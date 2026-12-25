"""Bounded owner-scoped text memory and timestamped, read-only rip facts.

Never store photographs, confirmation codes, credentials or live action state.
Conversation is not an execution authority. Storage lives in the local manager.
"""
from __future__ import annotations

import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import db

TTL = 24 * 3600
MAX_ROWS = 24
MAX_GLOBAL_ROWS = 1200

def timezone():
    try:
        return ZoneInfo(db.get_setting("assistant_timezone", "Europe/London"))
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")

def stamp(value=None):
    try:
        return datetime.fromtimestamp(time.time() if value is None else float(value), timezone()).isoformat(timespec="minutes")
    except (ValueError, TypeError, OSError, OverflowError):
        return None

def clean(value):
    value = str(value or "")[:1500]
    # Do not keep credentials accidentally pasted into chat.
    if re.search(r"(?i)\b(?:password|passcode|pin|api[ _-]?key|bot[ _-]?token|access[ _-]?token)\b\s*[:=]", value):
        return "[credential-like message omitted]"
    value = re.sub(r"\b[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{15,}\b", "[redacted]", value)
    return re.sub(r"(?i)\bconfirm\s+[a-f0-9]{4,16}\b", "confirm [code omitted]", value)

def history(scope, now=None):
    now = time.time() if now is None else now
    try:
        rows = db.query("SELECT role,text,created_at FROM assistant_conversation WHERE scope=? AND created_at>=? ORDER BY id DESC LIMIT 12", (scope, now-TTL))
        budget=3000; out=[]
        for row in rows:
            text=clean(row["text"])
            if budget<=0:break
            text=text[:min(budget,900)];budget-=len(text)
            out.append({"role":row["role"],"text":text,"time":stamp(row["created_at"])})
        return list(reversed(out))
    except Exception:
        return []

def record(scope, user, answer, now=None):
    now=time.time() if now is None else now
    try:
        with db.write() as conn:
            conn.execute("DELETE FROM assistant_conversation WHERE created_at<?",(now-TTL,))
            conn.executemany("INSERT INTO assistant_conversation(scope,role,text,created_at) VALUES (?,?,?,?)",
                             [(scope,"user",clean(user),now),(scope,"assistant",clean(answer),now)])
            conn.execute("DELETE FROM assistant_conversation WHERE scope=? AND id NOT IN (SELECT id FROM assistant_conversation WHERE scope=? ORDER BY id DESC LIMIT ?)",(scope,scope,MAX_ROWS))
            conn.execute("DELETE FROM assistant_conversation WHERE id NOT IN (SELECT id FROM assistant_conversation ORDER BY id DESC LIMIT ?)",(MAX_GLOBAL_ROWS,))
    except Exception:
        pass # Memory is optional; never interfere with the controller.

def clear(scope):
    try:
        with db.write() as conn:conn.execute("DELETE FROM assistant_conversation WHERE scope=?",(scope,))
    except Exception:
        pass

def transfer_state(row):
    if row["transfer_state"] != "complete":return row["transfer_state"]
    if not row["transfer_error"]:return "copied"
    err=str(row["transfer_error"]).casefold()
    return "verified in review" if "verified" in err and "review" in err else "needs attention"

def jobs(node_id, now=None):
    now=time.time() if now is None else now
    rows=db.query("""SELECT j.drive,j.title,j.year,j.media_type,j.season,j.disc,j.state,j.progress,
                    j.started_at,j.finished_at,j.last_message,j.updated_at,
                    q.state AS transfer_state,q.error AS transfer_error,q.finished_at AS transfer_finished,q.ai_state
                    FROM jobs_history j LEFT JOIN transfer_queue q USING(manager_job_id)
                    WHERE j.node_id=? AND (j.updated_at>=? OR j.state IN ('starting','ripping','verifying','cancelling'))
                    ORDER BY COALESCE(q.finished_at,j.finished_at,j.started_at,j.updated_at) DESC LIMIT 32""",(node_id,now-7*86400))
    out=[]
    for row in rows:
        rec={"drive":row["drive"],"title":str(row["title"] or "Unknown")[:150],"year":row["year"],
             "type":row["media_type"],"season":row["season"],"disc":row["disc"],"rip":row["state"],
             "start":stamp(row["started_at"]) if row["started_at"] else None,
             "finish":stamp(row["finished_at"]) if row["finished_at"] else None,
             "transfer":transfer_state(row),"transfer_finish":stamp(row["transfer_finished"]) if row["transfer_finished"] else None,
             "progress":row["progress"],"ai":row["ai_state"]}
        if row["state"] in {"failed","verification_failed","interrupted"}:rec["error"]=clean(row["last_message"])[:180]
        out.append({k:v for k,v in rec.items() if v is not None})
    return out

NUMBER_WORDS={"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,"eight":8,"nine":9,"ten":10,"fourteen":14,"thirty":30}
def date_window(message,now=None):
    """Return start/end datetimes and user-facing label for a requested period."""
    from datetime import timedelta
    now=now or datetime.now(timezone())
    midnight=now.replace(hour=0,minute=0,second=0,microsecond=0)
    m=re.search(r"(?i)\b(?:last|past)\s*(\d+|one|two|three|four|five|six|seven|eight|nine|ten|fourteen|thirty)\s*(days?|weeks?)\b",message)
    if m:
        n=int(m[1]) if m[1].isdigit() else NUMBER_WORDS[m[1].lower()]
        days=n*(7 if m[2].lower().startswith("week") else 1)
        if 1<=days<=366:return now-timedelta(days=days),now+timedelta(seconds=1),f"the past {n} {m[2].lower()}"
        return None
    if re.search(r"(?i)\b(?:last week|past week)\b",message):return now-timedelta(days=7),now+timedelta(seconds=1),"the past 7 days"
    if re.search(r"(?i)\b(?:yesterday|last night)\b",message):return midnight-timedelta(days=1),midnight,"yesterday"
    if re.search(r"(?i)\btoday\b",message):return midnight,now+timedelta(seconds=1),"today"
    m=re.search(r"(?i)\b(?:on|the)\s+(\d{1,2})(?:st|nd|rd|th)\b",message)
    if m:
        try:
            target=midnight.replace(day=int(m[1]))
            if target>midnight:
                end=midnight.replace(day=1)-timedelta(days=1);target=end.replace(day=int(m[1]))
            return target,target+timedelta(days=1),target.date().isoformat()
        except ValueError:return None
    return None

def failed_rips(node_id,message,now=None):
    if not re.search(r"(?i)\b(?:fail(?:ed|ures?|ing)?|interrupted)\b",message):return None
    if not re.search(r"(?i)\b(?:discs?|disks?|dvds?|rips?|ripping|drives?|how many|how much)\b",message):return None
    now=now or datetime.now(timezone())
    window=date_window(message,now) or (now.replace(hour=0,minute=0,second=0,microsecond=0),now,"today")
    start,end,label=window
    rows=db.query("""SELECT manager_job_id,title,year,media_type,season,disc,drive,state FROM jobs_history
        WHERE node_id=? AND state IN ('failed','verification_failed','interrupted')
        AND COALESCE(finished_at,updated_at)>=? AND COALESCE(finished_at,updated_at)<?""",(node_id,start.timestamp(),end.timestamp()))
    failed=[x for x in rows if x["state"]!="interrupted"];interrupted=len(rows)-len(failed)
    unique={}
    for x in failed:
        k=(str(x["title"] or x["manager_job_id"]).casefold(),x["year"],x["media_type"],x["season"],x["disc"])
        unique[k]=x["title"] or "Unknown disc"
    return {"label":label,"attempts":len(failed),"discs":len(unique),"interrupted":interrupted,"titles":list(unique.values())[:6]}
