"""Persistent, single-folder transfer queue for completed rips."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import time
from pathlib import Path
from typing import Optional

import archive
import db
import media_prep

log = logging.getLogger("rip-manager.mover")
_task: Optional[asyncio.Task] = None
_wakeup: Optional[asyncio.Event] = None


def _under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _resolve_paths(job: dict) -> tuple[Path, Path]:
    node_id = job["node_id"]
    mounts = db.get_setting_json("mover_node_mounts", {})
    source_roots = db.get_setting_json("mover_node_source_roots", {})
    configured_mount = mounts.get(node_id)
    output = Path(job.get("output_dir") or "")
    if node_id == "Media-Intake":
        import media_intake
        mount = media_intake.root().resolve()
        source = output.resolve()
        if not _under(source, mount) or source == mount:
            raise ValueError("Unsafe media intake source path")
    else:
        if not configured_mount or not output.is_absolute():
            raise ValueError(f"No mounted rip-share path is configured for {node_id}")
        mount = Path(configured_mount).resolve()
        node_root = Path(source_roots.get(node_id, "/mnt/ripping"))
        try:
            relative = output.relative_to(node_root)
        except ValueError as exc:
            raise ValueError(f"Node output is outside its configured rip root: {output}") from exc
        source = (mount / relative).resolve()
        if not _under(source, mount) or source == mount:
            raise ValueError("Unsafe source path")
    destination_root = Path(db.get_setting("mover_destination_root", "/media")).resolve()
    folders = db.get_setting_json("mover_destination_folders", {})
    media_folder = folders.get(job.get("media_type"), "Other")
    destination_parent = (destination_root / media_folder).resolve()
    if not _under(destination_parent, destination_root):
        raise ValueError("Unsafe destination folder setting")
    # Optical TV rips use show/season/disc folders, not an episode map.
    # Keep them outside the live library until episode identification is reviewed.
    if job.get("media_type") == "tv" and job.get("drive") not in {"INTAKE", "RECOVERY"}:
        import media_intake
        relative = source.relative_to(mount)
        parts = relative.parts
        if parts and parts[0].casefold() == "rips":
            parts = parts[1:]
        if parts and parts[0].casefold() == "tv":
            parts = parts[1:]
        destination = (media_intake.root() / "Review" / "TV" / Path(*parts)).resolve()
    else:
        destination=(destination_parent/source.name).resolve()
    if not _under(destination,destination_root) or _under(destination,source) or _under(source,destination):
        raise ValueError("Source and destination must be separate, non-overlapping folders")
    return source, destination


def enqueue(manager_job_id: str, ai_requested: bool = False) -> bool:
    """Queue only the completion event that called us; never sweep old history."""
    if not db.get_setting_bool("mover_enabled"):
        return False
    row = db.query_one("SELECT state FROM jobs_history WHERE manager_job_id=?", (manager_job_id,))
    if not row or row["state"] != "complete":
        return False
    now = time.time()
    with db.write() as conn:
        inserted = conn.execute(
            "INSERT OR IGNORE INTO transfer_queue(manager_job_id,state,created_at,updated_at,ai_requested) VALUES (?,'queued',?,?,?)",
            (manager_job_id, now, now, int(ai_requested)),
        ).rowcount
    wake()
    return bool(inserted)


def wake() -> None:
    if _wakeup is not None:
        _wakeup.set()


def _set(transfer_id: int, **values) -> None:
    if not values:
        return
    values["updated_at"] = time.time()
    fields = ",".join(f"{key}=?" for key in values)
    with db.write() as conn:
        conn.execute(f"UPDATE transfer_queue SET {fields} WHERE id=?", (*values.values(), transfer_id))


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _inventory(source: Path) -> list[tuple[Path, Path, int]]:
    if not source.is_dir():
        raise FileNotFoundError(f"Source folder is unavailable: {source}")
    files = []
    for path in sorted(source.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Symbolic links are not moved: {path.name}")
        if path.is_file():
            files.append((path, path.relative_to(source), path.stat().st_size))
    if not files:
        raise ValueError("Source folder is empty")
    return files


def _source_snapshot(source: Path) -> dict:
    """Include directory identity so replacements and new entries fail closed."""
    snapshot = {}
    for path in [source, *sorted(source.rglob("*"))]:
        if path.is_symlink():
            raise ValueError(f"Symbolic links are not moved: {path.name}")
        stat = path.stat()
        snapshot[path.relative_to(source).as_posix()] = (
            stat.st_mode, stat.st_dev, stat.st_ino, stat.st_size,
            stat.st_mtime_ns, stat.st_ctime_ns,
        )
    return snapshot


def _verify_source(source: Path, snapshot: dict, digests: dict) -> None:
    try:
        if _source_snapshot(source) != snapshot:
            raise IOError("Source changed during transfer; source retained")
        files = _inventory(source)
        if {relative for _, relative, _ in files} != set(digests):
            raise IOError("Source changed during transfer; source retained")
        for path, relative, _ in files:
            if _hash(path) != digests[relative]:
                raise IOError(f"Source changed during transfer: {relative}; source retained")
        if _source_snapshot(source) != snapshot:
            raise IOError("Source changed during verification; source retained")
    except (OSError, ValueError) as exc:
        raise IOError(f"Source changed or could not be verified; source retained: {exc}") from exc


def _verify_destination(destination: Path, digests: dict, owner=None) -> None:
    files = _inventory(destination)
    if owner is not None:
        marker=destination/".rip-manager-owner.json"
        if marker.is_symlink() or json.loads(marker.read_text())!=owner:
            raise IOError("Verification failed: partial ownership changed")
        files=[item for item in files if item[1].as_posix()!=".rip-manager-owner.json"]
    if {relative for _, relative, _ in files} != set(digests):
        raise IOError("Verification failed: destination inventory changed")
    for path, relative, _ in files:
        if _hash(path) != digests[relative]:
            raise IOError(f"Verification failed for {relative}")


def _release_verified_source(source: Path, job: dict, warning, classification_warning, legacy_cleanup: bool) -> bool:
    # Only a classification warning may be carried through SSD cleanup. Any
    # archive/verification failure keeps the source, with original behavior
    # preserved for every non-SSD source.
    if warning != classification_warning:
        return False
    if not warning and legacy_cleanup:
        return True
    verification = job.get("verification") or {}
    if job.get("node_id") != "wyse-5070" or job.get("state") != "complete" or not verification.get("ok") or not verification.get("files"):
        return False
    root = Path("/rip-nodes/wyse-ssd").resolve()
    try:
        relative = Path(job.get("output_dir") or "").relative_to(Path("/mnt/wyse-ssd-rips"))
    except ValueError:
        return False
    return bool(relative.parts and source != root and _under(source, root) and source == (root / relative).resolve())


def _copy_transfer(transfer: dict, job: dict) -> None:
    transfer_id = transfer["id"]
    source, destination = _resolve_paths(job)
    tv_review = job.get("media_type") == "tv" and job.get("drive") not in {"INTAKE", "RECOVERY"}
    verified_movie = job.get("media_type") == "movie" and job.get("drive") not in {"INTAKE", "RECOVERY"} and bool((job.get("verification") or {}).get("files"))
    movie_review = None
    if verified_movie:
        try:
            media_prep.validate_verified_movie(source, job)
        except media_prep.MovieNeedsReview as exc:
            # Only the classification stage can be deferred. A failed or changed
            # rip inventory still raises and cannot be disguised as verified.
            import media_intake
            root = Path(db.get_setting("mover_destination_root", "/media")).resolve()
            review = media_intake.root() / "Review" / "Movies"
            target = (review / source.name).resolve()
            if not _under(target, root) or not _under(target, review.resolve()) or _under(target, source) or _under(source, target):
                raise ValueError("Unsafe movie review destination")
            movie_review = str(exc)
            destination = target
            verified_movie = False
    partial = destination.with_name(f".{destination.name}.partial-{transfer_id}")
    marker_name=".rip-manager-owner.json"
    owner={"transfer_id":transfer_id,"job":job["manager_job_id"],"source":str(source),"destination":str(destination)}
    if (source/marker_name).exists():
        raise ValueError("Source contains a reserved Mover ownership file; source retained")
    if destination.exists():
        raise FileExistsError(f"Destination already exists: {destination}")
    # The generated text sidecar is the completion marker for preparation.
    # It is written only for the exact completed job being transferred.
    archive.sync_sidecars(job["manager_job_id"], source)
    if not (source / "disc-info.txt").is_file():
        raise ValueError("Completed-rip marker could not be written")
    archive.record_process_event(source, "rip_finished", "complete", {
        "verification": (job.get("verification") or {}).get("ok"),
    })
    archive.record_process_event(source, "transfer_started", "running", {
        "destination": str(destination),
    })
    prep = ({"ok": True, "prepared": 0, "structure_preserved": True}
            if job.get("drive") in {"INTAKE", "RECOVERY"} or tv_review or movie_review or verified_movie
            else media_prep.prepare_completed_rip(source, job))
    log.info("Prepared %s before mover transfer: %s", job["manager_job_id"], prep)
    files = _inventory(source)
    snapshot = _source_snapshot(source)
    digests = {}
    total = sum(item[2] for item in files)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if partial.is_symlink():
        raise ValueError("Partial destination is a symbolic link; source retained")
    if partial.exists():
        marker=partial/marker_name
        try:
            owned=not marker.is_symlink() and json.loads(marker.read_text())==owner
        except (OSError,ValueError):
            owned=False
        if not owned:
            raise FileExistsError("Unowned partial destination exists; it was not deleted; source retained")
        _inventory(partial)  # Reject links before removing only this job's owned copy.
        shutil.rmtree(partial)
    partial.mkdir()
    (partial/marker_name).write_text(json.dumps(owner))
    _set(transfer_id, state="copying", source_dir=str(source), destination_dir=str(destination),
         bytes_total=total, bytes_copied=0, files_total=len(files), files_copied=0,
         error=None, started_at=time.time())
    copied = 0
    for number, (source_file, relative, size) in enumerate(files, 1):
        target = partial / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        source_hash = hashlib.sha256()
        with source_file.open("rb") as src, target.open("wb") as dst:
            while True:
                chunk = src.read(4 * 1024 * 1024)
                if not chunk:
                    break
                dst.write(chunk)
                source_hash.update(chunk)
                copied += len(chunk)
                _set(transfer_id, bytes_copied=copied)
            dst.flush()
            os.fsync(dst.fileno())
        shutil.copystat(source_file, target)
        if target.stat().st_size != size or _hash(target) != source_hash.hexdigest():
            raise IOError(f"Verification failed for {relative}")
        digests[relative] = source_hash.hexdigest()
        _set(transfer_id, files_copied=number)
    _set(transfer_id, state="verifying")
    # Re-read the complete destination and source, including files copied early.
    # A per-file check alone cannot detect later changes or newly added extras.
    _verify_destination(partial, digests, owner)
    _verify_source(source, snapshot, digests)
    # For a verified optical movie, prepare only the verified copy. Original
    # media and names remain intact even if preparation fails.
    if verified_movie:
        before = dict(digests)
        prepared_job = dict(job)
        if job.get("year") and not str(job.get("title", "")).endswith(f"({job['year']})"):
            prepared_job["title"] = f"{job['title']} ({job['year']})"
        prep = media_prep.prepare_completed_rip(partial, prepared_job)
        from collections import Counter
        copied_video = Counter(before[r] for r in before if r.suffix.lower() in media_prep.VIDEO_EXTENSIONS)
        prepared_video = Counter(_hash(p) for p, r, _ in _inventory(partial) if r.suffix.lower() in media_prep.VIDEO_EXTENSIONS)
        if prepared_video != copied_video:
            raise IOError("Movie preparation changed video inventory; source retained")
        # Reconcile path changes against content hashes instead of guessing.
        prepared_paths = {}
        for p, r, size in _inventory(partial):
            if r.as_posix() != marker_name:
                prepared_paths[r] = (_hash(p), size)
        original_by_hash = {}
        for r, digest in before.items():
            original_by_hash.setdefault(digest, []).append(r)
    os.replace(partial, destination)
    (destination/marker_name).unlink()
    warning = ("Verified TV disc held in Intake/Review; episode numbering needs review" if tv_review
               else f"Verified movie held in Intake/Review: {movie_review}" if movie_review else None)
    classification_warning = warning
    try:
        archive.set_final_dir(job["manager_job_id"], destination)
    except OSError as exc:
        warning = f"Media copied and verified, but archive sidecars need attention: {exc}"
    source_removed = False
    release_source = _release_verified_source(source, job, warning, classification_warning, db.get_setting_bool("mover_delete_source", True))
    ssd_release = _release_verified_source(source, job, warning, classification_warning, False)
    if release_source:
        try:
            # Archive finalization may rewrite the two manifests. Preserve their exact original bytes.
            if ssd_release:
                originals = [(relative, digest) for relative, digest in digests.items() if relative.name in ("disc-info.json", "disc-info.txt") and relative.parent == Path(".")]
                if originals:
                    preserved = destination / ".ssd-source-sidecars"
                    preserved.mkdir()
                    for relative, digest in originals:
                        shutil.copy2(source / relative, preserved / relative)
                        if _hash(preserved / relative) != digest:
                            raise OSError(f"Original sidecar verification failed: {relative}")
            # Archive finalization may take time; recheck immediately before cleanup.
            _verify_source(source, snapshot, digests)
        except OSError as exc:
            warning = str(exc)
            release_source = False
    if release_source:
        try:
            shutil.rmtree(source)
            source_removed = True
        except OSError as exc:
            warning = f"Media copied and verified; source cleanup failed: {exc}"
    if source_removed and ssd_release and warning == classification_warning:
        archive.record_process_event(destination, "ssd_staging_released", "complete", {"source": str(source), "verified": True})
    if not warning:
        transferred = []
        reported_files = ([(None, r, size) for r, (digest, size) in prepared_paths.items()] if verified_movie else files)
        for _, relative, size in reported_files:
            item = archive.file_metadata(destination / relative, destination)
            item["action"] = "moved_and_verified"
            item["old_paths"] = ([str(source / original) for original in original_by_hash.get(prepared_paths[relative][0], [])]
                                 if verified_movie else [str(source / relative)])
            item["current_path"] = relative.as_posix()
            item["verified_size_bytes"] = size
            transferred.append(item)
        archive.record_file_changes(destination, transferred + [
            {"path": str(source), "action": "source_removed"} if source_removed else
            {"path": str(source), "action": "source_retained"},
        ])
        current_paths = [relative.as_posix() for _, relative, _ in reported_files]
        archive.record_file_process_events(destination, current_paths, "transfer_finished", "complete", {
            "verified": True,
        })
        archive.record_process_event(destination, "transfer_finished", "complete", {
            "files": len(files), "bytes": total, "source_removed": source_removed,
        })
    tv_pending = bool(tv_review and warning and warning.startswith("Verified TV disc held"))
    movie_pending = bool(movie_review and warning and warning.startswith("Verified movie held"))
    ai_enabled = bool(transfer.get("ai_requested") and db.get_setting_bool("local_ai_on_demand", True)
                      and (job.get("verification") or {}).get("ok") and (job.get("verification") or {}).get("files"))
    _set(transfer_id, state="publishing" if tv_pending else "complete", bytes_copied=total, files_copied=len(files),
         error=warning, finished_at=time.time(), ai_state="queued" if movie_pending and ai_enabled else None)
    if tv_pending:
        # First consult exact catalogue evidence; AI is a fallback only for a
        # verified review copy, and never holds up an independent Mover job.
        try:
            import tv_specials
            result=tv_specials.automatically_publish(transfer_id, job)
            if not result and job.get("season",0)>0:
                import tv_episodes
                result=tv_episodes.automatically_publish(transfer_id,job)
            if result:
                warning=None
        except (OSError,ValueError,KeyError,TypeError) as exc:
            warning=f"TV disc verified; episode match needs review: {exc}"
        finally:
            _set(transfer_id,state="complete",error=warning,finished_at=time.time(),
                 ai_state="queued" if warning and ai_enabled else None)


def _next() -> Optional[dict]:
    row = db.query_one("SELECT * FROM transfer_queue WHERE state='queued' ORDER BY created_at,id LIMIT 1")
    return dict(row) if row else None


def list_transfers() -> list[dict]:
    rows = db.query(
        """SELECT q.*,j.title,j.year,j.media_type,j.node_id
           FROM transfer_queue q JOIN jobs_history j USING(manager_job_id)
           ORDER BY CASE q.state WHEN 'copying' THEN 0 WHEN 'verifying' THEN 0 WHEN 'publishing' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END,
                    q.created_at"""
    )
    result=[]
    for row in rows:
        item=dict(row)
        item["status_group"]=("attention" if item["state"]=="failed" or item.get("error") and item["state"]=="complete"
                              else "waiting" if item["state"] in {"queued","copying","verifying","publishing"} else "history")
        error=(item.get("error") or "").lower()
        item["attention_kind"]=("collision" if "already exists" in error or "unowned partial" in error else "verification" if "verification" in error or "source changed" in error else "unavailable" if "unavailable" in error or "no such file" in error else "transfer") if item["status_group"]=="attention" else None
        result.append(item)
    return result


def retry(transfer_id: int) -> None:
    row = db.query_one("SELECT state FROM transfer_queue WHERE id=?", (transfer_id,))
    if not row:
        raise KeyError(transfer_id)
    if row["state"] not in {"failed", "cancelled"}:
        raise ValueError("Only failed or cancelled transfers can be retried")
    _set(transfer_id, state="queued", error=None, bytes_copied=0, files_copied=0,
         started_at=None, finished_at=None)
    wake()


def cancel(transfer_id: int) -> None:
    row = db.query_one("SELECT state,destination_dir FROM transfer_queue WHERE id=?", (transfer_id,))
    if not row:
        raise KeyError(transfer_id)
    if row["state"] != "queued":
        raise ValueError("Only a queued transfer can be cancelled safely")
    _set(transfer_id, state="cancelled", finished_at=time.time())


async def _loop() -> None:
    global _wakeup
    _wakeup = asyncio.Event()
    next_reconciliation=0.0
    while True:
        transfer = _next()
        if transfer:
            job_row = db.query_one("SELECT * FROM jobs_history WHERE manager_job_id=?", (transfer["manager_job_id"],))
            if not job_row:
                _set(transfer["id"], state="failed", error="Rip history record is missing", finished_at=time.time())
                continue
            import jobs
            job = jobs.row_to_dict(job_row)
            try:
                await asyncio.to_thread(_copy_transfer, transfer, job)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.exception("Transfer %s failed", transfer["id"])
                _set(transfer["id"], state="failed", error=str(exc), finished_at=time.time())
            continue
        try:
            if db.get_setting_bool("mover_enabled"):
                import ssd_partial_drain
                if await asyncio.to_thread(ssd_partial_drain.drain_one):
                    continue
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("SSD failed-rip review drain failed; source retained")
        if time.monotonic()>=next_reconciliation:
            next_reconciliation=time.monotonic()+300
            try:
                import tv_publication_recovery
                for transfer_id in tv_publication_recovery.next_pending():
                    if _next():break
                    await asyncio.to_thread(tv_publication_recovery.reconcile,transfer_id,verify_targets=True)
                if not _next():
                    import legacy_library_audit
                    await asyncio.to_thread(legacy_library_audit.sweep)
            except (OSError,ValueError,TypeError,KeyError):
                log.exception("Verified TV publication reconciliation deferred")
        try:
            _wakeup.clear()
            await asyncio.wait_for(_wakeup.wait(), timeout=5)
        except asyncio.TimeoutError:
            pass


def start() -> None:
    global _task
    # An interrupted copy is safe to retry: the worker recreates only its own
    # hidden .partial directory and the source was never deleted.
    with db.write() as conn:
        conn.execute(
            "UPDATE transfer_queue SET state='queued',error='Manager restarted; transfer queued again',updated_at=? "
            "WHERE state IN ('copying','verifying')", (time.time(),)
        )
    with db.write() as conn:
        conn.execute("UPDATE transfer_queue SET state='complete',error='Verified TV review retained; publication interrupted, retry from AI Organisation',updated_at=? WHERE state='publishing'", (time.time(),))
    _task = asyncio.create_task(_loop())


async def stop() -> None:
    if _task is None:
        return
    _task.cancel()
    try:
        await _task
    except asyncio.CancelledError:
        pass
