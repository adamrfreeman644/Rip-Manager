import json
import time
from pathlib import Path
import db, jobs, mover, legacy_library_audit as audit
from test_tv_episodes import normal
from test_tv_specials import fixture

def prepared(normal,monkeypatch):
    source,target,tid,files,cat=normal
    job=dict(db.query_one("SELECT * FROM jobs_history"))
    v=json.loads(job["verification_json"])
    target.mkdir(parents=True,exist_ok=True)
    monkeypatch.setattr(mover,"_resolve_paths",lambda j:(source,target))
    return source,target,job,v,files

def test_exact_library_coverage_not_just_size(normal,monkeypatch):
    src,target,job,v,files=prepared(normal,monkeypatch)
    for i,(name,data) in enumerate(files.items(),1):
        (target/f"Example Show (2005) - S01E{i:02}.mkv").write_bytes(data)
    assert audit.classify(job,v)[0]=="library_present"
    (target/"Example Show (2005) - S01E01.mkv").write_bytes(b"XXXXXXX")
    assert audit.classify(job,v)[0]=="source_waiting"

def test_raw_titles_are_not_finished(normal,monkeypatch):
    src,target,job,v,files=prepared(normal,monkeypatch)
    for name,data in files.items():(target/name).write_bytes(data)
    assert audit.classify(job,v)[0]=="stored_unorganised"

def test_sweep_keeps_history_and_never_creates_transfer(normal,monkeypatch):
    src,target,job,v,files=prepared(normal,monkeypatch)
    for i,(name,data) in enumerate(files.items(),1):
        (target/f"Example Show (2005) - S01E{i:02}.mkv").write_bytes(data)
    with db.write() as c:
        c.execute("DELETE FROM transfer_queue")
        c.execute("UPDATE jobs_history SET finished_at=?,cleared=0",(time.time()-7200,))
    assert audit.sweep()==1
    result=json.loads(db.query_one("SELECT verification_json FROM jobs_history")[0])
    assert result["library_audit"]["status"]=="library_present"
    assert result["files"]==v["files"]
    assert db.query_one("SELECT COUNT(*) FROM transfer_queue")[0]==0
    assert all((src/n).read_bytes()==d for n,d in files.items())

def test_poll_preserves_same_verification_but_not_changed_one(normal,monkeypatch):
    src,target,job,v,files=prepared(normal,monkeypatch)
    original=dict(v);v["library_audit"]={"source":"local-library-audit","status":"library_present","detail":"verified"}
    with db.write() as c:
        # Test in an independent job without modifying the fixture's FK.
        node={"id":"new","state":"complete","drive":"A","output_dir":job["output_dir"],"verification":original}
        jobs.upsert_polled_job(c,"node-1",node)
        c.execute("UPDATE jobs_history SET verification_json=? WHERE manager_job_id='node-1:new'",(json.dumps(v),))
        jobs.upsert_polled_job(c,"node-1",node)
        assert json.loads(c.execute("SELECT verification_json FROM jobs_history WHERE manager_job_id='node-1:new'").fetchone()[0])["library_audit"]["status"]=="library_present"
        node["verification"]=dict(original,ok=False)
        jobs.upsert_polled_job(c,"node-1",node)
        assert "library_audit" not in json.loads(c.execute("SELECT verification_json FROM jobs_history WHERE manager_job_id='node-1:new'").fetchone()[0])
