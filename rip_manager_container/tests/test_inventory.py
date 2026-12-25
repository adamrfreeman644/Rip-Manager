import csv, io, asyncio
from test_library import fresh
import inventory

def sample():
    f=io.StringIO()
    w=csv.writer(f)
    w.writerow(inventory.HEADER)
    w.writerows([
        ["2","4","5050582752908","FALSE","TRUE","Box Set","Film A","FALSE","FALSE","FALSE","Movie","?","Owner",""],
        ["2","4","5050582752908","TRUE","FALSE","Box Set","Film B","TRUE","TRUE","TRUE","Movie","Yes","Owner",""],
        ["1","9","","TRUE","TRUE","DVD","No barcode","FALSE","FALSE","FALSE","TV","","",""],
        ["","","Plex","TRUE","TRUE","","Digital","FALSE","FALSE","TRUE","Movie","","",""],
        ["","","","TRUE","TRUE","","Unknown","FALSE","FALSE","FALSE","Movie","","",""],
    ])
    return f.getvalue()

def test_preview_import_shared_barcodes_and_review(tmp_path,monkeypatch):
    db=fresh(tmp_path,monkeypatch)
    d=inventory.import_csv(sample())
    assert d=={"physical":3,"review":1,"digital_excluded":1,"blank":0,"need":2,"to_rip":2,"missing_barcode":1,"total":4,"preview":True}
    assert not inventory.all_items()
    assert inventory.import_csv(sample(),False)["total"]==4
    assert inventory.import_csv(sample(),False)["total"]==4
    rows=inventory.search("5050582752908")
    assert [r["title"] for r in rows]==["Film A","Film B"]
    assert all("got" not in x for x in rows)
    assert rows[0]["shelf"]=="2" and rows[0]["position"]=="4"
    assert len(inventory.search(status="to_rip"))==2
    assert len(inventory.search(status="review"))==1
    assert len(inventory.search(status="ripped"))==1
    assert len(inventory.search("Digital"))==0
    assert db.query_one("SELECT COUNT(*) n FROM jobs_history")["n"]==0

def test_inventory_router(tmp_path,monkeypatch):
    db=fresh(tmp_path,monkeypatch)
    from routes import library as routes
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    monkeypatch.setattr(routes.library_maintenance,"ensure_initial_index",lambda:None)
    app=FastAPI();app.include_router(routes.router)
    with TestClient(app) as client:
        assert client.post("/api/collection/inventory",json={"csv":sample(),"preview":False}).status_code==200
        response=client.get("/api/collection/inventory",params={"status":"to_rip"})
        assert len(response.json()["items"])==2
        assert client.get("/api/collection/inventory:2").json()["title"]=="Film A"
        assert len(client.get("/api/collection/smart/5050582752908").json()["items"])==2
        assert client.post("/api/collection/inventory",json={"csv":"bad","preview":False}).status_code==422
        assert len(client.get("/api/collection/inventory").json()["items"])==4

def test_gtin():
    assert inventory.gtin("5050582752908")=="5050582752908"
    assert inventory.gtin("44005189421")=="044005189421"
    assert inventory.gtin("5050582752909") is None
