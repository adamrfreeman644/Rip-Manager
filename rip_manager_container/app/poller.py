"""The background poll loop.

Responsibilities:
- ask every enabled node for health, drives, jobs and statistics
- cache the last good answer so a slow node never blanks the GUI
- keep job history and the event stream up to date
- start any Wait for Disc request as soon as its disc appears
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time
from typing import List, Optional

from config import ACTIVE_JOB_STATES, DEFAULT_ACTIVE_POLL, DEFAULT_IDLE_POLL
import db
import disc_intake
import disc_queue
import jobs as job_history
import nodes as node_client
import mover
import outage_recovery

log = logging.getLogger("rip-manager.poller")

wakeup = asyncio.Event()
_task: Optional[asyncio.Task] = None
_recovery_tasks = {}
_recovery_last = {}


def has_active_jobs(job_list: List[dict]) -> bool:
    return any(job.get("state") in ACTIVE_JOB_STATES for job in job_list)


def _store_node_results(node_id: str, now: float, drives_result, jobs_result, stats_result) -> list[str]:
    """Persist one poll. Partial failures reuse the previous good payload."""
    drives_ok = isinstance(drives_result, list)
    jobs_ok = isinstance(jobs_result, list)
    stats_ok = isinstance(stats_result, dict)

    warnings = []
    for label, ok, result in (
        ("Drive information", drives_ok, drives_result),
        ("Jobs", jobs_ok, jobs_result),
        ("Statistics", stats_ok, stats_result),
    ):
        if not ok:
            detail = str(result).strip() or type(result).__name__
            warnings.append(f"{label} temporarily unavailable: {detail}")

    newly_completed = []
    with db.write() as conn:
        previous = conn.execute(
            "SELECT drives_json,jobs_json,stats_json,fetched_at FROM node_cache WHERE node_id=?",
            (node_id,),
        ).fetchone()

        drives_json = json.dumps(drives_result) if drives_ok else (previous["drives_json"] if previous else "[]")
        jobs_json = json.dumps(jobs_result) if jobs_ok else (previous["jobs_json"] if previous else "[]")
        stats_json = json.dumps(stats_result) if stats_ok else (previous["stats_json"] if previous else "{}")
        fetched_at = now if (drives_ok or jobs_ok or stats_ok) else (previous["fetched_at"] if previous else now)

        conn.execute(
            """
            INSERT INTO node_cache(node_id,drives_json,jobs_json,stats_json,fetched_at)
            VALUES (?,?,?,?,?)
            ON CONFLICT(node_id) DO UPDATE SET
                drives_json=excluded.drives_json, jobs_json=excluded.jobs_json,
                stats_json=excluded.stats_json, fetched_at=excluded.fetched_at
            """,
            (node_id, drives_json, jobs_json, stats_json, fetched_at),
        )
        conn.execute(
            "UPDATE nodes SET online=1,last_seen=?,last_poll=?,last_error=? WHERE id=?",
            (now, now, "; ".join(warnings) if warnings else None, node_id),
        )

        if not jobs_ok:
            return []

        for job in jobs_result:
            if job_history.upsert_polled_job(conn, node_id, job):
                newly_completed.append(f"{node_id}:{job.get('id')}")
        reported = {str(job.get("id")) for job in jobs_result if job.get("id")}
        job_history.mark_missing_jobs_interrupted(conn, node_id, reported, now)
    return newly_completed


async def _start_pending(node: sqlite3.Row, drives: List[dict]) -> None:
    """Wait for Disc: launch anything whose disc has now arrived."""
    waiting = disc_intake.for_node(node["id"])
    if not waiting:
        return

    by_name = {str(d.get("name", "")).upper(): d for d in drives}
    auto_eject = db.get_setting_bool("auto_eject", True)

    for row in waiting:
        drive_name = row["drive"]
        if disc_intake.exhausted(row):
            continue
        drive = by_name.get(drive_name)
        if not drive:
            continue
        if drive.get("active_job"):
            continue
        if not node_client.drive_preference(node["id"], drive_name, "enabled", True):
            continue
        if not node_client.drive_preference(node["id"], drive_name, "detect", True):
            continue
        media_ready = disc_intake.media_is_ready(drive)
        ready_at = await asyncio.to_thread(
            disc_intake.mark_ready, node["id"], drive_name, media_ready
        )
        if not media_ready or ready_at is None:
            continue
        if time.time() - ready_at < disc_intake.AUTO_START_DELAY_SECONDS:
            continue

        request = disc_intake.to_request(row)
        try:
            result = await node_client.post(
                node, f"/drives/{drive_name}/rip", request.node_payload(auto_eject)
            )
        except Exception as exc:  # HTTPException included: the node refused
            detail = getattr(exc, "detail", None) or str(exc)
            log.warning("Auto-start failed on %s/%s: %s", node["id"], drive_name, detail)
            await asyncio.to_thread(disc_intake.record_error, node["id"], drive_name, str(detail))
            continue

        await asyncio.to_thread(
            job_history.record_started_job,
            node["id"], drive_name, request.model_dump(), result, True,
        )
        await asyncio.to_thread(disc_intake.clear, node["id"], drive_name)
        log.info("Auto-started %s on %s: %s", drive_name, node["id"], row["title"])


async def recover_node(node, base, headers):
    node_id = node["id"]
    if not db.get_setting_bool("mover_enabled"):
        return
    try:
        intents = await node_client.get_json(f"{base}/recovery/intents", headers)
    except Exception:
        # Legacy node or temporarily unavailable. No cached fallback.
        return
    if not isinstance(intents,list):
        return
    for intent in intents:
        try:
            if not node_client.drive_preference(node_id,intent["drive"],"enabled",True):
                continue
            intent = await node_client.post(node,f"/recovery/{intent['id']}/claim",{})
            try:
                await asyncio.to_thread(outage_recovery.preserve_interrupted,node_id,intent)
            except (ValueError, KeyError, FileNotFoundError) as exc:
                # Missing evidence is not a reason to lock the target forever.
                # Do not defer a genuine temporary network or storage error.
                await node_client.post(node,f"/recovery/{intent['id']}/defer",{"reason":str(exc)[:300]})
                continue
            result = await node_client.post(node,f"/recovery/{intent['id']}/resume",{"archived":True})
            await asyncio.to_thread(job_history.record_started_job,node_id,intent["drive"],
                                    intent["request"],result,True)
        except Exception as exc:
            log.warning("Interrupted recovery deferred on %s: %s",node_id,exc)


async def poll_node(node_id: str) -> None:
    node = db.query_one("SELECT * FROM nodes WHERE id=?", (node_id,))
    if not node or not node["enabled"]:
        return

    now = time.time()
    base = node_client.base_url(node)
    headers = node_client.headers_for(node)

    try:
        # Online status depends only on the lightweight health endpoint. Slow
        # media or statistics requests must not hide a healthy node.
        await node_client.get_json(f"{base}/health", headers)
    except Exception as exc:
        detail = str(exc).strip() or type(exc).__name__
        with db.write() as conn:
            conn.execute(
                "UPDATE nodes SET online=0,last_poll=?,last_error=? WHERE id=?",
                (now, f"Health check failed: {detail}", node_id),
            )
        await asyncio.to_thread(disc_intake.clear_ready_for_node, node_id)
        return

    with db.write() as conn:
        conn.execute(
            "UPDATE nodes SET online=1,last_seen=?,last_poll=?,last_error=NULL WHERE id=?",
            (now, now, node_id),
        )

    drives_result, jobs_result, stats_result = await node_client.gather_settled(
        node_client.get_json(f"{base}/drives", headers, timeout=node_client.COMMAND_TIMEOUT),
        node_client.get_json(f"{base}/jobs", headers),
        node_client.get_json(f"{base}/system/stats", headers),
    )

    try:
        completed = await asyncio.to_thread(_store_node_results, node_id, now, drives_result, jobs_result, stats_result)
        for manager_job_id in completed:
            await asyncio.to_thread(mover.enqueue, manager_job_id, True)
        if isinstance(jobs_result,list):
            await asyncio.to_thread(outage_recovery.reconcile_completed_polled,node_id,jobs_result)
    except sqlite3.Error as exc:
        log.error("Could not store poll results for %s: %s", node_id, exc)
        return

    if isinstance(drives_result, list):
        await _start_pending(node, drives_result)
    if isinstance(drives_result, list) and isinstance(jobs_result, list):
        await asyncio.to_thread(disc_queue.reconcile,node_id,drives_result,jobs_result)
    previous = _recovery_tasks.get(node_id)
    if isinstance(drives_result,list) and isinstance(jobs_result,list) and (not previous or previous.done()) and now-_recovery_last.get(node_id,0)>=60:
        _recovery_last[node_id]=now
        _recovery_tasks[node_id]=asyncio.create_task(recover_node(node,base,headers))


async def poll_once() -> None:
    ids = [row["id"] for row in db.query("SELECT id FROM nodes WHERE enabled=1")]
    await asyncio.gather(*(poll_node(node_id) for node_id in ids), return_exceptions=True)
    previous=db.get_setting_json("node_deployments",{})
    if time.time()-previous.get("checked_at",0)>=60:
        await node_client.verify_api_deployments()


def any_active_cached() -> bool:
    for row in db.query("SELECT jobs_json FROM node_cache"):
        try:
            if has_active_jobs(json.loads(row["jobs_json"] or "[]")):
                return True
        except json.JSONDecodeError:
            continue
    return False


def waiting_for_disc() -> bool:
    row = db.query_one("SELECT COUNT(*) AS n FROM pending_intake")
    return bool(row and row["n"])


async def poll_loop() -> None:
    housekeeping = 0.0
    while True:
        try:
            await poll_once()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("Poll cycle failed: %s", exc)

        now = time.time()
        if now - housekeeping > 3600:
            housekeeping = now
            try:
                await asyncio.to_thread(db.prune_history)
            except sqlite3.Error as exc:
                log.warning("History pruning failed: %s", exc)

        # A drive waiting for a disc deserves the fast cadence too, otherwise
        # inserting a disc appears to do nothing for several seconds.
        if any_active_cached() or waiting_for_disc():
            delay = db.get_setting_int("active_poll_seconds", DEFAULT_ACTIVE_POLL)
        else:
            delay = db.get_setting_int("idle_poll_seconds", DEFAULT_IDLE_POLL)

        try:
            wakeup.clear()
            await asyncio.wait_for(wakeup.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass


def start() -> None:
    global _task
    _task = asyncio.create_task(poll_loop())


async def stop() -> None:
    if _task is None:
        return
    _task.cancel()
    try:
        await _task
    except asyncio.CancelledError:
        pass
