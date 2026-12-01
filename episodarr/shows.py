"""Putting one show together: Sonarr's episodes, plus TMDB fills where they are safe.

The result is kept for 10 minutes, because Plex asks about the same show many
times while refreshing it.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from .airdate import MatchResult, match
from .report import ReportStore, show_report
from .sonarr import SonarrClient
from .tmdb import TmdbClient, TmdbError, TmdbUnreachable, need_for

SHOW_TTL = 600


class Unavailable(Exception):
    """A source Plex depends on can't be reached: answer 'try again later' (503)."""


@dataclass
class Show:
    series: dict
    episodes: list[dict]
    result: MatchResult = field(default_factory=MatchResult)
    tmdb_show: dict | None = None
    tmdb_seasons: dict = field(default_factory=dict)

    @property
    def tvdb_id(self) -> int:
        return int(self.series["tvdbId"])

    def season_numbers(self) -> list[int]:
        return sorted({e["seasonNumber"] for e in self.episodes})

    def season_episodes(self, season: int) -> list[dict]:
        return sorted(
            (e for e in self.episodes if e["seasonNumber"] == season), key=lambda e: e["episodeNumber"]
        )

    def all_episodes(self) -> list[dict]:
        return sorted(self.episodes, key=lambda e: (e["seasonNumber"], e["episodeNumber"]))


class ShowBuilder:
    def __init__(
        self,
        sonarr: SonarrClient,
        tmdb: TmdbClient | None,
        reports: ReportStore,
        clock: Callable[[], float] = time.monotonic,
        ttl: float = SHOW_TTL,
    ) -> None:
        self._sonarr = sonarr
        self._tmdb = tmdb
        self._reports = reports
        self._clock = clock
        self._ttl = ttl
        self._cache: dict[int, tuple[float, Show]] = {}
        self._lock = threading.Lock()

    def build(self, series: dict) -> Show:
        """Raises Unavailable when Sonarr (or TMDB, when it is required) can't be reached."""
        tvdb = int(series["tvdbId"])
        now = self._clock()
        with self._lock:
            hit = self._cache.get(tvdb)
            if hit and now - hit[0] < self._ttl:
                return hit[1]
        show = self._build(series)
        with self._lock:
            self._cache[tvdb] = (now, show)
        return show

    def _build(self, series: dict) -> Show:
        episodes = self._sonarr.episodes(series["id"])  # SonarrUnreachable propagates
        show = Show(series=series, episodes=episodes)
        title = series.get("title") or ""
        if self._tmdb is None:
            self._reports.save(show_report(title, show.tvdb_id, episodes, None, "tmdb_off"))
            return show
        need = need_for(episodes, series)
        tmdb_id, failed = None, False
        try:
            tmdb_id = series.get("tmdbId") or self._tmdb.find_by_tvdb(series["tvdbId"])
            if tmdb_id:
                show.tmdb_show = self._tmdb.show(tmdb_id)
                if need != "no" and show.tmdb_show:
                    show.tmdb_seasons = self._tmdb.seasons(tmdb_id)
        except TmdbUnreachable as exc:
            failed = True
            self._tmdb_problem(series, need, "TMDB couldn't be reached")
            if need == "required":
                raise Unavailable(f"TMDB is needed for {series.get('title')} and {exc}") from None
            show.tmdb_show, show.tmdb_seasons = None, {}
        except TmdbError:
            # A rejected key is a setup problem shown on /health; serve Sonarr's data.
            failed = True
            self._tmdb_problem(series, need, "TMDB rejected the API key (check TMDB_API_KEY)")
            if need == "required":
                raise Unavailable("TMDB rejected the API key (check TMDB_API_KEY)") from None
            show.tmdb_show, show.tmdb_seasons = None, {}
        if show.tmdb_seasons:
            show.result = match(episodes, show.tmdb_seasons)
            self._reports.save(show_report(title, show.tvdb_id, episodes, show.result))
        elif not (failed and need != "no"):  # a TMDB problem stays on the report until a good check
            if need == "no":
                why = "no_match"  # nothing is missing, so no reason is shown
            elif not (tmdb_id and show.tmdb_show):
                why = "not_on_tmdb"
            else:
                why = "tmdb_no_episodes"
            self._reports.save(show_report(title, show.tvdb_id, episodes, None, why))
        return show

    def _tmdb_problem(self, series: dict, need: str, what: str) -> None:
        """Put the failure in the episode data report, so it isn't only in the log."""
        if need == "no":
            return  # nothing needed filling, so nothing was missed
        if need == "required":
            then = ("Plex was told to try again later, because this show has placeholder titles or empty "
                    "summaries that only TMDB can fill.")
        else:
            then = "The show was served from Sonarr's data alone, so nothing was filled for it this time."
        self._reports.problem(series.get("title") or "", int(series["tvdbId"]), f"{what}. {then}")
