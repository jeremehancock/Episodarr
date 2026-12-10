"""Putting one show together: Sonarr's episodes, plus TMDB fills where they are safe,
then TVmaze fills for what TMDB left (same rules, never required).

The result is kept for 10 minutes, because Plex asks about the same show many
times while refreshing it.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from . import orders
from .airdate import Fill, MatchResult, _has_thumb, match
from .report import TVMAZE_PROBLEM, Backup, ReportStore, show_report
from .sonarr import SonarrClient
from .titles import is_placeholder
from .tmdb import TmdbClient, TmdbError, TmdbUnreachable, need_for
from .tvmaze import TvmazeClient, TvmazeUnreachable

SHOW_TTL = 60  # a refresh asks for a show, its seasons and episodes within seconds; one build serves them all


class Unavailable(Exception):
    """A source Plex depends on can't be reached: answer 'try again later' (503)."""


@dataclass
class Show:
    series: dict
    episodes: list[dict]
    result: MatchResult = field(default_factory=MatchResult)
    tmdb_show: dict | None = None
    tmdb_seasons: dict = field(default_factory=dict)
    tmdb_id: int | None = None  # the TMDB show Episodarr used (Sonarr's, or found by TheTVDB id), for the report
    backup: Backup = field(default_factory=Backup)  # what TVmaze filled after TMDB
    _absolute: list[dict] | None = field(default=None, repr=False, compare=False)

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

    # The Absolute order (orders.py): regular episodes in season 1 by absolute number, specials as they are.

    def absolute_episodes(self) -> list[dict]:
        """Worked out once per build, so a left-out episode is logged once per refresh, not once per request."""
        if self._absolute is None:
            self._absolute = orders.absolute_episodes(self.episodes, self.series.get("title") or "")
        return self._absolute

    def absolute_season_numbers(self) -> list[int]:
        return ([0] if self.season_episodes(0) else []) + ([1] if self.absolute_episodes() else [])


class ShowBuilder:
    def __init__(
        self,
        sonarr: SonarrClient,
        tmdb: TmdbClient | None,
        reports: ReportStore,
        clock: Callable[[], float] = time.monotonic,
        ttl: float = SHOW_TTL,
        tvmaze: TvmazeClient | None = None,
    ) -> None:
        self._sonarr = sonarr
        self._tmdb = tmdb
        self._tvmaze = tvmaze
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
        why, failed = self._tmdb_pass(show)  # may raise Unavailable
        self._tvmaze_pass(show)
        site_ids = {"tmdb": show.tmdb_id, "tvmaze": show.series.get("tvMazeId")}
        if show.tmdb_seasons:
            self._reports.save(show_report(title, show.tvdb_id, episodes, show.result, backup=show.backup,
                                           site_ids=site_ids))
        elif why:
            self._reports.save(show_report(title, show.tvdb_id, episodes, None, why, backup=show.backup,
                                           site_ids=site_ids))
        if show.backup.state == "unreachable" and not failed:  # a TMDB problem already explains this refresh
            self._reports.problem(title, show.tvdb_id, TVMAZE_PROBLEM)
        return show

    def _tmdb_pass(self, show: Show) -> tuple[str | None, bool]:
        """TMDB's fills. Returns (the reason for gaps when there's no match result, or None
        when the report shouldn't be saved now; whether a TMDB problem was recorded)."""
        series, episodes = show.series, show.episodes
        if self._tmdb is None:
            return "tmdb_off", False
        need = need_for(episodes, series)
        tmdb_id, failed = None, False
        try:
            tmdb_id = series.get("tmdbId") or self._tmdb.find_by_tvdb(series["tvdbId"])
            show.tmdb_id = tmdb_id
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
            return None, failed
        if failed and need != "no":  # a TMDB problem stays on the report until a good check
            return None, True
        if need == "no":
            return "no_match", failed  # nothing is missing, so no reason is shown
        if not (tmdb_id and show.tmdb_show):
            return "not_on_tmdb", failed
        return "tmdb_no_episodes", failed

    def _tvmaze_pass(self, show: Show) -> None:
        """TVmaze fills only the parts TMDB left. Never raises: TVmaze is never required."""
        if self._tvmaze is None:
            return
        still = {}
        for ep in show.episodes:
            if not ep.get("hasFile"):
                continue
            parts = still_missing(ep, show.result.fills.get(ep["id"]))
            if parts:
                still[ep["id"]] = parts
        if not still:
            return  # nothing left to fill, so TVmaze isn't asked
        tvmaze_id = show.series.get("tvMazeId")
        if not tvmaze_id:
            show.backup = Backup("not_on_tvmaze")
            return
        try:
            seasons = self._tvmaze.seasons(tvmaze_id)
        except TvmazeUnreachable:
            show.backup = Backup("unreachable")
            return
        if not seasons:
            show.backup = Backup("not_on_tvmaze")
            return
        result = match(show.episodes, seasons)
        fills = {}
        for sid, parts in still.items():
            fill = result.fills.get(sid)
            if not fill:
                continue
            keep = Fill(sid, fill.season, fill.episode, evidence=fill.evidence,
                        title=fill.title if "title" in parts else None,
                        summary=fill.summary if "summary" in parts else None,
                        thumb=fill.thumb if "picture" in parts else None)
            if keep.title or keep.summary or keep.thumb:
                fills[sid] = keep
        show.backup = Backup("checked", result, fills)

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


def still_missing(ep: dict, tmdb_fill: Fill | None) -> set[str]:
    """What an episode still lacks after TMDB: 'title', 'summary' and/or 'picture'."""
    parts = set()
    if is_placeholder(ep.get("title")) and not (tmdb_fill and tmdb_fill.title):
        parts.add("title")
    if not (ep.get("overview") or "").strip() and not (tmdb_fill and tmdb_fill.summary):
        parts.add("summary")
    if not _has_thumb(ep) and not (tmdb_fill and tmdb_fill.thumb):
        parts.add("picture")
    return parts
