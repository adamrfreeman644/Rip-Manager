import json
from test_library import fresh
from test_inventory import sample
import inventory as inv
import inventory_reconcile as rec

def film(name,year=2010,quality=2,iid="a"):
    return {"id":iid,"name":name,"year":year,"kind":"Movie","quality":quality}
def entry(**kw):
    return {"title":"Film A","original_upc":"5050582752908","media_type":"movie","format":"DVD","need":True,"ripped":False,"named":False,"byte_me":False,**kw}

def test_reconcile_keeps_inventory_and_manual_override(tmp_path,monkeypatch):
    db=fresh(tmp_path,monkeypatch)
    inv.import_csv(sample(),False)
    # A box set is uncertain; create a clearly identified standard movie.
    x=inv.save_entry(entry(title="Film C",original_upc="",year=2011,format="DVD"))
    monkeypatch.setattr(rec,"catalogue",lambda:[film("Film C",2011,1)])
    result=rec.check()
    assert result["queue_covered"]==1
    assert len(inv.all_items())==5 and len(inv.search(status="to_rip"))==2
    assert [r["title"] for r in inv.search(status="in_jellyfin")]==["Film C"]
    inv.keep_entry(x["sheet_row"],True)
    assert len(inv.search(status="to_rip"))==3
    assert rec.check()["queue_covered"]==0
    assert inv.get_item(x["id"])["jellyfin_keep"] is True

def test_edition_quality_tv_and_year_ambiguity():
    idx={("movie","film a"):[film("Film A",2010,1)],("tv","scrubs"):[{"name":"Scrubs","kind":"Series","year":2001,"quality":0}]}
    assert rec.classify(entry(format="BR"),idx)["state"]=="review"
    assert rec.classify(entry(format="DVD",year=2000),idx)["state"]=="review"
    assert rec.classify(entry(format="DVD",extras="Yes"),idx)["state"]=="review"
    assert rec.classify(entry(title="Scrubs S1",media_type="tv"),idx)["state"]=="review"
    assert rec.classify(entry(title="Film A",format="DVD"),idx)["state"]=="covered"
    idx[("movie","film a")].append(film("Film A",1990,1,"b"))
    assert rec.classify(entry(),idx)["state"]=="review"
    assert rec.classify(entry(year=2010),idx)["state"]=="covered"
    assert rec.resolution({"MediaStreams":[{"Type":"Video","Width":3840,"Height":1600}]})==3

def test_add_edit_duplicates_and_reimport(tmp_path,monkeypatch):
    db=fresh(tmp_path,monkeypatch)
    from routes.library import router
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app=FastAPI();app.include_router(router)
    with TestClient(app) as client:
        client.post("/api/collection/inventory",json={"csv":sample(),"preview":False})
        assert client.post("/api/collection/inventory/entry",json=entry()).status_code==422
        result=client.post("/api/collection/inventory/entry",json=entry(title="Another edition",allow_duplicate=True,year=2012,shelf="4",position="2"))
        assert result.status_code==200
        row=result.json();assert row["source"]=="manual" and row["sheet_row"]>10001
        r=client.put("/api/collection/inventory/entry/"+str(row["sheet_row"]),json=entry(title="Another edition",year=2012,shelf="6",position="5"))
        assert r.status_code==200 and r.json()["shelf"]=="6"
        client.post("/api/collection/inventory",json={"csv":sample(),"preview":False})
        assert inv.get_item(row["id"])["shelf"]=="6"
        assert len(inv.search("5050582752908"))==3

def test_complete_catalogue_uses_read_only_pages(tmp_path,monkeypatch):
    db=fresh(tmp_path,monkeypatch)
    db.set_settings({"assistant_jellyfin_url":"http://192.168.1.1:8096","assistant_jellyfin_token":"test-token","assistant_jellyfin_user":"user","assistant_jellyfin_device":"device"})
    calls=[]
    def get(url,device,method,path,params=None,body=None,token=""):
        assert method=="GET" and path=="/Items" and body is None
        calls.append(params["StartIndex"])
        start=params["StartIndex"];total=63
        return {"TotalRecordCount":total,"Items":[{"Id":str(i),"Name":"Movie "+str(i),"Type":"Movie","ProductionYear":2000,"MediaStreams":[{"Type":"Video","Width":1920,"Height":1080}]} for i in range(start,min(total,start+params["Limit"]))]}
    monkeypatch.setattr(rec.jf,"_request",get)
    assert len(rec.catalogue())==63 and calls==[0,60]

def test_failed_catalogue_does_not_change_inventory(tmp_path,monkeypatch):
    db=fresh(tmp_path,monkeypatch);inv.import_csv(sample(),False)
    before=inv.all_items()
    def error():raise ValueError("partial catalogue")
    monkeypatch.setattr(rec,"catalogue",error)
    import pytest
    with pytest.raises(ValueError):rec.check()
    assert inv.all_items()==before
