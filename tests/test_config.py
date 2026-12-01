import logging

import pytest

from episodarr.config import ConfigError, RedactingFilter, Settings, load_settings, redact

GOOD = {"SONARR_URL": "http://192.168.1.50:8989/", "SONARR_API_KEY": "abc123sonarrkeyvalue"}


def test_minimal_settings_and_defaults():
    s = load_settings(GOOD)
    assert s.sonarr_url == "http://192.168.1.50:8989"  # trailing slash removed
    assert s.sonarr_api_key == "abc123sonarrkeyvalue"
    assert s.tmdb_api_key is None and not s.tmdb_enabled
    assert s.port == 8790 and s.log_level == "info"


def test_all_settings():
    s = load_settings({**GOOD, "TMDB_API_KEY": " tmdbkey ", "PORT": "9000", "LOG_LEVEL": "DEBUG"})
    assert s.tmdb_api_key == "tmdbkey" and s.tmdb_enabled
    assert s.port == 9000 and s.log_level == "debug"


def test_blank_tmdb_key_means_off():
    assert not load_settings({**GOOD, "TMDB_API_KEY": "  "}).tmdb_enabled


@pytest.mark.parametrize(
    "env, words",
    [
        ({"SONARR_API_KEY": "x"}, "SONARR_URL is not set"),
        ({"SONARR_URL": "sonarr:8989", "SONARR_API_KEY": "x"}, "must start with http://"),
        ({"SONARR_URL": "http://x:8989"}, "SONARR_API_KEY is not set. Copy it from Sonarr > Settings > General > API Key."),
        ({**GOOD, "PORT": "eighty"}, "PORT must be a number"),
        ({**GOOD, "PORT": "70000"}, "PORT must be a number"),
        ({**GOOD, "LOG_LEVEL": "loud"}, "LOG_LEVEL must be one of"),
    ],
)
def test_plain_words_errors(env, words):
    with pytest.raises(ConfigError) as err:
        load_settings(env)
    assert words in str(err.value)


def test_repr_never_shows_keys():
    s = load_settings({**GOOD, "TMDB_API_KEY": "tmdbsecret123"})
    text = repr(s) + str(s)
    assert "abc123sonarrkeyvalue" not in text and "tmdbsecret123" not in text


def test_redact_hides_keys_and_tmdb_addresses():
    line = "GET https://api.themoviedb.org/3/tv/45?language=en-US&api_key=tmdbsecret123 key=abc123sonarrkeyvalue"
    out = redact(line, ["abc123sonarrkeyvalue"])
    assert "tmdbsecret123" not in out and "abc123sonarrkeyvalue" not in out
    assert "api_key=<hidden>" in out


def test_logging_filter_scrubs_every_line(caplog):
    log = logging.getLogger("episodarr.test")
    log.addFilter(RedactingFilter(["abc123sonarrkeyvalue", "tmdbsecret123"]))
    with caplog.at_level(logging.INFO, logger="episodarr.test"):
        log.info("calling %s with %s", "https://x/?api_key=tmdbsecret123", "abc123sonarrkeyvalue")
    assert "tmdbsecret123" not in caplog.text and "abc123sonarrkeyvalue" not in caplog.text


def test_tvmaze_on_by_default():
    assert load_settings(GOOD).tvmaze_enabled


@pytest.mark.parametrize("value, on", [("true", True), ("TRUE", True), ("false", False), (" False ", False), ("", True)])
def test_tvmaze_setting(value, on):
    assert load_settings({**GOOD, "TVMAZE_ENABLED": value}).tvmaze_enabled is on


def test_tvmaze_mistyped():
    with pytest.raises(ConfigError) as err:
        load_settings({**GOOD, "TVMAZE_ENABLED": "no"})
    assert str(err.value) == "TVMAZE_ENABLED must be true or false (it is 'no')."
