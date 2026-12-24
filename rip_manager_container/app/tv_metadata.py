"""Bounded official TMDB lookup for a single special from the original rip label."""
from __future__ import annotations
import json
import os
import re
import httpx
import db

API = "https://api.themoviedb.org/3"


def _normalize(value):
    return re.sub(r"[^a-z0-9]+","",str(value).casefold())


def configured():
    return bool(os.getenv("RIP_MANAGER_TMDB_READ_TOKEN") or db.get_setting("tmdb_read_token",""))


def save_token(value):
    # This is the public catalogue's API read token, not a Jellyfin admin key.
    value=value.strip()
    if not value or len(value)>1000 or not re.fullmatch(r"[A-Za-z0-9._~-]+",value):
        raise ValueError("Enter a valid TMDB API read access token")
    db.set_setting("tmdb_read_token",value)
    return {"configured":True}


def _get(path, params=None):
    token=os.getenv("RIP_MANAGER_TMDB_READ_TOKEN") or db.get_setting("tmdb_read_token","")
    if not token:raise ValueError("TMDB metadata lookup is not configured")
    try:
        with httpx.Client(timeout=12,trust_env=False,follow_redirects=False) as client:
            response=client.get(API+path,params=params or {},headers={"Authorization":"Bearer "+token,"Accept":"application/json"})
            response.raise_for_status()
            return response.json()
    except (httpx.HTTPError,ValueError) as exc:
        # Never include credentials, response bodies, request headers or URLs in errors.
        raise ValueError("TMDB metadata lookup unavailable; disc retained for review") from None


def test():
    _get("/configuration")
    return {"configured":True,"reply":"TMDB metadata connection is working."}


def resolve(job, series_options):
    # A catalog match must agree with the user-entered entire title AND air year.
    # Never infer season/episode numbers from track order.
    if job.get("media_type")!="tv" or job.get("season")!=0 or not job.get("year"):
        return None
    title=str(job.get("title") or "")
    if " - " not in title:return None
    show_name,episode_name=title.split(" - ",1)
    show_matches=[]
    catalog=_get("/search/tv",{"query":show_name,"language":"en-GB","include_adult":"false"})
    for show in catalog.get("results",[]):
        if _normalize(show.get("name"))!=_normalize(show_name) and _normalize(show.get("original_name"))!=_normalize(show_name):
            continue
        series_year=str(show.get("first_air_date") or "")[:4]
        options=[n for n in series_options if _normalize(n)==_normalize(show_name+" ("+series_year+")")]
        if len(options)==1 and isinstance(show.get("id"),int):
            show_matches.append((show["id"],options[0]))
    if len(show_matches)!=1:return None
    tv_id,series=show_matches[0]
    specials=_get(f"/tv/{tv_id}/season/0",{"language":"en-GB"})
    matches=[ep for ep in specials.get("episodes",[]) if _normalize(ep.get("name"))==_normalize(episode_name)
             and str(ep.get("air_date") or "")[:4]==str(job["year"]) and ep.get("season_number")==0
             and isinstance(ep.get("episode_number"),int) and isinstance(ep.get("runtime"),(int,float))
             and 20<=ep["runtime"]<=240]
    if len(matches)!=1:return None
    ep=matches[0]
    return {"series":series,"episode":ep["episode_number"],"episode_title":ep["name"],
            "runtime_minutes":ep["runtime"],"provider_url":f"https://www.themoviedb.org/tv/{tv_id}/season/0"}
