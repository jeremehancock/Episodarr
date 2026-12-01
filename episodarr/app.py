"""Start-up: read settings, set up logging that hides keys, and build the web app.

gunicorn runs:  episodarr.app:application
"""
from __future__ import annotations

import logging
import os
import sys

from .config import ConfigError, RedactingFilter, load_settings
from .provider import create_app
from .report import ReportStore
from .sonarr import SonarrClient
from .tmdb import Cache, TmdbClient
from .tvmaze import TvmazeClient

log = logging.getLogger("episodarr")


def build(env=None):
    try:
        settings = load_settings(os.environ if env is None else env)
    except ConfigError as exc:
        # Plain words in the container log, then stop.
        print(f"Episodarr cannot start: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1) from None

    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(RedactingFilter(settings.secrets()))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(settings.log_level.upper())
    # requests/urllib3 log full addresses at debug level; keep them quiet.
    logging.getLogger("urllib3").setLevel(logging.WARNING)

    extra = None
    if settings.test_series_file:
        import json

        with open(settings.test_series_file) as handle:
            extra = json.load(handle)
        log.warning("TEST MODE: also serving %r from %s", extra["series"].get("title"), settings.test_series_file)
    sonarr = SonarrClient(settings.sonarr_url, settings.sonarr_api_key, extra=extra)
    tmdb = None
    if settings.tmdb_enabled:
        tmdb = TmdbClient(settings.tmdb_api_key, Cache(os.path.join(settings.cache_dir, "episodarr.sqlite")))
    else:
        log.info("No TMDB_API_KEY set: running without gap-filling and TMDB pictures.")
    tvmaze = None
    if settings.tvmaze_enabled:
        tvmaze = TvmazeClient(Cache(os.path.join(settings.cache_dir, "tvmaze.sqlite")))
    else:
        log.info("TVMAZE_ENABLED=false: TVmaze isn't asked for anything.")
    log.info("Episodarr starting: Sonarr at %s, TMDB %s, TVmaze %s", settings.sonarr_url, "on" if tmdb else "off",
             "on" if tvmaze else "off")
    return create_app(settings, sonarr, tmdb, ReportStore(os.path.join(settings.cache_dir, "report.json")),
                      tvmaze=tvmaze)


def __getattr__(name):
    # Built only when gunicorn asks for it, so importing this module in tests has no side effects.
    if name == "application":
        return build()
    raise AttributeError(name)
