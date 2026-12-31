import errno
import json
import uuid
from pathlib import Path
from types import SimpleNamespace
import pytest
from test_reliability import fresh_database, configure
from test_node_verification import load_node


def test_expected_mount_and_reconnect(tmp_path, monkeypatch):
    node=load_node()
    monkeypatch.setattr(node,"EXPECTED_SHARE","//host/Rip-Intake")
    monkeypatch.setattr(node.subprocess,"run",lambda *a,**k: SimpleNamespace(stdout=json.dumps({"filesystems":[{"target":str(tmp_path),"source":"//different/share","fstype":"cifs"}]})))
    with pytest.raises(OSError,match="Expected CIFS"):
        node.check_storage(tmp_path)
    monkeypatch.setattr(node.subprocess,"run",lambda *a,**k: SimpleNamespace(stdout=json.dumps({"filesystems":[{"target":str(tmp_path),"source":"//host/Rip-Intake","fstype":"cifs"}]})))
    statvfs=node.os.statvfs
    monkeypatch.setattr(node.os,"statvfs",lambda p: (_ for _ in ()).throw(OSError(errno.ESTALE,"Stale file handle")))
    with pytest.raises(OSError, match="Stale"):
        node.check_storage(tmp_path)
    monkeypatch.setattr(node.os,"statvfs",statvfs)
    node.check_storage(tmp_path)


def test_retry_evidence_requires_same_disc_target_and_archive(tmp_path):
    node=load_node()
    output=tmp_path/"output"
    fp={"uuid":"exact","label":"exact","serial":"drive","port":"USB","sample_sha256":"abc"}
    assignment={"title":"Test","media_type":"movie"}
    intent={"state":"recovering","request":assignment,"fingerprint":fp,"drive":"A","output":str(output)}
    assert node.retry_evidence(intent,assignment,"A",output,fp,True)
    assert not node.retry_evidence(intent,assignment,"A",output,fp,False)
    assert not node.retry_evidence(intent,assignment,"A",output,{**fp,"sample_sha256":"different"},True)
    assert not node.retry_evidence(intent,assignment,"B",output,fp,True)
    assert not node.retry_evidence(intent,assignment,"A",output,None,True)
    output.mkdir()
    assert not node.retry_evidence(intent,assignment,"A",output,fp,True)


def test_interrupted_copy_restart_and_duplicate_protection(tmp_path,monkeypatch):
    db=fresh_database(tmp_path,monkeypatch)
    node=tmp_path/"node"
    configure(db,tmp_path,node)
    import outage_recovery, mover, media_intake
    root=tmp_path/"media"/"Intake"
    monkeypatch.setattr(media_intake,"root",lambda:root)
    job_id=str(uuid.uuid4())
    source=node/"TV"/"Test"/"Season 1"/"Disk 1"
    source.mkdir(parents=True)
    (source/"partial.mkv").write_bytes(b"not complete")
    (source/"disc-info.json").write_text(json.dumps({"node_job_id":job_id,"rip":{"state":"ripping"}}))
    intent={"id":job_id,"state":"recovering","request":{"media_type":"tv"},
            "output":"/mnt/ripping/TV/Test/Season 1/Disk 1"}
    real=mover._verify_source
    monkeypatch.setattr(mover,"_verify_source",lambda *a:(_ for _ in ()).throw(OSError(errno.ESTALE,"share interrupted")))
    with pytest.raises(OSError,match="share interrupted"):
        outage_recovery.preserve_interrupted("node-1",intent)
    assert (source/"partial.mkv").read_bytes()==b"not complete"
    monkeypatch.setattr(mover,"_verify_source",real)
    result=outage_recovery.preserve_interrupted("node-1",intent)
    assert not source.exists()
    assert (result/"partial.mkv").read_bytes()==b"not complete"
    assert outage_recovery.preserve_interrupted("node-1",intent)==result
    (result/"partial.mkv").write_bytes(b"damaged")
    with pytest.raises(IOError,match="verification failed"):
        outage_recovery.preserve_interrupted("node-1",intent)


def test_manager_recovers_promoted_receipt(tmp_path,monkeypatch):
    db=fresh_database(tmp_path,monkeypatch)
    mount=tmp_path/"node"
    source=mount/"Movies"/"Test"
    source.mkdir(parents=True)
    (source/"movie.mkv").write_bytes(b"known contents")
    configure(db,tmp_path,mount)
    import mover,recovery,jobs,archive
    result=recovery.adopt("node-1","Test","movie")
    job=jobs.row_to_dict(db.query_one("SELECT * FROM jobs_history WHERE manager_job_id=?",(result["manager_job_id"],)))
    transfer=dict(db.query_one("SELECT * FROM transfer_queue WHERE manager_job_id=?",(job["manager_job_id"],)))
    real=archive.set_final_dir
    def fail(*args,**kwargs): raise RuntimeError("crash after atomic publish")
    monkeypatch.setattr(archive,"set_final_dir",fail)
    with pytest.raises(RuntimeError,match="crash"):
        mover._copy_transfer(transfer,job)
    assert source.exists()
    monkeypatch.setattr(archive,"set_final_dir",real)
    transfer=dict(db.query_one("SELECT * FROM transfer_queue WHERE manager_job_id=?",(job["manager_job_id"],)))
    assert transfer["recovery_receipt"]
    mover._copy_transfer(transfer,job)
    assert db.query_one("SELECT state FROM transfer_queue WHERE id=?",(transfer["id"],))["state"]=="complete"
    assert not source.exists()
    assert (tmp_path/"media"/"1 ~ Movies"/"Test"/"movie.mkv").read_bytes()==b"known contents"


def test_unavailable_retry_does_not_block_other_jobs(tmp_path,monkeypatch):
    db=fresh_database(tmp_path,monkeypatch)
    import mover
    import time
    from test_archive_mover import add_complete_job
    add_complete_job(db,"/mnt/ripping/Movies/Test Film")
    db.set_settings({"mover_enabled":1})
    assert mover.enqueue("rip-node-1:job-1")
    first=mover._next()
    mover._set(first["id"],retry_at=time.time()+60,state="queued")
    assert mover._next() is None
    mover._set(first["id"],retry_at=time.time()-1)
    assert mover._next()["id"]==first["id"]


def test_interrupted_manifest_must_match_exact_job(tmp_path,monkeypatch):
    db=fresh_database(tmp_path,monkeypatch)
    node=tmp_path/"node"
    configure(db,tmp_path,node)
    import outage_recovery,media_intake
    monkeypatch.setattr(media_intake,"root",lambda:tmp_path/"media"/"Intake")
    job_id=str(uuid.uuid4())
    source=node/"Movies"/"Test"
    source.mkdir(parents=True)
    (source/"film.mkv").write_bytes(b"valuable")
    (source/"disc-info.json").write_text(json.dumps({"node_job_id":str(uuid.uuid4()),"rip":{"state":"ripping"}}))
    intent={"id":job_id,"state":"recovering","request":{"media_type":"movie"},"output":"/mnt/ripping/Movies/Test"}
    with pytest.raises(ValueError,match="does not identify"):
        outage_recovery.preserve_interrupted("node-1",intent)
    assert (source/"film.mkv").read_bytes()==b"valuable"


def test_stale_share_does_not_break_job_size_reporting(tmp_path):
    node=load_node()
    class StalePath:
        def exists(self): raise OSError(errno.ESTALE,"stale mount")
    assert node.directory_size(StalePath()) == 0


def test_no_destructive_rollback_after_stale_mount_recovers(tmp_path,monkeypatch):
    node=load_node()
    req=node.RipRequest(title="Test",media_type="movie")
    target=tmp_path/"source"
    target.mkdir()
    (target/"partial.mkv").write_bytes(b"valuable")
    job=node.Job("A",target,[],req)
    job.recovery_storage_failed=True
    monkeypatch.setattr(node,"check_storage",lambda:None)
    monkeypatch.setattr(node,"prepare_replacement",lambda j:(_ for _ in ()).throw(OSError(errno.ESTALE,"mount recovered after failure")))
    monkeypatch.setattr(node,"write_source_manifest",lambda j:None)
    monkeypatch.setattr(node,"play_sound",lambda *a:None)
    monkeypatch.setattr(node,"roll_back_replacement",lambda j:pytest.fail("rollback must not discard the interrupted copy"))
    node.run_rip(job)
    assert job.state=="failed"
    assert (target/"partial.mkv").read_bytes()==b"valuable"
