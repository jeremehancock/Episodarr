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


# ------------------------------------------------------------ plain reasons and groups

import re
from pathlib import Path

from test_airdate import s_ep, t_ep, tmdb

from episodarr.report import WORDING, nice_date, overview


def _with_files(eps):
    for e in eps:
        e["hasFile"] = True
    return eps


def test_every_kind_of_reason_has_a_sentence():
    source = (Path(__file__).parent.parent / "episodarr" / "airdate.py").read_text()
    kinds = set(re.findall(r'Why\(\s*"(\w+)"', source))
    assert kinds and kinds <= set(WORDING), kinds - set(WORDING)


def test_dates_read_like_words():
    assert nice_date("2018-01-21") == "21 January 2018"


def test_double_episode_night_is_normal_and_explained():
    # A double-episode night: titled, no summaries, two aired the same day.
    eps = _with_files([s_ep(12, 1, "2018-01-07", "Meri Moving? Part 1"), s_ep(12, 2, "2018-01-07", "Meri Moving? Part 2")])
    report = show_report("Double Night Show", 1, eps, match(eps, tmdb(t_ep(12, 1, "2018-01-07"), t_ep(12, 2, "2018-01-07"))))
    row = report["not_filled"][1]
    assert row["group"] == "normal" and row["missing"] == ["summary", "picture"]
    assert row["explanation"].startswith("Two episodes aired on 7 January 2018")
    assert row["why"] == "2 Sonarr regular episodes on 2018-01-07"  # the old evidence stays
    assert overview([report])["headline"] == "Nothing needs your attention."


def test_placeholder_title_with_no_match_is_worth_a_look():
    eps = _with_files([s_ep(3, 7, "2021-05-02", "TBA")])
    report = show_report("Temptation Island (US)", 2, eps, match(eps, tmdb(t_ep(3, 1, "2021-03-01"))))
    row = report["not_filled"][0]
    assert row["group"] == "worth a look" and row["plex_shows"] == "TBA" and "TheTVDB" in row["fix"]
    assert row["explanation"].startswith("TMDB has no episode within a day of 2 May 2021")
    top = overview([report])
    assert top["status"] == "worth a look" and top["headline"].startswith("Nothing is broken. 1 episode is worth a look")


def test_untrusted_season_explained_in_words():
    report = top_gear_report()
    s3 = next(r for r in report["refused_seasons"] if r["season"] == 3)
    assert s3["group"] == "normal" and "follow one numbering pattern" in s3["explanation"] and "90%" in s3["explanation"]
    s0 = next(r for r in report["refused_seasons"] if r["season"] == 0)
    assert s0["explanation"].startswith("Specials are never filled")
    row = next(r for r in report["not_filled"] if r["kind"] == "season_untrusted" and r["episode"].startswith("S03"))
    assert row["explanation"].startswith("Season 3 wasn't trusted.")


def test_fill_explained_in_words():
    report = report_for(260, 60694, "Last Week Tonight with John Oliver", 278518)
    fill = report["fills"][0]
    assert fill["explanation"].startswith("Got a title") and "TMDB's S" in fill["explanation"]
    assert fill["season_explanation"].startswith("Season trusted:")


def test_every_saved_show_is_fully_explained():
    from test_airdate import PAIRS, real
    for sonarr_id in PAIRS:
        eps, t = real(sonarr_id)
        report = show_report("x", sonarr_id, eps, match(eps, t))
        for row in report["not_filled"] + report["refused_seasons"]:
            assert row["explanation"] and row["explanation"] != row.get("why") and row["group"] in ("normal", "worth a look")


def test_overview_cases():
    assert overview([])["lines"][0].startswith("No show has been checked yet")
    assert overview([], tmdb_on=False)["lines"][0].startswith("TMDB isn't set up")
    problem = {"show": "Deadliest Catch", "problem": "TMDB couldn't be reached", "counts": {}}
    assert overview([problem])["headline"] == "1 problem needs your attention."


# ------------------------------------------------------------ kept across restarts

def test_report_survives_a_restart(tmp_path):
    path = str(tmp_path / "report.json")
    store = ReportStore(path, clock=lambda: 1700000000.0)
    store.save(top_gear_report())
    again = ReportStore(path).all()
    assert again == store.all() and again[0]["updated"] == 1700000000.0
    assert not list(tmp_path.glob("*.tmp"))  # written whole, then renamed


def test_damaged_saved_report_starts_empty_and_is_set_aside(tmp_path, caplog):
    path = tmp_path / "report.json"
    path.write_text('{"shows": [{"show": "Top Gear", "tvdb_id": 746')  # cut short
    store = ReportStore(str(path))
    assert store.all() == [] and (tmp_path / "report.json.bad").exists() and not path.exists()
    assert sum("couldn't be read" in r.message for r in caplog.records) == 1
    store.save({"show": "Friends", "tvdb_id": 79168, "fills": []})
    assert ReportStore(str(path)).all()[0]["show"] == "Friends"


def test_shows_gone_from_sonarr_are_dropped(tmp_path):
    path = str(tmp_path / "report.json")
    store = ReportStore(path)
    store.save({"show": "Top Gear", "tvdb_id": 74608, "fills": []})
    store.save({"show": "Friends", "tvdb_id": 79168, "fills": []})
    store.keep_only({79168})
    assert [r["show"] for r in ReportStore(path).all()] == ["Friends"]
