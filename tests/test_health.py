import json

from conftest import TEST_KEY, TEST_URL, FakeSonarr
from episodarr.config import load_settings
from episodarr.health import TMDB_OFF, health
from episodarr.sonarr import SonarrClient

ENV = {"SONARR_URL": TEST_URL, "SONARR_API_KEY": TEST_KEY}
TMDB_KEY = "tmdbtestkey000111222333444555666"


def run(fake, env=ENV, tmdb_check=None):
    settings = load_settings(env)
    return health(settings, SonarrClient(settings.sonarr_url, settings.sonarr_api_key, http=fake), tmdb_check)


def assert_no_keys(page):
    text = json.dumps(page)
    assert TEST_KEY not in text and TMDB_KEY not in text and "wrongkey" not in text


def test_all_good_without_tmdb():
    page = run(FakeSonarr())
    assert page["status"] == "ok"
    assert page["sonarr"]["state"] == "ok" and page["sonarr"]["version"].startswith("4.")
    assert page["tmdb"]["state"] == TMDB_OFF
    assert_no_keys(page)


def test_all_good_with_tmdb():
    page = run(FakeSonarr(), {**ENV, "TMDB_API_KEY": TMDB_KEY}, lambda: {"state": "ok"})
    assert page["status"] == "ok" and page["tmdb"]["state"] == "ok"
    assert_no_keys(page)


def test_wrong_sonarr_key():
    page = run(FakeSonarr(), {**ENV, "SONARR_API_KEY": "wrongkey123"})
    assert page["status"] == "problem" and page["sonarr"]["state"] == "key rejected"
    assert_no_keys(page)


def test_pointed_at_radarr():
    page = run(FakeSonarr(status={"appName": "Radarr", "version": "5.14.0"}))
    assert page["sonarr"]["state"] == "not Sonarr v4"
    assert "Radarr" in page["sonarr"]["detail"]


def test_sonarr_down():
    fake = FakeSonarr()
    fake.down = True
    page = run(fake)
    assert page["status"] == "problem" and page["sonarr"]["state"] == "unreachable"


def test_tmdb_key_rejected_is_a_problem():
    page = run(FakeSonarr(), {**ENV, "TMDB_API_KEY": TMDB_KEY}, lambda: {"state": "key rejected"})
    assert page["status"] == "problem"
    assert_no_keys(page)


# ------------------------------------------------------------ plain sentences and the page

from episodarr.health_page import render  # noqa: E402

BROWSER = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}


def test_every_state_has_a_plain_sentence():
    assert run(FakeSonarr())["sonarr"]["say"].startswith("Working. Sonarr 4.")
    assert "Check SONARR_API_KEY" in run(FakeSonarr(), {**ENV, "SONARR_API_KEY": "wrongkey123"})["sonarr"]["say"]
    radarr = run(FakeSonarr(status={"appName": "Radarr", "version": "5.14.0"}))["sonarr"]["say"]
    assert "isn't Sonarr v4" in radarr and "Check SONARR_URL" in radarr
    fake = FakeSonarr()
    fake.down = True
    assert "can't reach Sonarr" in run(fake)["sonarr"]["say"]
    assert run(FakeSonarr())["tmdb"]["say"].startswith("Off, because TMDB_API_KEY isn't set")
    for state, words in (("ok", "Working."), ("key rejected", "Check TMDB_API_KEY"), ("unreachable", "can't reach TMDB")):
        page = run(FakeSonarr(), {**ENV, "TMDB_API_KEY": TMDB_KEY}, lambda s=state: {"state": s})
        assert words in page["tmdb"]["say"]
        assert_no_keys(page)


def test_page_all_working_is_green():
    html = render(run(FakeSonarr(), {**ENV, "TMDB_API_KEY": TMDB_KEY}, lambda: {"state": "ok"}), "Nothing needs your attention.")
    assert "box normal" in html and "Everything is working." in html
    assert "Nothing needs your attention." in html and "href='report'" in html and "<script" not in html


def test_page_tmdb_off_stays_green():
    html = render(run(FakeSonarr()))
    assert "box normal" in html and "tag off'>Off<" in html and "Off, because TMDB_API_KEY isn&#x27;t set" in html


def test_page_problems_are_red_with_what_to_do():
    html = render(run(FakeSonarr(), {**ENV, "TMDB_API_KEY": TMDB_KEY}, lambda: {"state": "key rejected"}))
    assert "box problem" in html and "Something needs fixing." in html and "Check TMDB_API_KEY" in html
    assert TMDB_KEY not in html and TEST_KEY not in html
    fake = FakeSonarr()
    fake.down = True
    html = render(run(fake))
    assert "box problem" in html and "can&#x27;t reach Sonarr" in html


def run_tvmaze(env=ENV, tvmaze_check=None):
    settings = load_settings(env)
    sonarr = SonarrClient(settings.sonarr_url, settings.sonarr_api_key, http=FakeSonarr())
    return health(settings, sonarr, None, tvmaze_check)


def test_tvmaze_working():
    page = run_tvmaze(tvmaze_check=lambda: {"state": "ok"})
    assert page["tvmaze"]["state"] == "ok" and page["tvmaze"]["say"].startswith("Working.")


def test_tvmaze_down_never_makes_a_problem():
    page = run_tvmaze(tvmaze_check=lambda: {"state": "unreachable", "detail": "TVmaze could not be reached."})
    assert page["status"] == "ok"
    assert "can't reach TVmaze" in page["tvmaze"]["say"]
    from episodarr.health_page import render
    html = render(page)
    assert "Everything is working." in html and "<span class='tag look'>Can't be reached</span>" in html


def test_tvmaze_off():
    page = run_tvmaze(env={**ENV, "TVMAZE_ENABLED": "false"}, tvmaze_check=lambda: {"state": "ok"})
    assert page["tvmaze"]["state"] == "off" and "TVMAZE_ENABLED is false" in page["tvmaze"]["say"]
    from episodarr.health_page import render
    assert "<th>TVmaze</th><td><span class='tag off'>Off</span>" in render(page)
