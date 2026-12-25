"""Slow, restart-safe, user-authorized OMDb title/year enrichment."""
from __future__ import annotations
import asyncio, json, re, time
from datetime import datetime, timezone
import db
import httpx
from inventory_reconcile import key, base_title

DAILY_LIMIT=60
SECONDS_BETWEEN=90

def _next():
    rows=[json.loads(x["data_json"]) for x in db.query("SELECT data_json FROM disc_inventory")]
    # Complete at least one local metadata pass before sending unresolved titles.
    if not any((x.get("jellyfin") or {}).get("checked_at") for x in rows):return None
    candidates=[]
    for r in rows:
        if not r.get("physical_confirmed") or r.get("year") or r.get("media_type") not in {"movie","tv"} or r.get("year_attempt") or len((r.get("year_candidates") or {}).get("years",[]))>1:continue
        title=base_title(r)
        if not title or len(title)>150 or re.search(r"(?i)\b(?:collection|box ?set|trilogy|double bill|edition|cut|vol(?:ume)?\s+\d|lots)\b",title) or "/" in title:continue
        candidates.append((r,title))
    candidates.sort(key=lambda p:(not (p[0].get("need") is True and not p[0].get("byte_me") and not p[0].get("ripped")),p[0]["sheet_row"]))
    return candidates[0] if candidates else None

def _lookup(title,kind,api_key):
    # Only title, public media type, and the existing OMDb authentication key.
    with httpx.Client(timeout=8,trust_env=False,follow_redirects=False) as client:
        response=client.get("https://www.omdbapi.com/",params={"apikey":api_key,"t":title,"type":"movie" if kind=="movie" else "series"})
        if response.status_code in (401,403,429):return "paused",None
        response.raise_for_status()
        result=response.json()
    if result.get("Response")!="True":
        msg=str(result.get("Error") or "").lower()
        if any(t in msg for t in ("limit","key","quota","too many")):return "paused",None
        return "no exact match",None
    match=re.match(r"^(18\d{2}|19\d{2}|20\d{2})",str(result.get("Year") or ""))
    if not match or key(result.get("Title"))!=key(title) or result.get("Type")!=("movie" if kind=="movie" else "series"):return "no exact match",None
    return "metadata candidate",int(match[1])

def tick(now=None):
    ts=int(time.time() if now is None else now)
    if not db.get_setting_bool("inventory_omdb_enrichment",False):return "disabled"
    api_key=str(db.get_setting("metadata_omdb_key","") or "").strip()
    if not api_key or not db.get_setting_bool("metadata_omdb",True):return "unconfigured"
    if ts<int(db.get_setting("inventory_year_pause_until","0") or 0):return "paused"
    day=datetime.fromtimestamp(ts,timezone.utc).date().isoformat()
    count=int(db.get_setting("inventory_year_count","0") or 0) if db.get_setting("inventory_year_day","")==day else 0
    if count>=DAILY_LIMIT:return "daily limit"
    if ts-int(db.get_setting("inventory_year_last_attempt","0") or 0)<SECONDS_BETWEEN:return "waiting"
    next_item=_next()
    if not next_item:return "complete or awaiting local check"
    row,title=next_item
    # Reserve quota before any call, including failures and restarts.
    db.set_settings({"inventory_year_day":day,"inventory_year_count":str(count+1),"inventory_year_last_attempt":str(ts)})
    try:status,year=_lookup(title,row["media_type"],api_key)
    except Exception:
        db.set_setting("inventory_year_pause_until",str(ts+900));return "waiting after failure"
    if status=="paused":
        db.set_setting("inventory_year_pause_until",str(ts+86400));return "paused"
    with db.write() as conn:
        for r in conn.execute("SELECT sheet_row,data_json FROM disc_inventory"):
            current=json.loads(r["data_json"])
            if current.get("year") or current.get("media_type")!=row["media_type"] or key(base_title(current))!=key(title):continue
            current["year_attempt"]={"at":ts,"state":status}
            if year:
                current["year"]=year;current["year_source"]="OMDb exact title (verify edition)"
            conn.execute("UPDATE disc_inventory SET data_json=? WHERE sheet_row=?",(json.dumps(current,ensure_ascii=False),r["sheet_row"]))
    return status

async def periodic():
    while True:
        await asyncio.sleep(SECONDS_BETWEEN)
        try:await asyncio.to_thread(tick)
        except Exception:pass
