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
            conn.execute("DELETE FROM disc_inventory")
            conn.executemany("INSERT INTO disc_inventory(sheet_row,barcode,title,data_json) VALUES (?,?,?,?)",[(r["sheet_row"],r["barcode"],r["title"],json.dumps(r,ensure_ascii=False)) for r in records])
    return counts | {"total":len(records),"preview":preview}

def all_items():
    data=[]
    for row in db.query("SELECT sheet_row,data_json FROM disc_inventory"):
        x=json.loads(row["data_json"])
        x.update(id=f"inventory:{row['sheet_row']}",ownership="inventory",manifest_path=None)
        x["location_status"]="Physical status needs review" if not x["physical_confirmed"] else "Byte-Me (sheet)" if x["byte_me"] else "Ripped (sheet)" if x["ripped"] else "To rip" if x["need"] is True else "Not requested" if x["need"] is False else "Rip preference unknown"
        data.append(x)
    return data

def search(q="",media_type="",status=""):
    terms=str(q).casefold().strip().split()
    exact_gtin=gtin(q)
    items=[]
    for x in all_items():
        if media_type and x["media_type"]!=media_type:continue
        if status=="to_rip" and not (x["physical_confirmed"] and x["need"] is True and not x["ripped"] and not x["byte_me"]):continue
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
