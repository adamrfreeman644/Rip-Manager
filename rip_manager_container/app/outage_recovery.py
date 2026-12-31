"""Recovery of interrupted optical jobs. Never treat an incomplete rip as complete."""
from __future__ import annotations
import json
import os
import shutil
import uuid
from pathlib import Path

import db
import mover
import media_intake

def preserve_interrupted(node_id, intent):
    with mover.transfer_lock:
        return _preserve_interrupted(node_id,intent)


def _preserve_interrupted(node_id, intent):
    """Copy an exact, inactive node job to HDD review and verify before cleanup.

    The caller must obtain the intent from the live node (not cached drive data).
    It must still use the authenticated resume endpoint, which rechecks identity.
    """
    job_id = str(uuid.UUID(intent["id"]))
    if job_id != intent["id"] or intent.get("state") != "recovering":
        raise ValueError("Not an interrupted optical job")
    row = db.query_one("SELECT state FROM jobs_history WHERE manager_job_id=?", (f"{node_id}:{job_id}",))
    if row and row["state"] in {"complete","cancelled"}:
        raise ValueError("Completed or cancelled job cannot be recovered automatically")
    source, _ = mover._resolve_paths({"node_id":node_id,"output_dir":intent["output"],
                                       "media_type":intent["request"]["media_type"],"drive":"RECOVERY"})
    mount = Path(db.get_setting_json("mover_node_mounts",{})[node_id]).resolve()
    if not source.relative_to(mount).parts or source.relative_to(mount).parts[0] not in {"TV","Movies"}:
        raise ValueError("Interrupted recovery may only claim normal optical output folders")
    # The server may not be mounted yet. No missing-share fallback.
    if not mount.is_dir():
        raise OSError("Rip intake mount unavailable")
    os.statvfs(mount)
    review = (media_intake.root() / "Review" / "Interrupted").resolve()
    if mover._under(review, mount) or mover._under(mount, review) or mover._under(review,source):
        raise ValueError("Recovery review must be separate from the rip intake")
    destination = review / job_id
    partial = review / ("."+job_id+".partial")
    receipt_name = ".interrupted-receipt.json"
    owner = {"node":node_id,"job":job_id,"source":str(source)}
    if source.is_symlink() or destination.is_symlink() or partial.is_symlink():
        raise ValueError("Symbolic links are not recovered")
    if destination.exists():
        receipt = json.loads((destination/receipt_name).read_text())
        if receipt["owner"] != owner:
            raise ValueError("Interrupted recovery destination is not owned by this job")
        digests = {Path(p):h for p,h in receipt["files"].items()}
        files = mover._inventory(destination)
        if {p for _, p, _ in files if p.as_posix()!=receipt_name} != set(digests):
            raise IOError("Interrupted archive inventory changed")
        for path, relative, _ in files:
            if relative.as_posix()!=receipt_name and mover._hash(path)!=digests[relative]:
                raise IOError("Interrupted archive verification failed")
        mover._sync_tree_directories(destination)
        mover._fsync_directory(destination.parent)
        if source.exists():
            mover._verify_remaining_source(source,digests)
            shutil.rmtree(source)
        return destination
    if not source.exists():
        # No source files remain; only retry if verified archive exists, never guess.
        raise FileNotFoundError("No interrupted source or verified recovery archive")
    manifest = json.loads((source/"disc-info.json").read_text())
    if manifest.get("node_job_id") != job_id or manifest.get("rip",{}).get("state") in {"complete","cancelled"}:
        raise ValueError("Source manifest does not identify this interrupted job")
    files = mover._inventory(source)
    if any(relative.as_posix()==receipt_name for _,relative,_ in files):
        raise ValueError("Reserved recovery receipt name")
    snapshot = mover._source_snapshot(source)
    review.mkdir(parents=True,exist_ok=True)
    if partial.exists():
        # Only remove an owned incomplete copy, never the source.
        marker = partial/receipt_name
        if marker.is_symlink() or json.loads(marker.read_text()).get("owner") != owner:
            raise ValueError("Unowned interrupted partial; left intact")
        mover._inventory(partial)
        shutil.rmtree(partial)
    partial.mkdir()
    (partial/receipt_name).write_text(json.dumps({"owner":owner}))
    digests = {}
    for path,relative,size in files:
        target = partial/relative
        target.parent.mkdir(parents=True,exist_ok=True)
        with path.open("rb") as src,target.open("xb") as dst:
            shutil.copyfileobj(src,dst,4*1024*1024)
            dst.flush()
            os.fsync(dst.fileno())
        if target.stat().st_size != size or mover._hash(path) != mover._hash(target):
            raise IOError("Interrupted copy mismatch")
        digests[relative] = mover._hash(target)
    mover._verify_source(source,snapshot,digests)
    receipt = {"owner":owner,"files":{p.as_posix():h for p,h in digests.items()},
               "state":"interrupted","not_playable_or_verified":True}
    with (partial/receipt_name).open("w") as dst:
        json.dump(receipt,dst,sort_keys=True)
        dst.flush()
        os.fsync(dst.fileno())
    mover._sync_tree_directories(partial)
    if destination.exists():
        raise FileExistsError("Interrupted recovery destination exists")
    os.rename(partial,destination)
    mover._fsync_directory(destination.parent)
    # Re-read after rename before destroying anything.
    return preserve_interrupted(node_id,intent)

def reconcile_completed_polled(node_id, jobs_reported):
    """Close the crash window between recording completion and enqueuing it.

    Only a currently-reported, fully verified node result and its exact
    matching source manifest are eligible. Never sweep old history.
    """
    for current in jobs_reported:
        if current.get("state")!="complete" or not current.get("id"):
            continue
        verification=current.get("verification") or {}
        if not verification.get("ok") or not verification.get("files"):
            continue
        manager_id=f"{node_id}:{current['id']}"
        if db.query_one("SELECT id FROM transfer_queue WHERE manager_job_id=?",(manager_id,)):
            continue
        row=db.query_one("SELECT * FROM jobs_history WHERE manager_job_id=? AND state='complete'",(manager_id,))
        if not row:
            continue
        try:
            import jobs
            source,_=mover._resolve_paths(jobs.row_to_dict(row))
            manifest=json.loads((source/"disc-info.json").read_text())
            if manifest.get("node_job_id")==current["id"] and manifest.get("rip",{}).get("state")=="complete":
                mover.enqueue(manager_id,True)
        except (OSError,ValueError,KeyError):
            continue
