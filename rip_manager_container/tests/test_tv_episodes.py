import json
from pathlib import Path
import pytest
import db, tv_episodes, tv_specials, media_prep, archive
from test_tv_specials import fixture

@pytest.fixture
def normal(fixture,monkeypatch):
    folder,season,args,files=fixture
    with db.write() as c:
        c.execute("UPDATE jobs_history SET title='Example Show',year=2005,season=1")
    monkeypatch.setattr(media_prep,'_duration',lambda p:1200 if p.name!='t02.mkv' else 90)
    titles={'t00.mkv':'The First','t01.mkv':'The Second','t02.mkv':'Bonus'}
    monkeypatch.setattr(archive,'file_metadata',lambda p,*a:{'duration_seconds':1200 if p.name!='t02.mkv' else 90,'metadata':{'title':titles[p.name]}})
    cat={'source':'TVmaze (CC BY-SA)','url':'https://www.tvmaze.com/shows/1','show_id':1,'episodes':[{'number':1,'title':'The First','runtime':20},{'number':2,'title':'The Second','runtime':20}]}
    monkeypatch.setattr(tv_episodes,'catalogue',lambda j:cat)
    return folder,season.parent/'Season 01',args[0],files,cat

def test_generic_tracks_not_episode_numbers(normal):
    folder,season,tid,files,cat=normal
    assert tv_episodes.match({'season':1},[{'path':'t00.mkv','title':'','duration_seconds':1200}],cat) is None
    assert tv_episodes.match({'season':1},[{'path':'t00.mkv','title':'The First','duration_seconds':1200}],cat)[0]['number']==1
    assert tv_episodes.match({'season':1},[{'path':'S01E01E02.mkv','title':'','duration_seconds':1200}],cat) is None

def test_no_guess_even_with_matching_count(normal):
    folder,season,tid,files,cat=normal
    assert tv_episodes.automatically_publish(tid,{'season':1}) is None # unlabeled extra keeps full disc in review
    assert not season.exists()
    assert all((folder/n).read_bytes()==d for n,d in files.items())

def test_operator_publication_has_collision_checks_and_retains_original(normal):
    folder,season,tid,files,cat=normal
    a=[{'path':'t00.mkv','role':'episode','number':1,'title':'The First'},{'path':'t01.mkv','role':'episode','number':2,'title':'The Second'},{'path':'t02.mkv','role':'extra','number':None,'title':'Bonus'}]
    assert tv_episodes.preview(tid,a,'Confirmed DVD menu')['source_retained']
    assert not season.exists()
    result=tv_episodes.publish(tid,a,'Confirmed DVD menu')
    assert result['verified']
    assert (season/'Example Show (2005) - S01E01 - The First.mkv').read_bytes()==files['t00.mkv']
    assert (season/'extras'/'Disc 01 - Bonus.mkv').read_bytes()==files['t02.mkv']
    assert all((folder/n).read_bytes()==d for n,d in files.items())
    assert tv_episodes.publish(tid,a,'Confirmed DVD menu')['verified']
    assert not tv_episodes.eligible()
    with pytest.raises(ValueError):tv_episodes.publish(tid,a[:2],'Confirmed DVD menu')

def test_auto_numbered_tracks_match_catalogue_and_runtime(normal):
    folder,season,tid,files,cat=normal
    tracks=[{'path':'S01E01.mkv','title':'','duration_seconds':1200},{'path':'S01E02.mkv','title':'','duration_seconds':1200},{'path':'extras/bonus.mkv','title':'','duration_seconds':90}]
    assert [v['number'] for v in tv_episodes.match({'season':1},tracks,cat)]==[1,2,None]
    tracks[1]['duration_seconds']=300
    assert tv_episodes.match({'season':1},tracks,cat) is None

def test_auto_verified_episode_titles_publish(normal,monkeypatch):
    folder,season,tid,files,cat=normal
    # Explicit source label: the third file has an extra filename, not just a short duration.
    (folder/'t02.mkv').rename(folder/'bonus.mkv')
    with db.write() as c:
        j=json.loads(c.execute('SELECT verification_json FROM jobs_history').fetchone()[0]);j['files'][2]['file']=j['files'][2]['file'].replace('t02.mkv','bonus.mkv');c.execute('UPDATE jobs_history SET verification_json=?',(json.dumps(j),))
    monkeypatch.setattr(archive,'file_metadata',lambda p,*a:{'duration_seconds':90 if p.name=='bonus.mkv' else 1200,'metadata':{'title':{'t00.mkv':'The First','t01.mkv':'The Second','bonus.mkv':''}[p.name]}})
    monkeypatch.setattr(media_prep,'_duration',lambda p:90 if p.name=='bonus.mkv' else 1200)
    assert tv_episodes.automatically_publish(tid,{'season':1})['verified']
    assert (season/'Example Show (2005) - S01E02 - The Second.mkv').exists()
