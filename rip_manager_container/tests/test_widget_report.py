"""Synthetic aggregate export tests; no provider credentials or live network."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
def import_file(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    m=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m
BASE=Path(__file__).resolve().parent
rip=import_file('widget_report',BASE.parent/'app'/'widget_report.py')

class RipTests(unittest.TestCase):
    def setUp(self):
        rip._OBSERVATIONS.clear()
        rip._LAST_WRITE=0
    def test_no_opt_in(self):
        with patch.dict(os.environ,{'RIP_WIDGET_REPORT_DIR':''}):
            rip.observe('node',100,[],[],{'ripping'})
        self.assertEqual(rip._OBSERVATIONS,{})
    def test_aggregate_and_stale(self):
        with patch.dict(os.environ,{'RIP_WIDGET_REPORT_DIR':'/test'}):
            rip.observe('A',100,[{'active_job':'private-id'}],[{'state':'ripping','title':'private-title'}],{'ripping'})
            rip.observe('B',100,[{'active_job':None}],[{'state':'complete','title':'other-private-title'}],{'ripping'})
        report=rip.build_summary([('A',),('B',)],3,1,rip._OBSERVATIONS,120)
        self.assertEqual(report['metrics'],{'queuedJobs':2,'exhaustedIntake':1,'totalNodes':2,'freshNodes':2,'unavailableNodes':0,'allNodesFresh':True,'activeJobs':1,'activeDrives':1,'totalDrives':2})
        self.assertNotIn('private',json.dumps(report))
        stale=rip.build_summary([('A',),('B',)],3,1,rip._OBSERVATIONS,150)
        self.assertFalse(stale['metrics']['allNodesFresh'])
        self.assertNotIn('activeJobs',stale['metrics'])
        self.assertNotIn('totalDrives',stale['metrics'])
    def test_partial_and_older_result(self):
        with patch.dict(os.environ,{'RIP_WIDGET_REPORT_DIR':'/test'}):
            rip.observe('A',200,[{'active_job':None}],[],{'ripping'})
            rip.observe('A',201,[],None,{'ripping'})
            rip.observe('A',199,[{'active_job':'x'}],[{'state':'ripping'}],{'ripping'})
        report=rip.build_summary([('A',)],0,0,rip._OBSERVATIONS,202)
        self.assertFalse(report['metrics']['allNodesFresh'])
        self.assertNotIn('activeDrives',report['metrics'])
    def test_fixed_output_and_atomic_mode(self):
        with tempfile.TemporaryDirectory() as d:
            report=rip.build_summary([],0,0,{},100)
            rip._write(d,report)
            self.assertEqual([p.name for p in Path(d).iterdir()],['rip-remote.json'])
            p=Path(d,'rip-remote.json')
            self.assertEqual(json.loads(p.read_text()),report)
            self.assertEqual(p.stat().st_mode & 0o777,0o640)
    def test_publish_db_queries_data_minimal(self):
        class DB:
            def query(self,sql):
                self.nodequery=sql
                return [{'id':'real'}]
            def query_one(self,sql,args):
                self.countquery=sql
                return {'pending':2,'exhausted':1}
        db=DB()
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'RIP_WIDGET_REPORT_DIR':d}):
            rip.observe('real',100,[{'active_job':False}],[],{'ripping'})
            rip.publish(db,5,100)
            out=json.loads(Path(d,'rip-remote.json').read_text())
            self.assertEqual(out['metrics']['totalNodes'],1)
            self.assertEqual(out['metrics']['queuedJobs'],1)
            self.assertIn("id!='simulator'",db.nodequery)
            self.assertNotIn('title',db.countquery)
            self.assertNotIn('select *',db.countquery.lower())

if __name__=='__main__':unittest.main(verbosity=2)
