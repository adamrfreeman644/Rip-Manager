import asyncio, json, time
import pytest
from fastapi import HTTPException

@pytest.fixture
def setup(tmp_path,monkeypatch):
    import db,disc_queue as q
    old=getattr(db._local,'conn',None)
    if old:old.close()
    db._local.conn=None
    monkeypatch.setattr(db,'DB_PATH',tmp_path/'queue.db')
    db.init_db()
    with db.write() as c:
        c.execute("INSERT INTO nodes(id,name,url,enabled,online) VALUES('test','Test','http://test',1,1)")
    yield db,q
    db._local.conn.close();db._local.conn=None

def disc(n=1,title='Prison Break',season=3,**kwargs):
    import disc_queue as q
    return q.QueueDisc(title=title,year=2005,media_type='tv',season=season,disc=n,**kwargs)

def batch(q,*entries):
    return q.add_batch(q.QueueBatch(discs=list(entries)))

def drive(name='A',tray='open',**kwargs):
    return {'name':name,'tray':tray,'exists':True,'media':{'present':tray=='disc','label':'PRISON_BREAK_S3_D1'},**kwargs}

def test_default_off_and_fifo_multi_series(setup):
    db,q=setup
    ids=batch(q,disc(3),disc(4),disc(1,title='House',season=2))
    q.reconcile('test',[drive(),drive('B')],[])
    assert not q.enabled() and not q.reservations()
    q.toggle(True)
    q.reconcile('test',[drive(),drive('B'),drive('C','disc')],[])
    assert q.reservations()['test','A']['id']==ids[0]
    assert q.reservations()['test','B']['id']==ids[1]
    assert ('test','C') not in q.reservations()
    assert q.status()['counts']=={'queued':1,'reserved':2}

def test_no_simulator_unknown_disabled_or_pending(setup):
    db,q=setup;q.toggle(True);batch(q,disc(1),disc(2))
    import disc_intake
    from models import RipRequest
    disc_intake.queue('test','A',RipRequest(title='Manual'))
    db.set_setting('drive_preferences',json.dumps({'test:B':{'enabled':False}}))
    q.reconcile('test',[drive(),drive('B'),drive('C','unknown'),drive('D','open',active_job={'id':'x'})],[])
    q.reconcile('simulator',[drive()],[])
    assert not q.reservations()

def test_batch_duplicate_atomic_and_unlimited_total(setup):
    db,q=setup;batch(q,disc(1))
    with pytest.raises(HTTPException):batch(q,disc(2),disc(1))
    assert q.status()['total']==1
    batch(q,*[disc(n) for n in range(2,502)])
    batch(q,*[disc(n) for n in range(502,702)])
    assert q.status()['total']==701 and len(q.status(600,100)['items'])==100

def test_pause_preserves_stack_and_manual_flow(setup):
    db,q=setup;q.toggle(True);ids=batch(q,disc())
    q.reconcile('test',[drive()],[])
    with pytest.raises(HTTPException):q.guard_manual('test','A')
    q.toggle(False)
    q.guard_manual('test','A')
    assert q.status()['items'][0]['state']=='queued'
    q.toggle(True);q.reconcile('test',[drive('B')],[])
    assert q.reservations()['test','B']['id']==ids[0]

def test_confirm_checks_fresh_media_and_label(setup,monkeypatch):
    db,q=setup;q.toggle(True)
    i=batch(q,disc(expected_label='PRISON_BREAK_S3_D1'))[0]
    q.reconcile('test',[drive()],[])
    import nodes
    async def no_post(*args):raise AssertionError('must not start')
    monkeypatch.setattr(nodes,'post',no_post)
    for live in [drive(),{**drive(tray='disc'),'media':{'label':'WRONG','present':True}},drive(tray='disc',active_job={'id':'x'})]:
        async def get(*args,live=live):return live
        monkeypatch.setattr(nodes,'get_json',get)
        with pytest.raises(HTTPException):asyncio.run(q.confirm(i,q.ConfirmDisc(node_id='test',drive='A',confirmed=True)))
    assert q.status()['items'][0]['state']=='reserved'

def test_two_phones_only_start_once_then_next_disc(setup,monkeypatch):
    db,q=setup;q.toggle(True);i,j=batch(q,disc(1),disc(2));q.reconcile('test',[drive()],[])
    import nodes
    async def get(*args):return drive(tray='disc')
    calls=[]
    async def post(*args):
        calls.append(args);await asyncio.sleep(.01)
        return {'job':{'id':'job1','state':'ripping','drive':'A','started_at':time.time()}}
    monkeypatch.setattr(nodes,'post',post);monkeypatch.setattr(nodes,'get_json',get)
    async def run():
        req=q.ConfirmDisc(node_id='test',drive='A',confirmed=True)
        return await asyncio.gather(q.confirm(i,req),q.confirm(i,req),return_exceptions=True)
    results=asyncio.run(run())
    assert len(calls)==1 and sum(isinstance(x,HTTPException) for x in results)==1
    q.reconcile('test',[drive(tray='disc')],[{'id':'job1','state':'ripping','drive':'A'}])
    assert q.status()['counts']=={'queued':1,'ripping':1}
    q.reconcile('test',[drive()],[{'id':'job1','state':'complete','drive':'A'}])
    assert q.reservations()['test','A']['id']==j
    assert q.status()['counts']=={'complete':1,'reserved':1}

def test_failed_does_not_consume_next_disc(setup,monkeypatch):
    db,q=setup;q.toggle(True);i,j=batch(q,disc(1),disc(2));q.reconcile('test',[drive()],[])
    with db.write() as c:c.execute("UPDATE disc_queue SET state='ripping',job_id='1' WHERE id=?",(i,))
    q.reconcile('test',[drive()],[{'id':'1','state':'failed','drive':'A'}])
    assert q.reservations()['test','A']['state']=='failed'
    q.release(i);q.reconcile('test',[drive()],[])
    assert q.reservations()['test','A']['id']==j

def test_timeout_is_uncertain_not_repeated(setup,monkeypatch):
    db,q=setup;q.toggle(True);i=batch(q,disc())[0];q.reconcile('test',[drive()],[])
    import nodes
    calls=[]
    async def get(*args):return drive(tray='disc')
    async def post(*args):calls.append(args);raise HTTPException(504,'Timeout')
    monkeypatch.setattr(nodes,'post',post);monkeypatch.setattr(nodes,'get_json',get)
    req=q.ConfirmDisc(node_id='test',drive='A',confirmed=True)
    for _ in range(2):
        with pytest.raises(HTTPException):asyncio.run(q.confirm(i,req))
    assert len(calls)==1 and q.reservations()['test','A']['state']=='attention'
    with pytest.raises(HTTPException):q.release(i)
    q.toggle(False)
    with pytest.raises(HTTPException):q.guard_manual('test','A')

def test_fifo_reorder_and_notification_once(setup):
    db,q=setup;q.toggle(True);i,j=batch(q,disc(1),disc(2));q.move_first(j)
    q.reconcile('test',[drive()],[]);q.reconcile('test',[drive()],[])
    assert q.reservations()['test','A']['id']==j
    assert len(db.query("SELECT * FROM events WHERE event_type='queue_swap'"))==1
    import ha_rip_notifier as ha
    snapshot=ha.snapshot(db.DB_PATH)
    assert snapshot[f'queue:{j}:A'][0]=='queue_swap'

def test_api_requires_human_confirmation(setup):
    db,q=setup;q.toggle(True);i=batch(q,disc())[0];q.reconcile('test',[drive()],[])
    from fastapi.testclient import TestClient
    import main
    client=TestClient(main.app)
    assert client.get('/disc-queue/api').json()['enabled']
    assert client.post(f'/disc-queue/api/{i}/confirm',json={'node_id':'test','drive':'A','confirmed':False}).status_code==409
    assert 'Disc Queue' in client.get('/disc-queue').text


def test_interrupted_job_rebinds_exact_recovery(setup):
    db,q=setup;q.toggle(True);i=batch(q,disc())[0];q.reconcile('test',[drive()],[])
    with db.write() as c:c.execute("UPDATE disc_queue SET state='ripping',job_id='old' WHERE id=?",(i,))
    original={'id':'old','state':'interrupted','drive':'A'}
    q.reconcile('test',[drive()],[original])
    assert q.reservations()['test','A']['state']=='attention'
    row=q.reservations()['test','A']
    new={'id':'new','state':'ripping','drive':'A','media':row['media'],'started_at':time.time()}
    q.reconcile('test',[drive(tray='disc')],[original,new])
    assert q.reservations()['test','A']['state']=='ripping'
    assert q.reservations()['test','A']['job_id']=='new'
