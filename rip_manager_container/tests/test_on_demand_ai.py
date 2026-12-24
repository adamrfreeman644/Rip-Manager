import json
from pathlib import Path
import pytest
import httpx
import db, local_ai, media_prep, mover, tv_specials
from test_reliability import fresh_database, configure
from test_verified_rip_workflow import physical_job

def make_disc(tmp_path, monkeypatch, kind="movie", ambiguous=True, fresh=True, enabled=True):
    fresh_database(tmp_path,monkeypatch)
    mount=tmp_path/"node"; media=configure(db,tmp_path,mount)
    db.set_settings({"mover_enabled":1,"mover_delete_source":1,"local_ai_on_demand":int(enabled),"local_ai_weekly":0,"local_ai_auto_apply":1})
    monkeypatch.setattr(local_ai,"DATA_DIR",tmp_path/"data")
    source=mount/("Movies" if kind=="movie" else "TV")/("Film (2010)" if kind=="movie" else "Show (2010)")
    if kind=="tv": source=source/"Season 0"/"Disk 1"
    source.mkdir(parents=True)
    files={"A1_t00.mkv":b"track1","B2_t01.mkv":b"track2"}
    for name,data in files.items(): (source/name).write_bytes(data)
    job=physical_job(db,source,mount,kind,files)
    monkeypatch.setattr(media_prep,"_duration",lambda p:5400 if ambiguous or p.name=="A1_t00.mkv" else 90)
    monkeypatch.setattr(local_ai.archive,"file_metadata",lambda p,*a:{"path":p.name,"duration_seconds":5400 if ambiguous or p.name=="A1_t00.mkv" else 90})
    assert mover.enqueue(job["manager_job_id"],fresh)
    return source,media,job,files

def finish(job):
    mover._copy_transfer(dict(db.query_one("SELECT * FROM transfer_queue")),job)
    return dict(db.query_one("SELECT * FROM transfer_queue"))

def film_plan(monkeypatch,calls):
    def call(*args):
        calls.append(args)
        return json.dumps({"files":[{"path":n,"role":"unknown","reason":"Cannot tell"} for n in ("A1_t00.mkv","B2_t01.mkv")]})
    monkeypatch.setattr(local_ai,"_call",call)

def test_ambiguous_fresh_movie_queued_and_analysed_once(tmp_path,monkeypatch):
    source,media,job,files=make_disc(tmp_path,monkeypatch)
    row=finish(job)
    assert row["ai_state"]=="queued" and row["state"]=="complete"
    review=Path(row["destination_dir"])
    assert review.is_relative_to(media/"0 ~ Intake"/"Review"/"Movies")
    assert all((source/n).read_bytes()==(review/n).read_bytes()==data for n,data in files.items())
    assert not (media/"1 ~ Movies"/source.name).exists()
    calls=[];film_plan(monkeypatch,calls)
    assert local_ai.run_next_review() is True
    assert local_ai.run_next_review() is False
    assert len(calls)==1
    row=db.query_one("SELECT * FROM transfer_queue")
    assert row["ai_state"]=="review_ready" and row["ai_plan_id"]
    plan=local_ai.load(row["ai_plan_id"])
    assert plan["status"]=="proposed" and plan["review"]
    assert all((source/n).read_bytes()==(review/n).read_bytes()==data for n,data in files.items())

@pytest.mark.parametrize("fresh,enabled,ambiguous",[(False,True,True),(True,False,True),(True,True,False)])
def test_no_history_sweep_no_call_for_disabled_or_clear_movies(tmp_path,monkeypatch,fresh,enabled,ambiguous):
    source,media,job,files=make_disc(tmp_path,monkeypatch,ambiguous=ambiguous,fresh=fresh,enabled=enabled)
    row=finish(job)
    assert row["ai_state"] is None
    monkeypatch.setattr(local_ai,"_call",lambda *a:pytest.fail("unexpected model call"))
    assert not local_ai.run_next_review()

@pytest.mark.parametrize("match",[True,False])
def test_tv_catalogue_precedes_ai(tmp_path,monkeypatch,match):
    source,media,job,files=make_disc(tmp_path,monkeypatch,kind="tv")
    monkeypatch.setattr(tv_specials,"automatically_publish",lambda *_: {"verified":True} if match else None)
    row=finish(job)
    assert row["ai_state"]==(None if match else "queued")
    assert all((source/n).read_bytes()==data for n,data in files.items())

def test_changed_verification_never_queues_or_publishes(tmp_path,monkeypatch):
    source,media,job,files=make_disc(tmp_path,monkeypatch)
    (source/"A1_t00.mkv").write_bytes(b"changed")
    with pytest.raises(ValueError,match="inventory changed"): finish(job)
    assert db.query_one("SELECT ai_state FROM transfer_queue")["ai_state"] is None
    assert not (media/"1 ~ Movies"/source.name).exists()
    assert not (media/"0 ~ Intake"/"Review"/"Movies"/source.name).exists()

def test_offline_ai_is_visible_without_repeat(tmp_path,monkeypatch):
    source,media,job,files=make_disc(tmp_path,monkeypatch)
    row=finish(job)
    def fail(*args): raise httpx.ConnectError("M1 offline")
    monkeypatch.setattr(local_ai,"_call",fail)
    assert local_ai.run_next_review()
    assert not local_ai.run_next_review()
    row=db.query_one("SELECT * FROM transfer_queue")
    assert row["ai_state"]=="needs_attention" and "offline" in row["ai_error"]
    assert all((source/n).read_bytes()==data for n,data in files.items())

def test_already_resolved_request_does_not_call_model(tmp_path,monkeypatch):
    source,media,job,files=make_disc(tmp_path,monkeypatch)
    finish(job)
    with db.write() as conn: conn.execute("UPDATE transfer_queue SET error=NULL")
    monkeypatch.setattr(local_ai,"_call",lambda *a:pytest.fail("unexpected model call"))
    assert local_ai.run_next_review()
    assert not local_ai.run_next_review()

def test_review_inventory_mutated_after_copy_does_not_call_model(tmp_path,monkeypatch):
    source,media,job,files=make_disc(tmp_path,monkeypatch)
    row=finish(job)
    (Path(row["destination_dir"])/"A1_t00.mkv").write_bytes(b"changed")
    monkeypatch.setattr(local_ai,"_call",lambda *a:pytest.fail("unexpected model call"))
    assert local_ai.run_next_review()
    assert db.query_one("SELECT ai_state FROM transfer_queue")["ai_state"]=="needs_attention"
