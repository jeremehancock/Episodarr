"""Reading from TMDB (read-only), with a cache file that survives restarts.

A show's details (one request, with its posters and backgrounds for Plex's
picker) are fetched for every show while TMDB is set up. Its episode lists
are only fetched when the show has something to fill:
- "required": an episode with a file has a placeholder title or no summary.
  If TMDB can't be reached then, Plex is told to try again later (503), so a
  placeholder is never stored in place of real text that is only briefly unavailable.
- "optional": only pictures are missing (episode thumbnails, season posters).
  If TMDB can't be reached, the show is served without them.
- "no": nothing to fill; TMDB is not asked at all.

Answers are kept 7 days. If TMDB fails and an older answer is in the cache,
the older answer is used rather than failing.

The API key travels inside the request address, so addresses are never logged
or put in error messages.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from typing import Any, Callable

from .sonarr import Http, RequestsHttp
from .titles import is_placeholder

BASE = "https://api.themoviedb.org/3"
DEFAULT_TTL = 7 * 24 * 3600
DEFAULT_TIMEOUT = 20


class TmdbError(Exception):
    pass


class TmdbUnreachable(TmdbError):
    pass


class TmdbKeyRejected(TmdbError):
    pass


class Cache:
    """A tiny key -> JSON store in one SQLite file."""

    def __init__(self, path: str):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, stored REAL, body TEXT)")
        self._db.commit()
        self._lock = threading.Lock()

    def get(self, key: str) -> tuple[float, Any] | None:
        with self._lock:
            row = self._db.execute("SELECT stored, body FROM cache WHERE key = ?", (key,)).fetchone()
        return (row[0], json.loads(row[1])) if row else None

    def put(self, key: str, stored: float, body: Any) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO cache (key, stored, body) VALUES (?, ?, ?)", (key, stored, json.dumps(body))
            )
            self._db.commit()


def need_for(episodes: list[dict], series: dict | None = None) -> str:
    """'required', 'optional' or 'no' (see module notes). Only episodes with files count."""
    with_files = [e for e in episodes if e.get("hasFile")]
    if any(is_placeholder(e.get("title")) or not (e.get("overview") or "").strip() for e in with_files):
        return "required"
    no_thumb = any(
        not any(i.get("coverType") == "screenshot" and i.get("remoteUrl") for i in e.get("images") or [])
        for e in with_files
    )
    seasons_with_files = {e["seasonNumber"] for e in with_files}
    no_season_poster = series is not None and any(
        s.get("seasonNumber") in seasons_with_files
        and not any(i.get("coverType") == "poster" for i in s.get("images") or [])
        for s in series.get("seasons") or []
    )
    return "optional" if (no_thumb or no_season_poster) else "no"


class TmdbClient:
    def __init__(
        self,
        api_key: str,
        cache: Cache,
        http: Http | None = None,
        ttl: float = DEFAULT_TTL,
        timeout: float = DEFAULT_TIMEOUT,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._key = api_key
        self._cache = cache
        self._http = http or RequestsHttp()
        self._ttl = ttl
        self._timeout = timeout
        self._clock = clock
        self._sleep = sleep
        self.requests_made = 0

    def _fetch(self, path: str) -> Any:
        """One request. Returns parsed JSON, or None when TMDB says there's no such thing."""
        sep = "&" if "?" in path else "?"
        url = f"{BASE}{path}{sep}api_key={self._key}"
        for attempt in range(3):
            try:
                status, body = self._http.get(url, headers={"Accept": "application/json"}, timeout=self._timeout)
            except OSError as exc:
                raise TmdbUnreachable(f"TMDB could not be reached ({exc}).") from None
            finally:
                self.requests_made += 1
            if status == 429 and attempt < 2:  # too many requests: wait a moment and retry
                self._sleep(1 + attempt)
                continue
            break
        if status == 401:
            raise TmdbKeyRejected("TMDB rejected the API key (check TMDB_API_KEY).")
        if status == 404:
            return None
        if status != 200 or body is None:
            raise TmdbUnreachable(f"TMDB gave an unexpected answer (HTTP {status}).")
        return body

    def _get(self, path: str) -> Any:
        now = self._clock()
        hit = self._cache.get(path)
        if hit and now - hit[0] < self._ttl:
            return hit[1]
        try:
            body = self._fetch(path)
        except TmdbUnreachable:
            if hit:  # an older answer beats no answer
                return hit[1]
            raise
        self._cache.put(path, now, body)
        return body

    # ------------------------------------------------------------ requests

    def check(self) -> dict:
        """For the health page."""
        try:
            self._fetch("/configuration")
        except TmdbKeyRejected:
            return {"state": "key rejected", "detail": "Check TMDB_API_KEY."}
        except TmdbUnreachable as exc:
            return {"state": "unreachable", "detail": str(exc)}
        return {"state": "ok"}

    def find_by_tvdb(self, tvdb_id: int) -> int | None:
        body = self._get(f"/find/{int(tvdb_id)}?external_source=tvdb_id")
        results = (body or {}).get("tv_results") or []
        return results[0]["id"] if len(results) == 1 else None

    def show(self, tmdb_id: int) -> dict | None:
        """Show details plus its posters and backgrounds."""
        return self._get(f"/tv/{int(tmdb_id)}?language=en-US&append_to_response=images&include_image_language=en,null")

    def season_images(self, tmdb_id: int, season: int) -> list[dict]:
        """A season's posters, for Plex's poster picker."""
        body = self._get(f"/tv/{int(tmdb_id)}/season/{int(season)}/images?include_image_language=en,null")
        return (body or {}).get("posters") or []

    def seasons(self, tmdb_id: int) -> dict[str, dict]:
        """Every season's episode list, keyed by season number as text."""
        show = self.show(tmdb_id)
        out: dict[str, dict] = {}
        for season in (show or {}).get("seasons") or []:
            number = season.get("season_number")
            if number is None:
                continue
            body = self._get(f"/tv/{int(tmdb_id)}/season/{int(number)}?language=en-US")
            if body:
                out[str(number)] = body
        return out
