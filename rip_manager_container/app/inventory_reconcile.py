"""Reconcile the physical queue against read-only Jellyfin movie/series metadata."""
from __future__ import annotations

import json, re, threading, time, unicodedata
import db
import assistant_jellyfin as jf

_lock=threading.Lock()
PAGE_SIZE=60
MAX_PAGES=250

def key(title):
    text=unicodedata.normalize("NFKD",str(title or "").casefold())
    text=re.sub(r"^007\s*[-:]\s*","",text)
    text="".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+",text.replace("&"," and ").replace("'","")))

def get_title_year(row):
    title=str(row.get("title") or "").strip()
    m=re.search(r"\s*\((19\d{2}|20\d{2})\)\s*$",title)
    year=row.get("year")
    if m and (not year or year==int(m[1])):return title[:m.start()].strip(),int(m[1])
    return title,year

def resolution(item):
    streams=item.get("MediaStreams") or []
    scores=[]
    for stream in streams:
        if stream.get("Type")!="Video" or stream.get("IsExternal"):continue
        w,h=stream.get("Width"),stream.get("Height")
        if not isinstance(w,int) or not isinstance(h,int) or w<=0 or h<=0:continue
        scores.append(3 if w>=3500 or h>=2000 else 2 if w>=1800 or h>=1000 else 1 if w>=640 or h>=470 else 0)
    return max(scores,default=0)

def required(fmt):
    return {"dvd":1,"br":2,"blu-ray":2,"bluray":2,"uhd br":3,"4k":3,"uhd":3,"dvd/br":2,"br/dvd":2,"vhs":1}.get(str(fmt or "").casefold().strip())

def catalogue():
    """Get complete bounded metadata pages; reject partial/changed snapshots."""
    cfg=jf.config()
    if not cfg["connected"]:raise ValueError("Connect Jellyfin in Rip Manager Assistant first")
    url=cfg["url"];uid=db.get_setting("assistant_jellyfin_user");device=db.get_setting("assistant_jellyfin_device");token=db.get_setting("assistant_jellyfin_token")
    rows=[];seen=set();total=None
    for page in range(MAX_PAGES):
        payload=jf._request(url,device,"GET","/Items",params={"UserId":uid,"Recursive":"true","IncludeItemTypes":"Movie,Series","Fields":"MediaStreams","EnableImages":"false","EnableUserData":"false","EnableTotalRecordCount":"true","IsMissing":"false","IsPlaceHolder":"false","SortBy":"SortName","SortOrder":"Ascending","StartIndex":len(rows),"Limit":PAGE_SIZE},token=token)
        items=payload.get("Items");n=payload.get("TotalRecordCount")
        if not isinstance(items,list) or not isinstance(n,int) or n<0 or (total is not None and total!=n):raise ValueError("Jellyfin catalogue changed during the check; retry")
        total=n
        for item in items:
            iid=item.get("Id")
            if not isinstance(iid,str) or iid in seen:raise ValueError("Jellyfin returned a duplicate or incomplete page; retry")
            seen.add(iid)
            rows.append({"id":iid,"name":item.get("Name"),"year":item.get("ProductionYear"),"kind":item.get("Type"),"quality":resolution(item)})
        if len(rows)==total:break
        if len(rows)>total or not items:raise ValueError("Jellyfin catalogue incomplete; nothing was changed")
    else:raise ValueError("Jellyfin catalogue is too large; nothing was changed")
    if not rows:raise ValueError("Jellyfin returned no movies or series; check library permissions")
    if not jf.config()["connected"] or token!=db.get_setting("assistant_jellyfin_token"):raise ValueError("Jellyfin connection changed during the check")
    return rows

def base_title(row):
    title,_=get_title_year(row)
    if row.get("media_type")=="tv":
        title=re.sub(r"(?i)\s*[-: ]*\b(?:seasons?\s*\d+|series\s*\d+|s\d{1,2})(?:\s*(?:disc|disk|d)\s*\d+)?\s*$","",title)
    return title.strip()

def enrich_year(row,idx,history):
    if row.get("year"):return False
    title,explicit=get_title_year(row)
    if explicit:row["year"]=explicit;row["year_source"]="Year in original title";return True
    matchkey=(row.get("media_type"),key(base_title(row)))
    local={x.get("year") for x in idx.get(matchkey,[]) if isinstance(x.get("year"),int)} | history.get(matchkey,set())
    if len(local)==1:
        row["year"]=next(iter(local));row["year_source"]="Local exact title (verify edition)"
        return True
    return False

def classify(row,by_key):
    title,year=get_title_year(row);kind=row.get("media_type")
    if str(row.get("year_source","")).endswith("(verify edition)"):year=None
    base=key(base_title(row))
    hits=by_key.get((kind,base),[])
    if not hits:return {"state":"no_match","reason":"No exact title match; not proof the title is missing"}
    if kind!="movie":return {"state":"review","reason":"Series exists; individual discs and episodes are not verified","matches":hits[:5]}
    if year:hits=[h for h in hits if h.get("year")==year]
    if len(hits)!=1 or not hits[0].get("year"):return {"state":"review","reason":"Release year or edition ambiguous","matches":hits[:5]}
    hit=hits[0]
    if re.search(r"(?i)\b(?:special edition|collector|director.?s cut|extended|unrated|3d|box set|collection|disc\s*\d|double feature|remaster)\b",title) or str(row.get("extras")).casefold()=="yes":return {"state":"review","reason":"Physical edition or extras may differ","matches":[hit]}
    disc_quality=required(row.get("format"))
    if not disc_quality or hit.get("quality",0)<disc_quality:return {"state":"review","reason":"Digital resolution is unknown or below the disc format","matches":[hit]}
    return {"state":"covered","reason":"Exact movie title"+(" and year" if year else " (sheet year not recorded)")+", adequate digital resolution; physical edition not guaranteed","matches":[hit]}

def check():
    if not _lock.acquire(blocking=False):raise ValueError("A Jellyfin inventory check is already running")
    try:
        before=[dict(x) for x in db.query("SELECT sheet_row,data_json FROM disc_inventory ORDER BY sheet_row")]
        if not before:raise ValueError("No physical inventory to check")
        catalog=catalogue();idx={}
        for item in catalog:
            kind={"Movie":"movie","Series":"tv"}.get(item["kind"])
            if kind and item.get("name"):idx.setdefault((kind,key(item["name"])),[]).append(item)
        history={}
        for j in db.query("SELECT DISTINCT title,year,media_type FROM jobs_history WHERE year IS NOT NULL"):
            try:history.setdefault((j["media_type"],key(j["title"])),set()).add(int(j["year"]))
            except (ValueError,TypeError):pass
        ts=int(time.time());updates=[];counts={"years_added":0,"covered":0,"review":0,"no_match":0,"queue_covered":0,"queue_remaining":0}
        for r in before:
            row=json.loads(r["data_json"])
            if not row.get("physical_confirmed"):continue
            if row.get("media_type") not in {"movie","tv"}:
                if row.get("need") is True and not row.get("byte_me") and not row.get("ripped"):counts["queue_remaining"]+=1
                continue
            if enrich_year(row,idx,history):counts["years_added"]+=1
            result=classify(row,idx)|{"checked_at":ts}
            row["jellyfin"]=result
            counts[result["state"]]+=1
            pending=row.get("need") is True and not row.get("byte_me") and not row.get("ripped")
            if pending:
                counts["queue_covered" if result["state"]=="covered" and not row.get("jellyfin_keep") else "queue_remaining"]+=1
            updates.append((json.dumps(row,ensure_ascii=False),r["sheet_row"]))
        with db.write() as conn:
            current=[dict(x) for x in conn.execute("SELECT sheet_row,data_json FROM disc_inventory ORDER BY sheet_row")]
            if current!=before:raise ValueError("Physical inventory changed during the check; retry")
            conn.executemany("UPDATE disc_inventory SET data_json=? WHERE sheet_row=?",updates)
        return counts|{"checked_at":ts,"library_items":len(catalog),"checked":len(updates)}
    finally:_lock.release()

async def periodic():
    """Metadata refresh only; does not trigger a Jellyfin library scan."""
    import asyncio, logging
    while True:
        await asyncio.sleep(3600)
        if jf.config()["connected"] and db.query_one("SELECT 1 FROM disc_inventory LIMIT 1"):
            try:await asyncio.to_thread(check)
            except Exception:logging.getLogger(__name__).warning("Physical inventory metadata refresh failed; previous results retained")
