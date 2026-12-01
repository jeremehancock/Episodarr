"""Settings, read only from environment variables.

Nothing here knows about any particular server, folder or secrets file.
Each person sets these in their own compose file (or a .env file next to it).
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Mapping

DEFAULT_PORT = 8790
DEFAULT_CACHE_DIR = "data"
LOG_LEVELS = ("debug", "info", "warning", "error")


class ConfigError(Exception):
    """A setting is missing or wrong. The message is meant for a person to read."""


@dataclass(frozen=True)
class Settings:
    sonarr_url: str
    sonarr_api_key: str
    tmdb_api_key: str | None = None
    tvmaze_enabled: bool = True
    port: int = DEFAULT_PORT
    log_level: str = "info"
    cache_dir: str = DEFAULT_CACHE_DIR
    test_series_file: str | None = None  # testing only, see load_settings

    @property
    def tmdb_enabled(self) -> bool:
        return bool(self.tmdb_api_key)

    def secrets(self) -> list[str]:
        """Every secret value, so logs and pages can be checked for them."""
        return [s for s in (self.sonarr_api_key, self.tmdb_api_key) if s]

    def __repr__(self) -> str:  # never show keys, even in a debug print
        return (
            f"Settings(sonarr_url={self.sonarr_url!r}, sonarr_api_key=<set>, "
            f"tmdb_api_key={'<set>' if self.tmdb_api_key else None}, tvmaze_enabled={self.tvmaze_enabled}, "
            f"port={self.port}, log_level={self.log_level!r}, cache_dir={self.cache_dir!r})"
        )


def _clean(value: str | None) -> str:
    return (value or "").strip()


def load_settings(env: Mapping[str, str]) -> Settings:
    """Build Settings from an environment mapping (normally os.environ).

    Raises ConfigError with a plain-words message for the first problem found.
    """
    url = _clean(env.get("SONARR_URL"))
    if not url:
        raise ConfigError(
            "SONARR_URL is not set. Set it to your Sonarr address, "
            "for example http://192.168.1.50:8989."
        )
    if not re.match(r"^https?://[^/\s]+", url):
        raise ConfigError(
            f"SONARR_URL must start with http:// or https:// (it is {url!r}), "
            "for example http://192.168.1.50:8989."
        )
    url = url.rstrip("/")

    key = _clean(env.get("SONARR_API_KEY"))
    if not key:
        raise ConfigError(
            "SONARR_API_KEY is not set. Copy it from Sonarr > Settings > General > API Key."
        )

    tmdb = _clean(env.get("TMDB_API_KEY")) or None

    tvmaze_text = _clean(env.get("TVMAZE_ENABLED"))
    if tvmaze_text.lower() not in ("", "true", "false"):
        raise ConfigError(f"TVMAZE_ENABLED must be true or false (it is {tvmaze_text!r}).")
    tvmaze = tvmaze_text.lower() != "false"

    port_text = _clean(env.get("PORT")) or str(DEFAULT_PORT)
    try:
        port = int(port_text)
    except ValueError:
        raise ConfigError(f"PORT must be a number between 1 and 65535 (it is {port_text!r}).") from None
    if not 1 <= port <= 65535:
        raise ConfigError(f"PORT must be a number between 1 and 65535 (it is {port}).")

    level = (_clean(env.get("LOG_LEVEL")) or "info").lower()
    if level not in LOG_LEVELS:
        raise ConfigError(
            f"LOG_LEVEL must be one of {', '.join(LOG_LEVELS)} (it is {level!r})."
        )

    cache_dir = _clean(env.get("CACHE_DIR")) or DEFAULT_CACHE_DIR

    # Testing only: one extra show served from a JSON file as if Sonarr had it
    # ({"series": {...}, "episodes": [...]}, in Sonarr's format). Lets a made-up
    # show be tested in Plex without touching Sonarr. Off unless set.
    test_file = _clean(env.get("EPISODARR_TEST_SERIES")) or None

    return Settings(
        sonarr_url=url, sonarr_api_key=key, tmdb_api_key=tmdb, tvmaze_enabled=tvmaze, port=port, log_level=level, cache_dir=cache_dir,
        test_series_file=test_file,
    )


# ---------------------------------------------------------------- keeping keys out of logs

_KEY_IN_URL = re.compile(r"(?i)(api_?key=)[^&\s\"']+")


def redact(text: str, secrets: list[str]) -> str:
    """Hide secret values and any api_key=... in addresses."""
    text = _KEY_IN_URL.sub(r"\1<hidden>", text)
    for secret in secrets:
        if secret:
            text = text.replace(secret, "<hidden>")
    return text


class RedactingFilter(logging.Filter):
    """A logging filter that removes keys from every log line before it is written."""

    def __init__(self, secrets: list[str]):
        super().__init__()
        self._secrets = list(secrets)

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        record.msg = redact(message, self._secrets)
        record.args = None
        return True
