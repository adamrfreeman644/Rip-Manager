"""Idempotent reconciliation and non-destructive Play All quarantine."""
from __future__ import annotations
import errno
import json
import os
import re
import shutil
import time
from pathlib import Path
from config import DATA_DIR
import db
import media_intake


def _load(path):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 4*1024*1024:
        raise ValueError("Missing or unsafe publication receipt")
    return json.loads(path.read_text())


def _atomic(path, obj):
    tmp=path.with_suffix(".tmp")
    with tmp.open("w") as f:
        json.dump(obj,f)
        f.flush(); os.fsync(f.fileno())
    tmp.replace(path)


def _receipt(transfer_id):
    from tv_specials import _under
    journal=DATA_DIR/"tv-publications"/f"{int(transfer_id)}.json"
    j=_load(journal)
    if j.get("status")!="published" or j.get("verified") is not True or j.get("transfer_id")!=transfer_id:
        raise ValueError("Publication not verified")
    root=media_intake.root().resolve()
    review=root/"Review"/"TV"
    library=Path(db.get_setting("mover_destination_root","/media")).resolve()
    tv=library/db.get_setting_json("mover_destination_folders",{}).get("tv","TV")
    if not tv.is_dir() or not _under(tv,library):
        raise ValueError("TV library is unavailable")
    hashes=j["sha256"]
    seen=set()
    for item in j["files"]:
        src=Path(item["source"]); dst=Path(item["target"])
        if (not _under(src,review) or not _under(dst,tv) or
                not re.fullmatch(r"[0-9a-f]{64}",hashes.get(str(src),"")) or
                not src.is_file() or not dst.is_file() or src.stat().st_size!=dst.stat().st_size or
                str(dst) in seen):
            raise ValueError("Publication inventory no longer matches")
        seen.add(str(dst))
    if not seen:
        raise ValueError("Empty publication")
    return j,review,tv


def _move_one(j, source, review, disc):
    from tv_specials import _hash, _safe_name, _under
    archive=[a for a in j.get("archive_only",[]) if a.get("source")==source]
    if len(archive)!=1:
        raise ValueError("Play All is not in verified excluded inventory")
    src=Path(source)
    if not _under(src,review):
        raise ValueError("Unsafe source path")
    expected=j["sha256"].get(source,"")
    if not re.fullmatch(r"[0-9a-f]{64}",expected):
        raise ValueError("Missing Play All hash")
    ident=j["identity"]; show=_safe_name(ident["series"]); season=ident["season"]
    if type(season) is not int or not 1<=season<=999 or type(disc) is not int or not 1<=disc<=999:
        raise ValueError("Invalid disc identity")
    root=media_intake.root().resolve(); dest=root/"Play All - Ready to Bin"
    if not _under(dest,root):
        raise ValueError("Unsafe disposal path")
    dest.mkdir(exist_ok=True)
    target=dest/f"{show} - S{season:02d} Disc {disc:02d} - Play All{src.suffix.lower()}"
    if not _under(target,dest):
        raise ValueError("Unsafe disposal filename")
    ledger=DATA_DIR/"play-all-relocations"; ledger.mkdir(parents=True,exist_ok=True)
    record=ledger/f"{j['transfer_id']}-{src.name}.json"
    # Reuse only the exact existing recovery receipt. Never replace an
    # unrelated file. An already-recovered destination can stand in for source.
    prior=_load(record) if record.exists() else None
    if prior:
        if any(prior.get(k)!=v for k,v in dict(source=source,destination=str(target),sha256=expected,transfer=str(j["transfer_id"])).items()):
            raise FileExistsError("Conflicting Play All recovery receipt")
        if not src.exists():
            if target.is_file() and target.stat().st_size==prior["bytes"] and _hash(target)==expected:
                return target
            raise ValueError("Quarantined Play All is missing or changed")
        if src.stat().st_size!=prior["bytes"]:
            raise ValueError("Play All source changed")
    if not src.is_file() or _hash(src)!=expected:
        raise ValueError("Play All source no longer verified")
    size=src.stat().st_size
    if not prior:
        if target.exists():
            raise FileExistsError("Different Play All already occupies destination")
        _atomic(record,dict(source=source,destination=str(target),sha256=expected,bytes=size,transfer=str(j["transfer_id"])))
    if not target.exists():
        # Hard-link is atomic and refuses existing destination. If crossing
        # array disks, copy to a unique temp then link without overwriting.
        try:
            os.link(src,target)
        except OSError as exc:
            if exc.errno not in {errno.EXDEV,errno.EOPNOTSUPP,errno.EPERM,errno.ENOSYS}:
                raise
            import uuid
            temp=dest/(".play-all-"+uuid.uuid4().hex+".partial")
            try:
                with src.open("rb") as inp, temp.open("xb") as out:
                    shutil.copyfileobj(inp,out,4*1024*1024);out.flush();os.fsync(out.fileno())
                if temp.stat().st_size!=size or _hash(temp)!=expected:
                    raise IOError("Play All copy verification failed")
                os.link(temp,target)
            finally:
                if temp.exists():
                    temp.unlink()
    if not target.is_file() or target.is_symlink() or target.stat().st_size!=size or _hash(target)!=expected:
        raise IOError("Play All destination verification failed")
    if src.stat().st_size!=size or _hash(src)!=expected:
        raise IOError("Play All source changed")
    src.unlink()  # only after a verified recoverable copy is in the named folder
    return target


def reconcile(transfer_id, *, quarantine=True, verify_targets=False):
    """Reconcile only a published, independently verified receipt.
    Returns False if any evidence is missing; no incomplete transfer is cleared.
    """
    from tv_specials import _hash, _lock
    with _lock:
        try:
            j,review,tv=_receipt(transfer_id)
            row=db.query_one("""SELECT q.state,q.error,q.ai_state,j.disc FROM transfer_queue q
                JOIN jobs_history j USING(manager_job_id) WHERE q.id=?""",(transfer_id,))
            if not row or row["state"] not in ("complete","publishing"):
                return False
            if verify_targets and any(_hash(Path(x["target"]))!=j["sha256"][x["source"]] for x in j["files"]):
                return False
            # A verified publication supersedes only stale AI/mover flags for the
            # same transfer, not unrelated failed jobs or source failures.
            with db.write() as conn:
                conn.execute("""UPDATE transfer_queue SET error=NULL,ai_state=NULL,ai_error=NULL,ai_plan_id=NULL
                    WHERE id=? AND state IN ('complete','publishing')""",(transfer_id,))
            if quarantine:
                for source in j.get("play_all_verified",[]):
                    _move_one(j,source,review,row["disc"])
            return True
        except (OSError,ValueError,TypeError,KeyError,AttributeError):
            return False


def next_pending(limit=20):
    """Return stale flags and uncompleted automatic quarantine jobs.
    Bound scans and skip any already-clean receipt.
    """
    rows=db.query("""SELECT id FROM transfer_queue WHERE state='complete'
        AND (error IS NOT NULL OR ai_state IS NOT NULL) ORDER BY id DESC LIMIT ?""",(limit,))
    result=[int(row["id"]) for row in rows if (DATA_DIR/"tv-publications"/f"{row['id']}.json").is_file()]
    for p in sorted((DATA_DIR/"tv-publications").glob("*.json"),key=lambda p:p.stat().st_mtime,reverse=True)[:100]:
        try:
            j=_load(p)
            if j.get("status")!="published" or j.get("verified") is not True:
                continue
            for source in j.get("play_all_verified",[]):
                ledger=DATA_DIR/"play-all-relocations"/f"{j['transfer_id']}-{Path(source).name}.json"
                if Path(source).exists() or not ledger.is_file():
                    if j["transfer_id"] not in result:
                        result.append(j["transfer_id"])
                    break
        except (OSError,ValueError,TypeError,KeyError):
            continue
        if len(result)>=limit:
            break
    return result[:limit]
