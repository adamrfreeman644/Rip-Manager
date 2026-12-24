import asyncio, time
from types import SimpleNamespace as NS
import pytest
import rip_assistant as a, discord_assistant as d
from pydantic import ValidationError

@pytest.fixture(autouse=True)
def clear():
    a._sessions.clear();a._locks.clear()
    yield
    a._sessions.clear();a._locks.clear()

@pytest.fixture
def mocked(monkeypatch):
    node={'id':'wyse','name':'Wyse','online':1,'url':'http://192.168.1.201'}
    monkeypatch.setattr(a,'_node',lambda:node)
    monkeypatch.setattr(a,'status_text',lambda:'A: empty')
    observed={'name':'A','tray':'empty','exists':True,'path':'usb-1','device':'sr0','media':{'present':False}}
    async def live(n,d):return {**observed,'name':d}
    monkeypatch.setattr(a,'_live',live)
    monkeypatch.setattr(a.disc_intake,'get',lambda *_:None)
    calls=[]
    async def intake(node,drive,req):calls.append((node,drive,req.title));return {'message':'Waiting for disc'}
    monkeypatch.setattr(a.control,'wait_for_disc',intake)
    monkeypatch.setattr(a,'_model',lambda *_:a.Intent(action='intake',drives=['A'],title='Example',year=2010,media_type='movie'))
    return calls,observed

def test_preview_requires_one_time_confirmation(mocked):
    calls,_=mocked
    async def run():
        r=await a.reply('x','Example in A 2010 movie');assert r.get('confirmation') and not calls
        assert 'no matching' in (await a.reply('other','yes'))['reply'] and not calls
        assert 'Waiting for disc' in (await a.reply('x',r['confirmation']))['reply']
        assert calls==[('wyse','A','Example')]
        assert 'no matching' in (await a.reply('x',r['confirmation']))['reply']
        assert len(calls)==1
    asyncio.run(run())

def test_changed_tray_or_path_refuses_confirmation(mocked):
    calls,observed=mocked
    async def run():
        r=await a.reply('x','Example in A 2010 movie');observed['path']='usb-2'
        assert 'not fully confirmed' in (await a.reply('x',r['confirmation']))['reply'];assert not calls
    asyncio.run(run())

def test_active_drive_refuses_preview(mocked,monkeypatch):
    calls,_=mocked
    async def live(*_):raise ValueError('active')
    monkeypatch.setattr(a,'_live',live)
    r=asyncio.run(a.reply('x','Example movie in A'));assert not r.get('confirmation') and not calls

def test_missing_tv_disc_number_cannot_prepare(mocked,monkeypatch):
    calls,_=mocked
    monkeypatch.setattr(a,'_model',lambda *_:a.Intent(action='intake',drives=['A'],title='Example',year=2010,media_type='tv',season=1))
    r=asyncio.run(a.reply('x','Series in A'));assert not r.get('confirmation') and not calls

def test_cancel_and_status_invalidate_pending(mocked):
    calls,_=mocked
    async def run():
        r=await a.reply('x','Example movie in A');await a.reply('x','status');assert 'no matching' in (await a.reply('x','yes'))['reply'];assert not calls
        r=await a.reply('x','Example movie in A');await a.reply('x','cancel');assert 'no matching' in (await a.reply('x','yes'))['reply'];assert not calls
    asyncio.run(run())

def test_negated_tray_action_is_read_only(mocked,monkeypatch):
    calls,_=mocked;monkeypatch.setattr(a,'_model',lambda *_:a.Intent(action='eject',drives=['A']))
    assert not asyncio.run(a.reply('x','Do not eject A')) .get('confirmation') and not calls

def test_arbitrary_action_schema_rejected():
    with pytest.raises(ValidationError):a.Intent(action='shell',drives=['A'])
    with pytest.raises(ValidationError):a.Intent(action='eject',drives=['Z'])
    with pytest.raises(ValidationError):a.Intent(action='eject',drives=['A'],command='rm')

def test_barcode_checksum_and_unique():
    assert a._barcode('Barcode: 5051892010221')=='5051892010221'
    assert a._barcode('Barcode: 5051892010222') is None
    assert a._barcode('5051892010221 and 5051561038495') is None

def test_scope_and_private_channel(monkeypatch):
    monkeypatch.setattr(d.db,'get_setting_bool',lambda *a:True)
    cfg={'enabled':True,'guild':'1','channel':'2','owner':'3'}
    guild=NS(id=1,default_role=object()); channel=NS(id=2,permissions_for=lambda role:NS(view_channel=False));author=NS(id=3,bot=False)
    message=NS(guild=guild,channel=channel,author=author)
    assert d.allowed(message,cfg)
    author.id=4;assert not d.allowed(message,cfg);author.id=3
    channel.id=5;assert not d.allowed(message,cfg);channel.id=2
    channel.permissions_for=lambda role:NS(view_channel=True);assert not d.allowed(message,cfg)


def test_assistant_requires_pin_session(monkeypatch):
    from routes import assistant
    from fastapi import HTTPException
    monkeypatch.setattr(assistant.db,'get_setting_bool',lambda *a:False)
    with pytest.raises(HTTPException) as e:assistant._owner(NS(cookies={}))
    assert e.value.status_code==401


def test_explicit_fields_recover_incomplete_model():
    intent=a.Intent(action='intake',title='Scrubs')
    r=a.enrich(intent,'Scrubs is in drive A, season 1 disc 3, TV, series year 2001')
    assert a._req(r).model_dump()['disc']==3 and r.season==1 and r.drives==['A'] and r.media_type=='tv'

def test_explicit_tray_command_only_targets_requested_letters():
    intent=a.Intent(action='clarify')
    r=a.enrich(intent,'Eject B and D, leave A and C alone')
    assert r.action=='eject' and r.drives==['B','D']

def test_future_disc_plan_is_not_executed():
    intent=a.Intent(action='intake',title='Willy Wonka',year=1971,media_type='movie',drives=['B'])
    assert a.enrich(intent,'I might put Willy Wonka in drive B tomorrow').action=='clarify'


def test_photo_magic_not_only_content_type():
    assert a._image_type(b'\x89PNG\r\n\x1a\nrest')=='.png'
    assert a._image_type(b'not a photo') is None

def test_ocr_extracts_printed_evidence(tmp_path,monkeypatch):
    monkeypatch.setattr(a.subprocess,'run',lambda cmd,**kw:NS(returncode=0,stdout='5051892010221' if cmd[0]=='zbarimg' else 'Example Show Season 2'))
    r=a._ocr([b'\x89PNG\r\n\x1a\nrest'])
    assert 'Barcode decoder: 5051892010221' in r and 'Example Show Season 2' in r
