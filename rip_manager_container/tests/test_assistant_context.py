from datetime import datetime
from zoneinfo import ZoneInfo
import threading
import pytest
import db, assistant_context as ctx, assistant_jellyfin as jf

@pytest.fixture
def memory(tmp_path,monkeypatch):
    monkeypatch.setattr(db,'DB_PATH',tmp_path/'context.db')
    monkeypatch.setattr(db,'_local',threading.local())
    db.connection().executescript(db.SCHEMA)
    yield
    db.connection().close()

def test_scoped_history_redacted_expiry_and_clear(memory):
    ctx.record('owner-one','A is Example','Confirm abcd',now=100000)
    ctx.record('owner-two','Other title','Okay',now=100000)
    ctx.record('owner-one','bot token: secret123','Received',now=100001)
    h=ctx.history('owner-one',now=100005)
    assert len(h)==4 and h[0]['text']=='A is Example'
    assert all('Other title' not in r['text'] and 'abcd' not in r['text'] and 'secret123' not in r['text'] for r in h)
    assert not ctx.history('owner-one',now=100001+ctx.TTL+1)
    ctx.clear('owner-one')
    assert not ctx.history('owner-one',now=100005) and ctx.history('owner-two',now=100005)

def test_bounded_memory(memory):
    for i in range(35):ctx.record('owner','message '+str(i),'reply',now=200000+i)
    assert len(db.query("SELECT * FROM assistant_conversation WHERE scope=?",('owner',)))==ctx.MAX_ROWS
    h=ctx.history('owner',now=200036)
    assert len(h)<=12 and h[-2]['text']=='message 34'

def test_jellyfin_url_rejects_public_host_credentials_and_path():
    for bad in ['https://example.com','http://8.8.8.8:8096','http://a:b@192.168.1.2','http://192.168.1.2/admin','http://192.168.1.2/?token=x']:
        with pytest.raises(ValueError):jf.validate_url(bad)
    assert jf.validate_url('http://192.168.1.2:8096/')=='http://192.168.1.2:8096'

def test_jellyfin_date_and_series_disambiguation(monkeypatch):
    monkeypatch.setattr(jf,'config',lambda:{'connected':True})
    def items(params):
        if params.get('SearchTerm'):
            return [{'Name':'Scrubs','Type':'Series','ProductionYear':2001}]
        return [{'Name':'Today','Type':'Movie','DateCreated':'2026-12-25T00:02:00Z'},
                {'Name':'Yesterday','Type':'Movie','DateCreated':'2026-12-24T21:10:00Z'}]
    monkeypatch.setattr(jf,'_items',items)
    now=datetime(2026,12,25,0,30,tzinfo=ZoneInfo('Europe/London'))
    job={'title':'Scrubs','type':'tv','season':1,'disc':3}
    today=jf.facts('what has been added to jellyfin today?',[],[job],now)
    assert today['date']=='2026-12-25' and today['new_count']==1 and today['recent_on_date'][0]['Name']=='Today'
    prev=[{'role':'user','text':'what has been added to Jellyfin today?'}]
    y=jf.facts('what about yesterday?',prev,[job],now)
    assert y['date']=='2026-12-24' and y['new_count']==1
    assert jf.facts('is Scrubs in Jellyfin?',[],[job],now)['named_matches'][0]['disc_verified'] is False

def test_jellyfin_authorisation_scope_and_admin_refused(monkeypatch):
    calls=[];saved=[]
    monkeypatch.setattr(jf,'_pending',{});monkeypatch.setattr(jf.db,'set_settings',lambda a:saved.append(a))
    def request(url,device,method,path,**kw):
        calls.append((method,path))
        if path=='/QuickConnect/Initiate':return {'Authenticated':False,'Code':'123456','Secret':'x'*32}
        if path=='/QuickConnect/Connect':return {'Authenticated':True}
        return {'User':{'Id':'a'*32,'Policy':{'IsAdministrator':True}},'AccessToken':'b'*32}
    monkeypatch.setattr(jf,'_request',request)
    assert jf.start('owner-a','http://192.168.1.2:8096')=={'state':'pending','code':'123456'}
    assert jf.check('other')=={'state':'expired'}
    assert jf.check('owner-a')['state']=='rejected' and not saved
    assert calls==[('POST','/QuickConnect/Initiate'),('GET','/QuickConnect/Connect'),('POST','/Users/AuthenticateWithQuickConnect')]

def test_jellyfin_reads_fixed_get_only(monkeypatch):
    monkeypatch.setattr(jf,'_cache',{})
    monkeypatch.setattr(jf,'config',lambda:{'url':'http://192.168.1.2:8096','connected':True})
    monkeypatch.setattr(jf.db,'get_setting',lambda *a:'x'*32)
    calls=[]
    def request(url,device,method,path,**kw):
        calls.append((method,path,kw['params']))
        return {'Items':[{'Name':'Movie','Type':'Movie','Path':'private/path','UserData':{'secret':1}}]}
    monkeypatch.setattr(jf,'_request',request)
    assert jf._items({'SearchTerm':'Movie'})==[{'Name':'Movie','Type':'Movie'}]
    assert calls[0][0:2]==('GET','/Items') and calls[0][2]['EnableUserData']=='false'


def test_direct_title_lookup_without_rip_history(monkeypatch):
    monkeypatch.setattr(jf,'config',lambda:{'connected':True})
    monkeypatch.setattr(jf,'_items',lambda p:[{'Name':'Example','Type':'Movie','ProductionYear':2001}])
    r=jf.facts('Do I have Example in Jellyfin?',[],[])
    assert r['state']=='title lookup' and r['exact'][0]['Name']=='Example'
    assert jf._direct_title('Is it in Jellyfin?') is None

def test_suggest_only_owned_missing_titles_not_completed(monkeypatch):
    monkeypatch.setattr(jf,'config',lambda:{'connected':True})
    def query(sql,*args):
        return [{'title':'Finished'},{'title':'Owned Missing'},{'title':'Owned In Library'}] if 'owned_upcs' in sql else [{'title':'Finished'}]
    monkeypatch.setattr(jf.db,'query',query)
    monkeypatch.setattr(jf,'_items',lambda p:[{'Name':'Owned In Library','Type':'Movie'}] if p.get('SearchTerm')=='Owned In Library' else [])
    r=jf.facts('What should I rip next?',[],[{'title':'Example Show','season':1,'disc':2,'transfer':'verified in review'}])
    assert r['state']=='suggestions' and r['details']['no_search_results']==['Owned Missing']
    assert r['details']['review_first']==['Example Show S1D2']

def test_two_week_jellyfin_count_does_not_inherit_yesterday_or_named_titles(monkeypatch):
    monkeypatch.setattr(jf,"config",lambda:{"connected":True})
    now=datetime(2026,12,25,1,40,tzinfo=ZoneInfo("Europe/London"))
    rows=[{"Id":str(i),"Name":"Film "+str(i),"Type":"Movie" if i%2 else "Episode","DateCreated":"2026-12-20T12:00:00Z"} for i in range(90)]
    rows.append({"Id":"older","Name":"Old","Type":"Movie","DateCreated":"2026-11-01T12:00:00Z"})
    calls=[]
    def items(params):
        assert "SearchTerm" not in params
        calls.append(params["StartIndex"])
        start=params["StartIndex"];return rows[start:start+80]
    monkeypatch.setattr(jf,"_items",items)
    prev=[{"text":"Jellyfin added Scrubs yesterday."}]
    jobs=[{"title":"Scrubs","type":"tv","season":1}]
    result=jf.facts("how much was added in the last 2weeks",prev,jobs,now)
    assert result["new_count"]==90 and result["movie_count"]==45 and result["episode_count"]==45
    assert result["period_label"]=="the past 2 weeks" and result["complete_day"] and calls==[0,80]
    assert jf.facts("how meany disks failed yesterday?",prev,jobs,now)=={"state":"not requested"}

def test_failed_discs_are_counted_from_jobs_not_jellyfin(memory):
    now=datetime(2026,12,25,1,40,tzinfo=ZoneInfo("Europe/London"))
    y=datetime(2026,12,24,20,0,tzinfo=ZoneInfo("Europe/London")).timestamp()
    with db.write() as c:
        for id,node,title,state,finish in [("1","wyse","Disc One","failed",y),("2","wyse","Disc One","verification_failed",y),("3","wyse","Disc Two","failed",y),("4","wyse","Disc Three","complete",y),("5","other","Other","failed",y),("6","wyse","Today","failed",now.timestamp())]:
            c.execute("INSERT INTO jobs_history(manager_job_id,node_id,title,state,finished_at,updated_at) VALUES(?,?,?,?,?,?)",(id,node,title,state,finish,finish))
    counts=ctx.failed_rips("wyse","how many disks failed yesterday?",now)
    assert counts["discs"]==2 and counts["attempts"]==3 and counts["label"]=="yesterday"
    assert ctx.failed_rips("wyse","what was uploaded yesterday?",now) is None
