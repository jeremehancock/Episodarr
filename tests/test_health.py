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
