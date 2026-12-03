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


def test_specials_listed_only_when_one_was_held_back():
    assert not any(r["season"] == 0 for r in top_gear_report()["refused_seasons"])  # none held back
    report = _specials_report()
    (s0,) = report["refused_seasons"]
    assert s0["season"] == 0 and s0["held_back"] == [{"episode": "S00E01", "missing": ["summary", "picture"]}]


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


def _specials_report():
    eps = _with_files([s_ep(0, 1, "2019-12-01", "Christmas Special"), s_ep(1, 1, "2019-01-06", "Pilot", "Text", True)])
    return show_report("Specials Show", 3, eps, match(eps, tmdb(t_ep(0, 1, "2019-12-01"), t_ep(1, 1, "2019-01-06"))))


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


def _tba_report(tmdb_title=None):
    """Temptation Island S03E07 "TBA". TMDB has its own S03E07 on the same day (titled when tmdb_title is given),
    but one date match is too few to trust the season, so it is held back; or, with no title, nothing near."""
    eps = _with_files([s_ep(3, 7, "2021-05-02", "TBA")])
    their = tmdb(t_ep(3, 7, "2021-05-02", tmdb_title, overview="", still=None)) if tmdb_title else tmdb(t_ep(3, 1, "2021-03-01"))
    return show_report("Temptation Island (US)", 2, eps, match(eps, their))


def test_placeholder_title_with_no_title_anywhere_is_normal():
    report = _tba_report()
    row = report["not_filled"][0]
    assert row["group"] == "normal" and row["plex_shows"] == "TBA" and "fix" not in row and "site_titles" not in row
    assert row["explanation"].startswith("The title is missing, and TMDB lists no regular episode on any of season 3's")
    assert "Nothing needs doing" not in row["explanation"] and row["explanation"].endswith("every Plex user gets it.")
    assert overview([report])["headline"] == "Nothing needs your attention."


def test_placeholder_with_a_held_back_title_is_worth_a_look():
    report = _tba_report("Hidden Truths")
    row = report["not_filled"][0]
    assert row["group"] == "worth a look" and row["plex_shows"] == "TBA"
    assert row["site_titles"] == [{"source": "tmdb", "title": "Hidden Truths", "date": "2021-05-02"}]
    assert row["why_not_used"].startswith("TMDB: TMDB wasn't used for season 3.")
    assert "set the title in Plex" in row["what_to_do"] and "TheTVDB" in row["what_to_do"]
    top = overview([report])
    assert top["status"] == "worth a look" and top["headline"].startswith("Nothing is broken. 1 episode is worth a look")


def test_untrusted_season_explained_in_words():
    report = top_gear_report()
    s3 = next(r for r in report["refused_seasons"] if r["season"] == 3)
    assert s3["group"] == "normal" and "follow one numbering pattern" in s3["explanation"] and "90%" in s3["explanation"]
    assert s3["explanation"].startswith("Season 3 kept Sonarr's data. S03E")
    assert s3["held_back"] and all(h["episode"].startswith("S03") for h in s3["held_back"])
    s0 = _specials_report()["refused_seasons"][0]
    assert s0["explanation"].startswith("Specials kept Sonarr's data. S00E01 (missing a summary and a picture) wasn't filled")
    assert "Specials are never filled from TMDB" in s0["explanation"]
    # Its placeholder rows have no title on TMDB, so they are normal and say so; the season line above says why.
    row = next(r for r in report["not_filled"] if r["kind"] == "season_untrusted" and r["episode"].startswith("S03"))
    assert row["group"] == "normal" and row["explanation"].startswith("Episodarr found no title it could use for this "
                                                                      "episode on TMDB, so it sends")


def test_fill_explained_in_words():
    report = report_for(260, 60694, "Last Week Tonight with John Oliver", 278518)
    fill = report["fills"][0]
    assert fill["explanation"].startswith("Got a title") and "TMDB's S" in fill["explanation"]
    assert fill["season_explanation"].startswith("Season trusted:")



def test_same_day_fills_explained_in_words():
    # Temptation Island season 5: three on 2023-08-23 in TMDB, two in Sonarr; titles decide.
    eps = _with_files([s_ep(5, n, "2023-08-23", t) for n, t in ((11, "Final Bonfire - Part 2"), (12, "Reunion"))])
    their = tmdb(t_ep(5, 11, "2023-08-23", "Final Bonfire (2)"), t_ep(5, 12, "2023-08-23", "The Reunion"))
    weekly = ["Into the Woods", "Harbour Lights", "A Long Goodbye"]
    eps += _with_files([s_ep(5, n, f"2023-08-0{n}", weekly[n - 1]) for n in range(1, 4)])
    their = tmdb(*their["5"]["episodes"], *[t_ep(5, n, f"2023-08-0{n}", weekly[n - 1]) for n in range(1, 4)])
    report = show_report("Temptation Island (US)", 2, eps, match(eps, their))
    by_ep = {f["episode"]: f for f in report["fills"]}
    assert "the only one that day whose title matches" in by_ep["S05E12"]["explanation"]
    weekly = ["Into the Woods", "Harbour Lights", "A Long Goodbye"]
    eps = _with_files([s_ep(1, 1, "2020-01-01", "Pilot story"), s_ep(1, 2, "2020-01-01")])
    eps += _with_files([s_ep(1, n, f"2020-01-0{n}", weekly[n - 3]) for n in range(3, 6)])
    their = tmdb(t_ep(1, 1, "2020-01-01", "Pilot story"), t_ep(1, 2, "2020-01-01", "Second story"),
                 *[t_ep(1, n, f"2020-01-0{n}", weekly[n - 3]) for n in range(3, 6)])
    report = show_report("Made Up", 3, eps, match(eps, their))
    by_ep = {f["episode"]: f for f in report["fills"]}
    assert "the only one left once the others were matched by title" in by_ep["S01E02"]["explanation"]


def _untitled_show(tvmaze_title=None):
    """Four weekly episodes, "Episode N" in Sonarr and on TMDB; TVmaze the same unless given a real title."""
    from episodarr.report import Backup
    eps = _with_files([s_ep(1, n, f"2010-09-{n * 7:02d}") for n in range(1, 5)])
    their = tmdb(*[t_ep(1, n, f"2010-09-{n * 7:02d}", f"Episode {n}") for n in range(1, 5)])
    names = {n: (tvmaze_title if n == 2 and tvmaze_title else f"Episode {n}") for n in range(1, 5)}
    # A real TVmaze title comes with a date three days off, so it can't be matched or confirmed.
    days = {n: f"2010-09-{n * 7 + (3 if n == 2 and tvmaze_title else 0):02d}" for n in range(1, 5)}
    tv = tmdb(*[t_ep(1, n, days[n], names[n], overview="", still=None) for n in range(1, 5)])
    tmdb_result = match(eps, tmdb(*[dict(e, overview="", still_path=None) for e in their["1"]["episodes"]]))
    tv_result = match(eps, tv)
    return eps, tmdb_result, Backup("checked", tv_result, {k: f for k, f in tv_result.fills.items()})


def test_episode_n_everywhere_is_normal():
    # Downton Abbey: no site names its episodes.
    eps, result, backup = _untitled_show()
    report = show_report("Downton Abbey", 1, eps, result, backup=backup)
    rows = report["not_filled"]
    assert rows and all(r["group"] == "normal" and r.get("untitled_everywhere") and "fix" not in r for r in rows)
    assert "doesn't name its episodes" in rows[0]["explanation"]
    assert report["counts"]["worth_a_look"] == 0


def test_a_title_on_another_date_doesnt_make_it_worth_a_look():
    # TVmaze has S01E02's real title three days off its date: not its date match, so it doesn't count.
    eps, result, backup = _untitled_show("The Garden Party")
    report = show_report("Made Up", 1, eps, result, backup=backup)
    row = next(r for r in report["not_filled"] if r["episode"] == "S01E02")
    assert row["group"] == "normal" and "site_titles" not in row and not row.get("untitled_everywhere")
    assert row["explanation"].startswith("Episodarr found no title it could use for this episode on TMDB or TVmaze")
    assert "TVmaze has no regular episode within a day of 14 September 2010" in row["explanation"]


def test_tvmaze_unreachable_is_normal_and_says_so():
    from episodarr.report import Backup
    eps, result, _ = _untitled_show()
    report = show_report("Downton Abbey", 1, eps, result, backup=Backup("unreachable"))
    rows = report["not_filled"]
    assert all(r["group"] == "normal" and "TVmaze couldn't be reached this time." in r["explanation"] for r in rows)
    assert not any(r.get("untitled_everywhere") for r in rows)  # TVmaze couldn't confirm, so the weaker wording


def test_tmdb_alone_can_confirm_when_tvmaze_is_off():
    eps, result, _ = _untitled_show()
    report = show_report("Downton Abbey", 1, eps, result)
    assert all(r["group"] == "normal" for r in report["not_filled"])


def test_no_check_at_all_is_normal_and_says_why():
    eps = _with_files([s_ep(1, 1, "2010-09-07")])
    report = show_report("Made Up", 1, eps, None, "not_on_tmdb")
    row = report["not_filled"][0]
    assert row["group"] == "normal" and "isn't on TMDB" in row["explanation"]


def test_binge_day_with_no_titles_anywhere_is_normal():
    # MINDHUNTER: the whole season on one day, "Episode N" everywhere.
    eps = _with_files([s_ep(1, n, "2017-10-13") for n in range(1, 4)])
    report = show_report("MINDHUNTER", 1, eps, match(eps, tmdb(*[t_ep(1, n, "2017-10-13", f"Episode {n}")
                                                                  for n in range(1, 4)])))
    assert all(r["group"] == "normal" for r in report["not_filled"])
    titled = match(eps, tmdb(*[t_ep(1, n, "2017-10-13", f"Real story {n}") for n in range(1, 4)]))
    report = show_report("Made Up", 1, eps, titled)
    assert all(r["group"] == "worth a look" for r in report["not_filled"])

def _site(days, names=None):
    """A source's lists for a made-up season 1 (no summaries or pictures, so only titles matter)."""
    names = names or {}
    return tmdb(*[t_ep(1, n, d, names.get(n, f"Episode {n}"), overview="", still=None) for n, d in days.items()])


# Harlots-like: weekly episodes, but Sonarr dates S01E03 ten days off, so it has no match on either site and its
# neighbours can't be confirmed one by one either.
_WEEKLY = {n: f"2017-03-{n * 7 - 6:02d}" for n in range(1, 5)}
_SHIFTED = {n: f"2017-04-{n * 7 - 6:02d}" for n in range(1, 5)}  # every date off: nothing lines up


def _harlots_eps():
    days = {**_WEEKLY, 3: "2017-03-25"}
    return _with_files([s_ep(1, n, d) for n, d in days.items()])


def _groups(report):
    return {r["episode"]: r["group"] for r in report["not_filled"]}


def _wording(report):
    """Each leftover's group and, for normal placeholders, which wording: "untitled" (the show most likely
    doesn't name its episodes) or "no title" (no site Episodarr checked has one)."""
    return {r["episode"]: r["group"] if r["group"] != "normal" else
            ("untitled" if r.get("untitled_everywhere") else "no title") for r in report["not_filled"]}


def test_untitled_show_proven_on_both_sites_is_normal():
    from episodarr.report import Backup
    eps = _harlots_eps()
    tm, tv = match(eps, _site(_WEEKLY)), match(eps, _site(_WEEKLY))
    assert tm.seasons[1].trusted and not tm.titled
    report = show_report("Harlots", 1, eps, tm, backup=Backup("checked", tv))
    assert _groups(report)["S01E03"] == "normal"
    row = next(r for r in report["not_filled"] if r["episode"] == "S01E03")
    assert row.get("untitled_everywhere") and "doesn't name its episodes" in row["explanation"] and "fix" not in row


def test_untitled_site_that_cant_be_lined_up_neither_confirms_nor_blocks():
    # Temple: TMDB proven and untitled; TVmaze untitled too but dated differently, so nothing proves it.
    from episodarr.report import Backup
    eps = _harlots_eps()
    tv = match(eps, _site(_SHIFTED))
    assert not any(v.trusted for v in tv.seasons.values())
    report = show_report("Temple", 1, eps, match(eps, _site(_WEEKLY)), backup=Backup("checked", tv))
    assert set(_wording(report).values()) == {"untitled"}


def test_no_site_lining_up_says_only_no_title():
    # Untitled everywhere, but neither site lines up with Sonarr by date at all.
    from episodarr.report import Backup
    eps = _harlots_eps()
    report = show_report("Made Up", 1, eps, match(eps, _site(_SHIFTED)),
                         backup=Backup("checked", match(eps, _site(_SHIFTED))))
    assert set(_wording(report).values()) == {"no title"}


def test_binge_day_confirmed_by_one_site_with_the_other_untitled_but_unlined_is_normal():
    # The Winter King: all on one day in Sonarr and on TMDB, untitled; TVmaze dates them a week later, untitled too.
    from episodarr.report import Backup
    eps = _with_files([s_ep(1, n, "2023-12-21") for n in range(1, 4)])
    tm = match(eps, _site({n: "2023-12-21" for n in range(1, 4)}))
    tv = match(eps, _site({n: "2023-12-28" for n in range(1, 4)}))
    report = show_report("The Winter King", 1, eps, tm, backup=Backup("checked", tv))
    assert set(_wording(report).values()) == {"untitled"}
    titled_tv = match(eps, _site({n: "2023-12-28" for n in range(1, 4)}, {2: "The Battle of Badon"}))
    report = show_report("The Winter King", 1, eps, tm, backup=Backup("checked", titled_tv))
    # TVmaze's title is on another date, so it doesn't count, but TVmaze can't confirm "untitled" either.
    assert set(_wording(report).values()) == {"no title"}


def test_titled_elsewhere_blocks_the_untitled_wording():
    # TVmaze has real titles for the show, so it can't vouch "untitled" for an episode it couldn't match.
    from episodarr.report import Backup
    eps = _harlots_eps()
    tv = match(eps, _site(_SHIFTED, {1: "Race Across St Petersburg"}))
    report = show_report("Top Gear", 1, eps, match(eps, _site(_WEEKLY)), backup=Backup("checked", tv))
    assert _wording(report)["S01E03"] == "no title"


def test_whole_show_rule_still_blocked_by_tvmaze_unreachable():
    from episodarr.report import Backup
    eps = _harlots_eps()
    report = show_report("Harlots", 1, eps, match(eps, _site(_WEEKLY)), backup=Backup("unreachable"))
    assert set(_wording(report).values()) == {"no title"}


def test_nobody_confirming_says_only_no_title():
    # TMDB off, TVmaze untitled but unproven: no site confirms.
    from episodarr.report import Backup
    eps = _harlots_eps()
    report = show_report("Harlots", 1, eps, None, "no_key", backup=Backup("checked", match(eps, _site(_SHIFTED))))
    assert set(_wording(report).values()) == {"no title"}


def test_whole_show_rule_never_covers_a_special():
    # A site may name specials while leaving regular episodes untitled, so a special isn't vouched for this way.
    eps = _harlots_eps() + _with_files([s_ep(0, 1, "2017-12-25")])
    site = _site(_WEEKLY)
    site["0"] = {"episodes": [t_ep(0, 1, "2017-12-20", "Christmas Special", overview="", still=None)]}
    report = show_report("Harlots", 1, eps, match(eps, site))
    wording = _wording(report)
    assert wording["S01E03"] == "untitled" and wording["S00E01"] == "no title"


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


# ------------------------------------------------------------ TheTVDB first, season notes

def test_complete_season_with_no_date_matches_is_not_listed():
    # Deadliest Catch season 14 style: everything there in Sonarr, nothing on TMDB lines up.
    eps = _with_files([s_ep(14, n, f"2018-04-{10 + n:02d}", f"Title {n}", "Text", True) for n in range(1, 6)])
    eps.append(_with_files([s_ep(15, 1, "2019-04-09", "Episode 1")])[0])
    report = show_report("Deadliest Catch", 4, eps, match(eps, tmdb(t_ep(14, 1, "2017-01-01"), t_ep(15, 1, "2019-04-09"))))
    assert not any(r["season"] == 14 for r in report["refused_seasons"])
    assert report["counts"]["episodes"] == 6 and report["counts"]["complete"] == 5


def test_more_than_five_held_back_shortens():
    report = top_gear_report()
    s3 = next(r for r in report["refused_seasons"] if r["season"] == 3)
    if len(s3["held_back"]) > 5:
        assert f"and {len(s3['held_back']) - 5} more" in s3["explanation"]
    from episodarr.airdate import SeasonVerdict
    from episodarr.report import _held_back_text
    held = [{"episode": f"S09E{n:02d}", "missing": ["picture"]} for n in range(1, 9)]
    text = _held_back_text(9, held, SeasonVerdict(9, False, "title", compared=8, agreed=7, candidates=8))
    assert "S09E05 (missing a picture) and 3 more weren't filled" in text and "S09E06" not in text


def test_counts_add_up_for_every_saved_show():
    from test_airdate import PAIRS, real
    for sonarr_id in PAIRS:
        eps, t = real(sonarr_id)
        c = show_report("x", sonarr_id, eps, match(eps, t))["counts"]
        assert c["filled"] + c["not_filled"] == c["gaps"] and c["complete"] + c["gaps"] == c["episodes"]


def test_no_match_result_lists_gaps_with_the_reason():
    eps = _with_files([s_ep(1, 1, "2020-01-01", "Episode 1"), s_ep(1, 2, "2020-01-08", "Real", "", True),
                       s_ep(1, 3, "2020-01-15", "Full", "Text", True)])
    for kind, words in (("tmdb_off", "TMDB isn't set up"), ("not_on_tmdb", "isn't on TMDB"),
                        ("tmdb_no_episodes", "no episode lists")):
        report = show_report("Top Gear", 74608, eps, None, kind)
        assert report["counts"] == {"episodes": 3, "complete": 1, "gaps": 2, "filled": 0, "filled_tmdb": 0,
                                    "filled_tvmaze": 0, "not_filled": 2, "refused_seasons": 0, "worth_a_look": 0, "normal": 2}
        assert all(words in r["explanation"] for r in report["not_filled"])
        assert report["not_filled"][0]["group"] == "normal"  # no site was checked, so none lists a title


def test_overview_leads_with_thetvdb():
    eps = _with_files([s_ep(1, n, f"2020-01-{n:02d}", f"T{n}", "Text", True) for n in range(1, 4)])
    complete = show_report("Arrested Development", 5, eps)
    top = overview([complete])
    assert top["tvdb"] == "Plex got 3 episodes across 1 show. All of them came complete from TheTVDB (through Sonarr)."
    report = top_gear_report()
    c = report["counts"]
    top = overview([report, complete])
    assert top["tvdb"].startswith(f"Plex got {c['episodes'] + 3:,} episodes across 2 shows. {c['complete'] + 3:,} came "
                                  f"complete from TheTVDB (through Sonarr). {c['gaps']:,} were missing something there")


def test_old_entries_add_nothing_to_thetvdb_totals():
    old = {"show": "Old Show", "tvdb_id": 9, "counts": {"filled": 4, "not_filled": 1, "refused_seasons": 2},
           "refused_seasons": [{"season": 2, "explanation": "x"}], "not_filled": [], "fills": []}
    top = overview([old])
    assert top["tvdb"] is None and top["refused_seasons"] == 0
    eps = _with_files([s_ep(1, 1, "2020-01-01", "T", "Text", True)])
    top = overview([old, show_report("New", 10, eps)])
    assert top["tvdb"].startswith("Plex got 1 episode across 1 show.") and "1 show checked by an older version" in top["tvdb"]


def test_worth_a_look_lists_start_folded():
    # A long page is easier to scan with one line per show; each opens on a click.
    from episodarr.report_page import render
    report = _tba_report("Hidden Truths")
    page = render([report], True, False)
    assert "Temptation Island (US): 1 episode</summary>" in page
    assert "<details open" not in page


def _leftovers(show, worth, normal):
    """A saved report entry with `worth` worth-a-look and `normal` normal episodes left (the shape show_report writes)."""
    rows = ([{"episode": f"S01E{i:02}", "group": "worth a look", "plex_shows": f"Episode {i}", "missing": ["title"],
              "explanation": "No match.", "sonarr_title": f"Episode {i}"} for i in range(1, worth + 1)]
            + [{"episode": f"S02E{i:02}", "group": "normal", "missing": ["title"], "explanation": "Untitled everywhere.",
                "sonarr_title": f"Episode {i}"} for i in range(1, normal + 1)])
    left = worth + normal
    return {"show": show, "tvdb_id": 1, "fills": [], "refused_seasons": [], "not_filled": rows, "problem": None,
            "updated": 1796177656.0,
            "counts": {"episodes": left, "complete": 0, "gaps": left, "filled": 0, "filled_tmdb": 0,
                       "filled_tvmaze": 0, "not_filled": left, "refused_seasons": 0, "worth_a_look": worth,
                       "normal": normal}}


def test_show_line_splits_left_from_worth_a_look():
    # Harlots on 2026-12-01 read "24 left, 6 worth a look", and the 24 included the 6.
    from episodarr.report_page import _show_line
    assert _show_line(_leftovers("Harlots", 6, 18)).endswith("18 left as they were, 6 worth a look")
    top_gear = _show_line(_leftovers("Top Gear", 8, 0))
    assert top_gear.endswith("8 worth a look") and "left" not in top_gear
    wives = _show_line(_leftovers("Sister Wives", 0, 11))
    assert wives.endswith("11 left as they were") and "worth a look" not in wives


def _section(page, show):
    start = page.index(f"<details><summary>{show} <span")
    return page[start:page.index("</details>", start)]


def test_show_entry_lists_its_worth_a_look_episodes_first():
    from episodarr.report_page import render
    page = render([_leftovers("Harlots", 6, 18), _leftovers("Top Gear", 8, 0), _leftovers("Sister Wives", 0, 11)],
                  True, True)
    harlots = _section(page, "Harlots")
    assert harlots.index("Worth a look</h3>") < harlots.index("Left as they were</h3>")
    worth_part = harlots[harlots.index("Worth a look</h3>"):harlots.index("Left as they were</h3>")]
    assert worth_part.count("<td class='ep'>") == 6
    assert harlots[harlots.index("Left as they were</h3>"):].count("<td class='ep'>") == 18
    top_gear = _section(page, "Top Gear")
    assert "Worth a look</h3>" in top_gear and "Left as they were" not in top_gear
    assert top_gear.count("<td class='ep'>") == 8
    assert "Worth a look</h3>" not in _section(page, "Sister Wives")
    # The quick list at the top still has every worth-a-look episode.
    quick = page[page.index("Worth a look</h2>"):page.index("Shows with gaps on TheTVDB")]
    assert "Harlots: 6 episodes</summary>" in quick and "Top Gear: 8 episodes</summary>" in quick


def test_held_back_tvmaze_title_is_worth_a_look_with_its_link():
    # Top Gear S22: TVmaze lists a real title on the same day, held back because a neighbour has no match.
    from episodarr.report import Backup
    eps = _harlots_eps()  # S01E03 dated ten days off, so S01E02 and S01E04 fail the neighbour check
    tv_eps = [t_ep(1, n, d, "Race Across St. Petersburg" if n == 2 else f"Episode {n}", overview="", still=None)
              for n, d in _WEEKLY.items()]
    tv_eps[1]["url"] = "https://www.tvmaze.com/episodes/1"
    tv = match(eps, tmdb(*tv_eps))
    report = show_report("Top Gear", 1, eps, match(eps, _site(_WEEKLY)), backup=Backup("checked", tv))
    row = next(r for r in report["not_filled"] if r["episode"] == "S01E02")
    assert row["group"] == "worth a look"
    assert row["site_titles"] == [{"source": "tvmaze", "title": "Race Across St. Petersburg", "date": _WEEKLY[2],
                                   "url": "https://www.tvmaze.com/episodes/1"}]
    assert row["why_not_used"].startswith("TVmaze: The episode next to it") and "TVmaze match" in row["why_not_used"]
    assert _wording(report)["S01E03"] in ("untitled", "no title")  # S01E03 has no title on its own date


def test_busy_day_with_titles_is_worth_a_look_listing_them():
    # Sister Wives: two placeholders on one day, TMDB has two real titles that day but can't say which is which.
    eps = _with_files([s_ep(12, n, "2018-01-07") for n in (1, 2)])
    their = tmdb(t_ep(12, 1, "2018-01-07", "Kody's Big Decision", overview="", still=None),
                 t_ep(12, 2, "2018-01-07", "Moving Day", overview="", still=None))
    report = show_report("Sister Wives", 1, eps, match(eps, their))
    for row in report["not_filled"]:
        assert row["group"] == "worth a look"
        assert [t["title"] for t in row["site_titles"]] == ["Kody's Big Decision", "Moving Day"]
        assert "can't tell them apart" in row["why_not_used"] or "can't say which" in row["why_not_used"]


def test_worth_a_look_page_shows_the_title_link_missing_and_advice():
    from episodarr.report_page import render
    row = {"episode": "S22E03", "group": "worth a look", "missing": ["title", "picture"], "plex_shows": "Episode 3",
           "sonarr_title": "Episode 3", "explanation": "x",
           "site_titles": [{"source": "tvmaze", "title": "Homemade Ambulance", "date": "2015-02-08",
                            "url": "https://www.tvmaze.com/episodes/9"}],
           "why_not_used": "TVmaze: The episode next to it (S22E08) has no TVmaze match.",
           "what_to_do": "If it looks right, you can set the title in Plex yourself."}
    page = render([_entry_with("Top Gear", [row])], True, True)
    assert "<a href='https://www.tvmaze.com/episodes/9'>" in page and "Homemade Ambulance" in page
    assert "on 8 February 2015" in page and "The title and picture" in page
    assert "set the title in Plex yourself" in page and "S22E08" in page


def test_an_old_saved_worth_a_look_row_still_renders():
    # Saved before this change: a fix and an explanation, no site titles.
    from episodarr.report_page import render
    row = {"episode": "S01E01", "group": "worth a look", "missing": ["title"], "plex_shows": "Episode 1",
           "sonarr_title": "Episode 1", "explanation": "TMDB has no episode within a day.", "fix": "Add it on TheTVDB."}
    page = render([_entry_with("Monster (2022)", [row])], True, True)
    assert "TMDB has no episode within a day." in page and "Add it on TheTVDB." in page
    assert "refresh the show to see it" in page


def test_report_never_claims_what_plex_shows():
    # Episodarr can't see Plex, and a title set by hand in Plex wins, so the report says what Episodarr sends.
    from episodarr.report_page import render
    report = _tba_report("Hidden Truths")
    assert "Plex keeps a title you set" in report["not_filled"][0]["what_to_do"]
    top = overview([report])
    assert top["headline"] == ("Nothing is broken. 1 episode is worth a look: Episodarr sends Plex a placeholder "
                               "title for it, but a site lists a real one.")
    page = render([report], True, True)
    assert "<th>Episodarr sends</th>" in page and "<td class='nw'>TBA</td>" in page
    assert "Episodarr can't see titles you set in Plex yourself" in page
    for wrong in ("Plex shows", "Plex will still show", "Plex will show"):
        assert wrong not in page and wrong not in top["headline"]
    normal = _tba_report()
    assert "so Episodarr sends TheTVDB's placeholder" in normal["not_filled"][0]["explanation"]
    assert "Plex shows" not in render([normal], True, True)


def test_the_wording_change_moves_nothing():
    # Same groups and counts as before the wording change (Temptation Island-style rows).
    worth, normal = _tba_report("Hidden Truths"), _tba_report()
    assert worth["counts"]["worth_a_look"] == 1 and worth["not_filled"][0]["plex_shows"] == "TBA"
    assert normal["counts"]["worth_a_look"] == 0 and normal["counts"]["normal"] == 1


def _entry_with(show, rows):
    worth = sum(r["group"] == "worth a look" for r in rows)
    return {"show": show, "tvdb_id": 1, "fills": [], "not_filled": rows, "refused_seasons": [],
            "counts": {"episodes": len(rows), "complete": 0, "gaps": len(rows), "filled": 0, "filled_tmdb": 0,
                       "filled_tvmaze": 0, "not_filled": len(rows), "refused_seasons": 0,
                       "worth_a_look": worth, "normal": len(rows) - worth}}


# ------------------------------------------------------------ searching the report

def _search_reports():
    from test_airdate import s_ep
    peugeot = {"episode": "S22E05", "group": "worth a look", "missing": ["title"], "plex_shows": "Episode 5",
               "sonarr_title": "Episode 5", "explanation": "x", "why_not_used": "held back",
               "site_titles": [{"source": "tvmaze", "title": "History of Peugeot", "date": "2015-02-22"}]}
    other = dict(peugeot, episode="S22E06", plex_shows="Episode 6", sonarr_title="Episode 6",
                 site_titles=[{"source": "tvmaze", "title": "Something Else", "date": "2015-03-01"}])
    top_gear = _entry_with("Top Gear", [peugeot, other])
    catch = _entry_with("Deadliest Catch", [{"episode": "S10E11", "group": "normal", "missing": ["summary"],
                                             "sonarr_title": "Bitter End", "explanation": "x"}])
    catch["fills"] = [{"episode": "S10E12", "source": "tmdb", "new_title": "Cold Front", "sonarr_title": "Episode 12",
                       "explanation": "same day"}]
    greys = _entry_with("Grey's Anatomy", [{"episode": "S01E01", "group": "normal", "missing": ["picture"],
                                            "sonarr_title": "A Hard Day's Night", "explanation": "x"}])
    eps = _with_files([s_ep(1, n, f"2020-01-{n:02d}", f"T{n}", "Text", True) for n in range(1, 4)])
    complete = show_report("Last Week Tonight with John Oliver", 9, eps)
    amelie = _entry_with("Amélie's Café", [{"episode": "S01E02", "group": "normal", "missing": ["picture"],
                                           "sonarr_title": "Crème Brûlée", "explanation": "x"}])
    return [top_gear, catch, greys, complete, amelie]


def _page(query):
    from episodarr.report_page import render
    return render(_search_reports(), True, True, query)


def _listed(page):
    return [name for name in ("Top Gear", "Deadliest Catch", "Grey&#x27;s Anatomy", "Last Week Tonight", "Amélie")
            if f"{name}" in page.split("<h2>How to read this</h2>")[0].split("</form>")[-1].split("</div>", 1)[-1]]


def test_search_by_show_name_opens_it():
    page = _page("top gear")
    assert _listed(page) == ["Top Gear"] and "1 show matches “top gear”." in page
    assert "<details open><summary>Top Gear" in page and "<a href='report'>Show everything</a>" in page


def test_search_by_episode_number_in_any_spelling():
    for query in ("S10E11", "s10e11", "s10 e11"):
        page = _page(query)
        assert _listed(page) == ["Deadliest Catch"], query
        assert "<tr class='hit'><td class='ep'>S10E11</td>" in page
    page = _page("s22e5")  # short form finds S22E05
    assert _listed(page) == ["Top Gear"] and "<tr class='hit'><td class='ep'>S22E05</td>" in page
    assert "<tr><td class='ep'>S22E06</td>" in page  # the show's other rows stay, not highlighted


def test_search_by_a_sites_title_or_a_filled_title():
    page = _page("peugeot")
    assert _listed(page) == ["Top Gear"] and "<tr class='hit'><td class='ep'>S22E05</td>" in page
    page = _page("cold front")
    assert _listed(page) == ["Deadliest Catch"]
    assert "<details open><summary>Filled from TMDB" in page and "<tr class='hit'><td class='ep'>S10E12</td>" in page


def test_search_ignores_capitals_accents_and_punctuation():
    assert _listed(_page("GREYS anatomy")) == ["Grey&#x27;s Anatomy"]
    assert _listed(_page("grey's")) == ["Grey&#x27;s Anatomy"]
    assert _listed(_page("hard days night")) == ["Grey&#x27;s Anatomy"]
    assert _listed(_page("amelie")) == ["Amélie"] and _listed(_page("creme brulee")) == ["Amélie"]


def test_search_finds_a_show_complete_from_thetvdb_by_name():
    page = _page("last week tonight")
    assert _listed(page) == ["Last Week Tonight"] and "<details open><summary>Complete from TheTVDB" in page
    assert _listed(_page("T2")) == []  # complete shows keep no episode rows, so only their name is searched


def test_search_with_no_match_says_so():
    page = _page("xyz")
    assert _listed(page) == []
    assert ("Nothing in the report matches “xyz”. The report only covers shows Plex has refreshed." in page)
    assert "<a href='report'>Show everything</a>" in page
    assert _listed(_page("!!!")) == []  # nothing searchable left


def test_search_text_is_shown_as_text():
    page = _page("<b>Temptation Island</b>'")
    assert "<b>Temptation" not in page and "&lt;b&gt;Temptation Island&lt;/b&gt;" in page
    assert "value='&lt;b&gt;Temptation Island&lt;/b&gt;&#x27;'" in page


def test_search_keeps_the_whole_reports_summary():
    from episodarr.report_page import render
    whole = render(_search_reports(), True, True)
    searched = _page("xyz")
    box = lambda p: p[p.index("<div class='box"):p.index("</div>") + 6]  # noqa: E731
    assert box(whole) == box(searched) and "worth a look" in box(whole)


def test_no_search_lists_everything_closed():
    from episodarr.report_page import render
    for query in (None, "", "   "):
        page = render(_search_reports(), True, True, query)
        assert "class='hit'" not in page and "<details open>" not in page and "class='found'" not in page
        assert _listed(page) == ["Top Gear", "Deadliest Catch", "Grey&#x27;s Anatomy", "Last Week Tonight", "Amélie"]
        assert "<form class='search'" in page



# ------------------------------------------------------------ saying only what the sites listed

def _backup(eps, seasons):
    from episodarr.report import Backup
    result = match(eps, seasons)
    return Backup("checked", result, dict(result.fills))


def _monster():
    """Monster (2022): ten season 1 episodes on 21 September 2022, E01 "Episode One". The TMDB and TVmaze shows
    Sonarr links to hold other stories of the anthology (Lizzie Borden 2026, Menendez 2024)."""
    titles = ["Episode One", "Please Don't Go", "Doin' A Dahmer", "The Good Boy Box", "Blood On Their Hands",
              "Silenced", "Cassandra", "Lionel", "The Bogeyman", "God of Forgiveness, God of Vengeance"]
    eps = _with_files([s_ep(1, n, "2022-09-21", titles[n - 1], "Summary", True) for n in range(1, 11)])
    eps += _with_files([s_ep(2, n, "2024-09-19", f"Menendez {n}", "Summary", True) for n in range(1, 10)])
    eps += _with_files([s_ep(4, n, "2026-09-17", f"Borden {n}", "Summary", True) for n in range(1, 9)])
    lizzie = tmdb(*[t_ep(1, n, "2026-09-17", f"Borden {n}") for n in range(1, 9)])
    menendez = tmdb(*[t_ep(1, n, "2024-09-19", f"Menendez {n}") for n in range(1, 10)])
    return show_report("Monster (2022)", 389492, eps, match(eps, lizzie), backup=_backup(eps, menendez),
                       site_ids={"tmdb": 299939, "tvmaze": 68626})


def test_monster_row_says_the_linked_shows_list_nothing_for_the_season():
    (row,) = _monster()["not_filled"]
    text = row["explanation"]
    assert row["episode"] == "S01E01" and row["group"] == "normal" and not row.get("untitled_everywhere")
    assert text.startswith("The title is missing, and TMDB lists no regular episode on any of season 1's dates under "
                           "the show Sonarr links to (TMDB show 299939) and TVmaze lists no regular episode on any of "
                           "season 1's dates under the show Sonarr links to (TVmaze show 68626)")
    assert "separate shows" in text and "set it in Plex" in text
    for gone in ("No site Episodarr checked has a title", "Nothing needs doing", "Their titles couldn't either"):
        assert gone not in text
    assert row["site_pages"] == [
        {"source": "tmdb", "label": "TMDB show 299939", "url": "https://www.themoviedb.org/tv/299939"},
        {"source": "tvmaze", "label": "TVmaze show 68626", "url": "https://www.tvmaze.com/shows/68626"}]


def test_same_day_reason_says_the_site_lists_nothing_that_day():
    from episodarr.airdate import Why
    from episodarr.report import explain
    why = Why("sonarr_same_day", "x", count=10, date="2022-09-21", untitled=False, titles=[], listed=0,
              episode_kind="regular")
    assert explain(why, {}) == "TMDB lists no regular episode on 21 September 2022, so there was nothing to match."
    older = Why("sonarr_same_day", "x", count=10, date="2022-09-21", untitled=False, titles=[])  # saved before
    assert explain(older, {}).startswith("10 episodes aired on 21 September 2022")


def _top_gear_s22e08(extra_specials=()):
    """Top Gear S22E08 "Episode 8" (28 June 2015): TMDB has it untitled; TVmaze has no regular episode near it but
    lists "The Big Send Off Special" that day."""
    weekly = [s_ep(22, n, f"2015-05-{n:02d}", f"Story {n}", "Summary", True) for n in range(1, 4)]
    e8 = s_ep(22, 8, "2015-06-28", overview="Classic cars", thumb=True)
    eps = _with_files(weekly + [e8])
    their = tmdb(*[t_ep(22, n, f"2015-05-{n:02d}", f"Story {n}") for n in range(1, 4)],
                 t_ep(22, 8, "2015-06-28", "Episode 8"))
    tv = tmdb(*[t_ep(22, n, f"2015-05-{n:02d}", f"Story {n}") for n in range(1, 4)],
              t_ep(0, 0, "2015-06-28", "The Big Send Off Special"), *extra_specials)
    return show_report("Top Gear", 74608, eps, match(eps, their), backup=_backup(eps, tv),
                       site_ids={"tmdb": 45, "tvmaze": 522})


def test_a_same_day_special_is_named_but_never_a_title():
    report = _top_gear_s22e08()
    (row,) = report["not_filled"]
    assert row["group"] == "normal" and "site_titles" not in row and report["counts"]["worth_a_look"] == 0
    assert "TVmaze has no regular episode within a day of 28 June 2015." in row["explanation"]
    assert ("TVmaze lists a special that day, \u201cThe Big Send Off Special\u201d, and Episodarr never pairs a "
            "regular episode with a special.") in row["explanation"]


def test_a_special_a_day_away_is_not_named():
    eps = [s_ep(22, 8, "2015-06-28")]
    result = match(eps, tmdb(t_ep(0, 0, "2015-06-29", "Day after")))
    assert result.special_titles == {}


def test_a_making_of_special_leaves_an_untitled_show_alone():
    # Peaky Blinders S01E01: every site lists it untitled; TMDB also lists "Making Peaky Blinders" that day.
    eps = _with_files([s_ep(1, n, f"2013-09-{n * 7:02d}", overview="Summary", thumb=True) for n in range(1, 5)])
    their = tmdb(*[t_ep(1, n, f"2013-09-{n * 7:02d}", f"Episode {n}") for n in range(1, 5)],
                 t_ep(0, 1, "2013-09-07", "Making Peaky Blinders"))
    report = show_report("Peaky Blinders", 1, eps, match(eps, their))
    row = next(r for r in report["not_filled"] if r["episode"] == "S01E01")
    assert row["group"] == "normal" and row.get("untitled_everywhere") and "Making Peaky" not in row["explanation"]


def test_page_links_the_show_pages_and_drops_the_old_claim():
    from episodarr.report_page import render
    page = render([_monster()], True, True)
    assert "<a href='https://www.themoviedb.org/tv/299939'>TMDB show 299939</a>" in page
    assert "<a href='https://www.tvmaze.com/shows/68626'>TVmaze show 68626</a>" in page
    assert "no site Episodarr checked has" not in page.lower()


def test_same_day_reasons_still_merge_when_the_sites_list_different_counts():
    # Sister Wives S12E02: two Sonarr episodes that day; TMDB lists two, TVmaze three. Same sentence, said once.
    from episodarr.airdate import MatchResult, Why
    from episodarr.report import Backup, _tvmaze_text
    tmdb_why = Why("sonarr_same_day", "x", count=2, date="2018-01-07", untitled=False, titles=[], listed=2,
                   episode_kind="regular")
    tv_why = Why("sonarr_same_day", "x", count=2, date="2018-01-07", untitled=False, titles=[], listed=3,
                 episode_kind="regular")
    nothing = Why("sonarr_same_day", "x", count=2, date="2018-01-07", untitled=False, titles=[], listed=0,
                  episode_kind="regular")
    assert _tvmaze_text(1, tmdb_why, Backup("checked", MatchResult(unmatched={1: tv_why}))) == "The same goes for TVmaze."
    assert _tvmaze_text(1, tmdb_why, Backup("checked", MatchResult(unmatched={1: nothing}))).startswith(
        "As for TVmaze: TVmaze lists no regular episode on 7 January 2018")


# ------------------------------------------------------------ the "doesn't name its episodes" opening

def test_untitled_opening_says_what_each_site_did():
    # Downton Abbey: both sites' date matches are untitled.
    eps, result, backup = _untitled_show()
    row = show_report("Downton Abbey", 1, eps, result, backup=backup)["not_filled"][0]
    assert row["explanation"].startswith("TMDB and TVmaze list this episode without a title.")
    # The verdict ends the row: what each site did and why it couldn't fill the gap come first.
    assert row["explanation"].endswith("So the show most likely doesn't name its episodes. Nothing needs doing.")
    assert row["explanation"].count("Nothing needs doing") == 1


def test_untitled_opening_when_a_site_cant_line_up():
    # The Winter King: ten on one day in Sonarr; TMDB lists ten untitled that day; TVmaze names no episode but
    # dates them all weeks apart (another country's broadcast), so it can't confirm.
    eps = _with_files([s_ep(1, n, "2023-12-21", overview="Summary", thumb=True) for n in range(1, 11)])
    their = tmdb(*[t_ep(1, n, "2023-12-21", f"Episode {n}") for n in range(1, 11)])
    tv = tmdb(*[t_ep(1, n, f"2023-08-{n + 10:02d}", f"Episode {n}") for n in range(1, 11)])
    row = show_report("The Winter King", 1, eps, match(eps, their), backup=_backup(eps, tv))["not_filled"][0]
    assert row["untitled_everywhere"] and row["group"] == "normal"
    assert row["explanation"].startswith(
        "TMDB lists every episode on 21 December 2023 without a title. TVmaze has no title for any episode of the "
        "show Sonarr links to, but its dates don't line up with Sonarr's, so it can't confirm this one.")
    assert row["explanation"].endswith("So the show most likely doesn't name its episodes. Nothing needs doing.")
    assert "Every site" not in row["explanation"]


def test_short_titles_stay_on_one_line_long_ones_wrap():
    from episodarr.report_page import render
    long_title = "God of Forgiveness, God of Vengeance"
    eps = _with_files([s_ep(1, 10, "2020-01-01", "Episode 10", "Summary"), s_ep(1, 11, "2020-01-08", long_title)])
    report = show_report("Made Up", 1, eps, match(eps, tmdb(t_ep(1, 1, "2019-01-01"))))
    page = render([report], True, False)
    assert "<td class='nw'>Episode 10</td>" in page and "<td class='nw'>The title and picture</td>" in page
    assert f"<td>{long_title}</td>" in page and "<td>The summary and picture</td>" not in page
    assert "@media (min-width:48rem){td.nw{white-space:nowrap}}" in page  # computers only; phones need the room


def test_left_as_they_were_intro_never_calls_the_gap_missing_by_mistake():
    # The intro holds for any show: it says a placeholder may be a show that doesn't name its episodes, and with
    # TVmaze off it says TMDB couldn't fill the gap (it once read "TMDB could safely fill it").
    from episodarr.report_page import render
    r = {"show": "X", "counts": {"episodes": 1, "complete": 0, "filled": 0, "not_filled": 1, "gaps": 1},
         "not_filled": [{"episode": "S01E01", "sonarr_title": "Episode 1", "missing": ["title"], "group": "normal",
                         "explanation": "e"}], "fills": []}
    with_tvmaze, without = render([r], True, True), render([r], True, False)
    assert "neither TMDB nor TVmaze could safely fill it in" in with_tvmaze
    assert "TMDB couldn't safely fill it in" in without and "TMDB could safely" not in without
    for page in (with_tvmaze, without):
        assert "missing something" not in page.split("Left as they were")[1]
        assert "some shows don't name their episodes" in page
