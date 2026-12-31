import asyncio
import hashlib
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import urllib.request
from urllib.parse import urlsplit

LOG = logging.getLogger(__name__)
CONFIG = Path('/config/ha-rip-notifier.json')
STATE = Path('/data/ha-rip-notifier-state.json')
DB = Path('/data/rip-manager.db')
TERMINAL = {'queue_swap','complete','failed','cancelled','verification_failed','interrupted','review','attention','needs_attention','verification_failed','error'}


def endpoint(value):
    p = urlsplit(value)
    if p.scheme not in ('http','https') or p.username or p.password or p.query or p.fragment or not p.port:
        raise ValueError('Invalid notification endpoint')
    ip = ipaddress.ip_address(p.hostname)
    if not any(ip in net for net in (ipaddress.ip_network('10.0.0.0/8'), ipaddress.ip_network('172.16.0.0/12'), ipaddress.ip_network('192.168.0.0/16'))):
        raise ValueError('Notification endpoint must be on a private IPv4 LAN')
    if not re.fullmatch(r'/api/webhook/[A-Za-z0-9_-]{32,128}',p.path):
        raise ValueError('Invalid webhook path')
    return value


def snapshot(db=DB):
    with sqlite3.connect(f'file:{db}?mode=ro',uri=True,timeout=2) as c:
        rows = c.execute('SELECT manager_job_id,title,drive,state FROM jobs_history').fetchall()
        transfers = c.execute('SELECT q.id,j.title,j.drive,q.state,q.error FROM transfer_queue q JOIN jobs_history j USING(manager_job_id)').fetchall()
        swaps=[]
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='disc_queue'").fetchone():
            swaps=c.execute("SELECT id,drive,media_json,episodes FROM disc_queue WHERE state='reserved'").fetchall()
    out = {}
    for key,title,drive,state in rows:
        out['job:'+str(key)] = (state, f'Drive {drive or "?"}: {title or "disc"} — rip {state}' + ('; awaiting transfer' if state=='complete' else ''))
    for key,title,drive,state,error in transfers:
        if state=='complete' and error:
            state = 'review' if 'verified' in error.casefold() and 'review' in error.casefold() else 'attention'
        detail = {'review':'verified on storage; episode identification pending','attention':'transfer requires attention','complete':'verified transfer complete; library scan follows'}.get(state,'transfer '+str(state))
        out['transfer:'+str(key)] = (state, f'{title or "disc"} (drive {drive or "?"}): {detail}')
    for key,drive,raw,episodes in swaps:
        item=json.loads(raw); bits=[item["title"]]
        if item.get("season") is not None: bits.append(f"Season {item['season']}")
        if item.get("disc") is not None: bits.append(f"Disc {item['disc']}")
        if episodes:bits.append(f"Episodes {episodes}")
        out["queue:"+str(key)+":"+str(drive)]=("queue_swap",f"Drive {'Ex' if drive=='EXTERNAL' else drive} ready: insert "+ " · ".join(bits)+", then confirm.")
    return out


def save_state(path, data):
    tmp = path.with_suffix('.tmp')
    fd = os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,'w') as f:
        json.dump(data,f,sort_keys=True)
        f.flush(); os.fsync(f.fileno())
    os.replace(tmp,path)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def send(url,key,message):
    body=json.dumps({'id':hashlib.sha256(key.encode()).hexdigest()[:24],'message':message[:500]}).encode()
    request=urllib.request.Request(endpoint(url),data=body,headers={'Content-Type':'application/json'},method='POST')
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    with opener.open(request,timeout=5) as res:
        if not 200<=res.status<300:
            raise OSError('notification delivery failed')


def transition(current, previous, deliver):
    next_state=dict(previous)
    for key,(state,msg) in current.items():
        if state==previous.get(key): continue
        if state in TERMINAL:
            try: deliver(key,msg)
            except Exception:
                # No endpoint or private title in logs; keep pending for retry.
                LOG.warning('Home Assistant rip notification could not be delivered; will retry')
                continue
        next_state[key]=state
    return {k:v for k,v in next_state.items() if k in current}


def tick(config=CONFIG,statefile=STATE,db=DB,sender=send):
    if not config.is_file():return
    url=endpoint(json.loads(config.read_text())['url'])
    current=snapshot(db)
    if not statefile.exists():
        save_state(statefile,{k:v[0] for k,v in current.items()})
        LOG.info('Home Assistant rip notifications baseline saved (no historical alerts)')
        return
    previous=json.loads(statefile.read_text())
    if not isinstance(previous,dict) or not all(isinstance(k,str) and isinstance(v,str) for k,v in previous.items()):
        raise ValueError('Invalid notification state')
    result=transition(current,previous,lambda key,msg:sender(url,key,msg))
    if result!=previous:save_state(statefile,result)


async def run():
    while True:
        try: await asyncio.to_thread(tick)
        except Exception: LOG.warning('Home Assistant rip notification check failed; will retry')
        await asyncio.sleep(30)
