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
