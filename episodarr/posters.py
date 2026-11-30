"""The poster keeper: save a Plex TV library's pictures, and put them back after the
library's agent is switched.

    python -m episodarr posters save     --library "TV Shows" [--locked-only] [--dry-run]
    python -m episodarr posters restore  --library "TV Shows" [--locked-only] [--no-lock] [--dry-run] [--from DIR]

PLEX_URL and PLEX_TOKEN are read from the environment for that run only.

Why: on an agent switch Plex drops hand-picked season posters (the season then shows
the show's poster and stays locked), uploaded posters and locked episode thumbnails
(they point at a missing picture). Backgrounds survived the one real switch, but
nothing else would bring them back.

`save` stores every show's and season's poster and background, and every episode's
thumbnail, noting which were locked (`--locked-only`: only those). `restore` puts back
every saved picture that changed (`--locked-only`: only locked ones) and locks it
(`--no-lock`: doesn't). Shows are found again by their TheTVDB id (or title and year),
seasons by number and episodes by season and episode number, so Plex's internal
numbers don't matter. Each Plex item's pictures get their own file names, so two
shows sharing a TheTVDB id can't overwrite each other.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, fields
from typing import Callable, Protocol

SAVE_ROOT_DEFAULT = "/data/posters"
SAVE_VERSION = 2
SHOW, SEASON, EPISODE = 2, 3, 4
TYPE_OF = {"show": SHOW, "season": SEASON, "episode": EPISODE}
FOLDER_OF = {"show": "shows", "season": "seasons", "episode": "episodes"}
# Which pictures each kind of item has: Plex field -> where to upload it.
PICTURES = {"show": ("thumb", "art"), "season": ("thumb", "art"), "episode": ("thumb",)}
UPLOAD_TO = {"thumb": "posters", "art": "arts"}
WORKERS = 8
PROGRESS_EVERY = 1000
_TVDB_IN_GUID = re.compile(r"(?:^tvdb://|://show/tvdb-|://season/tvdb-)(\d+)")


def category(kind: str, plex_field: str) -> str:
    if kind == "episode":
        return "episode thumbnails"
    return "backgrounds" if plex_field == "art" else "posters"


CATEGORIES = ("posters", "backgrounds", "episode thumbnails")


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
        params = {"type": kind, "includeGuids": 1, "X-Plex-Container-Start": 0, "X-Plex-Container-Size": 1000000}
        return self._call("GET", f"/library/sections/{section_key}/all", params).get("Metadata", [])

    def details(self, rating_key: str) -> dict:
        return self._call("GET", f"/library/metadata/{rating_key}", {"includeGuids": 1})["Metadata"][0]

    def image(self, path: str) -> bytes:
        return self._call("GET", path, want_json=False)

    def upload(self, rating_key: str, picture: bytes, plex_field: str = "thumb") -> None:
        """Upload a picture and make sure the item shows it.

        Plex names an upload after its SHA-1 (`upload://posters/<sha1>`, `upload://art/<sha1>`). When that
        picture was uploaded to the item before, Plex keeps it as a choice but doesn't select it again
        (seen on 1.43.5 after switching a library back), so it's selected explicitly.
        """
        self._call("POST", f"/library/metadata/{rating_key}/{UPLOAD_TO[plex_field]}", body=picture,
                   content_type="image/jpeg", want_json=False)
        name = f"upload://{UPLOAD_TO[plex_field] if plex_field == 'thumb' else 'art'}/{hashlib.sha1(picture).hexdigest()}"
        self._call("PUT", f"/library/metadata/{rating_key}/{'poster' if plex_field == 'thumb' else 'art'}",
                   {"url": name}, want_json=False)

    def lock(self, section_key: str, kind: int, rating_key: str, plex_field: str = "thumb",
             locked: bool = True) -> None:
        self._call("PUT", f"/library/sections/{section_key}/all",
                   {"type": kind, "id": rating_key, f"{plex_field}.locked": 1 if locked else 0}, want_json=False)


# ------------------------------------------------------------------ what gets saved

def fingerprint(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def tvdb_id(item: dict) -> int | None:
    for g in [item.get("guid", "")] + [x.get("id", "") for x in item.get("Guid", []) or []]:
        m = _TVDB_IN_GUID.search(g or "")
        if m:
            return int(m.group(1))
    return None


def field_locked(item: dict, plex_field: str) -> bool:
    return any(f.get("name") == plex_field and f.get("locked") for f in item.get("Field", []) or [])


def poster_locked(item: dict) -> bool:
    return field_locked(item, "thumb")


@dataclass
class Entry:
    kind: str  # "show", "season" or "episode"
    show_title: str
    show_year: int | None
    tvdb: int | None
    season: int | None
    locked: bool
    file: str
    fingerprint: str
    field: str = "thumb"  # Plex's field: "thumb" (poster or episode thumbnail) or "art" (background)
    episode: int | None = None

    @property
    def category(self) -> str:
        return category(self.kind, self.field)

    def label(self) -> str:
        name = f"{self.show_title} ({self.show_year})" if self.show_year else self.show_title
        where = {"show": name, "season": f"{name}, season {self.season}",
                 "episode": f"{name}, S{(self.season or 0):02d}E{(self.episode or 0):02d}"}[self.kind]
        what = {"posters": "poster", "backgrounds": "background", "episode thumbnails": "thumbnail"}[self.category]
        return f"{where} ({what})"


class Library:
    """A library's shows, seasons and episodes, findable by TheTVDB id (or title and year),
    season number and episode number."""

    def __init__(self, plex: Plex, name: str, workers: int = WORKERS, details=None,
                 say: Callable[[str], None] = lambda m: None):
        self.plex = plex
        self.section = plex.section(name)
        self.key = str(self.section["key"])
        get = details or plex.details
        listed = {kind: plex.items(self.key, TYPE_OF[kind]) for kind in ("show", "season", "episode")}
        say(f"Found {len(listed['show'])} shows, {len(listed['season'])} seasons and "
            f"{len(listed['episode'])} episodes. Reading each one's pictures and locks...")
        with ThreadPoolExecutor(workers) as pool:
            self.shows = list(pool.map(lambda s: get(s["ratingKey"]), listed["show"]))
            self.seasons = list(pool.map(lambda s: get(s["ratingKey"]), listed["season"]))
            self.episodes = []
            for n, ep in enumerate(pool.map(lambda s: get(s["ratingKey"]), listed["episode"]), 1):
                self.episodes.append(ep)
                if n % PROGRESS_EVERY == 0:
                    say(f"  read {n} of {len(listed['episode'])} episodes")
        self._show_by_key = {str(s["ratingKey"]): s for s in self.shows}
        self._seasons = {(str(s.get("parentRatingKey")), s.get("index")): s for s in self.seasons}
        self._episodes = {(str(e.get("grandparentRatingKey")), e.get("parentIndex"), e.get("index")): e
                          for e in self.episodes}

    def show_of(self, item: dict) -> dict | None:
        key = item.get("parentRatingKey") if item.get("type") == "season" else item.get("grandparentRatingKey")
        return self._show_by_key.get(str(key))

    def everything(self):
        """(kind, item, its show) for every show, season and episode."""
        for s in self.shows:
            yield "show", s, s
        for s in self.seasons:
            yield "season", s, self.show_of(s)
        for e in self.episodes:
            yield "episode", e, self.show_of(e)

    def find_show(self, entry: Entry) -> dict | None:
        same_name = lambda s: s.get("title") == entry.show_title and s.get("year") == entry.show_year  # noqa: E731
        candidates = [s for s in self.shows if entry.tvdb and tvdb_id(s) == entry.tvdb]
        if len(candidates) > 1:
            candidates = [s for s in candidates if same_name(s)]  # shows sharing a TheTVDB id
        elif not candidates:
            candidates = [s for s in self.shows if same_name(s)]
        return candidates[0] if len(candidates) == 1 else None

    def find(self, entry: Entry) -> dict | None:
        show = self.find_show(entry)
        if show is None or entry.kind == "show":
            return show
        rk = str(show["ratingKey"])
        if entry.kind == "season":
            return self._seasons.get((rk, entry.season))
        return self._episodes.get((rk, entry.season, entry.episode))


# ------------------------------------------------------------------ the report

@dataclass
class Counts:
    saved: int = 0
    locked: int = 0
    unreadable: int = 0
    changed: int = 0
    same: int = 0
    not_found: int = 0
    skipped: int = 0
    failed: int = 0


@dataclass
class Report:
    by: dict = field(default_factory=lambda: {c: Counts() for c in CATEGORIES})
    size: int = 0

    def __getitem__(self, cat: str) -> Counts:
        return self.by[cat]

    @property
    def failed(self) -> int:
        return sum(c.failed + c.unreadable for c in self.by.values())

    def lines(self, action: str, dry: bool, locked_only: bool) -> list[str]:
        out = []
        for cat, c in self.by.items():
            name = cat[0].upper() + cat[1:]
            if action == "save":
                out.append(f"{name}: {'would save' if dry else 'saved'} {c.saved} ({c.locked} locked)"
                           + (f", {c.unreadable} could not be read" if c.unreadable else "") + ".")
            else:
                verb = "would change" if dry else "changed"
                skipped = f", left alone (not locked) {c.skipped}" if locked_only else ""
                out.append(f"{name}: {verb} {c.changed}, already the same {c.same}, not found {c.not_found}"
                           f"{skipped}, failed {c.failed}.")
        return out


# ------------------------------------------------------------------ save and restore

def save(lib: Library, folder: str, dry: bool, say: Callable[[str], None], locked_only: bool = False) -> Report:
    report = Report()
    todo = []
    for kind, item, show in lib.everything():
        if show is None:
            continue
        for plex_field in PICTURES[kind]:
            if not item.get(plex_field):
                continue
            locked = field_locked(item, plex_field)
            if locked_only and not locked:
                continue
            todo.append((kind, item, show, plex_field, locked))
    if dry:
        for kind, _, _, plex_field, locked in todo:
            c = report[category(kind, plex_field)]
            c.saved += 1
            c.locked += locked
        return report
    for sub in FOLDER_OF.values():
        os.makedirs(os.path.join(folder, sub), exist_ok=True)

    def fetch(job):
        kind, item, show, plex_field, locked = job
        try:
            return job, lib.plex.image(item[plex_field]), None
        except PosterError as exc:
            return job, None, exc

    entries = []
    with ThreadPoolExecutor(WORKERS) as pool:
        for n, (job, picture, error) in enumerate(pool.map(fetch, todo), 1):
            kind, item, show, plex_field, locked = job
            entry = Entry(kind, show.get("title") or "", show.get("year"), tvdb_id(show),
                          None if kind == "show" else (item.get("index") if kind == "season" else item.get("parentIndex")),
                          locked, f"{FOLDER_OF[kind]}/{item['ratingKey']}-{plex_field}.jpg", "", plex_field,
                          item.get("index") if kind == "episode" else None)
            c = report[entry.category]
            if error is not None:
                c.unreadable += 1
                say(f"  could not read {entry.label()}: {error}")
                continue
            with open(os.path.join(folder, entry.file), "wb") as f:
                f.write(picture)
            entry.fingerprint = fingerprint(picture)
            entries.append(entry.__dict__)
            c.saved += 1
            c.locked += locked
            report.size += len(picture)
            if n % PROGRESS_EVERY == 0:
                say(f"  saved {n} of {len(todo)} pictures")
    # Written last: a save cut short has no posters.json, so restore never picks it.
    with open(os.path.join(folder, "posters.json"), "w") as f:
        json.dump({"version": SAVE_VERSION, "library": lib.section.get("title"),
                   "saved": time.strftime("%Y-%m-%d %H:%M:%S"), "locked_only": locked_only, "entries": entries},
                  f, indent=1)
    say(f"Saved {len(entries)} pictures to {folder} ({report.size / 1_000_000:.1f} MB).")
    return report


def load_saved(folder: str, say: Callable[[str], None] = lambda m: None) -> list[Entry]:
    path = os.path.join(folder, "posters.json")
    if not os.path.exists(path):
        raise PosterError(f"No saved posters in {folder} (run `posters save` first).")
    with open(path) as f:
        data = json.load(f)
    known = {f.name for f in fields(Entry)}
    if "version" not in data:
        say("This save was made by Episodarr 0.2.0: it has show and season posters only, no backgrounds or "
            "episode thumbnails.")
    elif data.get("locked_only"):
        say("This save holds locked pictures only (it was made with --locked-only).")
    return [Entry(**{k: v for k, v in e.items() if k in known}) for e in data["entries"]]


def put_back(lib: Library, folder: str, entries: list[Entry], locked_only: bool, dry: bool,
             say: Callable[[str], None], lock: bool = True) -> Report:
    """Upload each saved picture whose item now shows a different (or broken) one, and lock it."""
    report = Report()
    todo = []
    for entry in entries:
        if locked_only and not entry.locked:
            report[entry.category].skipped += 1
        else:
            todo.append(entry)

    def one(entry: Entry) -> tuple[Entry, str, str | None]:
        item = lib.find(entry)
        if item is None:
            return entry, "not_found", None
        current = None
        if item.get(entry.field):
            try:
                current = fingerprint(lib.plex.image(item[entry.field]))
            except PosterError:
                current = None
        if current == entry.fingerprint:
            return entry, "same", None
        if dry:
            return entry, "changed", None
        try:
            with open(os.path.join(folder, entry.file), "rb") as f:
                lib.plex.upload(str(item["ratingKey"]), f.read(), entry.field)
            # Plex locks a picture by itself when one is uploaded or chosen, so --no-lock unlocks it again.
            lib.plex.lock(lib.key, TYPE_OF[entry.kind], str(item["ratingKey"]), entry.field, locked=lock)
            return entry, "changed", None
        except (PosterError, OSError) as exc:
            return entry, "failed", str(exc)

    with ThreadPoolExecutor(WORKERS) as pool:
        for n, (entry, outcome, error) in enumerate(pool.map(one, todo), 1):
            c = report[entry.category]
            setattr(c, outcome, getattr(c, outcome) + 1)
            if outcome == "not_found":
                say(f"  not found: {entry.label()}")
            elif outcome == "changed":
                say(f"  {'would put back' if dry else 'put back'}: {entry.label()}")
            elif outcome == "failed":
                say(f"  failed: {entry.label()}: {error}")
            if n % PROGRESS_EVERY == 0:
                say(f"  checked {n} of {len(todo)} pictures")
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
    parser = argparse.ArgumentParser(
        prog="python -m episodarr posters",
        description="Save and restore a Plex TV library's posters, backgrounds and episode thumbnails "
                    "around an agent switch.")
    parser.add_argument("action", choices=["save", "restore"])
    parser.add_argument("--library", required=True, help='the library\'s name in Plex, for example "TV Shows"')
    parser.add_argument("--locked-only", action="store_true",
                        help="only pictures that were locked (hand-picked) in Plex")
    parser.add_argument("--no-lock", action="store_true",
                        help="restore: put pictures back without locking them (a later refresh may replace them)")
    parser.add_argument("--all", action="store_true",
                        help="kept for scripts written for 0.2.0; every picture is now the default")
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
        say(f'Reading "{args.library}" from Plex (every show, season and episode; this can take a while '
            f'on a big library)...')
        lib = Library(plex, args.library, say=say)
        if args.action == "save":
            folder = os.path.join(base, time.strftime("%Y%m%d-%H%M%S"))
            report = save(lib, folder, args.dry_run, say, args.locked_only)
        else:
            folder = args.source or newest(base)
            say(f"Using the pictures saved in {folder}.")
            entries = load_saved(folder, say)
            report = put_back(lib, folder, entries, args.locked_only, args.dry_run, say, lock=not args.no_lock)
        for line in report.lines(args.action, args.dry_run, args.locked_only):
            say(line)
        if args.action == "restore" and args.no_lock and not args.dry_run:
            say("These pictures were put back without locking them, so a later metadata refresh may replace them.")
        return 0 if report.failed == 0 else 1
    except PosterError as exc:
        say(f"Poster keeper stopped: {exc}")
        return 1
