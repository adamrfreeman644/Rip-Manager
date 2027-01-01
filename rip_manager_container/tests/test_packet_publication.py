import json
from pathlib import Path
import pytest
import tv_packet_evidence as pe
import tv_publication_recovery as rec
import tv_episodes, tv_specials, db, media_prep, archive
from test_tv_episodes import normal
from test_tv_specials import fixture

JOB=dict(title="The Example",year=2020,season=2,disc=3,barcode="1234567890123",media_type="tv")
CAT=dict(show_id=123,episodes=[dict(number=6,title="Six",runtime=40),dict(number=7,title="Seven",runtime=40)])
PROFILE=dict(title="Example",year=2020,season=2,disc=3,barcode=JOB["barcode"],show_id=123,
             numbers=[6,7],fps="25/1",evidence="Owner-confirmed physical disc menu")

def inputs(tmp_path,extra=None):
    # Filename order intentionally disagrees with the chronological order.
    values={"z.mkv":2400.4,"a.mkv":2400.4,"whole.mkv":4800.0,"bonus.mkv":100}
    if extra:values.update(extra)
    for k in values:(tmp_path/k).write_bytes(k.encode())
    return [dict(path=k,duration_seconds=v,title="") for k,v in values.items()]

def packets(name,t):
    return {f"{name}-{int(t)}-{i}" for i in range(240)}

def probe(path,t):
    if path.name=="whole.mkv":
        name="z.mkv" if t<2400 else "a.mkv"
        return packets(name,t if t<2400 else t-2400.4)
    return packets(path.name,t)

def match(tmp_path,tracks,**kwargs):
    return pe.match(kwargs.pop("job",JOB),tmp_path,tracks,kwargs.pop("cat",CAT),
        rows=kwargs.pop("rows",[PROFILE]),probe=kwargs.pop("probe",probe),fps_probe=lambda p:"25/1",**kwargs)

def test_unordered_names_and_different_chapter_durations_do_not_prevent_packet_proof(tmp_path):
    rows,e,master=match(tmp_path,inputs(tmp_path))
    assert master=="whole.mkv"
    assert [(x["path"],x["number"]) for x in rows if x["role"]=="episode"]==[("z.mkv",6),("a.mkv",7)]
    assert any(x["path"]=="bonus.mkv" and x["role"]=="extra" for x in rows)
    assert "unique local video-packet" in e

def test_no_layout_or_wrong_barcode_does_not_publish(tmp_path):
    tracks=inputs(tmp_path)
    assert match(tmp_path,tracks,rows=[]) is None
    assert match(tmp_path,tracks,job=dict(JOB,barcode="9999999999999")) is None
    assert match(tmp_path,tracks,cat=dict(CAT,show_id=124)) is None

def test_unscanned_only_when_explicitly_confirmed_by_owner(tmp_path):
    tracks=inputs(tmp_path); job=dict(JOB,barcode=None)
    p=dict(PROFILE,barcode=None)
    assert match(tmp_path,tracks,job=job,rows=[p]) is None
    assert match(tmp_path,tracks,job=job,rows=[dict(p,operator_confirmed=True,allow_unscanned=True)])
    assert match(tmp_path,tracks,job=job,rows=[dict(p,operator_confirmed=True)]) is None

def test_conflicting_episode_ranges_rejected(tmp_path):
    assert match(tmp_path,inputs(tmp_path),rows=[PROFILE,dict(PROFILE,numbers=[7,8])]) is None

def test_alternate_track_with_same_packets_is_ambiguous(tmp_path):
    tracks=inputs(tmp_path,{"alternate.mkv":2400.4})
    def dup(path,t):
        return probe(tmp_path/"z.mkv",t) if path.name=="alternate.mkv" else probe(path,t)
    assert match(tmp_path,tracks,probe=dup) is None

def test_unknown_long_bonus_preserved_without_guessing(tmp_path):
    rows,e,master=match(tmp_path,inputs(tmp_path,{"alternate.mkv":2400.4}))
    assert next(x for x in rows if x["path"]=="alternate.mkv")["role"]=="archive_only"

def test_failed_probe_or_partial_match_is_rejected(tmp_path):
    tracks=inputs(tmp_path)
    def broken(p,t):
        return set() if p.name=="a.mkv" and t==600 else probe(p,t)
    assert match(tmp_path,tracks,probe=broken) is None
    tracks[2]["duration_seconds"]+=3
    assert match(tmp_path,tracks) is None

def test_alternate_compilation_blocks_publication(tmp_path):
    assert match(tmp_path,inputs(tmp_path,{"another.mkv":4800})) is None

def test_verified_internal_publication_quarantines_only_proven_compilation(normal,monkeypatch,tmp_path):
    folder,season,tid,files,cat=normal
    monkeypatch.setattr(rec,"DATA_DIR",tmp_path/"data")
    monkeypatch.setattr(media_prep,"_duration",lambda p:2400 if p.name=="t02.mkv" else 1200)
    with db.write() as c:
        c.execute("UPDATE transfer_queue SET ai_state='needs_attention',ai_error='stale',ai_plan_id='old' WHERE id=?",(tid,))
    a=[dict(path="t00.mkv",role="episode",number=1,title="The First"),
       dict(path="t01.mkv",role="episode",number=2,title="The Second"),
       dict(path="t02.mkv",role="archive_only",number=None,title="",reason=pe.REASON)]
    result=tv_episodes.publish(tid,a,"Confirmed packet match",verified_compilation="t02.mkv")
    assert result["verified"]
    target=rec.media_intake.root()/"Play All - Ready to Bin"/"Example Show (2005) - S01 Disc 01 - Play All.mkv"
    assert target.read_bytes()==files["t02.mkv"] and not (folder/"t02.mkv").exists()
    assert (season/"Example Show (2005) - S01E01 - The First.mkv").read_bytes()==files["t00.mkv"]
    assert (folder/"t00.mkv").exists()
    assert rec.reconcile(tid,verify_targets=True)
    row=db.query_one("SELECT error,ai_state,ai_error,ai_plan_id FROM transfer_queue WHERE id=?",(tid,))
    assert not any(row)

def test_manual_archive_reason_alone_is_not_automatic_permission(normal,monkeypatch,tmp_path):
    folder,season,tid,files,cat=normal
    monkeypatch.setattr(rec,"DATA_DIR",tmp_path/"data")
    a=[dict(path="t00.mkv",role="episode",number=1,title="The First"),
       dict(path="t01.mkv",role="episode",number=2,title="The Second"),
       dict(path="t02.mkv",role="archive_only",number=None,title="",reason=pe.REASON)]
    tv_episodes.publish(tid,a,"Operator review")
    assert rec.reconcile(tid)
    assert (folder/"t02.mkv").read_bytes()==files["t02.mkv"]
    assert not (rec.media_intake.root()/"Play All - Ready to Bin").exists()

def test_destination_collision_never_overwrites(normal,monkeypatch,tmp_path):
    folder,season,tid,files,cat=normal
    monkeypatch.setattr(rec,"DATA_DIR",tmp_path/"data")
    dest=rec.media_intake.root()/"Play All - Ready to Bin";dest.mkdir()
    target=dest/"Example Show (2005) - S01 Disc 01 - Play All.mkv";target.write_bytes(b"unrelated")
    a=[dict(path="t00.mkv",role="episode",number=1,title="The First"),
       dict(path="t01.mkv",role="episode",number=2,title="The Second"),
       dict(path="t02.mkv",role="archive_only",number=None,title="",reason=pe.REASON)]
    result=tv_episodes.publish(tid,a,"Confirmed packet match",verified_compilation="t02.mkv")
    assert result["verified"] and target.read_bytes()==b"unrelated"
    assert (folder/"t02.mkv").read_bytes()==files["t02.mkv"]
    assert not rec.reconcile(tid)

def test_learn_confirmed_scanned_edition_from_previous_success(normal,monkeypatch,tmp_path):
    folder,season,tid,files,cat=normal
    monkeypatch.setattr(pe,"DATA_DIR",tmp_path/"data")
    with db.write() as c:
        c.execute("UPDATE jobs_history SET barcode='1234567890123'")
    a=[dict(path="t00.mkv",role="episode",number=1,title="The First"),
       dict(path="t01.mkv",role="episode",number=2,title="The Second"),
       dict(path="t02.mkv",role="extra",number=None,title="Bonus")]
    tv_episodes.publish(tid,a,"Operator confirmed the physical disc menu")
    job=dict(db.query_one("SELECT * FROM jobs_history"))
    learned=pe.learned_profiles(job,cat,lambda p:"25/1")
    assert len(learned)==1 and learned[0]["numbers"]==[1,2]
    assert not pe.learned_profiles(dict(job,barcode=None),cat,lambda p:"25/1")
    assert not pe.learned_profiles(dict(job,barcode="999"),cat,lambda p:"25/1")
