"""Reconcile old completed jobs without inventing missing mover receipts.

Only byte-identical, uniquely matched source files can prove library coverage
automatically. Ambiguous old records stay visible with an actionable reason.
Never enqueue historical jobs, move files, or delete anything here.
"""
import datetime
import json
import re
import time
from pathlib import Path
import db
import media_intake
import tv_specials

_checked={}
VIDEO={".mkv",".mp4",".m4v",".avi",".mov",".wmv",".webm",".ts",".m2ts"}


def _key(s):
    return re.sub(r"[^a-z0-9]","",re.sub(r"^\s*the\s+","",str(s or ""),flags=re.I).casefold())


def _library_folder(job):
    root=Path(db.get_setting("mover_destination_root","/media")).resolve()
    sec=root/db.get_setting_json("mover_destination_folders",{}).get(job["media_type"],"")
    if not sec.is_dir() or sec==root or not tv_specials._under(sec,root) or not job.get("year"):
        return None
    matches=[]
    for p in sec.iterdir():
        if not p.is_dir() or p.is_symlink():
            continue
        m=re.fullmatch(r"(.*?)\s*\((\d{4})\)",p.name)
        if m and int(m[2])==job["year"] and _key(m[1])==_key(job["title"]):
            matches.append(p)
    if len(matches)!=1:
        return None
    if job["media_type"]=="tv" and isinstance(job.get("season"),int):
        choices=[matches[0]/n for n in {f"Season {job['season']}",f"Season {job['season']:02d}"} if (matches[0]/n).is_dir()]
        return choices[0] if len(choices)==1 else None
    return matches[0] if job["media_type"]=="movie" else None


def _files(job,v):
    output=Path(job.get("output_dir") or "")
    if not output.is_absolute() or not v.get("ok"):
        return None
    out={}
    for f in v.get("files",[]):
        p=Path(f["file"])
        if p.suffix.lower() not in VIDEO:
            continue
        rel=p.relative_to(output)
        size=f["bytes"]
        if not rel.parts or ".." in rel.parts or type(size)is not int or size<=0 or not f.get("ffprobe_ok") or not f.get("video_streams"):
            return None
        if rel in out:
            return None
        out[rel]=(size,f.get("sha256") or "")
    return out if 1<=len(out)<=30 else None


def classify(job, verification, hash_file=tv_specials._hash):
    from mover import _resolve_paths
    try:
        expected=_files(job,verification)
        if not expected:
            return None
        target=_library_folder(job)
        source=None
        try:
            candidate,_=_resolve_paths(job)
            if candidate.is_dir():
                source=candidate
        except (OSError,ValueError,TypeError,KeyError):
            pass
        # A raw movie/TV directory in the library must not be mistaken for
        # a named, usable publication.
        if target:
            paths=[p for p in target.rglob("*") if p.is_file() and p.suffix.lower() in VIDEO and tv_specials._under(p,target)]
            if len(paths)>300:
                return None
            sizes={}
            for p in paths:sizes.setdefault(p.stat().st_size,[]).append(p)
            used=set();matched=[]
            for rel,(size,digest) in expected.items():
                if not re.fullmatch(r"[0-9a-f]{64}",str(digest)):
                    src=source/rel if source else None
                    if src is None or not src.is_file() or not tv_specials._under(src,source) or src.stat().st_size!=size:
                        break
                    digest=hash_file(src)
                options=[p for p in sizes.get(size,[]) if p not in used and hash_file(p)==digest]
                if len(options)!=1:break
                used.add(options[0]);matched.append(options[0])
            if len(matched)==len(expected):
                if job["media_type"]=="tv":
                    numbered=[p for p in matched if re.search(rf"(?i)\bS0*{job['season']}E\d+",p.stem)]
                    if not numbered:
                        return "stored_unorganised","Byte-identical verified files are in the library folder but still need episode naming."
                elif not any(_key(re.sub(r"\s*\(\d{4}\)$","",p.stem))==_key(job["title"]) for p in matched):
                    return "stored_unorganised","Byte-identical verified files are in the library folder but need movie naming."
                return "library_present",f"Exact SHA-256 match for all {len(matched)} original video files in the existing library folder."
        if source and all((source/rel).is_file() and (source/rel).stat().st_size==size for rel,(size,_) in expected.items()):
            return "source_waiting","Original verified inventory remains available; no unique complete library match."
        # Don't declare a copy missing while its configured mount is unavailable.
        mount=db.get_setting_json("mover_node_mounts",{}).get(job.get("node_id"))
        if not mount or not Path(mount).is_dir():
            return None
        if not any(Path(mount).iterdir()):
            return None
        return "missing_or_partial","No complete verified original or byte-identical library copy found; review before re-ripping."
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        return None


def sweep(limit=2):
    now=time.time()
    rows=db.query("""SELECT j.* FROM jobs_history j LEFT JOIN transfer_queue q USING(manager_job_id)
        WHERE q.id IS NULL AND j.state='complete' AND j.cleared=0
        AND j.media_type IN ('movie','tv') AND COALESCE(j.finished_at,j.updated_at)<?
        AND json_valid(j.verification_json) AND json_extract(j.verification_json,'$.ok')=1
        AND (json_extract(j.verification_json,'$.library_audit') IS NULL OR
          (json_extract(j.verification_json,'$.library_audit.method')='sha256-ledger'
           AND json_extract(j.verification_json,'$.library_audit.status') IN ('source_waiting','stored_unorganised','missing_or_partial')
           AND datetime(json_extract(j.verification_json,'$.library_audit.checked_at'))<datetime('now','-6 hours')))
        ORDER BY COALESCE(j.finished_at,j.updated_at) DESC LIMIT 50""",(now-3600,))
    changed=0; checked=0
    for row in rows:
        if checked>=limit:break
        job=dict(row);original=row["verification_json"]
        ident=job["manager_job_id"]
        if now-_checked.get(ident,0)<3600:
            continue
        _checked[ident]=now
        if len(_checked)>2000:
            for k in sorted(_checked,key=_checked.get)[:500]:
                del _checked[k]
        checked+=1
        result=classify(job,json.loads(original))
        if not result:continue
        state,detail=result
        v=json.loads(original)
        v["library_audit"]=dict(source="local-library-audit",method="sha256-ledger",checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),status=state,detail=detail)
        with db.write() as c:
            changed+=c.execute("""UPDATE jobs_history SET verification_json=? WHERE manager_job_id=?
                AND state='complete' AND verification_json=? AND NOT EXISTS
                (SELECT 1 FROM transfer_queue WHERE manager_job_id=?)""",
                (json.dumps(v),job["manager_job_id"],original,job["manager_job_id"])).rowcount
    return changed
