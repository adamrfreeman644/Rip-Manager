from __future__ import annotations
"""Separate physical inventory imported from the user's spreadsheet; never creates rip jobs."""
import csv, io, json, re
import db

HEADER = ("shelf","row","upc","got","need?","quality","title","ripped","named","byte-me","style","have extras?","where from","notes")
def flag(value):
    return {"true":True,"false":False,"yes":True,"no":False,"1":True,"0":False}.get(str(value).strip().lower())

def gtin(value):
    s = str(value or "").strip()
    if not re.fullmatch(r"\d{11,14}",s):return None
    if len(s)==11:s="0"+s
    return s if sum(int(d)*(1 if i%2==0 else 3) for i,d in enumerate(reversed(s)))%10==0 else None

def parse(text):
    if len(text)>2_000_000:raise ValueError("Inventory CSV exceeds 2 MB")
    reader=csv.reader(io.StringIO(text.lstrip("\ufeff")))
    header=next(reader,[])
    if tuple(str(c).strip().casefold() for c in header)!=HEADER:raise ValueError("Expected DVD Collection Full List headers, including Need?")
    counts={"physical":0,"review":0,"digital_excluded":0,"blank":0,"need":0,"to_rip":0,"missing_barcode":0}
    items=[]
    for n,row in enumerate(reader,2):
        if n>10001:raise ValueError("Maximum 10,000 spreadsheet rows")
        if len(row)>len(HEADER):raise ValueError(f"Unexpected columns at CSV record {n}")
        r=[str(c).strip() for c in row]+[""]*(len(HEADER)-len(row))
        if any(len(c)>4000 for c in r):raise ValueError(f"Field too long at CSV record {n}")
        title=r[6]
        if not title:counts["blank"]+=1;continue
        if r[2].casefold()=="plex":counts["digital_excluded"]+=1;continue
        barcode=gtin(r[2])
        physical=bool(barcode or r[0] or r[1] or re.match(r"^(dvd|br|uhd br|box set|vhs|3d)",r[5],re.I))
        kind={"movie":"movie","tv":"tv","music":"music","audiobook":"audiobook"}.get(r[10].casefold())
        rec={"sheet_row":n,"title":title,"barcode":barcode,"original_upc":r[2],"shelf":r[0],"position":r[1],"need":flag(r[4]),"format":r[5],"ripped":flag(r[7]),"named":flag(r[8]),"byte_me":flag(r[9]),"media_type":kind,"extras":r[11],"origin":r[12],"notes":r[13],"physical_confirmed":physical}
        counts["physical" if physical else "review"]+=1
        if physical and rec["need"] is True:counts["need"]+=1
        if physical and rec["need"] is True and not rec["ripped"] and not rec["byte_me"]:counts["to_rip"]+=1
        if physical and not barcode:counts["missing_barcode"]+=1
        items.append(rec)
    return items,counts

def import_csv(text, preview=True):
    records,counts=parse(text)
    if not records:raise ValueError("No titled physical/review rows; existing inventory unchanged")
    if not preview:
        with db.write() as conn:
            conn.execute("DELETE FROM disc_inventory WHERE sheet_row <= 10001")
            conn.executemany("INSERT INTO disc_inventory(sheet_row,barcode,title,data_json) VALUES (?,?,?,?)",[(r["sheet_row"],r["barcode"],r["title"],json.dumps(r,ensure_ascii=False)) for r in records])
    return counts | {"total":len(records),"preview":preview}

def all_items():
    data=[]
    for row in db.query("SELECT sheet_row,data_json FROM disc_inventory"):
        x=json.loads(row["data_json"])
        x.update(id=f"inventory:{row['sheet_row']}",ownership="inventory",manifest_path=None)
        x["location_status"]="Physical status needs review" if not x["physical_confirmed"] else "Byte-Me (sheet)" if x["byte_me"] else "Ripped (sheet)" if x["ripped"] else "To rip" if x["need"] is True else "Not requested" if x["need"] is False else "Rip preference unknown"
        match=x.get("jellyfin") or {}
        if x["physical_confirmed"] and match.get("state")=="covered" and not x.get("jellyfin_keep"):x["location_status"]="In Jellyfin · title match"
        elif x["physical_confirmed"] and match.get("state")=="review" and x["need"] is True and not x["ripped"] and not x["byte_me"]:x["location_status"]="To rip · check Jellyfin"
        data.append(x)
    return data

def to_rip(x):
    return bool(x["physical_confirmed"] and x["need"] is True and not x["ripped"] and not x["byte_me"] and ((x.get("jellyfin") or {}).get("state")!="covered" or x.get("jellyfin_keep")))

def search(q="",media_type="",status=""):
    terms=str(q).casefold().strip().split()
    exact_gtin=gtin(q)
    items=[]
    for x in all_items():
        if media_type and x["media_type"]!=media_type:continue
        if status=="to_rip" and not to_rip(x):continue
        if status=="in_jellyfin" and (x.get("jellyfin") or {}).get("state")!="covered":continue
        if status=="jellyfin_review" and not ((x.get("jellyfin") or {}).get("state")=="review" and to_rip(x)):continue
        if status=="year_review" and not (x["physical_confirmed"] and not x.get("year") and (x.get("year_candidates") or {}).get("years")):continue
        if status=="review" and x["physical_confirmed"]:continue
        if status=="ripped" and not (x["ripped"] or x["byte_me"]):continue
        if status=="not_requested" and x["need"] is not False:continue
        hay=" ".join(str(x.get(k) or "") for k in ("title","barcode","original_upc","shelf","position","format","origin","location_status")).casefold()
        if exact_gtin and x["barcode"]!=exact_gtin:continue
        if not exact_gtin and not all(term in hay for term in terms):continue
        items.append(x)
    return sorted(items,key=lambda x:(x["title"].casefold(),x["sheet_row"]))

def get_item(item_id):
    try:n=int(item_id.split(":",1)[1])
    except (ValueError,IndexError):return None
    return next((x for x in all_items() if x["sheet_row"]==n),None)

def save_entry(data,entry_id=None,allow_duplicate=False):
    title=str(data.get("title") or "").strip()
    code=str(data.get("original_upc") or "").strip()
    if not title or len(title)>500:raise ValueError("Enter a title (up to 500 characters)")
    barcode=gtin(code)
    if data.get("year") is not None and not 1880<=data["year"]<=2100:raise ValueError("Enter a valid release year")
    if any(data.get(k) is not None and not 0<=data[k]<=999 for k in ("season","disc")):raise ValueError("Invalid season or disc number")
    if any(len(str(v or ""))>4000 for k,v in data.items()):raise ValueError("Field too long")
    if data.get("media_type") not in ("movie","tv","music","audiobook",None):raise ValueError("Invalid media type")
    with db.write() as conn:
        existing=conn.execute("SELECT data_json FROM disc_inventory WHERE sheet_row=?",(entry_id,)).fetchone() if entry_id is not None else None
        if entry_id is not None and not existing:raise ValueError("Entry not found")
        old=json.loads(existing["data_json"]) if existing else {}
        if code and not barcode and (not existing or code!=old.get("original_upc")):raise ValueError("Barcode check digit is invalid; rescan or leave blank")
        if barcode and (not existing or old.get("barcode")!=barcode) and not allow_duplicate:
            if conn.execute("SELECT 1 FROM disc_inventory WHERE barcode=? AND sheet_row<>?",(barcode,entry_id or -1)).fetchone():raise ValueError("This barcode already exists. Confirm another disc / box-set title to add it.")
        if entry_id is None:
            entry_id=max(10001,conn.execute("SELECT COALESCE(MAX(sheet_row),0) FROM disc_inventory").fetchone()[0])+1
        row=old|{k:data.get(k) for k in ("title","year","season","disc","creator","narrator","shelf","position","format","need","ripped","named","byte_me","media_type","extras","origin","notes")}
        row.update(sheet_row=entry_id,title=title,original_upc=code,barcode=barcode,physical_confirmed=True)
        if not existing:row["source"]="manual"
        if row.get("year") and row.get("year")!=old.get("year"):row["year_source"]="User confirmed"
        if any(row.get(k)!=old.get(k) for k in ("title","media_type")):
            row.pop("year_attempt",None);row.pop("year_candidates",None)
        if not row.get("year"):row.pop("year_source",None)
        if data.get("jellyfin_keep") is not None:row["jellyfin_keep"]=bool(data["jellyfin_keep"])
        # A changed title/year/format invalidates stale evidence.
        if any(old.get(k)!=row.get(k) for k in ("title","year","format","media_type","extras")):row.pop("jellyfin",None)
        conn.execute("INSERT INTO disc_inventory(sheet_row,barcode,title,data_json) VALUES (?,?,?,?) ON CONFLICT(sheet_row) DO UPDATE SET barcode=excluded.barcode,title=excluded.title,data_json=excluded.data_json",(entry_id,barcode,title,json.dumps(row,ensure_ascii=False)))
    return get_item(f"inventory:{entry_id}")

def keep_entry(entry_id,keep):
    with db.write() as conn:
        existing=conn.execute("SELECT data_json FROM disc_inventory WHERE sheet_row=?",(entry_id,)).fetchone()
        if not existing:raise ValueError("Entry not found")
        row=json.loads(existing["data_json"]);row["jellyfin_keep"]=bool(keep)
        conn.execute("UPDATE disc_inventory SET data_json=? WHERE sheet_row=?",(json.dumps(row,ensure_ascii=False),entry_id))
    return get_item(f"inventory:{entry_id}")


YEAR_IMPORT_SOURCE = "IMDb personal-use title.basics dataset"
YEAR_ATTRIBUTION = "Information courtesy of IMDb (https://www.imdb.com). Used with permission."

def import_year_candidates(entries, preview=True):
    """Fill only missing years and store alternative year suggestions, never alter disc identity."""
    if not entries or len(entries)>2000:
        raise ValueError("Choose 1–2000 metadata entries")
    ids=set()
    for entry in entries:
        if entry["entry_id"] in ids:raise ValueError("Duplicate inventory record in metadata file")
        ids.add(entry["entry_id"])
        years=entry.get("candidate_years") or []
        if len(years)>5 or len(years)!=len(set(years)) or any(not isinstance(y,int) or not 1880<=y<=2100 for y in years):
            raise ValueError("Invalid candidate years")
        year=entry.get("year")
        if year is not None and (not 1880<=year<=2100 or years and years!=[year]):
            raise ValueError("A confirmed candidate must have one unambiguous year")
        imdb_ids=entry.get("imdb_ids") or []
        if not imdb_ids or len(imdb_ids)>10 or any(not re.fullmatch(r"tt[0-9]{7,12}",x) for x in imdb_ids):
            raise ValueError("Missing or invalid IMDb title reference")
    counts={"submitted":len(entries),"years_added":0,"suggestions_added":0,"already_known":0,"changed_or_missing":0,"unchanged":0}
    with db.write() as conn:
        for entry in entries:
            r=conn.execute("SELECT data_json FROM disc_inventory WHERE sheet_row=?",(entry["entry_id"],)).fetchone()
            if not r:
                counts["changed_or_missing"]+=1;continue
            row=json.loads(r["data_json"])
            if not row.get("physical_confirmed") or row.get("title")!=entry["title"] or row.get("media_type")!=entry["media_type"]:
                counts["changed_or_missing"]+=1;continue
            if row.get("year"):
                counts["already_known"]+=1;continue
            year=entry.get("year");years=entry.get("candidate_years") or []
            evidence={"source":YEAR_ATTRIBUTION,"years":years or ([year] if year else []),"imdb_ids":entry["imdb_ids"]}
            if year is not None:
                row["year"]=year
                row["year_source"]="IMDb unique title year (verify edition)"
                row["year_candidates"]=evidence
                counts["years_added"]+=1
            elif years and row.get("year_candidates")!=evidence:
                row["year_candidates"]=evidence
                counts["suggestions_added"]+=1
            else:
                counts["unchanged"]+=1;continue
            if not preview:
                conn.execute("UPDATE disc_inventory SET data_json=? WHERE sheet_row=?",(json.dumps(row,ensure_ascii=False),entry["entry_id"]))
    return counts|{"preview":preview,"attribution":YEAR_ATTRIBUTION}
