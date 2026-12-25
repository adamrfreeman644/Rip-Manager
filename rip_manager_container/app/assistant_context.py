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
