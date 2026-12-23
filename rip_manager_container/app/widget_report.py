"""Optional private, aggregate-only Rip Manager widget reports; no node requests."""
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from datetime import datetime, timezone

_STATE_LOCK=threading.Lock()
_OBSERVATIONS={}
_LAST_WRITE=0.0
FRESH_SECONDS=45
MIN_INTERVAL=30
MAX_COUNT=1000000


def _countable(items):
    return isinstance(items,list) and all(isinstance(x,dict) for x in items) and len(items)<=MAX_COUNT


def observe(node_id, observed, drives, jobs, active_states):
    """Store aggregate from one successful complete poll; never use old partial cache."""
    if not os.environ.get('RIP_WIDGET_REPORT_DIR'):return
    summary=None
    if _countable(drives) and _countable(jobs):
        if (all(isinstance(x.get('state'),str) for x in jobs)
                and all('active_job' in x for x in drives)):
            summary={
                'activeJobs':sum(x['state'] in active_states for x in jobs),
                'activeDrives':sum(bool(x['active_job']) for x in drives),
                'totalDrives':len(drives),
            }
    _record(node_id,observed,summary)


def _record(node_id,observed,summary):
    with _STATE_LOCK:
        previous=_OBSERVATIONS.get(node_id)
        if previous is None or observed>=previous[0]:
            _OBSERVATIONS[node_id]=(observed,summary)


def invalidate(node_id,observed=None):
    if os.environ.get('RIP_WIDGET_REPORT_DIR'):
        _record(node_id,observed if observed is not None else time.time(),None)


def build_summary(nodes, pending_count, exhausted_count, observations, now):
    # Source selects only enabled, physical nodes; no identifiers in output.
    ids={n[0] for n in nodes}
    if type(pending_count) is not int or not 0<=pending_count<=MAX_COUNT:raise ValueError()
    if type(exhausted_count) is not int or not 0<=exhausted_count<=pending_count:raise ValueError()
    good=[]
    for node_id in ids:
        seen, summary=observations.get(node_id,(0,None))
        if summary is not None and 0<=now-seen<=FRESH_SECONDS:
            good.append((seen,summary))
    metrics={'queuedJobs':pending_count-exhausted_count,'exhaustedIntake':exhausted_count,
             'totalNodes':len(ids),'freshNodes':len(good),'unavailableNodes':len(ids)-len(good),
             'allNodesFresh':len(good)==len(ids)}
    observed=now
    if metrics['allNodesFresh']:
        if good: observed=min(seen for seen,_ in good)
        for key in ('activeJobs','activeDrives','totalDrives'):
            metrics[key]=sum(s[key] for _,s in good)
    return {'version':1,'kind':'rip-remote','observedAt':datetime.fromtimestamp(observed,timezone.utc).isoformat(),'metrics':metrics}


def _write(directory, report):
    dest=Path(directory)/'rip-remote.json'
    fd,name=tempfile.mkstemp(prefix='.rip-widget-',dir=directory)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as handle:
            json.dump(report,handle,separators=(',',':'),allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
            os.fchmod(handle.fileno(),0o640)
        os.replace(name,dest)
    finally:
        try:os.unlink(name)
        except FileNotFoundError:pass


def publish(db, max_attempts, now=None):
    """Call after poll_once. Nothing runs or opens a new network connection."""
    global _LAST_WRITE
    directory=os.environ.get('RIP_WIDGET_REPORT_DIR')
    if not directory:return
    now=time.time() if now is None else now
    with _STATE_LOCK:
        if now-_LAST_WRITE<MIN_INTERVAL:return
        _LAST_WRITE=now
        observations=dict(_OBSERVATIONS)
    # SQL only counts pending rows for actual enabled nodes, not titles or jobs.
    # Exclude simulator using existing source's criteria.
    nodes=db.query("SELECT id FROM nodes WHERE enabled=1 AND id!='simulator' AND url NOT LIKE '%simulator-node%'")
    node_ids=[(n['id'],) for n in nodes]
    counts=db.query_one("""
        SELECT COUNT(*) AS pending,
        COALESCE(SUM(CASE WHEN COALESCE(p.attempts,0)>=? THEN 1 ELSE 0 END),0) AS exhausted
        FROM pending_intake p JOIN nodes n ON n.id=p.node_id
        WHERE n.enabled=1 AND n.id!='simulator' AND n.url NOT LIKE '%simulator-node%'
        """,(max_attempts,))
    report=build_summary(node_ids,int(counts['pending']),int(counts['exhausted']),observations,now)
    _write(directory,report)
