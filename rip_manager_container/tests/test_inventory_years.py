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

def test_ambiguous_candidates_are_not_guessed_by_omdb(tmp_path,monkeypatch):
    db=fresh(tmp_path,monkeypatch)
    import inventory as inv
    from test_inventory_reconcile import entry
    a=inv.save_entry(entry(title="Ambiguous film",original_upc=""))
    b=inv.save_entry(entry(title="Other film",original_upc=""))
    import json
    with db.write() as c:
        for row in (a,b):
            r=c.execute("SELECT data_json FROM disc_inventory WHERE sheet_row=?",(row["sheet_row"],)).fetchone()
            x=json.loads(r["data_json"]);x["jellyfin"]={"checked_at":100}
            if row==a:x["year_candidates"]={"years":[1985,2001]}
            c.execute("UPDATE disc_inventory SET data_json=? WHERE sheet_row=?",(json.dumps(x),row["sheet_row"]))
    assert years._next()[0]["title"]=="Other film"
