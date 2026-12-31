"""Opt-in persistent FIFO for physical discs. Never starts a rip without a
human confirming a freshly detected disc on the reserved drive."""
from __future__ import annotations

import json
import logging
import sqlite3
import time

from fastapi import HTTPException
from pydantic import BaseModel, Field

import db
import disc_intake
import jobs
import nodes
from config import ACTIVE_JOB_STATES
from models import RipRequest

LOG = logging.getLogger(__name__)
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
LOCKED = ('reserved','starting','ripping','attention','failed')
TERMINAL = ('complete','skipped')
MEDIA_KEYS = ('title','year','media_type','season','disc','barcode','creator','narrator')


class QueueDisc(RipRequest):
    episodes: str = Field(default='', max_length=160)
    expected_label: str = Field(default='', max_length=160)


class QueueBatch(BaseModel):
    discs: list[QueueDisc] = Field(min_length=1, max_length=500)


class QueueToggle(BaseModel):
    enabled: bool


class ConfirmDisc(BaseModel):
    node_id: str
    drive: str
    confirmed: bool
    retry_failed: bool = False
    confirmed_label: str = Field(default='', max_length=160)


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
    rows=db.query('SELECT * FROM disc_queue ORDER BY CASE WHEN state IN (\'complete\',\'skipped\') THEN 1 ELSE 0 END,position,id LIMIT ? OFFSET ?',(limit,offset))
    counts={r['state']:r['n'] for r in db.query('SELECT state,COUNT(*) AS n FROM disc_queue GROUP BY state')}
    return {'enabled':enabled(),'counts':counts,'total':sum(counts.values()),'items':[item(r) for r in rows]}


def reservations():
    # Pause hides ordinary reservations, but uncertain/started actions must
    # remain visible and cannot be enqueued twice.
    states=LOCKED if enabled() else ('starting','ripping','attention','failed')
    marks=','.join('?' for _ in states)
    return {(r['node_id'],r['drive']):item(r) for r in db.query(f'SELECT * FROM disc_queue WHERE state IN ({marks})',states)}


def guard_manual(node_id,drive):
    reservation=reservations().get((node_id,drive.upper()))
    if reservation:
        raise HTTPException(409,'This drive has a disc queue assignment. Use Disc Queue to confirm, release or retry it.')


FAILED_RIP_STATES = ("failed","verification_failed","cancelled")


def _failure_reason(job):
    verification=job.get("verification") or {}
    parts=[]
    for value in (verification.get("error"),job.get("last_message"),job.get("current_operation")):
        if value and str(value).strip() and str(value).strip() not in parts:
            parts.append(str(value).strip())
    code=job.get("return_code")
    if code is not None:
        parts.append(f"Exit code {code}")
    return (" · ".join(parts) or "Rip failed; check the disc and retry or skip.")[:500]


def _is_empty(drive):
    # Unknown/read failure is not an empty physical slot. Only a positive tray
    # state can cause a queue assignment.
    return (drive.get('tray') or (drive.get('media') or {}).get('tray')) in ('open','empty')


def reconcile(node_id,drives,reported_jobs):
    """Called only on a fresh successful poll of both drives and jobs."""
    now=time.time()
    by_job={str(j.get('id')):j for j in reported_jobs if j.get('id')}
    with db.write() as c:
        rows=c.execute("SELECT * FROM disc_queue WHERE node_id=? AND state IN ('starting','ripping','attention')",(node_id,)).fetchall()
        for row in rows:
            jid=row['job_id']
            job=by_job.get(str(jid)) if jid else None
            if not jid:
                # Recover a lost command response only with a unique exact
                # matching job created after the recorded start claim.
                expected=json.loads(row['media_json'])
                matches=[j for j in reported_jobs if j.get('id') and str(j.get('id'))!=str(row['previous_job_id']) and str(j.get('drive','')).upper()==row['drive']
                         and j.get('started_at') and float(j['started_at']) >= row['updated_at']-2
                         and all((j.get('media') or {}).get(k)==expected.get(k) for k in MEDIA_KEYS)]
                if len(matches)==1:
                    job=matches[0];jid=str(job['id'])
                    c.execute('UPDATE disc_queue SET job_id=? WHERE id=?',(jid,row['id']))
                elif row['state']=='starting' and now-row['updated_at']>120:
                    c.execute("UPDATE disc_queue SET state='attention',error='Start response lost; check live job before retrying.' WHERE id=?",(row['id'],))
            if not job and jid:
                historical=c.execute("SELECT state,last_message,verification_json,raw_json FROM jobs_history WHERE manager_job_id=?",(f'{node_id}:{jid}',)).fetchone()
                if historical and historical['state'] in ('complete','failed','verification_failed','cancelled','interrupted'):
                    try: raw=json.loads(historical['raw_json'] or '{}')
                    except (ValueError,TypeError): raw={}
                    job={**raw,'state':historical['state'],'last_message':historical['last_message']}
            if job and job.get('state')=='interrupted':
                expected=json.loads(row['media_json'])
                # Automatic outage recovery may produce a replacement job ID.
                # Require exact identity and the same drive; never advance on
                # a mere stale or interrupted history record.
                resumed=[j for j in reported_jobs if j.get('id') and str(j['id'])!=str(jid)
                         and str(j.get('drive','')).upper()==row['drive']
                         and j.get('started_at') and float(j['started_at'])>=row['updated_at']-2
                         and all((j.get('media') or {}).get(k)==expected.get(k) for k in MEDIA_KEYS)]
                if len(resumed)==1:
                    job=resumed[0];jid=str(job['id'])
                    c.execute('UPDATE disc_queue SET job_id=? WHERE id=?',(jid,row['id']))
                else:
                    if row['state']!='attention':
                        c.execute("UPDATE disc_queue SET state='attention',error='Interrupted rip; waiting for recovery or operator review.' WHERE id=?",(row['id'],))
                    continue
            if not job: continue
            state=job.get('state')
            next_state='complete' if state=='complete' else 'failed' if state in ('failed','verification_failed','cancelled') else 'ripping' if state in ACTIVE_JOB_STATES else None
            if next_state and next_state!=row['state']:
                c.execute('UPDATE disc_queue SET state=?,error=?,updated_at=? WHERE id=?',
                          (next_state, None if next_state!='failed' else _failure_reason(job),now,row['id']))
        for row in c.execute("SELECT id,job_id FROM disc_queue WHERE node_id=? AND state='failed'",(node_id,)):
            failed=by_job.get(str(row['job_id']))
            if failed and failed.get('state') in FAILED_RIP_STATES:
                c.execute("UPDATE disc_queue SET error=? WHERE id=?",(_failure_reason(failed),row['id']))
        if not enabled(): return
        # Never assign the built-in test node physical work.
        if node_id=='simulator': return
        for drive in drives:
            name=str(drive.get('name') or '').upper()
            if not name or drive.get('exists') is False or drive.get('active_job') or not _is_empty(drive): continue
            if any(str(j.get('drive','')).upper()==name and j.get('state') in ACTIVE_JOB_STATES for j in reported_jobs): continue
            if not nodes.drive_preference(node_id,name,'enabled',True) or not nodes.drive_preference(node_id,name,'detect',True): continue
            if c.execute('SELECT 1 FROM pending_intake WHERE node_id=? AND drive=?',(node_id,name)).fetchone():continue
            if c.execute("SELECT 1 FROM disc_queue WHERE node_id=? AND drive=? AND state IN ('reserved','starting','ripping','attention','failed')",(node_id,name)).fetchone():continue
            row=c.execute("SELECT * FROM disc_queue WHERE state='queued' ORDER BY position,id LIMIT 1").fetchone()
            if not row:break
            c.execute("UPDATE disc_queue SET state='reserved',node_id=?,drive=?,updated_at=? WHERE id=?",(node_id,name,now,row['id']))
            jobs.add_event(c,node_id,None,name,'queue_swap',{'message':f"Drive {alias(name)} ready: insert {describe(row)}, then confirm.",'queue_id':row['id']})
    # No hardware command here. Waiting for the operator is intentional.


def toggle(value):
    # Do not cancel running/in-flight jobs. Turning mode off returns only
    # unconfirmed reservations to FIFO, allowing original manual controls.
    db.set_setting('disc_queue_enabled', int(value))
    if not value:
        with db.write() as c:
            c.execute("UPDATE disc_queue SET state='queued',node_id=NULL,drive=NULL,updated_at=? WHERE state='reserved'",(time.time(),))
    return {'enabled':enabled()}


def release(entry_id,skip=False):
    with db.write() as c:
        row=c.execute('SELECT * FROM disc_queue WHERE id=?',(entry_id,)).fetchone()
        if not row:raise HTTPException(404,'Disc not found')
        if row['state'] not in ('queued','reserved','failed'):
            raise HTTPException(409,'Cannot change a running or uncertain rip; inspect the recorded job first')
        c.execute("UPDATE disc_queue SET state=?,node_id=NULL,drive=NULL,job_id=NULL,error=NULL,updated_at=? WHERE id=?",
                  ('skipped' if skip else 'queued',time.time(),entry_id))
        if not skip:
            c.execute('UPDATE disc_queue SET position=(SELECT COALESCE(MAX(position),0)+1 FROM disc_queue) WHERE id=?',(entry_id,))
    return {'ok':True}


async def _fresh_retry(row):
    """Fresh terminal evidence only; never infer a retry from cached history."""
    if row['state']!='failed' or not row['job_id']:
        raise HTTPException(409,'No confirmed failed rip to retry')
    node=nodes.get_node(row['node_id'])
    drive=row['drive']
    if not nodes.drive_preference(row['node_id'],drive,'enabled',True) or not nodes.drive_preference(row['node_id'],drive,'detect',True):
        raise HTTPException(409,'Drive is disabled')
    try:
        live=await nodes.get_json(f'{nodes.base_url(node)}/drives/{drive}',nodes.headers_for(node),nodes.COMMAND_TIMEOUT)
        reported=await nodes.get_json(f'{nodes.base_url(node)}/jobs',nodes.headers_for(node))
    except Exception as exc:
        raise HTTPException(503,'Cannot verify the failed job and disc now; no retry started') from exc
    if not isinstance(live,dict) or not isinstance(reported,list) or live.get('active_job') or not disc_intake.media_is_ready(live):
        raise HTTPException(409,'Drive must be idle with the assigned disc detected before retry')
    if any(str(j.get('drive','')).upper()==drive and j.get('state') in ACTIVE_JOB_STATES for j in reported):
        raise HTTPException(409,'A job is active on this drive; no retry started')
    old=next((j for j in reported if str(j.get('id'))==str(row['job_id'])),None)
    expected=json.loads(row['media_json'])
    if old is None:
        # Node process restarts can erase in-memory jobs. Only a durable exact
        # terminal record, never an interrupted or uncertain one, may stand in.
        history=db.query_one("SELECT * FROM jobs_history WHERE manager_job_id=?",(f"{row['node_id']}:{row['job_id']}",))
        if not history or history['state'] not in FAILED_RIP_STATES:
            raise HTTPException(409,'The exact previous terminal job is unavailable; inspect before retrying')
        try: raw=json.loads(history['raw_json'] or '{}')
        except (ValueError,TypeError): raw={}
        if (str(raw.get('id'))!=str(row['job_id']) or raw.get('state')!=history['state']
                or raw.get('output_dir')!=history['output_dir'] or not raw.get('output_dir')
                or raw.get('started_at')!=history['started_at'] or raw.get('finished_at')!=history['finished_at']
                or not all(history[k]==expected.get(k) for k in MEDIA_KEYS)
                or history['drive']!=drive):
            raise HTTPException(409,'Persisted failed-job evidence is incomplete or disagrees with assignment')
        old={**raw,'_historical':True}
    if (old.get('state') not in FAILED_RIP_STATES or str(old.get('drive','')).upper()!=drive
            or not old.get('finished_at') or not old.get('started_at')
            or not all((old.get('media') or {}).get(k)==expected.get(k) for k in MEDIA_KEYS)):
        raise HTTPException(409,'The exact previous failed job is not confirmed; inspect it before retrying')
    if db.query_one("SELECT 1 FROM jobs_history WHERE node_id=? AND drive=? AND node_job_id!=? AND started_at>=? LIMIT 1",
                    (row['node_id'],drive,str(old['id']),float(old['started_at']))):
        raise HTTPException(409,'A newer job is recorded for this drive; inspect it before retrying')
    if any(str(j.get('drive','')).upper()==drive and str(j.get('id'))!=str(old['id'])
           and j.get('started_at') and float(j['started_at'])>=float(old['started_at']) for j in reported):
        raise HTTPException(409,'Another newer job exists on this drive; inspect it before retrying')
    media=live.get('media') or {}
    label=str(media.get('label') or '').strip()
    if not label or media.get('stale') or media.get('reason') in {'detected_cached','probe_error','probe_timeout'}:
        raise HTTPException(409,'A fresh physical disc label is required to confirm retry')
    expected_label=row['expected_label'] or row['confirmed_label']
    if expected_label and label.casefold()!=expected_label.strip().casefold():
        raise HTTPException(409,f'Disc label differs from expected {expected_label}; check the physical disc')
    return node,label,old


async def retry_check(entry_id):
    if not enabled():raise HTTPException(409,'Enable Disc Queue before retry')
    row=db.query_one('SELECT * FROM disc_queue WHERE id=?',(entry_id,))
    if not row:raise HTTPException(404,'Disc not found')
    _,label,old=await _fresh_retry(row)
    return {'label':label,'assignment':describe(row),'failure':_failure_reason(old),
            'job_id':str(old['id']),'historical':bool(old.get('_historical'))}


async def confirm(entry_id,req):
    if not req.confirmed or not enabled():raise HTTPException(409,'Enable Disc Queue and confirm the physical disc first')
    drive=req.drive.upper()
    row=db.query_one('SELECT * FROM disc_queue WHERE id=?',(entry_id,))
    if not row or row['state'] not in ('reserved','failed') or row['node_id']!=req.node_id or row['drive']!=drive:
        raise HTTPException(409,'Assignment changed; refresh the queue')
    retry=row['state']=='failed'
    if retry != req.retry_failed:
        raise HTTPException(409,'Explicitly confirm Retry queued disc; no retry started')
    if retry:
        node,label,old=await _fresh_retry(row)
        if not req.confirmed_label.strip() or req.confirmed_label.strip().casefold()!=label.casefold():
            raise HTTPException(409,'Detected disc changed since confirmation; check it again')
    else:
        node=nodes.get_node(req.node_id)
    if not nodes.drive_preference(req.node_id,drive,'enabled',True) or not nodes.drive_preference(req.node_id,drive,'detect',True):
        raise HTTPException(409,'Drive is disabled')
    if not retry:
        # Fresh node response, never stale cache or optimistic UI.
        try:
            live=await nodes.get_json(f'{nodes.base_url(node)}/drives/{drive}',nodes.headers_for(node),nodes.COMMAND_TIMEOUT)
        except Exception as exc:
            raise HTTPException(503,'Cannot verify drive now; no rip was started') from exc
        if not isinstance(live,dict) or live.get('active_job') or not disc_intake.media_is_ready(live):
            raise HTTPException(409,'Insert the assigned disc and wait for detection before confirming')
        label=(live.get('media') or {}).get('label') or ''
        expected=row['expected_label']
        if expected and label.strip().casefold()!=expected.strip().casefold():
            raise HTTPException(409,f'Disc label differs from expected {expected}; check the physical disc')
    if disc_intake.get(req.node_id,drive):
        raise HTTPException(409,'A manual intake is already assigned; no rip was started')
    media=json.loads(row['media_json'])
    rip=RipRequest(**media)
    # Compare-and-set before any remote command: two phones cannot start twice.
    with db.write() as c:
        if not enabled():raise HTTPException(409,'Queue was paused; no rip was started')
        changed=c.execute("UPDATE disc_queue SET state='starting',previous_job_id=?,job_id=NULL,confirmed_label=?,updated_at=? WHERE id=? AND state=? AND node_id=? AND drive=? AND job_id IS ?",
                          (row['job_id'] if retry else None,label,time.time(),entry_id,row['state'],req.node_id,drive,row['job_id'])).rowcount
        if not changed:raise HTTPException(409,'Already confirmed or assignment changed')
    try:
        payload=rip.node_payload(db.get_setting_bool('auto_eject',True))
        if retry:
            retry_payload={'job_id':str(old['id']),'confirmed_label':label,'media':payload}
            if old.get('_historical'):
                retry_payload['historical']={k:old[k] for k in ('drive','state','started_at','finished_at','output_dir','media')}
            result=await nodes.post(node,f'/drives/{drive}/retry-queued',retry_payload)
        else:
            result=await nodes.post(node,f'/drives/{drive}/rip',payload)
        job_id=jobs.record_started_job(req.node_id,drive,media,result)
        if not job_id:raise RuntimeError('Node did not return a job ID')
    except Exception as exc:
        # A transport failure can mean a command reached the node. Never
        # submit twice after timeout. Only explicit node rejection is retryable.
        rejection=isinstance(exc,HTTPException) and exc.status_code in (400,403,404,409,422,429,507)
        with db.write() as c:
            c.execute("UPDATE disc_queue SET state=?,error=?,job_id=? WHERE id=? AND state='starting'",
                      (row['state'] if rejection else 'attention',
                       (str(exc.detail)[:500] if rejection else 'Start not confirmed; inspect live job before retrying.'),
                       row['job_id'] if rejection else None,entry_id))
        raise HTTPException(409 if rejection else 503,str(exc.detail)[:500] if rejection else 'Start not confirmed; check the queue before trying again') from exc
    with db.write() as c:
        c.execute("UPDATE disc_queue SET state='ripping',job_id=?,updated_at=? WHERE id=? AND state='starting'",(job_id,time.time(),entry_id))
    return {'ok':True,'job_id':job_id}

def move_first(entry_id):
    with db.write() as c:
        changed=c.execute("UPDATE disc_queue SET position=(SELECT COALESCE(MIN(position),0)-1 FROM disc_queue),updated_at=? WHERE id=? AND state='queued'",(time.time(),entry_id)).rowcount
        if not changed:raise HTTPException(409,'Only unassigned queued discs can move to the front')
    return {'ok':True}


async def resolve_attention(entry_id):
    row=db.query_one("SELECT * FROM disc_queue WHERE id=? AND state='attention'",(entry_id,))
    if not row:raise HTTPException(409,'No uncertain start to resolve')
    node=nodes.get_node(row['node_id'])
    drive=row['drive']
    try:
        live=await nodes.get_json(f'{nodes.base_url(node)}/drives/{drive}',nodes.headers_for(node),nodes.COMMAND_TIMEOUT)
        reported=await nodes.get_json(f'{nodes.base_url(node)}/jobs',nodes.headers_for(node))
    except Exception as exc:raise HTTPException(503,'Node unavailable; do not retry yet') from exc
    if not isinstance(live,dict) or not isinstance(reported,list) or live.get('active_job') or not _is_empty(live):
        raise HTTPException(409,'Remove the disc and wait for the drive to report empty before releasing the uncertain start')
    if any(str(j.get('drive','')).upper()==drive and j.get('state') in ACTIVE_JOB_STATES for j in reported):
        raise HTTPException(409,'A job is still active; do not retry')
    # Refuse an uncertain duplicate if any matching completed or failed job
    # could be attributable to this start; leave evidence for operator review.
    if any(str(j.get('drive','')).upper()==drive and str(j.get('id'))!=str(row['job_id']) and j.get('started_at') and float(j['started_at'])>=row['updated_at']-2 for j in reported):
        raise HTTPException(409,'A recent job exists for this drive; inspect it before changing this assignment')
    with db.write() as c:
        if not c.execute("UPDATE disc_queue SET state='queued',node_id=NULL,drive=NULL,job_id=NULL,error=NULL,updated_at=? WHERE id=? AND state='attention'",(time.time(),entry_id)).rowcount:
            raise HTTPException(409,'Assignment changed; refresh')
    return {'ok':True}
