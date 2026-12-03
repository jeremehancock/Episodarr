import json

import pytest

from conftest import TEST_KEY, TEST_URL, FakeSonarr, FakeTmdb, FakeTvmaze
from episodarr.config import load_settings
from episodarr.provider import IDENTIFIER, create_app
from episodarr.report import ReportStore
from episodarr.sonarr import SonarrClient
from episodarr.tmdb import Cache, TmdbClient
from episodarr.tvmaze import TvmazeClient

TMDB_KEY = "tmdbtestkey000111222333444555666"
ENV = {"SONARR_URL": TEST_URL, "SONARR_API_KEY": TEST_KEY, "TMDB_API_KEY": TMDB_KEY}


class Env:
    def __init__(self, tmdb_on=True, tvmaze_on=False, reports=None):
        self.sonarr_http, self.tmdb_http, self.tvmaze_http = FakeSonarr(), FakeTmdb(), FakeTvmaze()
        settings = load_settings(ENV if tmdb_on else {k: v for k, v in ENV.items() if k != "TMDB_API_KEY"})
        sonarr = SonarrClient(TEST_URL, TEST_KEY, http=self.sonarr_http)
        tmdb = TmdbClient(TMDB_KEY, Cache(":memory:"), http=self.tmdb_http, sleep=lambda s: None) if tmdb_on else None
        tvmaze = (TvmazeClient(Cache(":memory:"), http=self.tvmaze_http, sleep=lambda s: None, spacing=0)
                  if tvmaze_on else None)
        self.reports = reports or ReportStore()
        self.client = create_app(settings, sonarr, tmdb, self.reports, tvmaze=tvmaze).test_client()

    def get(self, path, **kw):
        return self.client.get(path, **kw)

    def match(self, body):
        return self.client.post("/library/metadata/matches", json=body)


@pytest.fixture
def env():
    return Env()


def items(resp):
    return resp.get_json()["MediaContainer"]["Metadata"]


def test_description(env):
    body = env.get("/").get_json()["MediaProvider"]
    assert body["identifier"] == IDENTIFIER and body["identifier"].startswith("tv.plex.agents.custom.")
    assert {t["type"] for t in body["Types"]} == {2, 3, 4}
    assert {f["type"] for f in body["Feature"]} == {"metadata", "match"}


def test_show_match_by_folder(env):
    resp = env.match({"type": 2, "title": "Top Gear", "filename": "Top Gear/Season 10/Top Gear - S10E01.mkv"})
    (show,) = items(resp)
    assert show["ratingKey"] == "tvdb-74608" and show["guid"] == f"{IDENTIFIER}://show/tvdb-74608"
    assert {"id": "tvdb://74608"} in show["Guid"] and {"id": "tmdb://45"} in show["Guid"]
    assert "Role" not in show and "Genre" not in show  # left for Plex Series


@pytest.mark.parametrize("kind", [1, 8, 9, 10, 13, "1", "movie"])
def test_non_tv_match_is_refused_with_an_error(env, kind, caplog):
    """A movie or music library using Episodarr gets an error, so Plex keeps what it has."""
    resp = env.match({"type": kind, "title": "Top Gear", "filename": "Top Gear (2002)/Top Gear.mkv"})
    assert resp.status_code == 503
    assert "TV libraries only" in resp.get_json()["error"]
    assert "TV libraries only" in caplog.text
    assert env.sonarr_http.calls == []  # never even looks the title up


def test_match_without_a_type_is_still_no_match(env):
    resp = env.match({"title": "Top Gear"})
    assert resp.status_code == 200 and items(resp) == []


def test_show_sonarr_doesnt_manage_is_no_match(env):
    resp = env.match({"type": 2, "title": "Nothing Like This", "filename": "Nothing Like This/Season 1/x.mkv"})
    assert resp.status_code == 200 and items(resp) == []


def test_season_match_includes_episodes_numbered_like_sonarr(env):
    resp = env.match({"type": 3, "parentTitle": "Deadliest Catch", "index": 10, "includeChildren": 1,
                      "filename": "Deadliest Catch/Season 10/Deadliest Catch - S10E11.mkv"})
    (season,) = items(resp)
    assert season["index"] == 10 and isinstance(season["Children"], dict)
    kids = season["Children"]["Metadata"]
    assert season["Children"]["size"] == len(kids)
    e11 = next(k for k in kids if k["index"] == 11)
    assert e11["title"] == "Blonde Ambition" and e11["parentIndex"] == 10
    assert e11["originallyAvailableAt"] == "2014-07-01"


def test_ids_are_the_same_after_a_restart():
    first = items(Env().get("/library/metadata/tvdb-74608-s10?includeChildren=1"))[0]
    second = items(Env().get("/library/metadata/tvdb-74608-s10?includeChildren=1"))[0]
    assert [k["ratingKey"] for k in first["Children"]["Metadata"]] == [k["ratingKey"] for k in second["Children"]["Metadata"]]


def test_episode_details_by_key(env):
    kids = items(env.get("/library/metadata/tvdb-74608-s10/children"))
    one = items(env.get(f"/library/metadata/{kids[0]['ratingKey']}"))[0]
    assert one["ratingKey"] == kids[0]["ratingKey"] and one["type"] == "episode"
    assert one["grandparentRatingKey"] == "tvdb-74608"


def test_every_episode_has_title_summary_field_and_date(env):
    for ep in items(env.get("/library/metadata/tvdb-74608/grandchildren?X-Plex-Container-Size=1000")):
        assert ep["title"] and "summary" in ep


def test_last_week_tonight_placeholder_filled(env):
    eps = items(env.get("/library/metadata/tvdb-278518/grandchildren?X-Plex-Container-Size=1000"))
    assert sum(e["title"].startswith("Episode ") and e["title"][8:].isdigit() for e in eps if e["parentIndex"] > 0) < 10


def test_top_gear_keeps_episode_n(env):
    eps = items(env.get("/library/metadata/tvdb-74608-s10/children"))
    assert eps[0]["title"] == "Episode 1"


def test_paging(env):
    url = "/library/metadata/tvdb-278518/grandchildren"
    first = env.get(url + "?X-Plex-Container-Start=0&X-Plex-Container-Size=20").get_json()["MediaContainer"]
    second = env.get(url, headers={"X-Plex-Container-Start": "20", "X-Plex-Container-Size": "20"}).get_json()["MediaContainer"]
    count = env.get(url + "?X-Plex-Container-Size=0").get_json()["MediaContainer"]
    assert first["size"] == 20 and second["size"] == 20
    assert first["totalSize"] == second["totalSize"] == count["totalSize"] and count["size"] == 0
    assert first["Metadata"][0]["ratingKey"] != second["Metadata"][0]["ratingKey"]


def test_default_page_is_20(env):
    assert env.get("/library/metadata/tvdb-278518/grandchildren").get_json()["MediaContainer"]["size"] == 20


def test_show_children_are_seasons(env):
    seasons = items(env.get("/library/metadata/tvdb-79168/children"))  # Friends
    assert [s["index"] for s in seasons][:3] == [0, 1, 2] and seasons[1]["title"] == "Season 1"


def test_unknown_id_is_404(env):
    assert env.get("/library/metadata/nonsense").status_code == 404
    assert env.get("/library/metadata/tvdb-1").status_code == 404


def test_sonarr_down_is_503(env):
    env.sonarr_http.down = True
    assert env.get("/library/metadata/tvdb-74608").status_code == 503
    assert env.match({"type": 2, "title": "Top Gear"}).status_code == 503


def test_tmdb_down_top_gear_is_503_friends_is_served():
    e = Env()
    e.tmdb_http.down = True
    assert e.get("/library/metadata/tvdb-74608").status_code == 503  # Top Gear needs TMDB
    assert e.get("/library/metadata/tvdb-79168").status_code == 200  # Friends doesn't


def test_arrested_development_fetches_no_episode_lists(env):
    env.get("/library/metadata/tvdb-72173?includeChildren=1")
    assert not [c for c in env.tmdb_http.calls if "/season/" in c]


def test_images_default_is_thetvdb(env):
    pics = env.get("/library/metadata/tvdb-79168/images").get_json()["MediaContainer"]["Image"]
    assert pics[0]["type"] == "coverPoster" and "thetvdb.com" in pics[0]["url"]
    assert all(p["url"].startswith(("https://artworks.thetvdb.com/", "https://image.tmdb.org/")) for p in pics)


def test_season_poster(env):
    season = items(env.get("/library/metadata/tvdb-74608-s1"))[0]
    assert "thetvdb.com" in season["thumb"]


def test_works_without_tmdb():
    e = Env(tmdb_on=False)
    eps = items(e.get("/library/metadata/tvdb-278518-s8/children"))
    assert eps and all(ep["title"] for ep in eps)


def test_report_search_through_the_web_page(env):
    env.get("/library/metadata/tvdb-278518?includeChildren=1")  # Last Week Tonight
    env.get("/library/metadata/tvdb-74608?includeChildren=1")  # Top Gear
    page = env.get("/report?q=top+gear").get_data(as_text=True)
    assert "1 show matches \u201ctop gear\u201d." in page and "<details open><summary>Top Gear" in page
    listed = page.split("</div>", 1)[1].split("How to read this")[0]
    assert "Last Week Tonight" not in listed
    assert "Nothing in the report matches" in env.get("/report?q=xyz").get_data(as_text=True)
    assert "<script" not in page
    whole = env.get("/report").get_data(as_text=True)
    assert "Last Week Tonight" in whole and "class='found'" not in whole


def test_report_page_after_a_refresh(env):
    env.get("/library/metadata/tvdb-278518?includeChildren=1")
    assert "Last Week Tonight" in env.get("/report").get_data(as_text=True)
    assert env.get("/report.json").get_json()["shows"][0]["counts"]["filled"] > 0


def test_health_page_has_no_keys(env):
    for path, headers in (("/health", {}), ("/health", BROWSER), ("/health.json", BROWSER)):
        text = env.get(path, headers=headers).get_data(as_text=True)
        assert TEST_KEY not in text and TMDB_KEY not in text


BROWSER = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}


def test_health_browser_gets_the_page_programs_get_json(env):
    page = env.get("/health", headers=BROWSER)
    assert page.status_code == 200 and page.mimetype == "text/html" and "Everything is working." in page.get_data(as_text=True)
    for headers in ({}, {"Accept": "*/*"}, {"Accept": "application/json"}):
        resp = env.get("/health", headers=headers)
        assert resp.mimetype == "application/json" and resp.get_json()["status"] == "ok"
    resp = env.get("/health.json", headers=BROWSER)
    assert resp.mimetype == "application/json" and resp.get_json()["status"] == "ok"


def test_health_is_503_in_every_form_when_sonarr_is_down(env):
    env.sonarr_http.down = True
    for path, headers in (("/health", {}), ("/health", BROWSER), ("/health.json", BROWSER)):
        assert env.get(path, headers=headers).status_code == 503


def test_health_page_shows_the_report_answer(env):
    assert "No show has been checked yet" in env.get("/health", headers=BROWSER).get_data(as_text=True)
    env.get("/library/metadata/tvdb-74608?includeChildren=1")
    assert "Nothing needs your attention" in env.get("/health", headers=BROWSER).get_data(as_text=True)


def test_start_up_refuses_missing_key(capsys):
    from episodarr.app import build
    with pytest.raises(SystemExit):
        build({"SONARR_URL": "http://x:8989"})
    assert "SONARR_API_KEY is not set" in capsys.readouterr().err


def test_check_command(monkeypatch, capsys, tmp_path):
    from episodarr.__main__ import main
    monkeypatch.delenv("SONARR_URL", raising=False)
    monkeypatch.delenv("SONARR_API_KEY", raising=False)
    monkeypatch.setenv("CACHE_DIR", str(tmp_path / "data"))
    assert main(["episodarr", "check"]) == 1
    assert "SONARR_URL is not set" in capsys.readouterr().err
    monkeypatch.setenv("SONARR_URL", "http://x:8989")
    monkeypatch.setenv("SONARR_API_KEY", "k")
    assert main(["episodarr", "check"]) == 0
    assert list((tmp_path / "data").iterdir()) == []  # its write test leaves nothing behind


def test_check_refuses_a_data_folder_it_cannot_write(monkeypatch, capsys, tmp_path):
    """A fresh install whose data folder Docker created owned by root."""
    from episodarr.__main__ import main
    locked = tmp_path / "data"
    locked.mkdir()
    locked.chmod(0o555)
    monkeypatch.setenv("SONARR_URL", "http://x:8989")
    monkeypatch.setenv("SONARR_API_KEY", "k")
    monkeypatch.setenv("CACHE_DIR", str(locked))
    try:
        assert main(["episodarr", "check"]) == 1
    finally:
        locked.chmod(0o755)
    err = capsys.readouterr().err
    assert "can't write to its data folder" in err and "PUID and PGID" in err


def test_season_images_offer_tmdb_posters_after_thetvdb(env):
    pics = env.get("/library/metadata/tvdb-74608-s1/images").get_json()["MediaContainer"]["Image"]
    assert "thetvdb.com" in pics[0]["url"]
    assert [p["url"] for p in pics[1:]] == ["https://image.tmdb.org/t/p/original/season1-a.jpg",
                                             "https://image.tmdb.org/t/p/original/season1-b.jpg"]


def test_season_images_without_tmdb():
    pics = Env(tmdb_on=False).get("/library/metadata/tvdb-74608-s1/images").get_json()["MediaContainer"]["Image"]
    assert len(pics) == 1 and "thetvdb.com" in pics[0]["url"]


def test_season_images_survive_tmdb_down(env):
    env.get("/library/metadata/tvdb-79168")  # Friends loads fine
    env.tmdb_http.down = True
    pics = env.get("/library/metadata/tvdb-79168-s1/images").get_json()["MediaContainer"]["Image"]
    assert len(pics) == 1


def test_exec_commands_switch_from_root_to_puid():
    """docker exec runs as root; files must belong to PUID:PGID like the data folder."""
    from episodarr.__main__ import run_as_owner
    calls = []
    run_as_owner({"PUID": "1001", "PGID": "1002"}, getuid=lambda: 0, setgid=lambda g: calls.append(("gid", g)),
                 setuid=lambda u: calls.append(("uid", u)), setgroups=lambda g: calls.append(("groups", g)))
    assert calls == [("groups", []), ("gid", 1002), ("uid", 1001)]  # groups and gid first, uid last


def test_exec_commands_default_owner_and_not_root(monkeypatch):
    from episodarr.__main__ import run_as_owner
    calls = []
    record = dict(setgid=lambda g: calls.append(g), setuid=lambda u: calls.append(u), setgroups=lambda g: None)
    run_as_owner({}, getuid=lambda: 0, **record)
    assert calls == [1000, 1000]
    calls.clear()
    run_as_owner({"PUID": "1001"}, getuid=lambda: 1000, **record)  # already a normal user: nothing to do
    assert calls == []
    with pytest.raises(SystemExit):
        run_as_owner({"PUID": "0"}, getuid=lambda: 0, **record)
    with pytest.raises(SystemExit):
        run_as_owner({"PUID": "abc"}, getuid=lambda: 0, **record)


def test_tmdb_down_is_a_problem_on_the_report_until_the_next_good_check():
    e = Env()
    e.tmdb_http.down = True
    assert e.get("/library/metadata/tvdb-74608").status_code == 503  # unchanged for Plex
    (top_gear,) = [r for r in e.reports.all() if r["tvdb_id"] == 74608]
    assert top_gear["problem"].startswith("TMDB couldn't be reached. Plex was told to try again later")
    e.tmdb_http.down = False
    assert e.get("/library/metadata/tvdb-74608").status_code == 200
    (top_gear,) = [r for r in e.reports.all() if r["tvdb_id"] == 74608]
    assert top_gear["problem"] is None and top_gear["counts"]["filled"] > 0


def test_rejected_key_is_a_problem_on_the_report():
    e = Env()
    e.tmdb_http.status = 401
    e.get("/library/metadata/tvdb-74608")
    (top_gear,) = e.reports.all()
    assert "rejected the API key" in top_gear["problem"]


def test_problem_keeps_the_last_good_fills():
    e = Env()
    e.get("/library/metadata/tvdb-74608?includeChildren=1")
    filled = e.reports.all()[0]["counts"]["filled"]
    e.reports.problem("Top Gear", 74608, "TMDB couldn't be reached. The show was served from Sonarr's data alone.")
    (top_gear,) = e.reports.all()
    assert top_gear["problem"] and top_gear["counts"]["filled"] == filled


# ------------------------------------------------------------ the report page

def test_report_page_answers_first_and_groups_items(env):
    env.get("/library/metadata/tvdb-74608?includeChildren=1")  # Top Gear: placeholders no site has a title for
    page = env.get("/report").get_data(as_text=True)
    assert page.index("came complete from TheTVDB") < page.index("Nothing needs your attention.")
    assert page.index("Nothing needs your attention.") < page.index("Shows with gaps on TheTVDB</h2>")
    assert "Worth a look</h2>" not in page  # TMDB lists no real title for any of them
    assert "Seasons where TMDB wasn't used" in page and "Season 3 kept Sonarr&#x27;s data." in page
    assert "Empty on TheTVDB" in page and "Why TMDB didn't fill it" in page
    assert "Missing on TheTVDB" not in page  # only the worth a look table says missing: a site has the title
    assert "episode data report" in page and "TMDB is only a backup" in page and "How to read this" in page
    assert "<script" not in page


def test_report_page_with_nothing_yet(env):
    assert "No show has been checked yet" in env.get("/report").get_data(as_text=True)


def test_report_page_without_tmdb():
    assert "TMDB isn&#x27;t set up" in Env(tmdb_on=False).get("/report").get_data(as_text=True)


def test_report_page_shows_a_problem_first():
    e = Env()
    e.tmdb_http.down = True
    e.get("/library/metadata/tvdb-74608")
    page = e.get("/report").get_data(as_text=True)
    assert "1 problem needs your attention." in page and "TMDB couldn&#x27;t be reached" in page


def test_report_json_has_summary_groups_and_old_fields(env):
    env.get("/library/metadata/tvdb-74608?includeChildren=1")
    body = env.get("/report.json").get_json()
    assert body["summary"]["status"] != "problem"
    row = body["shows"][0]["not_filled"][0]
    assert {"episode", "sonarr_title", "why", "group", "explanation", "missing"} <= set(row)


def test_report_never_shows_a_key(env):
    env.get("/library/metadata/tvdb-74608?includeChildren=1")
    env.tmdb_http.down = True
    env.get("/library/metadata/tvdb-79168")
    for path in ("/report", "/report.json"):
        text = env.get(path).get_data(as_text=True)
        assert TEST_KEY not in text and TMDB_KEY not in text


def test_shows_gone_from_sonarr_drop_off_the_report(env):
    env.reports.save({"show": "Gone Show", "tvdb_id": 1, "fills": [], "counts": {}})
    assert "Gone Show" not in env.get("/report").get_data(as_text=True)


def test_report_kept_when_sonarr_is_down(env):
    env.reports.save({"show": "Kept Show", "tvdb_id": 1, "fills": [], "counts": {}})
    env.sonarr_http.down = True
    assert "Kept Show" in env.get("/report").get_data(as_text=True)


# ------------------------------------------------------------ every refreshed show is on the report

def _entry(e, tvdb_id):
    (entry,) = [r for r in e.get("/report.json").get_json()["shows"] if r["tvdb_id"] == tvdb_id]
    return entry


def test_complete_show_is_on_the_report_without_fetching_episode_lists(env):
    before = env.get("/library/metadata/tvdb-72173?includeChildren=1").get_json()  # Arrested Development
    entry = _entry(env, 72173)
    c = entry["counts"]
    assert c["episodes"] > 0 and c["complete"] == c["episodes"] and c["gaps"] == 0
    assert not any("/season/" in p and not p.endswith("/images") for p in env.tmdb_http.calls)
    assert "Arrested Development" in env.get("/report").get_data(as_text=True)
    assert before["MediaContainer"]["Metadata"]  # Plex still gets the show


def test_no_tmdb_key_still_lists_the_gaps():
    e = Env(tmdb_on=False)
    e.get("/library/metadata/tvdb-74608?includeChildren=1")
    entry = _entry(e, 74608)
    assert entry["counts"]["gaps"] > 0 and entry["counts"]["worth_a_look"] == 0  # no site checked, so no title
    assert all(r["kind"] == "tmdb_off" and "TMDB isn't set up" in r["explanation"] for r in entry["not_filled"])


def test_show_not_on_tmdb_lists_the_gaps():
    e = Env()
    real_get = e.tmdb_http.get

    def no_deadliest_catch(url, headers, timeout):
        return (404, {"status_message": "not found"}) if "/tv/2612" in url else real_get(url, headers, timeout)

    e.tmdb_http.get = no_deadliest_catch
    plain = Env(tmdb_on=False).get("/library/metadata/tvdb-78957?includeChildren=1").get_json()
    assert e.get("/library/metadata/tvdb-78957?includeChildren=1").get_json() == plain  # Plex gets Sonarr's data
    entry = _entry(e, 78957)
    assert entry["not_filled"] and all(r["kind"] == "not_on_tmdb" for r in entry["not_filled"])


def test_tmdb_failure_for_a_pictures_only_show_stays_a_problem(monkeypatch):
    import episodarr.shows
    monkeypatch.setattr(episodarr.shows, "need_for", lambda eps, series=None: "optional")  # only pictures missing
    e = Env()
    e.tmdb_http.down = True
    assert e.get("/library/metadata/tvdb-72173").status_code == 200  # served from Sonarr's data
    entry = _entry(e, 72173)
    assert entry["problem"].startswith("TMDB couldn't be reached")  # not replaced by a plain entry


def test_report_page_folds_complete_shows_at_the_end(env):
    env.get("/library/metadata/tvdb-72173?includeChildren=1")  # Arrested Development, nothing missing
    env.get("/library/metadata/tvdb-74608?includeChildren=1")  # Top Gear, gaps
    page = env.get("/report").get_data(as_text=True)
    assert page.index("Shows with gaps on TheTVDB") < page.index("Complete from TheTVDB (1 show)")
    assert page.index("Complete from TheTVDB (1 show)") < page.index("Arrested Development")
    assert "<script" not in page and TEST_KEY not in page and TMDB_KEY not in page


def test_report_page_skips_seasons_saved_by_an_older_version(env):
    env.reports.save({"show": "Top Gear", "tvdb_id": 74608, "fills": [], "not_filled": [], "counts": {"filled": 0},
                      "refused_seasons": [{"season": 14, "group": "normal",
                                           "explanation": "No episode in this season matched a TMDB episode by date"}]})
    page = env.get("/report").get_data(as_text=True)
    assert "Top Gear" in page and "No episode in this season matched" not in page


def test_complete_shows_are_tagged_complete_not_normal():
    env = Env()
    env.get("/library/metadata/tvdb-72173")  # Arrested Development: nothing missing
    page = env.get("/report").get_data(as_text=True)
    assert "<h2><span class='tag normal'>Complete</span> Complete from TheTVDB</h2>" in page
    assert "<strong>Complete</strong>: TheTVDB had everything" in page


def test_favicon_is_served_and_linked(env):
    icon = env.get("/favicon.svg")
    assert icon.status_code == 200 and icon.mimetype == "image/svg+xml"
    assert icon.get_data(as_text=True).lstrip().startswith("<svg")
    link = "<link rel='icon' type='image/svg+xml' href='favicon.svg'>"  # relative, like the pages' other links
    for path, headers in (("/report", {}), ("/health", BROWSER)):
        assert link in env.get(path, headers=headers).get_data(as_text=True)


def test_show_added_to_sonarr_after_the_list_was_read_matches(env, monkeypatch):
    import conftest
    import episodarr.sonarr
    real_load = conftest.load
    body = {"type": 2, "title": "Brand New Show", "filename": "Brand New Show/Season 1/Brand New Show - S01E01.mkv"}
    assert items(env.match(body)) == []  # not in Sonarr yet

    def with_new_show(*parts):
        data = real_load(*parts)
        if parts == ("sonarr", "series.json"):
            data = data + [{**data[0], "id": 999001, "tvdbId": 999001, "title": "Brand New Show", "year": 2026,
                            "path": "/tv/Brand New Show", "titleSlug": "brand-new-show", "tmdbId": 0}]
        return data

    monkeypatch.setattr(conftest, "load", with_new_show)  # the owner adds it to Sonarr
    assert items(env.match(body)) == []  # within a minute of the last re-check: the saved list is used
    monkeypatch.setattr(episodarr.sonarr, "SERIES_RECHECK", 0)  # a minute later
    (show,) = items(env.match(body))
    assert show["ratingKey"] == "tvdb-999001"


def test_unknown_folders_reread_the_series_list_at_most_once_a_minute(env):
    for n in range(10):
        env.match({"type": 2, "title": f"Not In Sonarr {n}", "filename": f"Not In Sonarr {n}/S01E01.mkv"})
    assert sum("/api/v3/series" in c for c in env.sonarr_http.calls) == 2  # the first read and one re-check


def test_requests_logged_at_debug_without_the_query(env, caplog):
    import logging
    with caplog.at_level(logging.DEBUG, logger="episodarr.provider"):
        env.get("/library/metadata/tvdb-74608?X-Plex-Token=secret123")
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("request:")]
    assert lines == ["request: GET /library/metadata/tvdb-74608"]
    assert "secret123" not in caplog.text
