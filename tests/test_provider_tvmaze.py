"""TVmaze as the second backup, driven through the provider like Plex does."""
from test_provider import Env, items

TOP_GEAR = "/library/metadata/tvdb-74608"


def episode(env, season, number):
    for ep in items(env.get(f"{TOP_GEAR}-s{season}/children")):
        if ep["index"] == number:
            return ep
    raise AssertionError(f"S{season}E{number} not found")


def top_gear_report(env):
    env.get(TOP_GEAR)
    return next(r for r in env.get("/report.json").get_json()["shows"] if r["tvdb_id"] == 74608)


def test_top_gear_title_tmdb_couldnt_give():
    off, on = Env(), Env(tvmaze_on=True)
    assert episode(off, 15, 1)["title"] == "Episode 1"
    assert episode(on, 15, 1)["title"] == "Icelandic Volcano"
    row = next(f for f in top_gear_report(on)["fills"] if f["episode"] == "S15E01")
    assert row["source"] == "tvmaze" and row["tvmaze_url"].startswith("https://www.tvmaze.com/episodes/")
    assert "from TVmaze's S15E01 \"Icelandic Volcano\"" in row["explanation"]


def test_counts_split_by_source():
    report = top_gear_report(Env(tvmaze_on=True))
    c = report["counts"]
    assert c["filled_tvmaze"] == 154 and c["filled"] == c["filled_tmdb"] + c["filled_tvmaze"]
    assert c["filled"] + c["not_filled"] == c["gaps"] and c["complete"] + c["gaps"] == c["episodes"]


def test_tmdb_wins_when_both_have_it():
    env = Env(tvmaze_on=True)
    assert episode(env, 12, 8)["title"] == "Vietnam Special"
    rows = [f for f in top_gear_report(env)["fills"] if f["episode"] == "S12E08"]
    assert [r["source"] for r in rows] == ["tmdb"]  # TVmaze adds nothing TMDB already gave


def test_left_over_reasons_mention_tvmaze():
    report = top_gear_report(Env(tvmaze_on=True))
    assert report["not_filled"], "Top Gear keeps a few placeholders"
    assert all("TVmaze" in r["explanation"] for r in report["not_filled"])


def test_no_tvmaze_call_for_a_complete_show():
    env = Env(tvmaze_on=True)
    env.get("/library/metadata/tvdb-72173")  # Arrested Development: nothing missing
    assert env.tvmaze_http.calls == []


def test_tvmaze_down_never_holds_the_show_back():
    env = Env(tvmaze_on=True)
    env.tvmaze_http.down = True
    assert env.get(TOP_GEAR).status_code == 200
    assert episode(env, 15, 1)["title"] == "Episode 1"
    report = top_gear_report(env)
    assert "TVmaze couldn't be reached" in report["problem"]


def test_problem_clears_on_a_good_check():
    env = Env(tvmaze_on=True)
    env.tvmaze_http.down = True
    assert top_gear_report(env)["problem"]
    later = Env(tvmaze_on=True, reports=env.reports)  # the next refresh, with TVmaze back
    report = top_gear_report(later)
    assert report["problem"] is None and report["counts"]["filled_tvmaze"] == 154


def test_off_gives_exactly_todays_answers():
    off, without = Env(), Env(tvmaze_on=False)
    for show in ("tvdb-74608", "tvdb-78957", "tvdb-355456", "tvdb-278518"):
        a = off.get(f"/library/metadata/{show}/grandchildren?X-Plex-Container-Size=5000").get_json()
        b = without.get(f"/library/metadata/{show}/grandchildren?X-Plex-Container-Size=5000").get_json()
        assert a == b
    assert without.tvmaze_http.calls == []


def test_no_tmdb_key_tvmaze_still_fills():
    env = Env(tmdb_on=False, tvmaze_on=True)
    assert episode(env, 15, 1)["title"] == "Icelandic Volcano"
    report = top_gear_report(env)
    assert report["counts"]["filled_tvmaze"] > 0
    assert all("TMDB isn't set up" in r["explanation"] for r in report["not_filled"])


def test_report_page_names_sources_and_credits_tvmaze():
    env = Env(tvmaze_on=True)
    env.get(TOP_GEAR)
    page = env.get("/report").get_data(as_text=True)
    assert "gaps filled from TVmaze" in page and "Filled from TMDB and TVmaze" in page
    assert "<a href='https://www.tvmaze.com/episodes/" in page and "CC BY-SA" in page
    assert "Why TMDB and TVmaze didn&#x27;t fill it" in page or "Why TMDB and TVmaze didn't fill it" in page
    summary = env.get("/report.json").get_json()["summary"]
    assert "from TVmaze" in summary["tvdb"]
    assert "tmdbtestkey" not in page


def test_report_page_without_tvmaze_is_unchanged():
    env = Env()
    env.get(TOP_GEAR)
    page = env.get("/report").get_data(as_text=True)
    assert "TVmaze" not in page


def test_saved_040_entry_still_renders():
    from episodarr.report_page import render
    old = {"show": "Top Gear", "tvdb_id": 74608, "problem": None, "updated": 1, "refused_seasons": [], "not_filled": [],
           "fills": [{"episode": "S15E01", "sonarr_title": "Episode 1", "filled": ["title"], "new_title": "X",
                      "explanation": "Got a title from TMDB's S15E01.", "season_explanation": "Season trusted."}],
           "counts": {"episodes": 10, "complete": 9, "gaps": 1, "filled": 1, "not_filled": 0, "refused_seasons": 0,
                      "worth_a_look": 0, "normal": 0}}
    page = render([old], True, True)
    assert "1 gap filled from TMDB" in page and "<td>TMDB</td>" in page


def test_every_tvmaze_state_has_a_sentence():
    from episodarr.airdate import Why
    from episodarr.report import Backup, _tvmaze_text
    tmdb = Why("tmdb_none_near", "x", date="2015-06-28")
    assert _tvmaze_text(1, tmdb, Backup("not_on_tvmaze")) == "This show isn't on TVmaze either."
    assert _tvmaze_text(1, tmdb, Backup("unreachable")) == "TVmaze couldn't be reached this time."
    assert _tvmaze_text(1, tmdb, Backup("off")) == ""
    assert _tvmaze_text(1, tmdb, None) == ""


def _checked(why):
    from episodarr.airdate import MatchResult
    from episodarr.report import Backup
    return Backup("checked", MatchResult(unmatched={1: why}))


def test_identical_reason_is_said_once():
    from episodarr.airdate import Why
    from episodarr.report import _tvmaze_text
    tmdb = Why("neighbour_no_match", "x", neighbour="S01E03")
    assert _tvmaze_text(1, tmdb, _checked(Why("neighbour_no_match", "y", neighbour="S01E03"))) \
        == "The same goes for TVmaze."


def test_different_reasons_are_both_said():
    from episodarr.airdate import Why
    from episodarr.report import _tvmaze_text
    tmdb = Why("neighbour_no_match", "x", neighbour="S01E03")
    other_neighbour = _tvmaze_text(1, tmdb, _checked(Why("neighbour_no_match", "y", neighbour="S01E05")))
    assert other_neighbour.startswith("As for TVmaze: The episode next to it (S01E05) has no TVmaze match")
    other_kind = _tvmaze_text(1, tmdb, _checked(Why("tmdb_none_near", "y", date="2016-07-16")))
    assert other_kind.startswith("As for TVmaze: TVmaze has no episode within a day of 16 July 2016")


def test_season_reasons_are_never_merged():
    from episodarr.airdate import MatchResult, SeasonVerdict, Why
    from episodarr.report import Backup, _tvmaze_text
    why = Why("season_untrusted", "x", season=10)
    verdict = SeasonVerdict(season=10, trusted=False, check="title", reason="r", compared=7, agreed=3, candidates=7)
    text = _tvmaze_text(1, why, Backup("checked", MatchResult(seasons={10: verdict}, unmatched={1: why})))
    assert text.startswith("As for TVmaze: TVmaze wasn't used for season 10. TVmaze and Sonarr disagree on 4 of the 7")


def test_health_json_has_tvmaze_and_stays_200_when_it_is_down():
    env = Env(tvmaze_on=True)
    env.tvmaze_http.down = True
    resp = env.get("/health.json")
    assert resp.status_code == 200 and resp.get_json()["tvmaze"]["state"] == "unreachable"


def test_worth_a_look_end_to_end_shows_tvmaze_titles():
    # Top Gear S22E01 to E07: TVmaze lists real titles on their dates, held back by the neighbour check.
    env = Env(tvmaze_on=True)
    report = top_gear_report(env)
    worth = [r for r in report["not_filled"] if r["group"] == "worth a look"]
    assert [r["episode"] for r in worth] == [f"S22E0{n}" for n in range(1, 8)]
    assert worth[0]["site_titles"][0]["title"] == "Race Across St. Petersburg"
    assert worth[0]["site_titles"][0]["url"].startswith("https://www.tvmaze.com/episodes/")
    page = env.get("/report").get_data(as_text=True)
    assert "Worth a look</h2>" in page and "Race Across St. Petersburg\u201d</a> on 25 January 2015" in page
