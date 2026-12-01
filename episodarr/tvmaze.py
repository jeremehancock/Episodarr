"""Reading from TVmaze (read-only, no key), the second backup after TMDB.

TVmaze is only asked about a show when, after TMDB, one of its episodes with a
file still has a placeholder title, an empty summary or no picture. It is
never required: when it can't be reached, the show is served without it.

Answers are kept 7 days in their own cache file. If TVmaze fails and an older
answer is cached, the older answer is used. Calls are spaced so Episodarr stays
well under TVmaze's limit (at least 20 calls every 10 seconds per address).

TVmaze's data is CC BY-SA: anything filled from it is credited in the report
with a link to the TVmaze page it came from.
"""
from __future__ import annotations

import html
import re
import threading
import time
from typing import Any, Callable

from .sonarr import Http, RequestsHttp
from .tmdb import Cache

BASE = "https://api.tvmaze.com"
DEFAULT_TTL = 7 * 24 * 3600
DEFAULT_TIMEOUT = 10
SPACING = 1.0  # seconds between calls: about 10 every 10 seconds, half TVmaze's limit
RATE_WAIT = 10.0  # TVmaze counts calls over 10 seconds; after a 429, wait that long once
CHECK_TTL = 300  # the health page's TVmaze check is reused for 5 minutes


class TvmazeUnreachable(Exception):
    pass


def plain_text(text: str | None) -> str:
    """TVmaze summaries are small web pages ("<p>The couples <b>arrive</b>.</p>"); Plex wants plain text."""
    text = re.sub(r"<br\s*/?>|</p>\s*<p>", "\n", text or "", flags=re.I)
    return html.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def as_seasons(episodes: list[dict] | None) -> dict[str, dict]:
    """TVmaze's episode list in the per-season form the air-date rules read (TMDB's shape).

    TVmaze keeps specials inside the regular seasons, with no episode number; they
    become season 0 here, so they can only ever meet Sonarr's specials, which are
    never filled. Pictures keep TVmaze's full link (`still_url`), and every episode
    keeps its TVmaze page (`url`) for the credit in the report.
    """
    seasons: dict[str, dict] = {}
    for ep in episodes or []:
        if not isinstance(ep, dict) or ep.get("id") is None:
            continue
        special = ep.get("type") != "regular" or ep.get("number") is None
        season = 0 if special else int(ep.get("season") or 0)
        seasons.setdefault(str(season), {"episodes": []})["episodes"].append({
            "id": ep["id"],
            "name": (ep.get("name") or "").strip(),
            "overview": plain_text(ep.get("summary")),
            "air_date": ep.get("airdate") or None,
            "season_number": season,
            "episode_number": ep.get("number") or 0,
            "still_url": (ep.get("image") or {}).get("original"),
            "url": ep.get("url"),
        })
    return seasons


class TvmazeClient:
    def __init__(
        self,
        cache: Cache,
        http: Http | None = None,
        ttl: float = DEFAULT_TTL,
        timeout: float = DEFAULT_TIMEOUT,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
        spacing: float = SPACING,
    ) -> None:
        self._cache = cache
        self._http = http or RequestsHttp()
        self._ttl = ttl
        self._timeout = timeout
        self._clock = clock
        self._sleep = sleep
        self._spacing = spacing
        self._last = 0.0
        self._gate = threading.Lock()
        self._checked: tuple[float, dict] | None = None
        self.requests_made = 0

    def _wait_turn(self) -> None:
        with self._gate:
            now = self._clock()
            wait = self._last + self._spacing - now
            if wait > 0:
                self._sleep(wait)
                now += wait
            self._last = now

    def _fetch(self, path: str) -> Any:
        """One request. Returns parsed JSON, or None when TVmaze doesn't have it."""
        for attempt in range(2):
            self._wait_turn()
            try:
                status, body = self._http.get(BASE + path, headers={"Accept": "application/json"},
                                              timeout=self._timeout)
            except OSError as exc:
                raise TvmazeUnreachable(f"TVmaze could not be reached ({exc}).") from None
            finally:
                self.requests_made += 1
            if status == 429 and attempt == 0:  # over the limit: wait once, then try again
                self._sleep(RATE_WAIT)
                continue
            break
        if status == 404:
            return None
        if status != 200 or body is None:
            raise TvmazeUnreachable(f"TVmaze gave an unexpected answer (HTTP {status}).")
        return body

    def _get(self, path: str) -> Any:
        now = self._clock()
        hit = self._cache.get("tvmaze:" + path)
        if hit and now - hit[0] < self._ttl:
            return hit[1]
        try:
            body = self._fetch(path)
        except TvmazeUnreachable:
            if hit:  # an older answer beats no answer
                return hit[1]
            raise
        self._cache.put("tvmaze:" + path, now, body)
        return body

    # ------------------------------------------------------------ requests

    def check(self) -> dict:
        """For the health page. Reused for a few minutes, so a monitor polling /health
        every minute doesn't call TVmaze every minute."""
        now = self._clock()
        if self._checked and now - self._checked[0] < CHECK_TTL:
            return self._checked[1]
        try:
            self._fetch("/shows/1")
            state = {"state": "ok"}
        except TvmazeUnreachable as exc:
            state = {"state": "unreachable", "detail": str(exc)}
        self._checked = (now, state)
        return state

    def seasons(self, tvmaze_id: int) -> dict[str, dict] | None:
        """A show's episodes by season, or None when TVmaze doesn't have the show."""
        body = self._get(f"/shows/{int(tvmaze_id)}/episodes?specials=1")
        if not isinstance(body, list):
            return None
        return as_seasons(body)
