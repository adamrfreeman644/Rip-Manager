"""Local AI controls use the Manager's existing controller authentication."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import Optional
import httpx
import archive, db, local_ai

router = APIRouter(prefix="/api/local-ai", tags=["local AI organiser"])

class Config(BaseModel):
    name: str = Field(default="AI Node 1 — MacBook M1", min_length=1, max_length=100)
    base_url: str = Field(max_length=200)
    model: str = Field(min_length=1, max_length=150)
    on_demand: bool = True
    weekly: bool = False
    auto_apply: bool = False

class Propose(BaseModel):
    job_id: str = Field(min_length=1, max_length=200)

def call(fn, *args):
    try: return fn(*args)
    except (OSError, ValueError, KeyError, httpx.HTTPError) as exc:
        raise HTTPException(422, str(exc)[:500]) from exc

@router.get("")
def status():
    return {"config": local_ai.config(), "plans": local_ai.plans(),
            "last_run": db.get_setting_json("local_ai_last_run", {}),
            "review_requests": local_ai.review_requests(),
            "media": [{"job_id": r["manager_job_id"], "title": r.get("display_title") or r.get("title")}
                      for r in archive.list_media() if r.get("final_dir") and r.get("state") == "complete" and r.get("media_type") in {"movie", "tv"}]}

@router.put("/config")
def configure(req: Config): return call(local_ai.save_config, req.model_dump())

@router.post("/test")
def test(): return call(local_ai.test_connection)

@router.post("/plans")
def propose(req: Propose): return call(local_ai.propose, req.job_id)

@router.post("/plans/{plan_id}/apply")
def apply(plan_id: str): return call(local_ai.apply, plan_id)

@router.post("/plans/{plan_id}/undo")
def undo(plan_id: str): return call(local_ai.undo, plan_id)

class TVSpecial(BaseModel):
    transfer_id: int = Field(ge=1)
    series: str = Field(min_length=1, max_length=160)
    episode: int = Field(ge=1, le=999)
    episode_title: str = Field(min_length=1,max_length=160)
    runtime_minutes: float = Field(ge=20, le=240)
    provider_url: str = Field(min_length=10,max_length=500)

@router.get("/tv-specials")
def tv_specials_status():
    import tv_specials
    return {"discs":tv_specials.eligible(),"series":tv_specials.series_options()}

@router.post("/tv-specials/preview")
def tv_specials_preview(req: TVSpecial):
    import tv_specials
    return call(lambda:tv_specials.preview(**req.model_dump()))

@router.post("/tv-specials/publish")
def tv_specials_publish(req: TVSpecial):
    import tv_specials
    return call(lambda:tv_specials.publish(**req.model_dump()))


class TMDBToken(BaseModel):
    token: str = Field(min_length=1,max_length=1000)

@router.get("/tv-metadata")
def tv_metadata_status():
    import tv_metadata
    return {"configured":tv_metadata.configured()}

@router.put("/tv-metadata")
def tv_metadata_save(req: TMDBToken):
    import tv_metadata
    return call(tv_metadata.save_token,req.token)

@router.post("/tv-metadata/test")
def tv_metadata_test():
    import tv_metadata
    return call(tv_metadata.test)


class TVTrack(BaseModel):
    path: str = Field(min_length=1,max_length=300)
    role: str = Field(pattern="^(episode|extra)$")
    number: Optional[int] = Field(default=None,ge=1,le=999)
    title: str = Field(default="",max_length=160)

class TVEpisodes(BaseModel):
    transfer_id: int = Field(ge=1)
    assignments: list[TVTrack] = Field(min_length=1,max_length=30)
    evidence: str = Field(min_length=5,max_length=500)

@router.get("/tv-episodes")
def tv_episodes_list():
    import tv_episodes
    return {"discs":tv_episodes.eligible()}

@router.get("/tv-episodes/{transfer_id}")
def tv_episodes_details(transfer_id:int):
    import tv_episodes
    return call(tv_episodes.details,transfer_id)

@router.post("/tv-episodes/preview")
def tv_episodes_preview(req:TVEpisodes):
    import tv_episodes
    return call(lambda:tv_episodes.preview(**req.model_dump()))

@router.post("/tv-episodes/publish")
def tv_episodes_publish(req:TVEpisodes):
    import tv_episodes
    return call(lambda:tv_episodes.publish(**req.model_dump()))
