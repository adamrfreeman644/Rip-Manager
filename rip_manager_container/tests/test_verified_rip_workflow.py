import json, time
from pathlib import Path
import pytest
from test_reliability import fresh_database, configure
import jobs, mover, recovery, media_prep, local_ai

def physical_job(db, source, mount, kind, files):
    now = time.time()
    output = Path("/mnt/ripping") / source.relative_to(mount)
    verified = [{"file":str(output / n), "bytes":len(data), "ffprobe_ok":True,"video_streams":1}
                for n,data in files.items()]
    with db.write() as con:
        con.execute("""INSERT INTO jobs_history (manager_job_id,node_id,node_job_id,drive,state,title,
          year,season,disc,media_type,finished_at,updated_at,output_dir,verification_json)
          VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
          ("node-1:actual","node-1","actual","C","complete","Film" if kind=="movie" else "Show",
           2010,0,1,kind,now,now,str(output),json.dumps({"ok":True,"files":verified})))
    return jobs.row_to_dict(db.query_one("SELECT * FROM jobs_history WHERE manager_job_id='node-1:actual'"))

@pytest.mark.parametrize("kind",["movie","tv"])
def test_original_verified_job_is_adopted_and_source_retained(tmp_path,monkeypatch,kind):
    db=fresh_database(tmp_path,monkeypatch);mount=tmp_path/"node";media=configure(db,tmp_path,mount)
    db.set_setting("mover_delete_source",0)
    top=mount/("Movies" if kind=="movie" else "TV")/("Film (2010)" if kind=="movie" else "Show (2010)")
    source=top if kind=="movie" else top/"Season 0"/"Disk 1"
    source.mkdir(parents=True)
    files={"A1_t00.mkv":b"main1","B2_t01.mkv":b"extra"}
    for n,data in files.items(): (source/n).write_bytes(data)
    job=physical_job(db,source,mount,kind,files)
    monkeypatch.setattr(media_prep,"_duration",lambda p:5400 if p.read_bytes()==b"main1" else 90)
    preview=recovery.analyse("node-1",top.name,kind)
    assert preview["prepare_verified_movie"] if kind=="movie" else preview["review_verified_tv"]
    result=recovery.adopt("node-1",top.name,kind)
    assert result["manager_job_id"]==job["manager_job_id"]
    transfer=dict(db.query_one("SELECT * FROM transfer_queue"))
    mover._copy_transfer(transfer,job)
    final=Path(preview["destination"])
    assert {n:(source/n).read_bytes() for n in files}==files
    if kind=="movie":
        assert (final/"Film (2010).mkv").read_bytes()==b"main1"
        assert len(list((final/"extras").glob("*.mkv")))==1
    else:
        assert final.is_relative_to(media/"0 ~ Intake"/"Review"/"TV")
        assert (final/"A1_t00.mkv").read_bytes()==b"main1"
        assert not (media/"2 ~ TV"/"Disk 1").exists()
        assert "episode numbering" in db.query_one("SELECT error FROM transfer_queue")["error"]

def test_ambiguous_movie_is_not_published(tmp_path,monkeypatch):
    db=fresh_database(tmp_path,monkeypatch);mount=tmp_path/"node";media=configure(db,tmp_path,mount)
    source=mount/"Movies"/"Film (2010)";source.mkdir(parents=True)
    files={"a.mkv":b"one","b.mkv":b"two"}
    for n,data in files.items(): (source/n).write_bytes(data)
    job=physical_job(db,source,mount,"movie",files)
    monkeypatch.setattr(media_prep,"_duration",lambda p:5400)
    recovery.adopt("node-1",source.name,"movie")
    mover._copy_transfer(dict(db.query_one("SELECT * FROM transfer_queue")),job)
    assert not (media/"1 ~ Movies"/source.name).exists()
    row=db.query_one("SELECT * FROM transfer_queue")
    assert "Ambiguous" in row["error"] and row["state"]=="complete"
    assert {n:(Path(row["destination_dir"])/n).read_bytes() for n in files}==files
    assert {n:(source/n).read_bytes() for n in files}==files
    assert row["ai_state"] is None  # Historical recovery is not a fresh rip event.
