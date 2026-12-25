from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional
import library
import inventory
import archive
import upc
import recovery
import media_intake
import library_maintenance

router=APIRouter(prefix="/api/collection",tags=["library"])

class BulkImport(BaseModel):
    upcs: str

class ResolveUPC(BaseModel):
    barcode: str
    title: str

@router.get("")
def list_library(q: str="", media_type: str="", extras: str="", sort: str="title"):
    job=library_maintenance.ensure_initial_index()
    return {"items":library.search(q, media_type=media_type, extras=extras, sort=sort),
            "index_job":job,"indexing":bool(job and job.get("status")=="running")}

@router.post("/bulk")
def bulk(req: BulkImport):
    return library.bulk_add(req.upcs)

class InventoryImport(BaseModel):
    csv: str
    preview: bool = True

@router.get("/inventory")
def list_inventory(q: str="", media_type: str="", status: str=""):
    from db import query_one
    checked=query_one("SELECT MAX(json_extract(data_json,'$.jellyfin.checked_at')) AS checked, SUM(CASE WHEN json_extract(data_json,'$.year') IS NOT NULL THEN 1 ELSE 0 END) AS years, SUM(CASE WHEN json_extract(data_json,'$.year') IS NULL AND json_array_length(json_extract(data_json,'$.year_candidates.years'))>0 THEN 1 ELSE 0 END) AS year_review, COUNT(*) AS total FROM disc_inventory WHERE json_extract(data_json,'$.physical_confirmed')=1")
    return {"items":inventory.search(q,media_type,status),"last_checked":checked["checked"] if checked else None,"years":checked["years"] if checked else 0,"physical_total":checked["total"] if checked else 0,"year_review":checked["year_review"] if checked else 0}

@router.post("/inventory")
def import_inventory(req: InventoryImport):
    from fastapi import HTTPException
    try: return inventory.import_csv(req.csv,req.preview)
    except ValueError as exc: raise HTTPException(422,str(exc)) from exc

class InventoryEntry(BaseModel):
    title: str
    original_upc: str = ""
    year: Optional[int] = None
    season: Optional[int] = None
    disc: Optional[int] = None
    creator: str = ""
    narrator: str = ""
    jellyfin_keep: Optional[bool] = None
    shelf: str = ""
    position: str = ""
    format: str = ""
    need: Optional[bool] = True
    ripped: Optional[bool] = False
    named: Optional[bool] = False
    byte_me: Optional[bool] = False
    media_type: Optional[str] = "movie"
    extras: str = ""
    origin: str = ""
    notes: str = ""
    allow_duplicate: bool = False

class InventoryKeep(BaseModel):
    keep: bool

@router.get("/inventory/metadata")
def inventory_metadata(title:str, media_type:str="movie"):
    import db, assistant_jellyfin, inventory_reconcile
    if not title.strip() or len(title)>500:return {"years":[]}
    years={}
    key=inventory_reconcile.key(title)
    for row in inventory.all_items():
        if not row.get("physical_confirmed") or row.get("media_type")!=media_type or inventory_reconcile.key(inventory_reconcile.base_title(row))!=key:continue
        if row.get("year"):
            years.setdefault(int(row["year"]),set()).add(row.get("year_source") or "Physical list")
        elif row.get("year_candidates"):
            for y in row["year_candidates"].get("years",[]):
                years.setdefault(y,set()).add("IMDb candidate (verify edition)")
    for row in db.query("SELECT DISTINCT title,year,media_type FROM jobs_history WHERE year IS NOT NULL AND title IS NOT NULL"):
        if row["media_type"]==media_type and inventory_reconcile.key(row["title"])==key:
            try:years.setdefault(int(row["year"]),set()).add("Rip Manager history")
            except (ValueError,TypeError):pass
    try:
        hits=assistant_jellyfin._items({"SearchTerm":title,"IncludeItemTypes":"Movie" if media_type=="movie" else "Series","Limit":25}) if media_type in ("movie","tv") else []
        for item in hits or []:
            if inventory_reconcile.key(item.get("Name"))==key and isinstance(item.get("ProductionYear"),int):
                years.setdefault(item["ProductionYear"],set()).add("Jellyfin")
    except Exception:pass
    return {"years":[{"year":y,"sources":sorted(src)} for y,src in sorted(years.items())]}

class InventoryYearCandidate(BaseModel):
    entry_id: int
    title: str
    media_type: str
    year: Optional[int] = None
    candidate_years: list[int] = []
    imdb_ids: list[str]

class InventoryYearImport(BaseModel):
    source: str
    entries: list[InventoryYearCandidate]
    preview: bool = True

@router.post("/inventory/year-candidates")
def import_inventory_years(req: InventoryYearImport):
    from fastapi import HTTPException
    if req.source != inventory.YEAR_IMPORT_SOURCE:
        raise HTTPException(422,"Unexpected metadata source")
    try:
        return inventory.import_year_candidates([e.model_dump() for e in req.entries],req.preview)
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc

class InventoryEnrichment(BaseModel):
    enabled: bool

@router.get("/inventory/enrichment")
def enrichment_status():
    import db
    from datetime import datetime, timezone
    day=datetime.now(timezone.utc).date().isoformat()
    return {"enabled":db.get_setting_bool("inventory_omdb_enrichment",False), "configured":bool(db.get_setting("metadata_omdb_key","")) and db.get_setting_bool("metadata_omdb",True), "today":int(db.get_setting("inventory_year_count","0")) if db.get_setting("inventory_year_day","")==day else 0, "limit":60}

@router.put("/inventory/enrichment")
def enrichment_set(req: InventoryEnrichment):
    import db
    db.set_setting("inventory_omdb_enrichment","1" if req.enabled else "0")
    return enrichment_status()

@router.post("/inventory/reconcile")
def reconcile_inventory():
    from fastapi import HTTPException
    import inventory_reconcile
    try:return inventory_reconcile.check()
    except Exception as exc:raise HTTPException(422,str(exc) if isinstance(exc,ValueError) else "Could not read Jellyfin metadata; inventory unchanged") from exc

@router.post("/inventory/entry")
def add_inventory_entry(req: InventoryEntry):
    from fastapi import HTTPException
    try:return inventory.save_entry(req.model_dump(),allow_duplicate=req.allow_duplicate)
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc

@router.put("/inventory/entry/{entry_id}")
def edit_inventory_entry(entry_id: int,req: InventoryEntry):
    from fastapi import HTTPException
    try:return inventory.save_entry(req.model_dump(),entry_id,req.allow_duplicate)
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc

@router.put("/inventory/entry/{entry_id}/keep")
def keep_inventory_entry(entry_id:int,req: InventoryKeep):
    from fastapi import HTTPException
    try:return inventory.keep_entry(entry_id,req.keep)
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc

@router.get("/smart/{code}")
async def smart_lookup(code: str, media_type: str=""):
    job=library_maintenance.ensure_initial_index()
    if job and job.get("status")!="complete":
        # Never fall through to an external UPC provider before the owned index
        # is ready: an unfinished initial scan does not mean the media is new.
        return {"state":"indexing","items":library.search(code,media_type=media_type),
                "index_job":job,"indexing":job.get("status")=="running"}
    # Owned always wins: never call an external provider for a UPC we already know.
    owned=library.search(code, media_type=media_type) + [x for x in inventory.search(code,media_type) if x["barcode"] and x["physical_confirmed"]]
    if owned:
        return {"state":"owned","items":owned}
    result=await upc.lookup(code)
    if not result.get("found"):
        # A failed metadata lookup must not block manual matching.  Return the
        # collection with a null detected title so the UI can keep the scanned
        # UPC pending while the user searches by title.
        return {"state":"new_unresolved","lookup":result,"detected_title":None,
                "matches":library.search(media_type=media_type)}
    lookup_matches=result.get("matches") or []
    title=lookup_matches[0].get("title") if lookup_matches else None
    return {"state":"new","lookup":result,"detected_title":title,
            "matches":library.fuzzy_search(title, media_type=media_type) if title else []}

@router.post("/resolve-upc")
def resolve_upc(req: ResolveUPC):
    return library.resolve_owned_upc(req.barcode,req.title)

@router.post("/check-manifests")
def manifests():
    return library.check_manifests()

@router.get("/manifest-backfill")
def manifest_backfill_preview():
    return archive.backfill_missing_manifests(preview=True)

@router.post("/manifest-backfill")
def manifest_backfill_create():
    result = archive.backfill_missing_manifests(preview=False)
    library.check_manifests()
    return result

@router.get("/health-scan")
def health_scan():
    return library_maintenance.health()


@router.post("/health-repair")
def health_repair():
    return library_maintenance.repair()


class MaintenanceRequest(BaseModel):
    kind: str


@router.post("/maintenance")
def start_maintenance(req: MaintenanceRequest):
    from fastapi import HTTPException
    try:
        return library_maintenance.start(req.kind)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc


@router.get("/maintenance")
def maintenance_status():
    return library_maintenance.status()


@router.post("/{item_id}/physical")
def attach_physical(item_id: str):
    from fastapi import HTTPException
    try:
        item = library.ensure_physical(item_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(status_code=404, detail="Library item not found")
    return item

@router.get("/{item_id}/artwork")
def library_artwork(item_id: str):
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    item = library.get_item(item_id)
    path = library.artwork_path(item) if item else None
    if path is None:
        raise HTTPException(status_code=404, detail="No local artwork found")
    return FileResponse(path)

@router.get("/{item_id}")
def library_item(item_id: str):
    item=inventory.get_item(item_id) if item_id.startswith("inventory:") else library.get_item(item_id)
    if not item:
        from fastapi import HTTPException
        raise HTTPException(status_code=404,detail="Library item not found")
    return item
