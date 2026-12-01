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
        return {"state": "key rejected", "detail": "Check SONARR_API_KEY.",
                "say": "Sonarr refused the key. Check SONARR_API_KEY. Until it's fixed, Plex is told to try again "
                       "later."}
    except NotSonarrV4 as exc:
        return {"state": "not Sonarr v4", "detail": str(exc),
                "say": f"The address answers, but it isn't Sonarr v4 ({exc}). Check SONARR_URL."}
    except SonarrUnreachable as exc:
        return {"state": "unreachable", "detail": str(exc),
                "say": "Episodarr can't reach Sonarr at that address. Check Sonarr is running and SONARR_URL is "
                       "right. Until then, Plex is told to try again later."}
    return {"state": "ok", "version": status["version"],
            "say": f"Working. Sonarr {status['version']} answers at the address in SONARR_URL."}


TMDB_SAY = {
    "ok": "Working. Missing titles, summaries and pictures can be filled from TMDB.",
    TMDB_OFF: "Off, because TMDB_API_KEY isn't set. Episodarr uses Sonarr's data only, which is fine if that's "
              "what you want.",
    "key rejected": "TMDB refused the key, so nothing is being filled from TMDB. Check TMDB_API_KEY.",
    "unreachable": "Episodarr can't reach TMDB right now. Shows are served from Sonarr's data; one that needs "
                   "TMDB is retried later.",
    "not checked": "Not checked.",
}


def health(settings: Settings, sonarr: SonarrClient, tmdb_check: Callable[[], dict] | None = None) -> dict:
    """tmdb_check returns a dict like {"state": "ok"} or {"state": "key rejected"}."""
    if not settings.tmdb_enabled:
        tmdb = {"state": TMDB_OFF}
    elif tmdb_check is None:
        tmdb = {"state": "not checked"}
    else:
        tmdb = dict(tmdb_check())
    tmdb.setdefault("say", TMDB_SAY.get(tmdb["state"], f"TMDB: {tmdb['state']}."))
    sonarr_info = sonarr_state(sonarr)
    ok = sonarr_info["state"] == "ok" and tmdb["state"] in ("ok", TMDB_OFF)
    return {
        "status": "ok" if ok else "problem",
        "version": __version__,
        "sonarr": {"url": settings.sonarr_url, **sonarr_info},
        "tmdb": tmdb,
    }
