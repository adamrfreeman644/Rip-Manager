"""Isolated manual queue tests: no hardware, API or real database."""
import sqlite3
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock
from fastapi import HTTPException
import disc_queue as q

class QueueTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.conn=sqlite3.connect(":memory:")
        self.conn.row_factory=sqlite3.Row
        self.conn.execute("CREATE TABLE pending_intake (node_id TEXT,drive TEXT)")
        self.settings={"disc_queue_enabled": True}
        @contextmanager
        def write():
            with self.conn:
                yield self.conn
        self.db=SimpleNamespace(write=write, query=lambda sql,args=():self.conn.execute(sql,args).fetchall(),
            query_one=lambda sql,args=():self.conn.execute(sql,args).fetchone(),
            get_setting_bool=lambda k,default=False:self.settings.get(k,default),
            set_setting=lambda k,v:self.settings.update({k:bool(v)}))
        self.get=AsyncMock(return_value={"exists":True,"tray":"open","active_job":None})
        self.nodes=SimpleNamespace(get_node=lambda n:{"id":n,"enabled":True}, drive_preference=lambda *a:True,
            base_url=lambda n:"http://test.invalid", headers_for=lambda n:{}, COMMAND_TIMEOUT=3, get_json=self.get)
        self.p1=patch.object(q,"db",self.db);self.p2=patch.object(q,"nodes",self.nodes)
        self.p1.start();self.p2.start()
        self.addCleanup(self.p1.stop);self.addCleanup(self.p2.stop);self.addCleanup(self.conn.close)
        q.init_db()
        self.ids=q.add_batch(q.QueueBatch(discs=[
            q.QueueDisc(title="Sample",year=2020,media_type="tv",season=1,disc=1,barcode="123",episodes="1-4"),
            q.QueueDisc(title="Sample",year=2020,media_type="tv",season=1,disc=2,episodes="5-8")]))
    async def load(self,drive="A",node="test"):
        return await q.load_next(q.LoadNext(node_id=node,drive=drive))
    async def test_fifo_only_metadata(self):
        a=await self.load();b=await self.load("B")
        self.assertEqual([a["id"],b["id"]],self.ids)
        self.assertEqual(a["state"],"loaded");self.assertEqual(a["media"]["barcode"],"123")
        self.assertEqual(a["episodes"],"1-4")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM pending_intake").fetchone()[0],0)
        self.assertEqual(self.get.await_count,2)
        self.assertFalse(q.availability()["available"])
    async def test_disabled(self):
        q.toggle(False); self.assertFalse(q.availability()["available"])
        with self.assertRaises(HTTPException): await self.load()
        self.get.assert_not_awaited()
        self.assertEqual(q.status()["counts"],{"queued":2})
    async def test_active_and_pending(self):
        self.get.return_value={"active_job":{"id":"active"}}
        with self.assertRaises(HTTPException): await self.load()
        self.get.return_value={"exists":True,"tray":"disc","active_job":None}
        self.conn.execute("INSERT INTO pending_intake VALUES ('test','A')")
        with self.assertRaises(HTTPException): await self.load()
        self.assertEqual(q.status()["counts"],{"queued":2})
    async def test_return_unused(self):
        a=await self.load()
        q.move_first(a["id"])
        self.assertEqual((await self.load("B"))["id"],a["id"])
    async def test_simulator_refused(self):
        with self.assertRaises(HTTPException):await self.load(node="simulator")
        self.get.assert_not_awaited()
    async def test_migrate_reservations_preserve_history(self):
        self.conn.execute("UPDATE disc_queue SET state='reserved',node_id='test',drive='A' WHERE id=?", (self.ids[0],))
        self.conn.execute("UPDATE disc_queue SET state='complete',node_id='test',drive='B' WHERE id=?", (self.ids[1],))
        q.init_db()
        self.assertEqual(q.status()["counts"],{"queued":1,"complete":1})
        self.assertEqual((await self.load())["id"],self.ids[0])
    async def test_unsafe_drive_rejected(self):
        with self.assertRaises(ValueError): q.LoadNext(node_id="test",drive="../jobs")

if __name__ == "__main__":
    unittest.main()
