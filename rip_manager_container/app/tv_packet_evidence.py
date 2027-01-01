"""Conservative content-based episode ordering for a confirmed DVD edition.

A Play All title proves track order, not episode numbers. Only a trusted disc
layout (matching scanned barcode, show ID, season, disc and range) may unlock
automatic publication. Filename order is never used as evidence.
No video/audio payload leaves the local filesystem.
"""
from __future__ import annotations

import json
import math
import re
import subprocess
import time
from pathlib import Path
from config import DATA_DIR
from tv_disc_evidence import frame_rate

MAX_TRACKS = 30
MAX_EPISODES = 8
MAX_CANDIDATES = 10
MIN_PACKETS = 100
SAMPLE_AT = (120, 600)
REASON = "Verified duplicate Play All: unique matching video packets at two offsets per episode."
HASH_LINE = re.compile(r"SHA256:[0-9a-fA-F]{64}\Z")


def series_key(s):
    return re.sub(r"[^a-z0-9]", "", re.sub(r"^\s*the\s+", "", str(s or ""), flags=re.I).casefold())


def profiles():
    """Read operator-confirmed edition layouts, plus existing curated PAL layouts."""
    from tv_edition_evidence import PROFILES
    result = [
        dict(title="The Flash", year=2014, show_id=13, season=season, disc=disc,
             barcode=ean, numbers=list(range(first, first + len(refs))), fps="25/1",
             evidence=f"Documented PAL disc edition: {source} ; {product}")
        for (season, disc), (ean, first, refs, source, product) in PROFILES.items()
    ]
    try:
        path = DATA_DIR / "dvd-layout-evidence.json"
        if path.is_file() and path.stat().st_size <= 1024 * 1024:
            rows = json.loads(path.read_text())
            if isinstance(rows, list):
                result.extend(rows[:500])
    except (OSError, ValueError, TypeError):
        pass
    return result


def learned_profiles(job, cat, fps_probe=frame_rate):
    """Reuse verified previous publications for the same scanned edition.
    Only a matching barcode and physical disc identity can teach numbering.
    No AI-generated guess or unscanned prior job becomes durable evidence.
    """
    import db
    if not cat or not job.get("barcode"):
        return []
    try:
        rows=db.query("""SELECT q.id,j.title,j.year,j.season,j.disc,j.barcode
            FROM transfer_queue q JOIN jobs_history j USING(manager_job_id)
            WHERE j.barcode=? AND j.year=? AND j.season=? AND j.disc=?
            AND j.media_type='tv' AND q.state='complete' ORDER BY q.id DESC LIMIT 10""",
            (job["barcode"],job["year"],job["season"],job["disc"]))
        out=[]
        for row in rows:
            if series_key(row["title"])!=series_key(job["title"]):
                continue
            try:
                path=DATA_DIR/"tv-publications"/f"{row['id']}.json"
                if not path.is_file() or path.stat().st_size>4*1024*1024:
                    continue
                j=json.loads(path.read_text())
                if j.get("status")!="published" or j.get("verified") is not True:
                    continue
                identity=j["identity"]
                episodes=[x for x in identity["assignments"] if x["role"]=="episode"]
                # A combined/multi-episode file requires its own evidence; don't
                # turn such a publication into an ordinary one-file-per-episode layout.
                nums=sorted(x["number"] for x in episodes)
                if not 2<=len(nums)<=MAX_EPISODES or nums!=list(range(nums[0],nums[0]+len(nums))):
                    continue
                media=[x for x in j["files"] if x["role"]=="episode"]
                if len(media)!=len(nums) or any(x.get("episode_numbers") and len(x["episode_numbers"])!=1 for x in media):
                    continue
                targets=[Path(x["target"]) for x in media]
                if not all(t.is_file() and not t.is_symlink() for t in targets):
                    continue
                rates={fps_probe(t) for t in targets}
                if len(rates)!=1 or not next(iter(rates)):
                    continue
                out.append(dict(title=row["title"],year=row["year"],show_id=cat["show_id"],
                                season=row["season"],disc=row["disc"],barcode=row["barcode"],
                                numbers=nums,fps=next(iter(rates)),
                                evidence="Previously verified publication for the same scanned edition"))
            except (OSError,ValueError,TypeError,KeyError):
                continue
        return out
    except (OSError,ValueError,KeyError,TypeError):
        return []


def layout(job, cat, rows):
    if not cat:
        return None
    result = {}
    barcode = str(job.get("barcode") or "")
    if barcode and not re.fullmatch(r"[0-9]{8,14}", barcode):
        return None
    for p in rows:
        try:
            if (series_key(p["title"]) != series_key(job["title"]) or
                    any(p[k] != job[k] for k in ("year", "season", "disc")) or
                    p["show_id"] != cat["show_id"]):
                continue
            # A barcode is preferred. The only unscanned exception is a local
            # explicitly operator-confirmed owned edition, not scraped guesses.
            if barcode:
                if str(p.get("barcode") or "") != barcode:
                    continue
            elif not (p.get("operator_confirmed") is True and p.get("allow_unscanned") is True
                      and not p.get("barcode")):
                continue
            nums = tuple(p["numbers"])
            if not 2 <= len(nums) <= MAX_EPISODES or any(type(n) is not int or not 1 <= n <= 999 for n in nums):
                continue
            if nums != tuple(range(nums[0], nums[0] + len(nums))):
                continue
            evidence = p["evidence"]
            if not isinstance(evidence, str) or not 5 <= len(evidence) <= 300:
                continue
            fps = p.get("fps", "")
            if not re.fullmatch(r"[0-9]+/[0-9]+", fps):
                continue
            result[(nums, fps)] = (nums, fps, evidence)
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    return next(iter(result.values())) if len(result) == 1 else None


def packet_hashes(path, offset):
    """Bounded video-only packet fingerprints. No decoding or media export."""
    try:
        out = subprocess.run([
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-read_intervals", f"{max(0, offset-4):.3f}%+12",
            "-show_packets", "-show_data_hash", "sha256", "-show_entries",
            "packet=data_hash", "-of", "csv=p=0", str(path),
        ], capture_output=True, text=True, timeout=20, check=True).stdout
        if len(out) > 2_000_000:
            return set()
        return {s for s in out.splitlines() if HASH_LINE.fullmatch(s)}
    except (OSError, subprocess.SubprocessError, ValueError):
        return set()


def _natural(path):
    # Numeric filename order is a candidate only; actual packets must prove it.
    return tuple((1, int(x)) if x.isdigit() else (0, x.casefold())
                 for x in re.split(r"(\d+)", path))


def _order(folder, inventory, master, candidates, seconds, probe, fits):
    """Walk Play All from the start. Every episode position must have exactly
    one candidate matching both nonadjacent video samples. Track numbering
    has no bearing on the result. A repeated/alternate match blocks it.
    """
    local = {}
    for k in candidates:
        values=[]
        for t in SAMPLE_AT:
            h=probe(folder/k,t)
            if len(h)<MIN_PACKETS:return None
            values.append(h)
        local[k]=values
    ordered=[]; off=0.0
    for expected in seconds:
        samples=[probe(folder/master,off+t) for t in SAMPLE_AT]
        if any(len(h)<MIN_PACKETS for h in samples):
            return None
        scores={k:[len(a&b) for a,b in zip(values,samples)] for k,values in local.items()}
        good=[k for k,v in scores.items() if all(n>=MIN_PACKETS for n in v)]
        if len(good)!=1:
            return None
        k=good[0]
        if k in ordered or not fits(inventory[k][0],expected):
            return None
        if any(n>5 for alt,v in scores.items() if alt!=k for n in v):
            return None
        ordered.append(k); off+=inventory[k][0]
    if abs(off-inventory[master][0])>min(4.0,0.5*len(ordered)):
        return None
    return ordered


def match(job, folder, tracks, cat, rows=None, probe=packet_hashes, fps_probe=frame_rate):
    selected = layout(job, cat, profiles()+learned_profiles(job,cat,fps_probe) if rows is None else rows)
    if selected is None or not isinstance(tracks, list) or not 3 <= len(tracks) <= MAX_TRACKS:
        return None
    nums, fps, evidence = selected
    try:
        ep = {e["number"]: e for e in cat["episodes"]}
        if len(ep) != len(cat["episodes"]):
            return None
        expected = [ep[n] for n in nums]
        seconds = [float(e["runtime"]) * 60 for e in expected]
        if any(not math.isfinite(t) or t < 720 or t > 7200 for t in seconds):
            return None
        inv = {}
        root = folder.resolve()
        for tr in tracks:
            name = tr["path"]
            relative = Path(name)
            path = folder / relative
            duration = float(tr["duration_seconds"])
            if (relative.is_absolute() or ".." in relative.parts or name in inv or
                    path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root) or
                    not math.isfinite(duration) or duration <= 0):
                return None
            inv[name] = (duration, str(tr.get("title") or ""))
        def fits(d, s):
            # Include PAL speed-up (up to 4%), provider rounding and padding.
            return abs(d-s) <= max(120, s*.09)
        candidates = sorted((k for k,(d,_) in inv.items() if any(fits(d,s) for s in seconds)),key=_natural)
        masters = [k for k,(d,_) in inv.items() if fits(d,sum(seconds)) and k not in candidates]
        if len(masters) != 1 or not len(nums) <= len(candidates) <= MAX_CANDIDATES:
            return None
        master = masters[0]
        if inv[master][1] or fps_probe(folder/master) != fps:
            return None
        if any(fps_probe(folder/k) != fps for k in candidates):
            return None
        deadline=time.monotonic()+90
        def bounded(path,t):
            if time.monotonic()>deadline:
                raise TimeoutError("Packet identification deadline exceeded")
            return probe(path,t)
        order = _order(folder,inv,master,candidates,seconds,bounded,fits)
        if order is None:
            return None
        assignments = []
        for name,e in zip(order,expected):
            if inv[name][1] and series_key(inv[name][1]) != series_key(e["title"]):
                return None
            assignments.append(dict(path=name,role="episode",number=e["number"],title=e["title"]))
        assignments.append(dict(path=master,role="archive_only",number=None,title="",reason=REASON))
        for name,(d,tag) in inv.items():
            if name in order or name == master:
                continue
            # A short disc track cannot be one of the confirmed episode slots.
            # Keep it in extras with a neutral name, never invent a feature title.
            if 30 <= d < min(seconds)*.5 and not tag:
                assignments.append(dict(path=name,role="extra",number=None,title="Bonus track "+Path(name).stem))
            else:
                assignments.append(dict(path=name,role="archive_only",number=None,title="",
                                        reason="Unidentified additional track retained for review."))
        identity = f"Scanned edition {job.get('barcode')}" if job.get("barcode") else "Operator-confirmed owned DVD edition"
        return assignments, f"{identity}; {evidence}; unique local video-packet matches at two offsets per episode.", master
    except (KeyError, TypeError, ValueError, OSError, AttributeError):
        return None
