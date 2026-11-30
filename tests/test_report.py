import json

from conftest import load
from episodarr.airdate import match
from episodarr.report import ReportStore, show_report


def report_for(sonarr_id, tmdb_id, title, tvdb_id):
    eps = load("sonarr", f"episodes-{sonarr_id}.json")
    seasons = load("tmdb", f"show-{tmdb_id}.json")["seasons"]
    return show_report(title, tvdb_id, eps, match(eps, seasons))


def top_gear_report():
    eps = load("sonarr", "episodes-72.json")
    seasons = load("tmdb", "show-45.json")["seasons"]
    return show_report("Top Gear", 74608, eps, match(eps, seasons))


def test_top_gear_season_3_listed_as_refused_with_its_score():
    report = top_gear_report()
    s3 = next(r for r in report["refused_seasons"] if r["season"] == 3)
    assert s3["check"] == "pattern" and "86%" in s3["reason"]
    assert any(r["episode"].startswith("S03") and "season 3 not trusted" in r["why"] for r in report["not_filled"])


def test_each_fill_carries_its_evidence():
    report = report_for(260, 60694, "Last Week Tonight with John Oliver", 278518)
    fill = report["fills"][0]
    assert fill["new_title"] and fill["tmdb_episode"] and fill["date"] and fill["season_check"]
    assert "title" in fill["filled"]


def test_specials_listed_as_refused():
    assert any(r["season"] == 0 for r in top_gear_report()["refused_seasons"])


def test_report_has_no_keys():
    text = json.dumps(top_gear_report())
    assert "api_key" not in text and "X-Api-Key" not in text


def test_store_keeps_latest_per_show():
    store = ReportStore(clock=lambda: 5.0)
    store.save({"show": "Top Gear", "tvdb_id": 74608, "fills": [1]})
    store.save({"show": "Top Gear", "tvdb_id": 74608, "fills": [1, 2]})
    store.save({"show": "Friends", "tvdb_id": 79168, "fills": []})
    reports = store.all()
    assert [r["show"] for r in reports] == ["Friends", "Top Gear"] and reports[1]["fills"] == [1, 2]
