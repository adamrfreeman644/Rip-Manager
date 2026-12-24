import pytest
import tv_metadata, tv_specials
from test_tv_specials import fixture

def setup_provider(monkeypatch):
    def get(path,params=None):
        if path=="/search/tv":return {"results":[{"name":"Example Show","original_name":"Example Show","first_air_date":"2005-03-26","id":123}]}
        assert path=="/tv/123/season/0"
        return {"episodes":[{"name":"Christmas Special","air_date":"2011-12-25","season_number":0,"episode_number":47,"runtime":60}]}
    monkeypatch.setattr(tv_metadata,"_get",get)


def test_exact_tv_match(monkeypatch):
    setup_provider(monkeypatch)
    job={"media_type":"tv","season":0,"year":2011,"title":"Example Show - Christmas Special"}
    assert tv_metadata.resolve(job,["Example Show (2005)"])["episode"]==47
    assert tv_metadata.resolve({**job,"year":2012},["Example Show (2005)"]) is None
    assert tv_metadata.resolve(job,["Example Show (1963)"]) is None

def test_confirmed_catalog_automatically_publishes_special(fixture,monkeypatch):
    folder,season,args,files=fixture
    setup_provider(monkeypatch)
    monkeypatch.setattr(tv_metadata,"configured",lambda:True)
    job={"media_type":"tv","season":0,"year":2011,"title":"Example Show - Christmas Special"}
    assert tv_specials.automatically_publish(args[0],job)["verified"]
    assert (season/"Example Show (2005) - S00E47 - Christmas Special.mkv").read_bytes()==files["t00.mkv"]
    assert (folder/"t00.mkv").exists()

def test_unconfigured_auto_publisher_stays_in_review(fixture,monkeypatch):
    folder,season,args,files=fixture
    monkeypatch.setattr(tv_metadata,"configured",lambda:False)
    assert tv_specials.automatically_publish(args[0],{}) is None
    assert not list(season.glob("*.mkv"))
