"""Safe publication of a uniquely identified TV special from a verified disc."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import archive
import db
import media_intake
import media_prep
from config import DATA_DIR

_lock = threading.RLock()


def _norm(value):
    return re.sub(r"[^a-z0-9]+", "", str(value).casefold())


def _safe_name(value):
    value = str(value).strip()
    if not value or len(value) > 160 or re.search(r'[\\/:*?"<>|\x00-\x1f]', value) or value in {".", ".."}:
        raise ValueError("Invalid title or folder name")
    return value


def _under(path, root):
    return path.resolve().is_relative_to(root.resolve()) and not any(
        p.is_symlink() for p in (path, *path.parents) if p.is_relative_to(root))


def _hash(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for data in iter(lambda: f.read(4*1024*1024), b""):
            h.update(data)
    return h.hexdigest()


def _verified_disc(transfer_id, season_zero=True):
    row = db.query_one("""SELECT q.*,j.title,j.year,j.season,j.disc,j.media_type,j.verification_json,j.output_dir
                          FROM transfer_queue q JOIN jobs_history j USING(manager_job_id)
                          WHERE q.id=?""", (transfer_id,))
    if not row or row["state"] not in {"complete","publishing"} or row["media_type"] != "tv" or (row["season"] != 0 if season_zero else not isinstance(row["season"], int) or row["season"] <= 0):
        raise ValueError("Only a completed verified TV disc of the requested season type can be published here")
    review = media_intake.root() / "Review" / "TV"
    folder = Path(row["destination_dir"] or "")
    if not folder.is_dir() or not _under(folder, review) or folder == review:
        raise ValueError("Verified review folder is unavailable")
    verification = json.loads(row["verification_json"] or "{}")
    expected = {Path(f["file"]).relative_to(Path(row["output_dir"])).as_posix(): f["bytes"]
                for f in verification.get("files",[]) if f.get("ffprobe_ok") and f.get("video_streams")}
    files = media_prep._videos(folder)
    actual = {p.relative_to(folder).as_posix(): p.stat().st_size for p in files}
    if not verification.get("ok") or not expected or actual != expected or any(p.is_symlink() for p in files):
        raise ValueError("Review media no longer matches the verified disc")
    return dict(row), folder, files


def eligible():
    result=[]
    for row in db.query("SELECT id FROM transfer_queue WHERE state='complete' ORDER BY id DESC"):
        try:
            job, folder, files = _verified_disc(row["id"])
        except (OSError,ValueError,TypeError,KeyError):
            continue
        journal=DATA_DIR/"tv-publications"/f"{row['id']}.json"
        if not journal.exists() or json.loads(journal.read_text()).get("status")!="published":
            result.append({"transfer_id": row["id"],"title":job["title"]})
    return result


def series_options():
    root = Path(db.get_setting("mover_destination_root","/media")).resolve()
    section = root / db.get_setting_json("mover_destination_folders",{}).get("tv","2 ~ TV")
    if not _under(section,root) or not section.is_dir():
        return []
    return sorted(p.name for p in section.iterdir() if p.is_dir() and not p.is_symlink())


def preview(transfer_id, series, episode, episode_title, runtime_minutes, provider_url):
    job, folder, files = _verified_disc(transfer_id)
    series = _safe_name(series); episode_title = _safe_name(episode_title)
    if series not in series_options() or not 1 <= episode <= 999 or not 20 <= runtime_minutes <= 240:
        raise ValueError("Select an existing series and a valid special number/runtime")
    show_name=re.sub(r"\s*\(\d{4}\)$","",series)
    if _norm(show_name + episode_title) != _norm(job["title"]):
        raise ValueError("Selected series and episode title must match the entered disc title")
    url=urlsplit(provider_url)
    if url.scheme!="https" or url.netloc not in {"www.themoviedb.org","themoviedb.org","www.thetvdb.com","thetvdb.com"} or url.query or url.fragment:
        raise ValueError("Provide a public TMDB or TVDB source URL for the episode match")
    root = Path(db.get_setting("mover_destination_root","/media")).resolve()
    show = root / db.get_setting_json("mover_destination_folders",{}).get("tv","2 ~ TV") / series
    seasons=[show/n for n in ("Specials","Season 00","Season 0") if (show/n).is_dir()]
    if len(seasons)!=1 or not _under(seasons[0],show):
        raise ValueError("Existing specials season is missing or ambiguous")
    season=seasons[0]
    durations={p:media_prep._duration(p) for p in files}
    if any(d<=0 for d in durations.values()):raise ValueError("All track durations must be readable")
    target_secs=runtime_minutes*60
    main=[p for p,d in durations.items() if abs(d-target_secs)<=max(120,target_secs*.035)]
    if len(main)!=1:raise ValueError("No unique track matches provider runtime; manual identification required")
    main=main[0]
    # Other tracks with a runtime close to the feature could be alternate cuts.
    if any(p!=main and durations[p]>=durations[main]*.85 for p in files):
        raise ValueError("Possible alternate feature requires review")
    for p in files:
        if any(x.is_file() and x!=p and x.name.startswith(p.stem+".") for x in p.parent.iterdir()):
            raise ValueError("Associated track sidecars require paired review")
    name=f"{series} - S00E{episode:02d} - {episode_title}"
    result=[]
    for i,p in enumerate([main]+sorted([p for p in files if p!=main])):
        target = season/(name+p.suffix.lower()) if i==0 else season/"extras"/(f"{episode_title} - Bonus {i:02d}"+p.suffix.lower())
        if not _under(target,show):raise ValueError("Unsafe publication destination")
        # Refuse another already-indexed file for the same season/episode number.
        if i==0 and any(x.is_file() and re.search(rf"(?i)\bS0{{1,2}}E0*{episode}\b",x.stem) and x!=target for x in season.iterdir()):
            raise FileExistsError("A different file already occupies the episode number")
        result.append({"source":str(p),"target":str(target),"duration_seconds":durations[p],"role":"episode" if i==0 else "extra"})
    identity={"series":series,"episode":episode,"episode_title":episode_title,"runtime_minutes":runtime_minutes,"provider_url":provider_url}
    journal=DATA_DIR/"tv-publications"/f"{transfer_id}.json"
    if journal.exists() and json.loads(journal.read_text()).get("identity")!=identity:
        raise ValueError("This disc already has a different verified publication; review its journal")
    return {"transfer_id":transfer_id,"title":job["title"],"provider_url":provider_url,"identity":identity,"files":result,"source_retained":True}


def publish(transfer_id, series, episode, episode_title, runtime_minutes, provider_url):
    with _lock:
        plan=preview(transfer_id,series,episode,episode_title,runtime_minutes,provider_url)
        return commit_plan(plan)


def commit_plan(plan):
    """Commit a server-validated complete publication, retaining source media."""
    with _lock:
        transfer_id=plan["transfer_id"]
        journal=DATA_DIR/"tv-publications"/f"{transfer_id}.json"
        previous=json.loads(journal.read_text()) if journal.exists() else {}
        if journal.exists() and previous.get("identity")!=plan["identity"]:
            raise ValueError("This disc already has a different verified publication; review its journal")
        # Verify existing destinations before changing anything; identical copies
        # make the operation safely retryable after an interrupted publication.
        digests={}
        for item in plan["files"]:
            src,dst=Path(item["source"]),Path(item["target"])
            digest=_hash(src);digests[item["source"]]=digest
            if dst.exists() and (dst.is_symlink() or not dst.is_file() or _hash(dst)!=digest):
                raise FileExistsError(f"Destination already exists and differs: {dst.name}")
        # Explicitly excluded tracks are retained, never copied to the library.
        # Hash them as part of the verified source inventory and refuse a changed
        # original on idempotent retry of a completed publication.
        for item in plan.get("archive_only",[]):
            source=item["source"];digest=_hash(Path(source));digests[source]=digest
            if previous.get("status")=="published" and previous.get("sha256",{}).get(source)!=digest:
                raise IOError("Archive-only source changed; publication stopped")
        journal=DATA_DIR/"tv-publications";journal.mkdir(parents=True,exist_ok=True)
        path=journal/f"{transfer_id}.json";tmp=path.with_suffix(".tmp")
        # Record the exact identity before the first publication write.
        tmp.write_text(json.dumps({**plan,"status":"publishing","verified":False},indent=2));tmp.replace(path)
        for item in plan["files"]:
            src,dst=Path(item["source"]),Path(item["target"])
            digest=digests[item["source"]]
            if dst.exists():continue
            dst.parent.mkdir(parents=True,exist_ok=True)
            # Use an unrecognised temporary extension in the final directory,
            # then hard-link without overwriting a destination on an interrupted run.
            temp=dst.parent/(".rip-special-"+uuid.uuid4().hex+".partial")
            try:
                with src.open("rb") as inp, temp.open("xb") as out:
                    shutil.copyfileobj(inp,out,4*1024*1024);out.flush();os.fsync(out.fileno())
                if _hash(temp)!=digest or _hash(src)!=digest:raise IOError("Verified source changed; publication stopped")
                os.link(temp,dst)
                if _hash(dst)!=digest:raise IOError("Published file verification failed")
            finally:
                if temp.exists():temp.unlink()
        for item in plan.get("archive_only",[]):
            source=item["source"]
            if _hash(Path(source))!=digests[source]:raise IOError("Archive-only source changed; publication stopped")
        plan["status"]="published"
        plan["verified"]=True
        plan["sha256"]=digests
        journal=DATA_DIR/"tv-publications";journal.mkdir(parents=True,exist_ok=True)
        path=journal/f"{transfer_id}.json";tmp=path.with_suffix(".tmp")
        tmp.write_text(json.dumps(plan,indent=2));tmp.replace(path)
        with db.write() as conn:
            conn.execute("UPDATE transfer_queue SET error=NULL,ai_state=NULL,ai_error=NULL,ai_plan_id=NULL WHERE id=? AND state IN ('complete','publishing')",(transfer_id,))
        return plan


def automatically_publish(transfer_id, job):
    """Only an exact provider match plus a unique source runtime may auto-publish."""
    import tv_metadata
    if not tv_metadata.configured():
        return None
    match=tv_metadata.resolve(job,series_options())
    if not match:
        return None
    return publish(transfer_id,**match)

