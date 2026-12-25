from test_library import fresh
from test_inventory import sample
import inventory as inv
import inventory_reconcile as rec
import inventory_years as years

def test_rate_limited_opt_in_and_no_private_fields(tmp_path,monkeypatch):
    db=fresh(tmp_path,monkeypatch);inv.import_csv(sample(),False)
    calls=[]
    monkeypatch.setattr(rec,"catalogue",lambda:[{"id":"abc","name":"Other","kind":"Movie","year":2000,"quality":1}])
    rec.check()
    db.set_settings({"metadata_omdb_key":"synthetic","metadata_omdb":"1"})
    monkeypatch.setattr(years,"_lookup",lambda title,kind,key:(calls.append((title,kind)) or ("metadata candidate",2009)))
    assert years.tick(100000)=="disabled" and not calls
    db.set_setting("inventory_omdb_enrichment","1")
    assert years.tick(100000)=="metadata candidate"
    assert calls==[("Film A","movie")]
    assert inv.search("Film A")[0]["year_source"]=="OMDb exact title (verify edition)"
    assert years.tick(100040)=="waiting" and len(calls)==1
    db.set_setting("inventory_year_count","60")
    assert years.tick(100200)=="daily limit" and len(calls)==1

def test_explicit_and_local_year_source(tmp_path,monkeypatch):
    db=fresh(tmp_path,monkeypatch)
    r=inv.save_entry({"title":"Skyfall (2012)","original_upc":"","media_type":"movie","format":"BR","need":True,"ripped":False,"byte_me":False})
    monkeypatch.setattr(rec,"catalogue",lambda:[{"id":"abc","name":"Skyfall","kind":"Movie","year":2012,"quality":2}])
    result=rec.check()
    assert result["years_added"]==1
    assert inv.get_item(r["id"])["year"]==2012
