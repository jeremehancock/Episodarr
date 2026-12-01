"""Things people's installs depend on. Changing any of these breaks existing setups.

Plex stores the provider's identifier and the item keys it was given, so a new identifier or key format
would make everyone re-add the provider or rematch their TV library. Compose files name the settings and
the port. If one of these tests fails, the change needs a migration plan, not a new expected value.
"""
from pathlib import Path

from episodarr import provider
from episodarr.config import DEFAULT_PORT

SETTINGS = ["SONARR_URL", "SONARR_API_KEY", "TMDB_API_KEY", "TVMAZE_ENABLED", "LOG_LEVEL", "PORT", "CACHE_DIR"]
ROOT = Path(__file__).resolve().parent.parent


def test_provider_identifier_never_changes():
    assert provider.IDENTIFIER == "tv.plex.agents.custom.episodarr"


def test_item_keys_never_change():
    assert provider.show_key(74608) == "tvdb-74608"
    assert provider.season_key(74608, 10) == "tvdb-74608-s10"
    assert provider.episode_key(74608, {"tvdbId": 5089331, "seasonNumber": 10, "episodeNumber": 1}) \
        == "tvdb-74608-e5089331"
    assert provider.episode_key(74608, {"tvdbId": 0, "seasonNumber": 10, "episodeNumber": 1}) == "tvdb-74608-s10e1"


def test_default_port_never_changes():
    assert DEFAULT_PORT == 8790


def test_setting_names_never_change():
    config = (ROOT / "episodarr" / "config.py").read_text()
    start = (ROOT / "episodarr" / "__main__.py").read_text()
    for name in SETTINGS:
        assert f'"{name}"' in config, name
    for name in ("PUID", "PGID"):
        assert f'"{name}"' in start, name
