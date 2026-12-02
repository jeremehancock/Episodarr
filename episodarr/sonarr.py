"""Reading from Sonarr (read-only).

Only three requests are ever made:
- /api/v3/system/status                          which app and version answers
- /api/v3/series?includeSeasonImages=true        every show, with show and season pictures
- /api/v3/episode?seriesId=N&includeImages=true  one show's episodes, with thumbnails

Answers are kept for an hour (a Plex refresh asks about the same show many
times in a few minutes), so a full library refresh costs about one request per show.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Protocol

DEFAULT_TIMEOUT = 20  # seconds; Plex itself gives up after about 90
DEFAULT_TTL = 3600  # seconds the series list is reused (episode lists are always read fresh)
SERIES_RECHECK = 60  # at most one extra series-list read a minute, for shows not found in it


class SonarrError(Exception):
    """Base class. The message is meant for a person to read."""


class SonarrUnreachable(SonarrError):
    """Sonarr didn't answer in time, couldn't be reached, or had an internal error.
    Plex should be told to try again later (HTTP 503)."""


class SonarrKeyRejected(SonarrError):
    """Sonarr answered but refused the API key."""


class NotSonarrV4(SonarrError):
    """Something answered at SONARR_URL, but it isn't Sonarr v4."""


class Http(Protocol):
    def get(self, url: str, headers: dict[str, str], timeout: float) -> tuple[int, Any]:
        """Return (HTTP status, parsed JSON or None). Raise OSError on network failure."""


class RequestsHttp:
    """The real transport, using the requests library."""

    def __init__(self) -> None:
        import requests

        self._session = requests.Session()
        self._requests = requests

    def get(self, url: str, headers: dict[str, str], timeout: float) -> tuple[int, Any]:
        try:
            response = self._session.get(url, headers=headers, timeout=timeout)
        except self._requests.RequestException as exc:
            # Never pass the exception text on: it can contain the full address.
            raise OSError(type(exc).__name__) from None
        try:
            body = response.json()
        except ValueError:
            body = None
        return response.status_code, body


class SonarrClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        http: Http | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        ttl: float = DEFAULT_TTL,
        clock: Callable[[], float] = time.monotonic,
        extra: dict | None = None,
    ) -> None:
        self._extra = extra  # testing only: {"series": {...}, "episodes": [...]}
        self._base = base_url.rstrip("/")
        self._key = api_key
        self._http = http or RequestsHttp()
        self._timeout = timeout
        self._ttl = ttl
        self._clock = clock
        self._cache: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()
        self._last_recheck: float | None = None
        self.requests_made = 0  # for the health page and tests

    # ------------------------------------------------------------ plumbing

    def _get(self, path: str) -> Any:
        try:
            status, body = self._http.get(
                self._base + path, headers={"X-Api-Key": self._key}, timeout=self._timeout
            )
        except OSError as exc:
            raise SonarrUnreachable(f"Sonarr could not be reached ({exc}).") from None
        finally:
            self.requests_made += 1
        if status in (401, 403):
            raise SonarrKeyRejected("Sonarr rejected the API key (check SONARR_API_KEY).")
        if status == 404:
            raise NotSonarrV4(
                "The address in SONARR_URL answered, but not like Sonarr v4 (no such page)."
            )
        if status >= 500 or status == 0:
            raise SonarrUnreachable(f"Sonarr had a problem (HTTP {status}).")
        if status != 200 or body is None:
            raise SonarrUnreachable(f"Sonarr gave an unexpected answer (HTTP {status}).")
        return body

    def _cached(self, path: str) -> Any:
        now = self._clock()
        with self._lock:
            hit = self._cache.get(path)
            if hit and now - hit[0] < self._ttl:
                return hit[1]
        body = self._get(path)
        with self._lock:
            self._cache[path] = (now, body)
        return body

    def forget(self) -> None:
        """Drop every cached answer (used by tests and a future refresh button)."""
        with self._lock:
            self._cache.clear()

    # ------------------------------------------------------------ the three requests

    def status(self) -> dict:
        """Check what answers at SONARR_URL. Never cached. Raises NotSonarrV4 if it isn't Sonarr v4."""
        body = self._get("/api/v3/system/status")
        if not isinstance(body, dict) or body.get("appName") != "Sonarr":
            name = body.get("appName") if isinstance(body, dict) else None
            raise NotSonarrV4(
                f"The address in SONARR_URL is {name or 'not Sonarr'}, not Sonarr v4."
            )
        version = str(body.get("version") or "")
        if not version.startswith("4."):
            raise NotSonarrV4(f"Sonarr {version or '(unknown version)'} found; Episodarr needs Sonarr v4.")
        return {"appName": "Sonarr", "version": version}

    SERIES_PATH = "/api/v3/series?includeSeasonImages=true"

    def series(self) -> list[dict]:
        body = self._cached(self.SERIES_PATH)
        if not isinstance(body, list):
            raise SonarrUnreachable("Sonarr's series list was not a list.")
        if self._extra:
            return body + [self._extra["series"]]
        return body

    def recheck_series(self) -> bool:
        """Read the series list again, for a show that wasn't in the saved one (added to Sonarr minutes ago).
        Done at most once every SERIES_RECHECK seconds; returns whether a fresh list was read."""
        now = self._clock()
        with self._lock:
            if self._last_recheck is not None and now - self._last_recheck < SERIES_RECHECK:
                return False
            self._last_recheck = now
            self._cache.pop(self.SERIES_PATH, None)
        self.series()
        return True

    def series_by_id(self, series_id: int) -> dict | None:
        for show in self.series():
            if show.get("id") == series_id:
                return show
        return None

    def series_by_tvdb(self, tvdb_id: int) -> dict | None:
        for show in self.series():
            if show.get("tvdbId") == tvdb_id:
                return show
        return None

    def episodes(self, series_id: int) -> list[dict]:
        if self._extra and self._extra["series"]["id"] == series_id:
            return self._extra["episodes"]
        # Always fresh: a show is only rebuilt when Plex refreshes it, and a refresh should see Sonarr as it is now
        # (new downloads, fixed titles). The built show is what's reused between a refresh's requests (shows.py).
        body = self._get(f"/api/v3/episode?seriesId={int(series_id)}&includeImages=true")
        if not isinstance(body, list):
            raise SonarrUnreachable("Sonarr's episode list was not a list.")
        return body
