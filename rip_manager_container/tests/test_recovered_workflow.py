from pathlib import Path
import rip_assistant as assistant
import tv_disc_evidence as dvd
import tv_chapters as chapters
import tv_subtitle_evidence as subtitles

def test_new_context_keeps_known_series_and_drive(monkeypatch):
    monkeypatch.setattr(assistant, '_series_rows', lambda: [{'title':'Example Show','year':2010}])
    monkeypatch.setattr(assistant, '_recent_series', lambda *args:'example show')
    intent=assistant._contextual_intake('test','Season 3 disc 2 is in drive C')
    assert (intent.title,intent.year,intent.season,intent.disc,intent.drives)==('Example Show',2010,3,2,['C'])
    next_intent=assistant._contextual_intake('test','disc 3',intent.model_dump())
    assert (next_intent.title,next_intent.season,next_intent.disc)==('Example Show',3,3)

def test_inventory_vs_job_history_and_drive_status():
    assert assistant._inventory_question('How many physical discs do I still need to rip?')
    assert not assistant._inventory_question('How many discs completed today?')
    assert assistant._drive_question('Which drives are available?')

def test_disc_evidence_requires_unique_complete_match(tmp_path):
    profile={'title':'Example','year':2020,'season':1,'disc':1,'fps':'25/1','evidence':'https://example.invalid/disc',
             'tracks':[{'path':'track.mkv','number':1,'reference_seconds':100,'observed_seconds':100}]}
    job={k:profile[k] for k in ('title','year','season','disc')}
    track={'path':'track.mkv','duration_seconds':100}
    catalogue={'episodes':[{'number':1,'title':'Pilot'}]}
    assert dvd.match(job,tmp_path,[track],catalogue,[profile],probe=lambda _: '25/1')[0][0]['number']==1
    assert dvd.match(job,tmp_path,[track],catalogue,[profile,profile],probe=lambda _: '25/1') is None
    assert dvd.match(job,tmp_path,[{**track,'duration_seconds':101}],catalogue,[profile],probe=lambda _: '25/1') is None

def test_chapter_signature_rejects_incomplete_metadata():
    assert chapters.signature({'format':{'duration':'20'},'chapters':[{'start_time':'0','end_time':'10'}]}) is None
    assert chapters.signature({'format':{'duration':'20'},'chapters':[{'start_time':'0','end_time':'10'},{'start_time':'10','end_time':'20'}]}) is not None

def test_subtitle_evidence_never_probes_outside_folder(tmp_path,monkeypatch):
    monkeypatch.setattr(subtitles,'sample',lambda *args: (_ for _ in ()).throw(AssertionError('unexpected probe')))
    evidence=[{'path':'../outside.mkv','duration_seconds':1000}]
    subtitles.enrich(tmp_path,evidence)
    assert 'local_subtitle_clues' not in evidence[0]
