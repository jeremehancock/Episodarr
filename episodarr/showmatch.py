"""Finding which Sonarr series a show in Plex is.

1. By folder: Plex sends the path of the show's first file. Any folder in that
   path whose name is the name of a Sonarr series folder decides it, starting
   from the deepest folder. Only folder names are compared, so it doesn't matter
   if Plex and Sonarr see the files under different paths (/tv vs /data/tv).
2. Otherwise by title (and year, when there is more than one candidate).
3. Otherwise no match. Only Sonarr's own shows are ever offered.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Iterable

_YEAR_SUFFIX = re.compile(r"\s*\((\d{4})\)\s*$")
_ID_TAG = re.compile(r"\s*[\[{](?:tvdb|tmdb|imdb)[-=]\w+[\]}]\s*", re.I)


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = text.replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", "", text)


def _folder_key(name: str) -> str:
    """Compare folder names ignoring case, accents and ID tags like {tvdb-123}."""
    return _norm(_ID_TAG.sub(" ", name))


def split_title_year(title: str) -> tuple[str, int | None]:
    """'Top Gear (2002)' -> ('Top Gear', 2002)."""
    found = _YEAR_SUFFIX.search(title or "")
    if found:
        return title[: found.start()], int(found.group(1))
    return title or "", None


def _folder_name(show: dict) -> str:
    path = (show.get("path") or "").replace("\\", "/").rstrip("/")
    return path.rsplit("/", 1)[-1]


def by_folder(series: Iterable[dict], filename: str | None) -> dict | None:
    if not filename:
        return None
    folders = {}
    for show in series:
        key = _folder_key(_folder_name(show))
        if key:
            folders.setdefault(key, []).append(show)
    parts = [p for p in filename.replace("\\", "/").split("/") if p]
    # Every part except the last is a folder; look from the deepest up.
    for part in reversed(parts[:-1]):
        found = folders.get(_folder_key(part))
        if found and len(found) == 1:
            return found[0]
    return None


def _titles(show: dict) -> set[str]:
    names = {show.get("title") or ""}
    for alt in show.get("alternateTitles") or []:
        if isinstance(alt, dict) and alt.get("title"):
            names.add(alt["title"])
    keys = set()
    for name in names:
        bare, _ = split_title_year(name)
        keys.add(_norm(name))
        keys.add(_norm(bare))
    keys.discard("")
    return keys


def by_title(series: Iterable[dict], title: str | None, year: int | None = None) -> dict | None:
    if not title:
        return None
    bare, year_in_title = split_title_year(title)
    year = year or year_in_title
    wanted = _norm(bare)
    if not wanted:
        return None
    candidates = [s for s in series if wanted in _titles(s)]
    if len(candidates) == 1:
        show = candidates[0]
        # A clearly different year means a different show with the same name.
        if year and show.get("year") and abs(int(show["year"]) - year) > 1:
            return None
        return show
    if len(candidates) > 1 and year:
        same_year = [s for s in candidates if s.get("year") == year]
        if len(same_year) == 1:
            return same_year[0]
    return None  # none, or too close to call: better unmatched than wrong


def find_series(
    series: list[dict], filename: str | None = None, title: str | None = None, year: int | None = None
) -> dict | None:
    return by_folder(series, filename) or by_title(series, title, year)
