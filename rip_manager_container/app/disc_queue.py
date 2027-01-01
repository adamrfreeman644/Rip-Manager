"""Optional manual FIFO: offers metadata only, never controls drives or starts jobs."""
from __future__ import annotations

import json
import sqlite3
import time

from fastapi import HTTPException
from pydantic import BaseModel, Field

import db
import nodes
from models import RipRequest

SCHEMA = """
CREATE TABLE IF NOT EXISTS disc_queue (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  position INTEGER NOT NULL, identity TEXT NOT NULL, media_json TEXT NOT NULL,
  episodes TEXT NOT NULL DEFAULT '', expected_label TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL DEFAULT 'queued',
  node_id TEXT, drive TEXT, job_id TEXT, error TEXT,
  confirmed_label TEXT NOT NULL DEFAULT '', previous_job_id TEXT,
  created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_disc_queue_order ON disc_queue(state,position,id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_disc_queue_slot ON disc_queue(node_id,drive)
WHERE state IN ('reserved','starting','ripping','attention','failed');
CREATE UNIQUE INDEX IF NOT EXISTS idx_disc_queue_identity ON disc_queue(identity)
WHERE state IN ('queued','reserved','starting','ripping','attention','failed');
"""
MEDIA_KEYS = ('title','year','media_type','season','disc','barcode','creator','narrator')


class QueueDisc(RipRequest):
    episodes: str = Field(default='', max_length=160)
    expected_label: str = Field(default='', max_length=160)


class QueueBatch(BaseModel):
    discs: list[QueueDisc] = Field(min_length=1, max_length=500)


class QueueToggle(BaseModel):
    enabled: bool


class LoadNext(BaseModel):
    node_id: str = Field(min_length=1, max_length=80)
    drive: str = Field(min_length=1, max_length=80, pattern=r'^[A-Za-z0-9_-]+$')


def enabled() -> bool:
    return db.get_setting_bool('disc_queue_enabled', False)


def alias(drive):
    return 'Ex' if drive == 'EXTERNAL' else drive


def describe(row):
    media=json.loads(row['media_json'])
    parts=[media['title']]
    if media.get('year') and str(media['year']) not in parts[0]: parts[0]+=f" ({media['year']})"
    if media.get('season') is not None: parts.append(f"Season {media['season']}")
    if media.get('disc') is not None: parts.append(f"Disc {media['disc']}")
    if row['episodes']: parts.append(f"Episodes {row['episodes']}")
    return ' · '.join(parts)


def item(row):
    return {**{k:row[k] for k in row.keys() if k not in ('media_json','identity')},
            'media':json.loads(row['media_json']), 'label':describe(row)}


def _identity(req):
    # No duplicate unfinished queue items even when the same box-set barcode
    # applies to all discs. Season and disc are part of the identity.
    return json.dumps([req.title.strip().casefold(), req.year, req.media_type,
                       req.season, req.disc, (req.creator or '').strip().casefold()],
                      separators=(',',':'))


def add_batch(batch):
    entries=[]
    for req in batch.discs:
        if not req.title.strip() or not req.media_type or req.year is None:
            raise HTTPException(422,'Title, year and media type are required')
        if req.media_type=='tv' and (req.season is None or not req.disc):
            raise HTTPException(422,'TV discs require season and disc number')
        if req.media_type in ('music','audiobook') and not req.disc:
            raise HTTPException(422,'Audio discs require a disc number')
        fields={k:getattr(req,k) for k in MEDIA_KEYS}
        fields['title']=fields['title'].strip()
        entries.append((_identity(req),json.dumps(fields),req.episodes.strip(),req.expected_label.strip()))
    now=time.time()
    ids=[]
    try:
        with db.write() as c:
            pos=c.execute('SELECT COALESCE(MAX(position),0) FROM disc_queue').fetchone()[0]
            for i,(identity,media,ep,label) in enumerate(entries,1):
                cursor=c.execute("""INSERT INTO disc_queue(position,identity,media_json,episodes,expected_label,created_at,updated_at)
                    VALUES (?,?,?,?,?,?,?)""",(pos+i,identity,media,ep,label,now,now))
                ids.append(cursor.lastrowid)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409,'An unfinished copy of this disc is already queued; no discs were added') from exc
    return ids


def status(offset=0,limit=100):
    rows=db.query("SELECT * FROM disc_queue ORDER BY CASE WHEN state='queued' THEN 0 WHEN state IN ('failed','attention') THEN 1 ELSE 2 END,position,id LIMIT ? OFFSET ?",(limit,offset))
    counts={r['state']:r['n'] for r in db.query('SELECT state,COUNT(*) AS n FROM disc_queue GROUP BY state')}
    return {'enabled':enabled(),'counts':counts,'total':sum(counts.values()),'items':[item(r) for r in rows]}


def init_db():
    # Adopt the existing stack without starting, registering or controlling a drive.
    with db.write() as c:
        c.executescript(SCHEMA)
        # Legacy reservations represented automatic proposals only. Return those
        # to the stack; keep failed and completed histories intact.
        c.execute("UPDATE disc_queue SET state='queued',node_id=NULL,drive=NULL,updated_at=? WHERE state='reserved'", (time.time(),))


def availability():
    return {"available": enabled() and bool(db.query_one("SELECT 1 FROM disc_queue WHERE state='queued' LIMIT 1"))}


def toggle(value):
    db.set_setting('disc_queue_enabled', int(value))
    return {"enabled": enabled()}


def move_first(entry_id):
    try:
        with db.write() as c:
            changed=c.execute("UPDATE disc_queue SET state='queued',position=(SELECT COALESCE(MIN(position),0)-1 FROM disc_queue),node_id=NULL,drive=NULL,job_id=NULL,error=NULL,updated_at=? WHERE id=? AND state IN ('queued','loaded','failed','skipped')",(time.time(),entry_id)).rowcount
            if not changed: raise HTTPException(409,"This disc cannot be returned; check its history first")
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409,"An unfinished copy of this disc is already in the stack") from exc
    return {"ok":True}


def skip(entry_id):
    with db.write() as c:
        changed=c.execute("UPDATE disc_queue SET state='skipped',updated_at=? WHERE id=? AND state IN ('queued','loaded','failed')", (time.time(),entry_id)).rowcount
        if not changed: raise HTTPException(409,"This disc cannot be skipped")
    return {"ok":True}


async def load_next(req):
    """Explicitly hand off ONE item to the existing manual form. No rip API
    calls, no pending intake writes, no polling hooks, no reservation guards."""
    if not enabled(): raise HTTPException(409,"Disc Queue is disabled")
    drive=req.drive.upper()
    if req.node_id=='simulator': raise HTTPException(409,"Use a physical drive for the real disc queue")
    node=nodes.get_node(req.node_id)
    if not node["enabled"] or not nodes.drive_preference(req.node_id,drive,'enabled',True) or not nodes.drive_preference(req.node_id,drive,'detect',True):
        raise HTTPException(409,"Drive is unavailable")
    try:
        live=await nodes.get_json(f'{nodes.base_url(node)}/drives/{drive}',nodes.headers_for(node),nodes.COMMAND_TIMEOUT)
    except Exception as exc:
        raise HTTPException(503,"Cannot verify the drive right now") from exc
    if not isinstance(live,dict) or live.get('exists') is False or live.get('active_job'):
        raise HTTPException(409,"Drive is already assigned or not connected")
    with db.write() as c:
        if not enabled(): raise HTTPException(409,"Disc Queue is disabled")
        if c.execute("SELECT 1 FROM pending_intake WHERE node_id=? AND drive=?",(req.node_id,drive)).fetchone():
            raise HTTPException(409,"Drive already has disc details")
        row=c.execute("SELECT * FROM disc_queue WHERE state='queued' ORDER BY position,id LIMIT 1").fetchone()
        if not row: raise HTTPException(409,"The queue is empty")
        # Validate the full metadata before taking an item out of the stack.
        RipRequest(**json.loads(row["media_json"]))
        changed=c.execute("UPDATE disc_queue SET state='loaded',node_id=?,drive=?,job_id=NULL,error=NULL,updated_at=? WHERE id=? AND state='queued'",(req.node_id,drive,time.time(),row["id"])).rowcount
        if not changed: raise HTTPException(409,"Queue changed; try again")
        result=item(c.execute("SELECT * FROM disc_queue WHERE id=?",(row["id"],)).fetchone())
    return result
