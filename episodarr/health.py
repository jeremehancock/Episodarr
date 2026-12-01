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


TVMAZE_SAY = {
    "ok": "Working. What TMDB can't fill, TVmaze may (no key needed).",
    "off": "Off, because TVMAZE_ENABLED is false, so TVmaze isn't asked for anything.",
    "unreachable": "Episodarr can't reach TVmaze right now. Shows are served without it, and it's tried again on "
                   "the next refresh. This doesn't stop anything else working.",
    "not checked": "Not checked.",
}


def health(settings: Settings, sonarr: SonarrClient, tmdb_check: Callable[[], dict] | None = None,
           tvmaze_check: Callable[[], dict] | None = None) -> dict:
    """tmdb_check and tvmaze_check return a dict like {"state": "ok"} or {"state": "unreachable"}.
    TVmaze is never required, so its state never makes the answer a problem."""
    if not settings.tmdb_enabled:
        tmdb = {"state": TMDB_OFF}
    elif tmdb_check is None:
        tmdb = {"state": "not checked"}
    else:
        tmdb = dict(tmdb_check())
    tmdb.setdefault("say", TMDB_SAY.get(tmdb["state"], f"TMDB: {tmdb['state']}."))
    if not settings.tvmaze_enabled:
        tvmaze = {"state": "off"}
    elif tvmaze_check is None:
        tvmaze = {"state": "not checked"}
    else:
        tvmaze = dict(tvmaze_check())
    tvmaze.setdefault("say", TVMAZE_SAY.get(tvmaze["state"], f"TVmaze: {tvmaze['state']}."))
    sonarr_info = sonarr_state(sonarr)
    ok = sonarr_info["state"] == "ok" and tmdb["state"] in ("ok", TMDB_OFF)
    return {
        "status": "ok" if ok else "problem",
        "version": __version__,
        "sonarr": {"url": settings.sonarr_url, **sonarr_info},
        "tmdb": tmdb,
        "tvmaze": tvmaze,
    }
