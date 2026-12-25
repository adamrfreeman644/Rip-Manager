from test_library import fresh
from test_inventory_reconcile import entry
import inventory as inv
import pytest

def candidate(row, year=None, years=None, **overrides):
    return {"entry_id":row["sheet_row"],"title":row["title"],"media_type":row["media_type"],"year":year,"candidate_years":years or [],"imdb_ids":["tt0123456"],**overrides}

def test_preview_apply_guarded_and_idempotent(tmp_path,monkeypatch):
    fresh(tmp_path,monkeypatch)
    a=inv.save_entry(entry(title="Example A",original_upc="",shelf="2"))
    b=inv.save_entry(entry(title="Example B",original_upc="",year=2002))
    c=inv.save_entry(entry(title="Example C",original_upc=""))
    d=inv.save_entry(entry(title="Example D",original_upc=""))
    rows=[candidate(a,2001),candidate(b,2003),candidate(c,years=[1998,2008]),candidate(d,2011,title="Changed title")]
    before=inv.all_items()
    report=inv.import_year_candidates(rows,True)
    assert report["years_added"]==1 and report["suggestions_added"]==1 and report["already_known"]==1 and report["changed_or_missing"]==1
    assert inv.all_items()==before
    inv.import_year_candidates(rows,False)
    aa=inv.get_item(a["id"]);assert aa["year"]==2001 and aa["year_source"].endswith("(verify edition)") and aa["shelf"]=="2" and aa["need"]
    assert inv.get_item(b["id"])["year"]==2002
    cc=inv.get_item(c["id"]);assert cc["year"] is None and cc["year_candidates"]["years"]==[1998,2008]
    assert inv.get_item(d["id"])["year"] is None
    assert [x["id"] for x in inv.search(status="year_review")]==[c["id"]]
    again=inv.import_year_candidates(rows,False)
    assert again["years_added"]==0 and again["suggestions_added"]==0 and len(inv.all_items())==4

def test_rejects_invalid_or_duplicate_entries_before_writing(tmp_path,monkeypatch):
    fresh(tmp_path,monkeypatch)
    a=inv.save_entry(entry(original_upc=""));before=inv.all_items()
    for entries in ([candidate(a,2001),candidate(a,2002)],[candidate(a,2001,years=[2001,2002])],[candidate(a,2001,imdb_ids=["wrong"])]):
        with pytest.raises(ValueError):inv.import_year_candidates(entries,False)
        assert inv.all_items()==before

def test_api_preview_source_guard(tmp_path,monkeypatch):
    fresh(tmp_path,monkeypatch)
    from routes.library import router
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    a=inv.save_entry(entry(original_upc=""))
    app=FastAPI();app.include_router(router)
    with TestClient(app) as client:
        url="/api/collection/inventory/year-candidates"
        data={"source":inv.YEAR_IMPORT_SOURCE,"entries":[candidate(a,1999)],"preview":True}
        assert client.post(url,json=data|{"source":"other"}).status_code==422
        assert client.post(url,json=data).json()["years_added"]==1
        assert inv.get_item(a["id"])["year"] is None
        assert client.post(url,json=data|{"preview":False}).json()["years_added"]==1
        assert inv.get_item(a["id"])["year"]==1999
