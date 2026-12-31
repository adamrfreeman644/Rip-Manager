import pytest,time,json
from types import SimpleNamespace
from fastapi import HTTPException
from test_node_verification import load_node


@pytest.fixture
def prepared_node(tmp_path,monkeypatch):
    node=load_node()
    root=tmp_path/"rip";root.mkdir()
    monkeypatch.setattr(node,"RIP_ROOT",root)
    monkeypatch.setattr(node,"EXPECTED_SHARE","")
    monkeypatch.setattr(node,"RECOVERY_LOCK","")
    monkeypatch.setattr(node,"RECOVERY_DIR",tmp_path/"intents")
    monkeypatch.setattr(node,"API_TOKEN","")
    monkeypatch.setattr(node,"get_device",lambda name:"/dev/sr0")
    monkeypatch.setattr(node,"device_exists",lambda dev:True)
    monkeypatch.setattr(node,"resolve_device",lambda dev:dev)
    monkeypatch.setattr(node,"package_maintenance_busy",lambda:False)
    monkeypatch.setattr(node,"read_disc_status",lambda dev:{"present":True,"tray":"disc"})
    monkeypatch.setattr(node,"_fresh_retry_label",lambda dev:"PRISON_BREAK_SEASON_3")
    monkeypatch.setattr(node,"ensure_makemkv_settings",lambda:None)
    monkeypatch.setattr(node.shutil,"which",lambda name:"/usr/bin/"+name)
    monkeypatch.setattr(node,"save_recovery_intent",lambda *a:None)
    monkeypatch.setattr(node.psutil,"process_iter",lambda *a:[])
    req=node.RipRequest(title="Prison Break",year=2005,media_type="tv",season=3,disc=3)
    target=root/node.build_output_name(req)
    old=node.Job("A",target,[],req);old.state="failed";old.started_at=time.time()-60;old.finished_at=time.time()-1
    node.jobs[old.id]=old
    launched=[]
    class FakeThread:
        def __init__(self,target,args,daemon): launched.append(args[0])
        def start(self):pass
    monkeypatch.setattr(node.threading,"Thread",FakeThread)
    retry=node.QueueRetryRequest(job_id=old.id,confirmed_label="PRISON_BREAK_SEASON_3",media=req)
    return node,old,target,retry,launched


def test_node_endpoint_retry_absent_target_preserves_old_job(prepared_node):
    node,old,target,req,launched=prepared_node
    result=node.retry_queued("A",req,authorization=None)
    assert result["ok"] and result["job"]["id"]!=old.id
    assert node.jobs[old.id].state=="failed"
    assert launched[0].recovery_retry is True
    assert not target.exists()
    with pytest.raises(HTTPException):node.retry_queued("A",req,authorization=None)
    assert len(launched)==1


def test_node_endpoint_never_overwrites_previous_output(prepared_node):
    node,old,target,req,launched=prepared_node
    target.mkdir(parents=True)
    (target/"partial.mkv").write_bytes(b"partial to preserve")
    with pytest.raises(HTTPException,match="wait for verified partial-file archival"):
        node.retry_queued("A",req,authorization=None)
    assert (target/"partial.mkv").read_bytes()==b"partial to preserve"
    assert not launched


def test_node_endpoint_requires_same_failed_assignment_and_fresh_label(prepared_node,monkeypatch):
    node,old,target,req,launched=prepared_node
    wrong=req.model_copy(update={"confirmed_label":"WRONG"})
    with pytest.raises(HTTPException,match="label changed"):node.retry_queued("A",wrong,authorization=None)
    changed=req.model_copy(update={"media":req.media.model_copy(update={"disc":4})})
    with pytest.raises(HTTPException,match="Exact previous failed job"):node.retry_queued("A",changed,authorization=None)
    old.state="verification_failed";old.finished_at=None
    with pytest.raises(HTTPException):node.retry_queued("A",req,authorization=None)
    assert not launched


def historical_request(node,old,req):
    evidence=node.QueueRetryEvidence(drive="A",state="failed",started_at=old.started_at,
        finished_at=old.finished_at,output_dir=str(old.output_dir),media=old.request)
    return req.model_copy(update={"historical":evidence})


def test_node_restart_uses_exact_terminal_history_without_overwriting(prepared_node):
    node,old,target,req,launched=prepared_node
    req=historical_request(node,old,req)
    node.jobs.clear()  # service restart loses in-memory jobs
    result=node.retry_queued("A",req,authorization=None)
    assert result["ok"] and launched[0].recovery_retry
    assert len(launched)==1


def test_history_fallback_refuses_interrupted_journal_existing_target_or_unknown_evidence(prepared_node):
    node,old,target,req,launched=prepared_node
    historical=historical_request(node,old,req)
    node.jobs.clear()
    with pytest.raises(HTTPException):node.retry_queued("A",req,authorization=None)
    node.RECOVERY_DIR.mkdir()
    (node.RECOVERY_DIR/(old.id+".json")).write_text(json.dumps({"id":old.id,"state":"interrupted",
       "output":str(target),"drive":"A","request":old.request.model_dump()}))
    with pytest.raises(HTTPException,match="journal disagrees"):node.retry_queued("A",historical,authorization=None)
    (node.RECOVERY_DIR/(old.id+".json")).unlink()
    target.mkdir(parents=True);(target/"partial.mkv").write_bytes(b"original")
    with pytest.raises(HTTPException,match="wait for verified partial-file archival"):node.retry_queued("A",historical,authorization=None)
    assert (target/"partial.mkv").read_bytes()==b"original"
    assert not launched


def test_retry_refuses_orphan_optical_process_but_not_other_drive(prepared_node,monkeypatch):
    node,old,target,req,launched=prepared_node
    historical=historical_request(node,old,req)
    node.jobs.clear()
    def proc(pid,args):return SimpleNamespace(info={"pid":pid,"name":"makemkvcon","cmdline":args},parents=lambda:[])
    monkeypatch.setattr(node.psutil,"process_iter",lambda *a:[proc(999,["makemkvcon","mkv","dev:/dev/sr0"])])
    with pytest.raises(HTTPException,match="active or untracked"):
        node.retry_queued("A",historical,authorization=None)
    monkeypatch.setattr(node.psutil,"process_iter",lambda *a:[proc(999,["makemkvcon","mkv","disc:0"])])
    with pytest.raises(HTTPException,match="active or untracked"):
        node.retry_queued("A",historical,authorization=None)
    monkeypatch.setattr(node.psutil,"process_iter",lambda *a:[proc(999,["makemkvcon","mkv","dev:/dev/sr1"])])
    assert node.retry_queued("A",historical,authorization=None)["ok"]
    assert len(launched)==1
