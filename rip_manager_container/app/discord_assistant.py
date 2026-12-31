"""Opt-in private Discord transport for the constrained rip assistant."""
from __future__ import annotations
import asyncio, time, re
import db, rip_assistant
import disc_queue

_task=None; _client=None; _state='disabled'; _config_key=None
_seen=set()


def config():
    return {'enabled':db.get_setting_bool('assistant_discord_enabled'),
            'token_set':bool(db.get_setting('assistant_discord_token','')),
            'guild':db.get_setting('assistant_discord_guild',''),
            'channel':db.get_setting('assistant_discord_channel',''),
            'owner':db.get_setting('assistant_discord_owner',''),
            'notifications':db.get_setting_bool('assistant_discord_notifications'),
            'status':_state}


def save(value):
    token=value.get('token') or db.get_setting('assistant_discord_token','')
    enabled=value['enabled']; guild=value.get('guild',''); channel=value.get('channel',''); owner=value.get('owner','')
    if enabled and (not db.get_setting_bool('lock_enabled') or not token or not all(re.fullmatch(r'\d{16,22}',v) for v in [guild,channel,owner])):
        raise ValueError('Enable the Rip Manager PIN and enter the bot token, server, private channel and owner IDs')
    if len(token)>300 or (token and not re.fullmatch(r'[A-Za-z0-9._-]+',token)):raise ValueError('Invalid bot token format')
    db.set_settings({'assistant_discord_enabled':int(enabled),'assistant_discord_token':token,
      'assistant_discord_guild':guild,'assistant_discord_channel':channel,'assistant_discord_owner':owner,
      'assistant_discord_notifications':int(value.get('notifications',False))})
    # Invalidates every previous pending Discord action on configuration change.
    for key in list(rip_assistant._sessions):
        if key.startswith('discord:'):rip_assistant._sessions.pop(key,None)
    return config()


def allowed(message,cfg):
    return bool(cfg['enabled'] and db.get_setting_bool('lock_enabled') and not message.author.bot and message.guild
        and str(message.guild.id)==cfg['guild'] and str(message.channel.id)==cfg['channel']
        and str(message.author.id)==cfg['owner'] and not message.channel.permissions_for(message.guild.default_role).view_channel)


def _private(channel,cfg):
    return bool(channel and channel.guild and str(channel.id)==cfg['channel'] and str(channel.guild.id)==cfg['guild']
                and not channel.permissions_for(channel.guild.default_role).view_channel)


def _snapshot():
    try:n=rip_assistant._node()
    except Exception:return {}
    out={}
    for row in db.query("SELECT manager_job_id,title,drive,state FROM jobs_history WHERE node_id=? ORDER BY updated_at DESC LIMIT 80",(n['id'],)):
        out['job:'+row['manager_job_id']]=(row['state'],f"Drive {row['drive']} · {row['title'] or 'disc'}: {row['state']}")
    for row in db.query("SELECT q.id,q.state,q.error,q.ai_state,j.title FROM transfer_queue q JOIN jobs_history j USING(manager_job_id) WHERE j.node_id=? ORDER BY q.id DESC LIMIT 80",(n['id'],)):
        state=('review' if 'verified' in (row['error'] or '').casefold() and 'review' in (row['error'] or '').casefold() else 'attention') if row['state']=='complete' and row['error'] else row['state']
        out['transfer:'+str(row['id'])]=(state,f"{row['title']}: verified in review; identification pending" if state=='review' else f"{row['title']}: transfer {state}")
    for (node_id,drive),row in disc_queue.reservations().items():
        if node_id==n["id"] and row["state"]=="reserved":
            out[f"queue:{row['id']}:{drive}"]=("queue_swap",f"Drive {disc_queue.alias(drive)} ready: insert {row['label']}, then confirm on Rip Manager.")
    return out


async def _run(cfg,token):
    global _client,_state
    import discord
    intents=discord.Intents.none(); intents.guilds=True;intents.guild_messages=True;intents.message_content=True
    client=discord.Client(intents=intents,allowed_mentions=discord.AllowedMentions.none())
    _client=client;_state='connecting'
    seen=_snapshot()
    async def notify():
        nonlocal seen
        await client.wait_until_ready()
        while not client.is_closed():
            await asyncio.sleep(30)
            current=_snapshot(); live=config()
            if live['enabled'] and live['notifications'] and db.get_setting_bool('lock_enabled'):
                channel=client.get_channel(int(live['channel']))
                if _private(channel,live):
                    for key,(state,message) in current.items():
                        if state in {'complete','failed','review','attention','queue_swap'} and (key not in seen or seen[key][0]!=state):
                            await channel.send(message[:1800],allowed_mentions=discord.AllowedMentions.none())
            seen=current
    @client.event
    async def on_ready():
        global _state
        _state='connected' if _private(client.get_channel(int(cfg['channel'])),cfg) else 'channel unavailable or not private'
    @client.event
    async def on_message(message):
        live=config()
        if not allowed(message,live) or message.id in _seen:return
        if (time.time()-message.created_at.timestamp())>180:return
        _seen.add(message.id)
        if len(_seen)>500:_seen.clear();_seen.add(message.id)
        if len(message.attachments)>2:
            await message.reply('Send up to two case photos.',mention_author=False);return
        images=[]
        for attachment in message.attachments:
            if attachment.size>8*1024*1024 or attachment.content_type not in {'image/jpeg','image/png','image/webp'}:
                await message.reply('Only JPEG, PNG or WebP photos up to 8 MB are supported.',mention_author=False);return
            images.append(await attachment.read())
        async with message.channel.typing():
            r=await rip_assistant.reply(f"discord:{live['guild']}:{live['channel']}:{live['owner']}",message.content,images)
        # If access changed while the model was thinking, do not send to the old channel.
        if not allowed(message,config()):return
        text=r['reply']
        for i in range(0,len(text),1800):await message.reply(text[i:i+1800],mention_author=False,allowed_mentions=discord.AllowedMentions.none())
    notification=asyncio.create_task(notify())
    try:await client.start(token,reconnect=True)
    except Exception:_state='connection failed — check bot token, channel access and Message Content Intent'
    finally:
        notification.cancel()
        await asyncio.gather(notification,return_exceptions=True)
        await client.close();_client=None


async def _supervise():
    global _state,_config_key
    running=None
    try:
        while True:
            cfg=config(); token=db.get_setting('assistant_discord_token','')
            ready=cfg['enabled'] and cfg['token_set'] and db.get_setting_bool('lock_enabled') and all(re.fullmatch(r'\d{16,22}',cfg[k]) for k in ('guild','channel','owner'))
            key=(bool(ready),cfg['guild'],cfg['channel'],cfg['owner'],token)
            if key!=_config_key:
                if running:
                    if _client:await _client.close()
                    running.cancel();await asyncio.gather(running,return_exceptions=True);running=None
                _config_key=key
                if ready:running=asyncio.create_task(_run(cfg,token))
                else:_state='disabled'
            if running and running.done():
                try:running.result()
                except Exception:_state='Discord connection failed'
                running=None
            await asyncio.sleep(5)
    finally:
        if _client:await _client.close()
        if running:running.cancel();await asyncio.gather(running,return_exceptions=True)
        _state='disabled';_config_key=None


def start():
    global _task
    if not _task or _task.done():_task=asyncio.create_task(_supervise())


async def stop():
    global _task
    if _task:_task.cancel();await asyncio.gather(_task,return_exceptions=True);_task=None
