"""What the /health page reports. Never includes a key."""
from __future__ import annotations

from typing import Callable

from . import __version__
from .config import Settings
from .sonarr import NotSonarrV4, SonarrClient, SonarrKeyRejected, SonarrUnreachable

TMDB_OFF = "off (no TMDB_API_KEY set, so no gap-filling and no TMDB pictures)"


def sonarr_state(client: SonarrClient) -> dict:
    try:
        status = client.status()
    except SonarrKeyRejected:
        return {"state": "key rejected", "detail": "Check SONARR_API_KEY."}
    except NotSonarrV4 as exc:
        return {"state": "not Sonarr v4", "detail": str(exc)}
    except SonarrUnreachable as exc:
        return {"state": "unreachable", "detail": str(exc)}
    return {"state": "ok", "version": status["version"]}


def health(settings: Settings, sonarr: SonarrClient, tmdb_check: Callable[[], dict] | None = None) -> dict:
    """tmdb_check returns a dict like {"state": "ok"} or {"state": "key rejected"}."""
    if not settings.tmdb_enabled:
        tmdb = {"state": TMDB_OFF}
    elif tmdb_check is None:
        tmdb = {"state": "not checked"}
    else:
        tmdb = tmdb_check()
    sonarr_info = sonarr_state(sonarr)
    ok = sonarr_info["state"] == "ok" and tmdb["state"] in ("ok", TMDB_OFF)
    return {
        "status": "ok" if ok else "problem",
        "version": __version__,
        "sonarr": {"url": settings.sonarr_url, **sonarr_info},
        "tmdb": tmdb,
    }
