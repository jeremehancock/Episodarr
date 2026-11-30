"""The fill report: every title, summary and thumbnail filled from TMDB, and every
season that was refused, with the evidence. Shown at /report. Never holds a key."""
from __future__ import annotations

import threading
import time

from .airdate import MatchResult


def show_report(title: str, tvdb_id: int, episodes: list[dict], result: MatchResult) -> dict:
    by_id = {e["id"]: e for e in episodes}
    fills = []
    for fill in sorted(result.fills.values(), key=lambda f: (f.season, f.episode)):
        c = fill.evidence
        fills.append({
            "episode": f"S{fill.season:02d}E{fill.episode:02d}",
            "sonarr_title": by_id[fill.sonarr_id].get("title") or "",
            "filled": [k for k in ("title", "summary", "thumb") if getattr(fill, k)],
            "new_title": fill.title,
            "tmdb_episode": f"S{c.tmdb_season:02d}E{c.tmdb_episode:02d}",
            "tmdb_title": c.tmdb_title,
            "date": c.date,
            "tmdb_date": c.tmdb_date,
            "how": c.how,
            "season_check": result.seasons[fill.season].reason,
        })
    refused = [
        {"season": v.season, "check": v.check, "reason": v.reason}
        for v in sorted(result.seasons.values(), key=lambda v: v.season)
        if not v.trusted
    ]
    not_filled = []
    for sid, why in result.unmatched.items():
        ep = by_id.get(sid)
        if ep and ep.get("hasFile"):
            not_filled.append({"episode": f"S{ep['seasonNumber']:02d}E{ep['episodeNumber']:02d}",
                               "sonarr_title": ep.get("title") or "", "why": why})
    not_filled.sort(key=lambda r: r["episode"])
    return {
        "show": title,
        "tvdb_id": tvdb_id,
        "fills": fills,
        "refused_seasons": refused,
        "not_filled": not_filled,
        "counts": {"filled": len(fills), "not_filled": len(not_filled), "refused_seasons": len(refused)},
    }


class ReportStore:
    """The latest report for each show, kept while the provider runs."""

    def __init__(self, clock=time.time):
        self._reports: dict[int, dict] = {}
        self._lock = threading.Lock()
        self._clock = clock

    def save(self, report: dict) -> None:
        with self._lock:
            self._reports[report["tvdb_id"]] = {**report, "updated": self._clock()}

    def all(self) -> list[dict]:
        with self._lock:
            return sorted(self._reports.values(), key=lambda r: r["show"].lower())
