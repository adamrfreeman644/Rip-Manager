"""Evidence-driven normal-season TV disc matching and standalone review.

Automatic matching uses only explicit identifiers or exact embedded titles,
checked against a public catalogue. Track numbers alone are not episode IDs.
"""
from __future__ import annotations
import json
import re
from pathlib import Path
from urllib.parse import urlencode
import httpx
import archive, db, media_prep, tv_chapters, tv_specials

API = 'https://api.tvmaze.com'


def norm(value):
    return re.sub(r'[^a-z0-9]+', '', str(value or '').casefold())


def series_key(value):
    return norm(re.sub(r'^\s*the\s+', '', str(value or ''), count=1, flags=re.I))


def _get(path, params=None):
    # Only a public catalogue title and season are sent, not files or local paths.
    try:
        with httpx.Client(timeout=10, trust_env=False, follow_redirects=False) as client:
            r=client.get(API+path, params=params or {})
            r.raise_for_status()
            return r.json()
    except (httpx.HTTPError, ValueError):
        raise ValueError('Public episode catalogue unavailable; verified tracks retained') from None


def catalogue(job):
    """Find one title (optional leading The) and premiere year; never use fuzzy results."""
    title=str(job.get('title') or '')
    year=job.get('year'); season=job.get('season')
    if not title or not year or not isinstance(season,int) or season<1:
        return None
    # Treat only a leading "The " as optional; all other words, premiere year
    # and a single provider identity must agree.
    alternate = re.sub(r'^\s*the\s+', '', title, count=1, flags=re.I)
    if alternate == title: alternate = 'The ' + title
    matches={}
    for query in dict.fromkeys((title,alternate)):
        for result in _get('/search/shows', {'q':query}):
            show=result.get('show') if isinstance(result,dict) else None
            if (isinstance(show,dict) and series_key(show.get('name'))==series_key(title)
                    and str(show.get('premiered') or '')[:4]==str(year)
                    and isinstance(show.get('id'),int)):
                matches[show['id']]=show
    if len(matches)!=1:
        return None
    ident,show=next(iter(matches.items()))
    episodes=[{'number':e['number'],'title':e['name'],'runtime':e.get('runtime'),'summary':re.sub(r'<[^>]+>',' ',str(e.get('summary') or ''))[:350]}
              for e in _get(f'/shows/{ident}/episodes') if isinstance(e,dict) and e.get('season')==season
              and isinstance(e.get('number'),int) and 1<=e['number']<=999 and isinstance(e.get('name'),str)]
    if not episodes or len({e['number'] for e in episodes})!=len(episodes):
        return None
    return {'source':'TVmaze (CC BY-SA)', 'url':f'https://www.tvmaze.com/shows/{ident}', 'show_id':ident, 'show_title':show['name'], 'episodes':episodes}


def dvd_context(cat, season):
    """Bounded DVD alternate order lookup, advisory only: edition/disc layout may differ."""
    if not cat:return []
    try:
        lists=_get(f"/shows/{cat['show_id']}/alternatelists")
        result=[]
        for order in [r for r in lists if isinstance(r,dict) and isinstance(r.get('id'),int) and 'dvd' in str(r.get('type') or r.get('name') or '').casefold()][:2]:
            rows=_get(f"/alternatelists/{order['id']}/alternateepisodes",{'embed':'episodes'})
            result.append({'name':str(order.get('name') or 'DVD order')[:100], 'episodes':[
                {'dvd_number':r.get('number'),'title':r.get('name'), 'aired_numbers':[e.get('number') for e in (r.get('_embedded') or {}).get('episodes',[]) if e.get('season')==season]}
                for r in rows if isinstance(r,dict) and r.get('season')==season][:100]})
        return result
    except (OSError,ValueError,TypeError,KeyError):return []


def _series(job):
    return tv_specials._safe_name(f"{job['title']} ({job['year']})")


def _season_folder(job):
    root=Path(db.get_setting('mover_destination_root','/media')).resolve()
    tv=root/db.get_setting_json('mover_destination_folders',{}).get('tv','2 ~ TV')
    if not tv.is_dir() or not tv_specials._under(tv,root):
        raise ValueError('TV library root is unavailable')
    series=_series(job); show=tv/series
    # Reuse one exact or clearly labelled complete-box-set folder; never create a duplicate.
    title=series_key(job['title']); year=str(job['year'])
    aliases=[]
    for other in tv.iterdir():
        if not other.is_dir() or other==show: continue
        stem=re.sub(r'\s*\(\d{4}\)$','',other.name)
        if series_key(stem) in {title,title+'complete',title+'thecompletecollection',title+'completecollection'} and other.name.endswith(f' ({year})'):
            aliases.append(other)
    if len(aliases)>1 or (show.exists() and aliases):
        raise ValueError('Multiple matching series folders require review before publication')
    if len(aliases)==1:
        show=aliases[0]
        stem=re.sub(r'\s*\(\d{4}\)$','',show.name)
        if series_key(stem)==title:
            # Keep the exact existing library title, including its leading article.
            series=tv_specials._safe_name(show.name)
    elif not show.exists():
        # A new folder uses the uniquely verified catalogue title when available.
        try: cat=catalogue(job)
        except ValueError: cat=None
        if cat and cat.get('show_title'):
            series=tv_specials._safe_name(f"{cat['show_title']} ({year})")
            show=tv/series
    n=int(job['season'])
    existing=[show/x for x in {f'Season {n}',f'Season {n:02d}'} if (show/x).exists()]
    if len(existing)>1: raise ValueError('Multiple season folders require review')
    season=existing[0] if existing else show/f'Season {n:02d}'
    if not tv_specials._under(season,tv) or (season.exists() and not season.is_dir()):
        raise ValueError('Unsafe TV library destination')
    return series,season,tv


def _tracks(folder, files):
    result=[]
    for p in files:
        metadata=archive.file_metadata(p,folder)
        tags={str(k).casefold():v for k,v in (metadata.get('metadata') or {}).items()}
        duration=metadata.get('duration_seconds') or media_prep._duration(p)
        if not duration or duration<=0: raise ValueError('Track duration is unreadable')
        result.append({'path':p.relative_to(folder).as_posix(),'duration_seconds':duration,
                       'title':str(tags.get('title') or '')[:160]})
    return result


def _journal(transfer_id):
    return tv_specials.DATA_DIR/'tv-publications'/f'{transfer_id}.json'


def eligible():
    rows=[]
    for r in db.query("SELECT id FROM transfer_queue WHERE state='complete' AND error IS NOT NULL ORDER BY id DESC"):
        try:
            j,_,_=tv_specials._verified_disc(r['id'],season_zero=False)
            journal=_journal(r['id'])
            if journal.exists() and json.loads(journal.read_text()).get('status')=='published': continue
            rows.append({'transfer_id':r['id'],'title':f"{j['title']} ({j['year']}) · S{j['season']:02d} · Disc {j['disc']}"})
        except (OSError,ValueError,TypeError,KeyError): continue
    return rows


def details(transfer_id):
    job,folder,files=tv_specials._verified_disc(transfer_id,season_zero=False)
    try: cat=catalogue(job)
    except ValueError: cat=None
    return {'transfer_id':transfer_id,'title':job['title'],'season':job['season'],'disc':job['disc'],
            'series':_series(job),'tracks':_tracks(folder,files),'catalogue':cat, 'dvd_orders':dvd_context(cat,job['season']),
            'chapter_suggestion':tv_chapters.suggest(folder,files),
            'search_url':'https://www.google.com/search?'+urlencode({'q':f"{job['title']} {job['year']} season {job['season']} DVD disc {job['disc']} episode list"})}


def match(job, tracks, cat):
    """A complete deterministic mapping, or None. Never use filename ordering."""
    if not cat: return None
    episodes=cat['episodes']; by_num={e['number']:e for e in episodes}; result=[]; used=set()
    for track in tracks:
        path=Path(track['path']); tag=track['title']; stem=path.stem
        if media_prep._cut_label(path) or re.search(r'(?i)S\d{1,2}E\d{1,3}(?:E|[-_]E?)\d{1,3}',stem+' '+tag):return None
        label=re.search(r'(?i)(?<![a-z0-9])S(\d{1,2})E(\d{1,3})(?![a-z0-9])',stem)
        tag_label=re.search(r'(?i)(?<![a-z0-9])S(\d{1,2})E(\d{1,3})(?![a-z0-9])',tag)
        if label and tag_label and label.groups()!=tag_label.groups(): return None
        number=label or tag_label
        title_matches=[e for e in episodes if norm(tag) and norm(tag)==norm(e['title'])]
        if number:
            if int(number[1])!=job['season']: return None
            e=by_num.get(int(number[2]))
            if title_matches and (len(title_matches)!=1 or title_matches[0]!=e): return None
        elif len(title_matches)==1: e=title_matches[0]
        elif re.search(r'(?i)\b(trailer|featurette|deleted[ ._-]*scenes|making[ ._-]*of|interview|bloopers|bonus|extra)\b',stem) or any(x.lower() in {'extras','bonus','featurettes'} for x in path.parts[:-1]):
            result.append({'path':track['path'],'role':'extra','number':None,'title':stem});continue
        else: return None
        if not e or e['number'] in used or not isinstance(e.get('runtime'),(int,float)) or e['runtime']<=0: return None
        runtime=e['runtime']*60; actual=track['duration_seconds']
        if abs(actual-runtime)>max(120,runtime*.08): return None
        used.add(e['number'])
        result.append({'path':track['path'],'role':'episode','number':e['number'],'title':e['title']})
    return result if used else None


def preview(transfer_id, assignments, evidence):
    job,folder,files=tv_specials._verified_disc(transfer_id,season_zero=False)
    if not isinstance(evidence,str) or not 5<=len(evidence.strip())<=500:
        raise ValueError('Record the episode identification evidence')
    if not isinstance(assignments,list) or len(assignments)!=len(files):
        raise ValueError('Identify every track before publication')
    expected={p.relative_to(folder).as_posix():p for p in files}
    if len({a['path'] for a in assignments})!=len(files) or {a['path'] for a in assignments}!=set(expected):
        raise ValueError('Assignments must cover the verified track inventory exactly')
    series,season,tv=_season_folder(job)
    nn=int(job['season']); seen=set(); targets=set(); rows=[]; archived=[]; reviewed=[]
    for a in sorted(assignments,key=lambda a:a['path']):
        src=expected[a['path']]; role=a['role']; number=a.get('number'); title=a.get('title') or ''
        title=re.sub(r'[\x00-\x1f]',' ',str(title)).strip()
        reason=a.get('reason')
        assignment=dict(a)
        # Do not change the identity of previously published episode/extra assignments.
        if role!='archive_only' and reason is None: assignment.pop('reason',None)
        elif role!='archive_only': raise ValueError('Archive reasons are only valid for archive-only tracks')
        reviewed.append(assignment)
        if any(x.is_file() and x!=src and (x.name.startswith(src.stem+'.') or x.name.startswith(src.stem+'-')) for x in src.parent.iterdir()):
            raise ValueError('Track sidecars require paired review')
        duration=media_prep._duration(src)
        if duration<=0: raise ValueError('Unreadable track duration')
        if role=='episode':
            if not isinstance(number,int) or isinstance(number,bool) or not 1<=number<=999 or number in seen:
                raise ValueError('Use distinct valid episode numbers')
            seen.add(number)
            filename=f'{series} - S{nn:02d}E{number:02d}'
            if title: filename+=' - '+media_prep._safe(title)[:120]
            dst=season/(filename+src.suffix.lower())
            if season.is_dir() and any(x.is_file() and x!=dst and re.search(rf'(?i)\bS0*{nn}E0*{number}(?!\d)',x.stem) for x in season.iterdir()):
                raise FileExistsError('Different file already occupies the episode number')
        elif role=='extra' and number is None:
            dst=season/'extras'/(f'Disc {job["disc"]:02d} - '+media_prep._safe(title or src.stem)[:120]+src.suffix.lower())
        elif role=='archive_only' and number is None and not title:
            if not isinstance(reason,str) or not 5<=len(reason.strip())<=160 or re.search(r'[\x00-\x1f]',reason):
                raise ValueError('Record a reason for each archive-only track (5 to 160 characters)')
            assignment['reason']=reason.strip()
            archived.append({'source':str(src),'duration_seconds':duration,'role':role,'reason':reason.strip()})
            continue
        else: raise ValueError('Choose episode, extra or archive only for each track; archived tracks have no title or episode number')
        if not tv_specials._under(dst,tv) or str(dst).casefold() in targets: raise ValueError('Unsafe or duplicate destination')
        targets.add(str(dst).casefold());rows.append({'source':str(src),'target':str(dst),'duration_seconds':duration,'role':role})
    if not seen: raise ValueError('At least one episode must be identified')
    identity={'series':series,'season':nn,'assignments':reviewed,'evidence':evidence}
    if _journal(transfer_id).exists() and json.loads(_journal(transfer_id).read_text()).get('identity')!=identity:
        raise ValueError('This disc already has a different verified publication')
    return {'transfer_id':transfer_id,'title':job['title'],'identity':identity,'files':rows,'archive_only':archived,'source_retained':True}


def publish(transfer_id, assignments, evidence, *, verified_compilation=None):
    with tv_specials._lock:
        plan=preview(transfer_id,assignments,evidence)
        if verified_compilation is not None:
            # This keyword is supplied only by the internal packet verifier,
            # never inferred from an operator-written archive reason.
            _,folder,_=tv_specials._verified_disc(transfer_id,season_zero=False)
            source=str(folder/verified_compilation)
            if sum(x["source"]==source for x in plan.get("archive_only",[]))!=1:
                raise ValueError("Verified compilation must be an excluded track")
            plan["play_all_verified"]=[source]
        result=tv_specials.commit_plan(plan)
        if verified_compilation is not None:
            import tv_publication_recovery
            # Failed quarantine is safely retried by the idle reconciler.
            tv_publication_recovery.reconcile(transfer_id)
        return result


def automatically_publish(transfer_id, job):
    if not isinstance(job.get('season'),int) or job['season']<=0: return None
    _,folder,files=tv_specials._verified_disc(transfer_id,season_zero=False)
    tracks=_tracks(folder,files); cat=catalogue(job)
    assignments=match(job,tracks,cat)
    if not assignments:
        import tv_disc_evidence
        verified=tv_disc_evidence.match(job,folder,tracks,cat)
        if not verified:
            import tv_packet_evidence
            packet=tv_packet_evidence.match(job,folder,tracks,cat)
            if packet:
                assignments,evidence,compiled=packet
                return publish(transfer_id,assignments,evidence,verified_compilation=compiled)
            import tv_edition_evidence
            verified=tv_edition_evidence.match(job,folder,tracks,cat)
        if not verified:return None
        assignments,evidence=verified
        return publish(transfer_id,assignments,evidence)
    return publish(transfer_id,assignments,f"Exact source episode title or number and matching runtime; {cat['source']} {cat['url']}")

