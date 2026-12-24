import json
from pathlib import Path
import pytest
import db, tv_specials, media_prep
from test_reliability import fresh_database, configure

@pytest.fixture
def fixture(tmp_path,monkeypatch):
    fresh_database(tmp_path,monkeypatch)
    media=configure(db,tmp_path,tmp_path/"node")
    monkeypatch.setattr(tv_specials,"DATA_DIR",tmp_path/"data")
    season=media/"2 ~ TV"/"Example Show (2005)"/"Specials";season.mkdir(parents=True)
    folder=media/"0 ~ Intake"/"Review"/"TV"/"Example"/"Season 0"/"Disk 1";folder.mkdir(parents=True)
    files={"t00.mkv":b"feature","t01.mkv":b"extra1","t02.mkv":b"extra2"}
    output="/mnt/ripping/TV/Example/Season 0/Disk 1"
    for name,data in files.items():(folder/name).write_bytes(data)
    verification={"ok":True,"files":[{"file":f"{output}/{name}","bytes":len(data),"ffprobe_ok":True,"video_streams":1} for name,data in files.items()]}
    with db.write() as c:
        c.execute("""INSERT INTO jobs_history(manager_job_id,node_id,node_job_id,drive,state,title,year,season,disc,media_type,output_dir,verification_json,updated_at)
        VALUES ('j','node-1','n','B','complete','Example Show - Christmas Special',2011,0,1,'tv',?,?,0)""",(output,json.dumps(verification)))
        tid=c.execute("INSERT INTO transfer_queue(manager_job_id,state,destination_dir,error,created_at,updated_at) VALUES ('j','complete',?,'needs review',0,0)",(str(folder),)).lastrowid
    monkeypatch.setattr(media_prep,"_duration",lambda p:3509 if p.name=="t00.mkv" else 2610)
    args=(tid,"Example Show (2005)",47,"Christmas Special",60,"https://www.themoviedb.org/tv/123/season/0")
    return folder,season,args,files

def test_preview_and_publish_preserve_every_byte_and_existing_season(fixture):
    folder,season,args,files=fixture
    (season/"Existing.mkv").write_bytes(b"existing")
    plan=tv_specials.preview(*args)
    assert [i["role"] for i in plan["files"]]==["episode","extra","extra"]
    assert not (season/"Example Show (2005) - S00E47 - Christmas Special.mkv").exists()
    result=tv_specials.publish(*args)
    assert result["verified"] and result["source_retained"]
    assert (season/"Existing.mkv").read_bytes()==b"existing"
    assert (season/"Example Show (2005) - S00E47 - Christmas Special.mkv").read_bytes()==files["t00.mkv"]
    assert {p.read_bytes() for p in (season/"extras").glob("*.mkv")}=={files["t01.mkv"],files["t02.mkv"]}
    assert {p.name:p.read_bytes() for p in folder.glob("*.mkv")}==files
    assert tv_specials.publish(*args)["verified"]

def test_wrong_episode_title_is_rejected(fixture):
    _,_,args,_=fixture
    with pytest.raises(ValueError,match="must match"):tv_specials.preview(*args[:3],"Wrong title",*args[4:])

def test_ambiguous_runtime_is_rejected(fixture):
    _,_,args,_=fixture
    with pytest.raises(ValueError,match="unique"):tv_specials.preview(*args[:4],43,*args[5:])

def test_collision_never_overwrites(fixture):
    _,season,args,_=fixture
    target=season/"Example Show (2005) - S00E47 - Christmas Special.mkv"
    target.write_bytes(b"valuable")
    with pytest.raises(FileExistsError):tv_specials.publish(*args)
    assert target.read_bytes()==b"valuable"

def test_changed_verified_source_is_rejected(fixture):
    folder,_,args,_=fixture
    (folder/"t00.mkv").write_bytes(b"changed bytes")
    with pytest.raises(ValueError,match="no longer matches"):tv_specials.preview(*args)

def test_same_disc_cannot_be_published_under_different_episode(fixture):
    _,_,args,_=fixture
    tv_specials.publish(*args)
    with pytest.raises(ValueError,match="different verified publication"):
        tv_specials.publish(*args[:2],48,*args[3:])
    assert not tv_specials.eligible()
