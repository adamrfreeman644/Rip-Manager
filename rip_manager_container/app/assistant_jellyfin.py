"""Optional ordinary-account Jellyfin pairing and fixed metadata-only reads."""
from __future__ import annotations

import ipaddress, re, secrets, threading, time
from datetime import datetime, timedelta
from urllib.parse import urlsplit
import httpx
import db, assistant_context

_lock=threading.Lock()
_pending={}
_cache={}
MAX_BODY=2_000_000
TTL=300

def validate_url(value):
    p=urlsplit(value.strip())
    ip=ipaddress.ip_address(p.hostname or "")
    if not (ip.is_private or ip.is_loopback) or ip.is_unspecified or ip.is_multicast or ip.is_link_local or p.scheme not in {"http","https"} or p.username or p.password or p.query or p.fragment or p.path not in {"","/"}:
        raise ValueError("Use a private numeric IP and Jellyfin port, without credentials")
    return value.strip().rstrip("/")

def config():
    return {"url":db.get_setting("assistant_jellyfin_url",""),
            "connected":bool(db.get_setting("assistant_jellyfin_token","") and db.get_setting("assistant_jellyfin_user",""))}

def _request(url, device, method, path, params=None, body=None, token=""):
    url=validate_url(url)
    # These functions invoke fixed routes only; no user/model-provided path.
    auth=f'MediaBrowser Client="Rip Manager", Device="Rip Assistant", DeviceId="{device}", Version="0.25.34"'
    if token:auth+=f', Token="{token}"'
    with httpx.Client(timeout=5,follow_redirects=False,trust_env=False) as client:
        with client.stream(method,url+path,params=params,json=body,headers={"Authorization":auth,"Accept":"application/json"}) as response:
            response.raise_for_status()
            if response.headers.get("content-type","").split(";")[0]!="application/json":raise ValueError("Unexpected Jellyfin response")
            data=bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data)>MAX_BODY:raise ValueError("Jellyfin response too large")
    import json
    return json.loads(data)

def start(scope, url):
    url=validate_url(url)
    with _lock:
        now=time.monotonic()
        for key,entry in list(_pending.items()):
            if entry["expires"]<=now:_pending.pop(key,None)
        old=_pending.get(scope)
        if old and old["url"]==url:return {"state":"pending","code":old["code"]}
        if len(_pending)>=8:raise ValueError("Too many pending connections")
        device=secrets.token_hex(16)
        r=_request(url,device,"POST","/QuickConnect/Initiate",body={})
        code,secret=r.get("Code"),r.get("Secret")
        if r.get("Authenticated") is not False or not isinstance(code,str) or not re.fullmatch(r"[A-Za-z0-9]{6}",code) or not isinstance(secret,str) or not re.fullmatch(r"[A-Za-z0-9_+/=.-]{16,512}",secret):
            raise ValueError("Invalid Jellyfin pairing response")
        _pending[scope]={"url":url,"device":device,"code":code,"secret":secret,"expires":now+TTL,"checked":-999}
        return {"state":"pending","code":code}

def check(scope):
    with _lock:
        pending=_pending.get(scope);now=time.monotonic()
        if not pending or pending["expires"]<=now:
            _pending.pop(scope,None);return {"state":"expired"}
        if now-pending["checked"]<3:return {"state":"pending"}
        pending["checked"]=now
        url,device,secret=pending["url"],pending["device"],pending["secret"]
        state=_request(url,device,"GET","/QuickConnect/Connect",params={"secret":secret})
        if state.get("Authenticated") is not True:return {"state":"pending"}
        _pending.pop(scope,None)
        result=_request(url,device,"POST","/Users/AuthenticateWithQuickConnect",body={"Secret":secret})
        user=result.get("User") or {}; policy=user.get("Policy") or {}; token=result.get("AccessToken");uid=user.get("Id")
        if policy.get("IsAdministrator") is not False or policy.get("IsDisabled") is True or not isinstance(uid,str) or not re.fullmatch(r"[a-fA-F0-9-]{32,36}",uid) or not isinstance(token,str) or not re.fullmatch(r"[a-zA-Z0-9._-]{16,256}",token):
            return {"state":"rejected","message":"Use an ordinary non-admin Jellyfin account."}
        db.set_settings({"assistant_jellyfin_url":url,"assistant_jellyfin_user":uid,
                         "assistant_jellyfin_device":device,"assistant_jellyfin_token":token})
        _cache.clear()
        return {"state":"connected"}

def forget(scope):
    with _lock:
        _pending.pop(scope,None)
        db.set_settings({"assistant_jellyfin_token":"","assistant_jellyfin_user":"","assistant_jellyfin_device":""})
        _cache.clear()
        return {"state":"disconnected"}

def _items(params):
    cfg=config()
    if not cfg["connected"]:return None
    url,uid,device,token=cfg["url"],db.get_setting("assistant_jellyfin_user"),db.get_setting("assistant_jellyfin_device"),db.get_setting("assistant_jellyfin_token")
    query={"UserId":uid,"Recursive":"true","IncludeItemTypes":"Movie,Episode,Series","Fields":"DateCreated","EnableImages":"false","EnableUserData":"false","Limit":80,**params}
    key=(url,uid,device,tuple(sorted(query.items())))
    with _lock:
        found=_cache.get(key)
        if found and time.monotonic()-found[0]<60:return found[1]
        payload=_request(url,device,"GET","/Items",params=query,token=token)
        if not isinstance(payload.get("Items"),list):raise ValueError("Invalid Jellyfin items response")
        result=[]
        for item in payload["Items"][:80]:
            if item.get("Type") not in {"Movie","Series","Episode"}:continue
            result.append({k:item[k] for k in ("Name","Type","SeriesName","ProductionYear","ParentIndexNumber","IndexNumber","DateCreated") if k in item and isinstance(item[k],(str,int))})
        if len(_cache)>=32:_cache.clear()
        _cache[key]=(time.monotonic(),result)
        return result

def norm(value):
    return re.sub(r"[^a-z0-9]+"," ",str(value or "").casefold()).strip()

def facts(message, history, jobs, now=None):
    """Return current metadata only for a library-related question, not files or playback."""
    related=re.search(r"(?i)\b(jellyfin|library|indexed|added|published|available|watch)\b",message)
    previous=" ".join(str(r.get("text","")) for r in history[-4:])[-1400:]
    followup=re.search(r"(?i)\b(?:how many|yesterday|today|last night|(?:is|are|were|was)\s+(?:it|they|those|them)\s+(?:there|in the library)|(?:did|have|has)\s+(?:it|they|those|them)\s+(?:get added|been added))\b",message) and re.search(r"(?i)\b(jellyfin|library|indexed|added|published)\b",previous)
    if not (related or followup):return {"state":"not requested"}
    if not config()["connected"]:return {"state":"not connected; library indexing cannot be verified"}
    now=datetime.now(assistant_context.timezone()) if now is None else now
    try:
        context=norm(message+" "+previous)
        named=[j for j in jobs if len(norm(j.get("title")))>=5 and norm(j.get("title")) in context]
        named.sort(key=lambda j:norm(j.get("title")) not in norm(message))
        if not named and re.search(r"(?i)\b(?:they|those|them|ones|all|rips|discs)\b",message) and not re.search(r"(?i)\b(?:today|yesterday|last night|how many)\b",message):
            named=[j for j in jobs if j.get("rip")=="complete" and j.get("transfer") in {"copied","verified in review"}][:8]
        # Search exact known rip titles. A series match never verifies a disc or its episodes.
        matches=[];seen=set()
        for j in named[:4]:
            name=j["title"]
            if name in seen:continue
            seen.add(name)
            terms=[name]
            if j.get("type")=="tv" and " - " in name:terms=[name.split(" - ",1)[1]]
            items=_items({"SearchTerm":terms[0],"Limit":12}) or []
            exact=[i for i in items if norm(i.get("Name"))==norm(terms[0]) and ((j.get("type")=="tv" and i.get("Type") in {"Series","Episode"}) or (j.get("type")=="movie" and i.get("Type")=="Movie" and (not j.get("year") or j["year"]==i.get("ProductionYear"))))]
            matches.append({"requested":name,"exact":exact[:4],"possible":[i for i in items if i not in exact][:3],"disc_verified":False if j.get("type")=="tv" else None})
        recent=_items({"SortBy":"DateCreated","SortOrder":"Descending","IncludeItemTypes":"Movie,Episode","Limit":80}) or []
        date=now.date()-timedelta(days=1) if re.search(r"(?i)\b(?:yesterday|last night)\b",message) else now.date()
        rows=[]; dates=[]
        for i in recent:
            try:dt=datetime.fromisoformat(i.get("DateCreated","").replace("Z","+00:00"))
            except (ValueError,TypeError):continue
            if dt.tzinfo is None:continue
            dt=dt.astimezone(assistant_context.timezone())
            dates.append(dt.date())
            if dt.date()==date:rows.append({**i,"DateCreated":dt.isoformat(timespec="minutes")})
        return {"state":"verified metadata lookup","date":date.isoformat(),"new_count":len(rows),
                "complete_day":bool(len(dates)==len(recent) and (len(recent)<80 or (dates and min(dates)<date))),
                "recent_on_date":rows[:12],"named_matches":matches,
                "note":"DateCreated is the Jellyfin library date, not necessarily the scan time. No write or scan performed."}
    except Exception:
        return {"state":"unavailable; Jellyfin could not be verified"}
