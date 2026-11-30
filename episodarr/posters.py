"""The poster keeper: save a Plex TV library's show and season posters, and put them back
after the library's agent is switched.

    python -m episodarr posters save     --library "TV Shows" [--dry-run]
    python -m episodarr posters restore  --library "TV Shows" [--all] [--dry-run] [--from DIR]

PLEX_URL and PLEX_TOKEN are read from the environment for that run only.

Why: on an agent switch Plex keeps show posters people chose by hand, but drops
hand-picked season posters (the season then shows the show's poster and stays locked).

`save` stores every show's and season's current poster, noting which were locked.
`restore` puts back the locked ones that changed (or every one that changed, with --all)
and locks them. Shows are found again by their TheTVDB id (or title and year), seasons
by number, so Plex's internal numbers don't matter.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable, Protocol

SAVE_ROOT_DEFAULT = "/data/posters"
SHOW, SEASON = 2, 3
_TVDB_IN_GUID = re.compile(r"(?:^tvdb://|://show/tvdb-|://season/tvdb-)(\d+)")


class PosterError(Exception):
    """A problem a person can act on. The message never contains the token."""


# ------------------------------------------------------------------ talking to Plex

class Http(Protocol):
    def request(self, method: str, url: str, headers: dict, body: bytes | None) -> tuple[int, bytes]:
        ...


class UrllibHttp:
    def request(self, method, url, headers, body):
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, b""
        except (urllib.error.URLError, OSError) as e:
            raise PosterError(f"Plex could not be reached ({type(e).__name__}). Check PLEX_URL.") from None


class Plex:
    def __init__(self, url: str, token: str, http: Http | None = None):
        self._base = url.rstrip("/")
        self._token = token
        self._http = http or UrllibHttp()

    def _call(self, method, path, params=None, body=None, content_type=None, want_json=True):
        query = urllib.parse.urlencode(params or {})
        url = self._base + path + (("&" if "?" in path else "?") + query if query else "")
        headers = {"X-Plex-Token": self._token, "Accept": "application/json"}
        if content_type:
            headers["Content-Type"] = content_type
        status, data = self._http.request(method, url, headers, body)
        if status == 401:
            raise PosterError("Plex rejected the token (check PLEX_TOKEN).")
        if status >= 400:
            raise PosterError(f"Plex answered HTTP {status} for {method} {path}.")
        if not want_json:
            return data
        return json.loads(data)["MediaContainer"] if data else {}

    def section(self, name: str) -> dict:
        found = [d for d in self._call("GET", "/library/sections").get("Directory", []) if d.get("title") == name]
        if not found:
            raise PosterError(f'No library called "{name}" in this Plex server.')
        if found[0].get("type") != "show":
            raise PosterError(f'"{name}" is not a TV library.')
        return found[0]

    def items(self, section_key: str, kind: int) -> list[dict]:
        params = {"type": kind, "includeGuids": 1, "X-Plex-Container-Start": 0, "X-Plex-Container-Size": 100000}
        return self._call("GET", f"/library/sections/{section_key}/all", params).get("Metadata", [])

    def details(self, rating_key: str) -> dict:
        return self._call("GET", f"/library/metadata/{rating_key}", {"includeGuids": 1})["Metadata"][0]

    def image(self, path: str) -> bytes:
        return self._call("GET", path, want_json=False)

    def upload(self, rating_key: str, picture: bytes) -> None:
        self._call("POST", f"/library/metadata/{rating_key}/posters", body=picture,
                   content_type="image/jpeg", want_json=False)

    def lock_poster(self, section_key: str, kind: int, rating_key: str) -> None:
        self._call("PUT", f"/library/sections/{section_key}/all",
                   {"type": kind, "id": rating_key, "thumb.locked": 1}, want_json=False)


# ------------------------------------------------------------------ what gets saved

def fingerprint(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def tvdb_id(item: dict) -> int | None:
    for g in [item.get("guid", "")] + [x.get("id", "") for x in item.get("Guid", []) or []]:
        m = _TVDB_IN_GUID.search(g or "")
        if m:
            return int(m.group(1))
    return None


def poster_locked(item: dict) -> bool:
    return any(f.get("name") == "thumb" and f.get("locked") for f in item.get("Field", []) or [])


@dataclass
class Entry:
    kind: str  # "show" or "season"
    show_title: str
    show_year: int | None
    tvdb: int | None
    season: int | None
    locked: bool
    file: str
    fingerprint: str

    def label(self) -> str:
        name = f"{self.show_title} ({self.show_year})" if self.show_year else self.show_title
        return name if self.kind == "show" else f"{name}, season {self.season}"


def _file_name(tvdb, rating_key, season=None):
    base = f"tvdb-{tvdb}" if tvdb else f"plex-{rating_key}"
    return f"{base}.jpg" if season is None else f"{base}-s{season}.jpg"


class Library:
    """A library's shows and seasons, findable by TheTVDB id or title and year, and season number."""

    def __init__(self, plex: Plex, name: str, workers: int = 6, details=None):
        self.plex = plex
        self.section = plex.section(name)
        self.key = str(self.section["key"])
        shows = plex.items(self.key, SHOW)
        seasons = plex.items(self.key, SEASON)
        get = details or plex.details
        with ThreadPoolExecutor(workers) as pool:
            self.shows = list(pool.map(lambda s: get(s["ratingKey"]), shows))
            self.seasons = list(pool.map(lambda s: get(s["ratingKey"]), seasons))
        self._show_by_key = {str(s["ratingKey"]): s for s in self.shows}

    def show_of(self, season: dict) -> dict | None:
        return self._show_by_key.get(str(season.get("parentRatingKey")))

    def find(self, entry: Entry) -> dict | None:
        candidates = [s for s in self.shows if entry.tvdb and tvdb_id(s) == entry.tvdb]
        if not candidates:
            candidates = [s for s in self.shows
                          if s.get("title") == entry.show_title and s.get("year") == entry.show_year]
        if len(candidates) != 1:
            return None
        show = candidates[0]
        if entry.kind == "show":
            return show
        for season in self.seasons:
            if str(season.get("parentRatingKey")) == str(show["ratingKey"]) and season.get("index") == entry.season:
                return season
        return None


# ------------------------------------------------------------------ the three actions

@dataclass
class Report:
    changed: int = 0
    same: int = 0
    not_found: int = 0
    skipped: int = 0
    failed: int = 0
    saved: int = 0

    def line(self, action: str, dry: bool) -> str:
        verb = "would change" if dry else "changed"
        if action == "save":
            return f"{'Would save' if dry else 'Saved'} {self.saved} posters ({self.failed} could not be read)."
        return (f"{verb.capitalize()} {self.changed}, already the same {self.same}, "
                f"not found {self.not_found}, left alone (not locked) {self.skipped}, failed {self.failed}.")


def save(lib: Library, folder: str, dry: bool, say: Callable[[str], None]) -> Report:
    report = Report()
    entries = []
    if not dry:
        os.makedirs(folder, exist_ok=True)
    items = [("show", s, None) for s in lib.shows] + [("season", s, lib.show_of(s)) for s in lib.seasons]
    for kind, item, parent in items:
        show = item if kind == "show" else parent
        if show is None or not item.get("thumb"):
            continue
        tvdb = tvdb_id(show)
        name = _file_name(tvdb, show["ratingKey"], None if kind == "show" else item.get("index"))
        if dry:
            report.saved += 1
            continue
        try:
            picture = lib.plex.image(item["thumb"])
        except PosterError as exc:
            report.failed += 1
            say(f"  could not read the poster of {show.get('title')}{'' if kind == 'show' else ', season ' + str(item.get('index'))}: {exc}")
            continue
        with open(os.path.join(folder, name), "wb") as f:
            f.write(picture)
        entries.append(Entry(kind, show.get("title") or "", show.get("year"), tvdb,
                             None if kind == "show" else item.get("index"), poster_locked(item), name,
                             fingerprint(picture)).__dict__)
        report.saved += 1
    if not dry:
        with open(os.path.join(folder, "posters.json"), "w") as f:
            json.dump({"library": lib.section.get("title"), "saved": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "entries": entries}, f, indent=1)
        locked = sum(1 for e in entries if e["locked"])
        say(f"Saved to {folder}: {sum(e['kind'] == 'show' for e in entries)} show and "
            f"{sum(e['kind'] == 'season' for e in entries)} season posters, {locked} of them locked.")
    return report


def load_saved(folder: str) -> list[Entry]:
    path = os.path.join(folder, "posters.json")
    if not os.path.exists(path):
        raise PosterError(f"No saved posters in {folder} (run `posters save` first).")
    with open(path) as f:
        return [Entry(**e) for e in json.load(f)["entries"]]


def put_back(lib: Library, folder: str, entries: list[Entry], include_all: bool, dry: bool,
             say: Callable[[str], None]) -> Report:
    """Upload each saved poster whose show or season now shows a different (or broken) picture, and lock it."""
    report = Report()
    for entry in entries:
        if not entry.locked and not include_all:
            report.skipped += 1
            continue
        item = lib.find(entry)
        if item is None:
            report.not_found += 1
            say(f"  not found: {entry.label()}")
            continue
        current = None
        if item.get("thumb"):
            try:
                current = fingerprint(lib.plex.image(item["thumb"]))
            except PosterError:
                current = None
        if current == entry.fingerprint:
            report.same += 1
            continue
        say(f"  {'would put back' if dry else 'putting back'}: {entry.label()}")
        if dry:
            report.changed += 1
            continue
        try:
            with open(os.path.join(folder, entry.file), "rb") as f:
                lib.plex.upload(str(item["ratingKey"]), f.read())
            lib.plex.lock_poster(lib.key, SHOW if entry.kind == "show" else SEASON, str(item["ratingKey"]))
            report.changed += 1
        except (PosterError, OSError) as exc:
            report.failed += 1
            say(f"  failed: {entry.label()}: {exc}")
    return report


# ------------------------------------------------------------------ command line

def newest(root: str) -> str:
    if not os.path.isdir(root):
        raise PosterError(f"No saved posters in {root} (run `posters save` first).")
    runs = sorted(d for d in os.listdir(root) if os.path.isfile(os.path.join(root, d, "posters.json")))
    if not runs:
        raise PosterError(f"No saved posters in {root} (run `posters save` first).")
    return os.path.join(root, runs[-1])


def _slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower() or "library"


def main(argv: list[str], env=os.environ, say: Callable[[str], None] = print, plex: Plex | None = None,
         root: str | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m episodarr posters",
                                     description="Save and restore a Plex TV library's posters around an agent switch.")
    parser.add_argument("action", choices=["save", "restore"])
    parser.add_argument("--library", required=True, help='the library\'s name in Plex, for example "TV Shows"')
    parser.add_argument("--all", action="store_true", help="also posters that were not locked")
    parser.add_argument("--dry-run", action="store_true", help="show what would happen, change nothing")
    parser.add_argument("--from", dest="source", help="a saved folder (default: the newest save)")
    args = parser.parse_args(argv)
    try:
        if plex is None:
            url = (env.get("PLEX_URL") or "").strip()
            token = (env.get("PLEX_TOKEN") or "").strip()
            if not url:
                raise PosterError("PLEX_URL is not set. Set it to your Plex address, for example "
                                  "http://host.docker.internal:32400 or http://192.168.1.50:32400.")
            if not token:
                raise PosterError("PLEX_TOKEN is not set. Plex's support article \"Finding an authentication "
                                  "token / X-Plex-Token\" shows how to find yours.")
            plex = Plex(url, token)
        base = os.path.join(root or env.get("POSTERS_DIR") or SAVE_ROOT_DEFAULT, _slug(args.library))
        say(f'Reading "{args.library}" from Plex (every show and season; this can take a few minutes)...')
        lib = Library(plex, args.library)
        if args.action == "save":
            folder = os.path.join(base, time.strftime("%Y%m%d-%H%M%S"))
            report = save(lib, folder, args.dry_run, say)
        else:
            folder = args.source or newest(base)
            entries = load_saved(folder)
            say(f"Using the posters saved in {folder}.")
            report = put_back(lib, folder, entries, args.all, args.dry_run, say)
        say(report.line(args.action, args.dry_run))
        return 0 if report.failed == 0 else 1
    except PosterError as exc:
        say(f"Poster keeper stopped: {exc}")
        return 1
