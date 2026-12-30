"""Read-only, conservative Play All chapter-signature suggestions.

This establishes a possible track order on this disc only. It cannot establish
episode identities, edition, season episode numbers or ownership.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import json
import subprocess

TOLERANCE = Decimal('0.08')
MAX_TRACKS = 30
MAX_CHAPTERS = 300
REASON = 'Unique consecutive chapter matches cover the full compilation; retain original without publishing.'


def _time(value):
    v = Decimal(str(value))
    if not v.is_finite() or v < 0:
        raise ValueError('Invalid chapter time')
    return v


def _near(a, b):
    return abs(a - b) <= TOLERANCE


def signature(raw):
    """Return contiguous, normalized chapter intervals, or () for no chapters.

    None means unreliable/unreadable metadata. Its presence blocks a suggestion
    because an unseen track could be another compilation or duplicate.
    """
    try:
        duration = _time(raw['format']['duration'])
        chapters = raw.get('chapters', [])
        if duration <= 0 or not isinstance(chapters, list) or len(chapters) > MAX_CHAPTERS:
            return None
        if not chapters:
            return ()
        intervals = [(_time(ch['start_time']), _time(ch['end_time'])) for ch in chapters]
        if not _near(intervals[0][0], Decimal(0)) or not _near(intervals[-1][1], duration):
            return None
        if any(end <= start for start, end in intervals):
            return None
        if any(not _near(intervals[i][1], intervals[i+1][0])
               or intervals[i+1][0] <= intervals[i][0]
               or intervals[i+1][1] <= intervals[i][1] for i in range(len(intervals)-1)):
            return None
        origin = intervals[0][0]
        return tuple((start-origin, end-origin) for start, end in intervals)
    except (InvalidOperation, ValueError, TypeError, KeyError, AttributeError):
        return None


def probe(path):
    """Read chapter and total duration metadata, without media decoding/writes."""
    try:
        result = subprocess.run(
            ['ffprobe', '-v', 'error', '-show_entries', 'format=duration:chapter=start_time,end_time',
             '-of', 'json', str(path)],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=15, check=False,
        )
        if result.returncode != 0 or len(result.stdout or '') > 1_000_000:
            return None
        return signature(json.loads(result.stdout))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def _positions(compilation, ordinary):
    """Find all contiguous exact-tolerance placements of one chapter sequence."""
    if len(ordinary) < 2 or len(ordinary) >= len(compilation):
        return []
    positions = []
    for first in range(len(compilation) - len(ordinary) + 1):
        origin = compilation[first][0]
        if all(_near(start, cstart-origin) and _near(end, cend-origin)
               for (start, end), (cstart, cend) in zip(ordinary, compilation[first:])):
            positions.append(first)
    return positions


def detect(signatures):
    """Return one unambiguous full-cover ordering, or None.

    Every detected placement in the candidate compilation must belong to the
    unique consecutive partition. Any repeated chapter signature, competing
    placement, alternate compilation, gap or overlap yields no suggestion.
    Nonmatching tracks receive no role; even a match is advisory only.
    """
    if not 3 <= len(signatures) <= MAX_TRACKS or any(s is None for s in signatures.values()):
        return None
    suggestions = []
    possible_compilations = 0
    for path, compilation in signatures.items():
        if len(compilation) < 4:
            continue
        placements = []
        for other, ordinary in signatures.items():
            if other == path:
                continue
            for first in _positions(compilation, ordinary):
                placements.append((first, first+len(ordinary), other))
        if len(placements) < 2:
            continue
        placements.sort()
        # Even a competing or repeated-tracks partition makes this a possible
        # compilation. It must not be silently ignored in favour of another title.
        reachable = {0}
        for first, stop, _ in placements:
            if first in reachable:
                reachable.add(stop)
        if len(compilation) in reachable:
            possible_compilations += 1
        end = 0
        seen = set()
        for first, stop, other in placements:
            if first != end or other in seen:
                break
            end = stop
            seen.add(other)
        else:
            if end == len(compilation):
                suggestions.append({
                    'compilation': path,
                    'ordered_tracks': [p[2] for p in placements],
                    'archive_reason': REASON,
                    'tolerance_seconds': float(TOLERANCE),
                })
    if len(suggestions) != 1 or possible_compilations != 1:
        return None
    suggestion = suggestions[0]
    # An exact duplicate of the entire compilation may not have been an eligible
    # shorter placement. Never select between two such titles.
    comp = signatures[suggestion['compilation']]
    for other, candidate in signatures.items():
        if other != suggestion['compilation'] and len(candidate) == len(comp) and all(
                _near(a,c) and _near(b,d) for (a,b),(c,d) in zip(comp,candidate)):
            return None
    return suggestion


def suggest(folder, files):
    """Probe only the already verified review inventory supplied by the caller."""
    if not 3 <= len(files) <= MAX_TRACKS:
        return None
    signatures = {}
    for path in files:
        result = probe(path)
        if result is None:
            return None
        signatures[path.relative_to(folder).as_posix()] = result
    return detect(signatures)
