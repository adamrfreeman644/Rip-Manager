"""Evidence-backed PAL DVD episode sequences. Only exact, scanned-edition matches may publish.
The names in the profile are track layout corroboration, never sole identification.
"""
import math
import re
from pathlib import Path
from tv_disc_evidence import frame_rate, norm

BBFC = 'https://www.bbfc.co.uk/release/the-flash-q29sbgvjdglvbjpwwc0znzg5njk'
S3 = 'https://www.videobuster.de/dvd-bluray-verleih/215159/the-flash-staffel-3'
S3EAN = 'https://hmv.com/store/film-tv/dvd/the-flash-the-complete-third-season'
S4 = 'https://library.bmcc.nsw.gov.au/client/en_AU/default/search/detailnonmodal/ent:$002f$002fSD_ILS$002f0$002fSD_ILS:214197/one'
S4EAN = 'https://imusic.uk/movies/5051892212847/the-flash-season-4-2018-the-flash-season-4-dvd'
# BBFC physical media times in seconds. Previous verified PAL discs had ~4s authoring padding.
# Season 4 discs 3 and 5 contain repeated episode runtimes; ambiguous unlabelled tracks are
# deliberately not automatically matched (the same rule applies to any other ambiguity).
PROFILES = {
    (3,6): ('5051892205948',21,(2436,2442,2416),S3,S3EAN),
    (4,3): ('5051892212847',10,(2443,2442,2442,2437,2438),S4,S4EAN),
    (4,4): ('5051892212847',15,(2392,2400,2436,2442,2439),S4,S4EAN),
    (4,5): ('5051892212847',20,(2443,2443,2420,2441),S4,S4EAN),
}
PADDING = 4.2
TOLERANCE = 1.4


def match(job,folder,tracks,cat,probe=frame_rate):
    try:
        if norm(job['title'])!='theflash' or job['year']!=2014 or job.get('media_type')!='tv' or cat['show_id']!=13: return None
        season,disc=job['season'],job['disc']
        profile=PROFILES.get((season,disc))
        if not profile:return None
        ean,first,refs,source,product=profile
        # No inferred barcode (or copied value from another disc) can unlock this profile.
        if str(job.get('barcode') or '')!=ean:return None
        episodes={e['number']:e for e in cat['episodes']}
        if len(episodes)!=len(cat['episodes']):return None
        expected=[episodes[k] for k in range(first,first+len(refs))]
        if any(not isinstance(e.get('title'),str) or not e['title'].strip() for e in expected):return None
        if not 2<=len(refs)<=8 or not len(refs)+1<=len(tracks)<=30:return None
        inv={}
        for tr in tracks:
            name=tr['path']; path=Path(name)
            if path.name!=name or not re.fullmatch(r'[A-Z]\d+_t\d{2}\.mkv',name) or name in inv:return None
            target=folder/path
            if target.is_symlink() or not target.is_file() or not target.resolve().is_relative_to(folder.resolve()):return None
            seconds=float(tr['duration_seconds'])
            if not math.isfinite(seconds) or seconds<=0:return None
            inv[name]=(seconds,str(tr.get('title') or ''),target)
        result=[]; total=0.; used=set()
        for i,(ref,e) in enumerate(zip(refs,expected),1):
            name=f'C{i}_t{i:02}.mkv'
            secs,tag,target=inv[name]
            if probe(target)!='25/1' or abs(secs-ref-PADDING)>TOLERANCE:return None
            # Check that an unlabelled track cannot fit another episode in this disc.
            alternatives=[k for k,r in enumerate(refs) if abs(secs-r-PADDING)<=TOLERANCE]
            if tag:
                if norm(tag)!=norm(e['title']):return None
            elif alternatives!=[i-1]:return None
            result.append({'path':name,'role':'episode','number':e['number'],'title':e['title']})
            used.add(name);total+=secs
        play='B1_t00.mkv'
        secs,tag,target=inv[play]
        if tag or probe(target)!='25/1' or abs(secs-total)>1.5:return None
        result.append({'path':play,'role':'archive_only','number':None,'title':'','reason':'Play-all-length title matches the separately identified episode durations; original retained.'})
        used.add(play)
        for name,(secs,tag,target) in sorted(inv.items()):
            if name in used:continue
            # No long unknown track can be automatically filed, even as an extra.
            if secs>=min(refs)*0.5 or tag:return None
            result.append({'path':name,'role':'extra','number':None,'title':'Bonus track '+Path(name).stem.replace('_','-')})
        evidence=f'Scanned EAN {ean}, documented DVD disc contents and exact BBFC PAL runtimes with calibrated authoring padding; unique episode tracks, matching play-all length; originals retained. {source} ; {BBFC} ; {product}'
        if len(evidence)>500:return None
        return result,evidence
    except (KeyError, TypeError, ValueError, OSError, AttributeError):return None
