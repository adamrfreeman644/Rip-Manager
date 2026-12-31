import unittest, tempfile, sqlite3, json
from pathlib import Path
from ha_rip_notifier import transition,endpoint,tick,snapshot

class Test(unittest.TestCase):
    def test_transition(self):
        sent=[]
        deliver=lambda k,m:sent.append((k,m))
        a=transition({'a':('complete','done'),'b':('ripping','running')},{'a':'complete'},deliver)
        self.assertEqual(sent,[]); self.assertEqual(a,{'a':'complete','b':'ripping'})
        a=transition({'a':('complete','done'),'b':('failed','failed')},a,deliver)
        self.assertEqual(sent,[('b','failed')]); self.assertEqual(a['b'],'failed')
    def test_retry(self):
        def fail(k,m):raise OSError()
        a=transition({'a':('complete','done')},{'a':'ripping'},fail)
        self.assertEqual(a,{'a':'ripping'})
    def test_endpoint(self):
        path='/api/webhook/'+'a'*64
        self.assertEqual(endpoint('http://192.168.1.2:8123'+path),'http://192.168.1.2:8123'+path)
        for host in ('8.8.8.8','127.0.0.1','example.com','192.168.1.2@evil.test'):
            with self.assertRaises(ValueError):endpoint('http://'+host+':8123'+path)
        with self.assertRaises(ValueError):endpoint('http://192.168.1.2:8123/api/services')
    def test_db_and_baseline(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td); db=d/'db'; p=d/'state'; c=d/'config'
            c.write_text(json.dumps({'url':'http://192.168.1.2:8123/api/webhook/'+'a'*64}))
            with sqlite3.connect(db) as x:
                x.executescript("create table jobs_history(manager_job_id,title,drive,state); create table transfer_queue(id,manager_job_id,state,error); insert into jobs_history values ('1','Test','A','complete'); insert into transfer_queue values (1,'1','complete','verified in review');")
            sent=[]; deliver=lambda url,k,m:sent.append((k,m))
            tick(c,p,db,deliver); self.assertEqual(sent,[])
            self.assertEqual(json.loads(p.read_text()),{'job:1':'complete','transfer:1':'review'})
            with sqlite3.connect(db) as x:x.execute("update transfer_queue set error=null")
            tick(c,p,db,deliver); self.assertEqual(len(sent),1); self.assertIn('verified transfer complete',sent[0][1])
            tick(c,p,db,deliver); self.assertEqual(len(sent),1)
            self.assertEqual(p.stat().st_mode & 0o777,0o600)
    def test_corrupt_state_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td); db=d/'missing'; c=d/'config'; p=d/'state'
            c.write_text(json.dumps({'url':'http://192.168.1.2:8123/api/webhook/'+'a'*64}));p.write_text('[]')
            with self.assertRaises(sqlite3.OperationalError):tick(c,p,db)
if __name__=='__main__':unittest.main()
