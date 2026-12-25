"""Authenticated local chat and opt-in private Discord settings."""
from __future__ import annotations
import base64, hashlib, ipaddress
from urllib.parse import urlsplit
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
import auth, db, rip_assistant, discord_assistant, assistant_jellyfin
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from config import SESSION_COOKIE

router=APIRouter(prefix='/api/assistant',tags=['assistant'])


def _owner(request):
    # Unlike ordinary read-only manager routes, remote assistant control may not
    # be enabled or used without the existing PIN-authenticated session.
    cookie=request.cookies.get(SESSION_COOKIE)
    if not db.get_setting_bool('lock_enabled') or not auth.session_valid(cookie):
        raise HTTPException(401,'Unlock Rip Manager with its PIN before using Assistant')
    return hashlib.sha256(cookie.encode()).hexdigest()


class Chat(BaseModel):
    message: str=Field(default='',max_length=1000)
    images: list[str]=Field(default_factory=list,max_length=2)


@router.post('/chat')
async def chat(req:Chat,request:Request):
    key=_owner(request);images=[]
    for value in req.images:
        if len(value)>11_200_000 or not value.startswith(('data:image/jpeg;base64,','data:image/png;base64,','data:image/webp;base64,')):
            raise HTTPException(422,'Only JPEG, PNG or WebP photos up to 8 MB')
        try:raw=base64.b64decode(value.split(',',1)[1],validate=True)
        except ValueError:raise HTTPException(422,'Invalid photo') from None
        if len(raw)>8*1024*1024:raise HTTPException(422,'Photo too large')
        images.append(raw)
    return await rip_assistant.reply('web:'+key,req.message,images)


class AssistantSettings(BaseModel):
    model:str=Field(min_length=1,max_length=150)
    vision_model:str=Field(min_length=1,max_length=150)
    node_id:str=Field(default='',max_length=80)
    text_url:str=Field(default='',max_length=200)
    vision_url:str=Field(default='',max_length=200)
    timezone:str=Field(default='Europe/London',max_length=80)


def _url(value):
    if not value:return ''
    p=urlsplit(value)
    try:ip=ipaddress.ip_address(p.hostname or '')
    except ValueError:raise HTTPException(422,'Use private numeric IP for local Ollama') from None
    if not (ip.is_private or ip.is_loopback) or ip.is_unspecified or ip.is_multicast or ip.is_link_local or p.scheme not in {'http','https'} or p.username or p.password or p.query or p.fragment or p.path not in {'','/'}:
        raise HTTPException(422,'Use a local Ollama URL without credentials')
    return value.rstrip('/')


@router.get('/settings')
def settings(request:Request):
    _owner(request)
    return {**rip_assistant.settings(),'nodes':rip_assistant._visible_nodes(),'discord':discord_assistant.config(),'jellyfin':assistant_jellyfin.config()}


@router.put('/settings')
def save(req:AssistantSettings,request:Request):
    _owner(request)
    if req.node_id and req.node_id not in {n['id'] for n in rip_assistant._visible_nodes()}:raise HTTPException(422,'Unknown physical node')
    try:ZoneInfo(req.timezone)
    except (ZoneInfoNotFoundError,ValueError):raise HTTPException(422,'Use a valid IANA time zone, e.g. Europe/London') from None
    db.set_settings({'assistant_timezone':req.timezone,'assistant_model':req.model,'assistant_vision_model':req.vision_model,'assistant_node_id':req.node_id,'assistant_text_url':_url(req.text_url),'assistant_vision_url':_url(req.vision_url)})
    return settings(request)


class DiscordSettings(BaseModel):
    enabled:bool=False
    token:str=Field(default='',repr=False)
    guild:str=Field(default='',max_length=22)
    channel:str=Field(default='',max_length=22)
    owner:str=Field(default='',max_length=22)
    notifications:bool=False


@router.put('/discord')
def discord_settings(req:DiscordSettings,request:Request):
    _owner(request)
    try:return discord_assistant.save(req.model_dump())
    except ValueError as e:raise HTTPException(422,str(e)) from None


class JellyfinStart(BaseModel):
    url:str=Field(min_length=1,max_length=200)

@router.post('/jellyfin/start')
def jellyfin_start(req:JellyfinStart,request:Request):
    key=_owner(request)
    try:return assistant_jellyfin.start(key,req.url)
    except Exception:raise HTTPException(422,'Cannot start Jellyfin Quick Connect; check the local URL and Quick Connect setting.') from None

@router.post('/jellyfin/check')
def jellyfin_check(request:Request):
    key=_owner(request)
    try:return assistant_jellyfin.check(key)
    except Exception:raise HTTPException(422,'Jellyfin pairing could not be completed; check the code and ordinary account.') from None

@router.post('/jellyfin/disconnect')
def jellyfin_disconnect(request:Request):
    key=_owner(request)
    return assistant_jellyfin.forget(key)
