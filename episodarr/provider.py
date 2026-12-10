"""The web service Plex talks to (Plex's custom metadata provider rules, see RESEARCH.md).

IDs (ratingKeys), built from TheTVDB ids so they never change:
    show     tvdb-<series id>                     tvdb-74608
    season   tvdb-<series id>-s<season>           tvdb-74608-s10
    episode  tvdb-<series id>-e<episode id>       tvdb-74608-e5089331
             tvdb-<series id>-s<season>e<number>  (only when Sonarr has no TheTVDB id for it)
The series id is part of every key, so any key can be answered after a restart.

The Absolute order (orders.py) has its own season and episode keys, because Plex names the order only on the
show request and then fetches seasons and episodes by key alone. The show and its specials keep the keys above.
    season   tvdb-<series id>-abs-s1              tvdb-76885-abs-s1
    episode  tvdb-<series id>-abs-e<episode id>   tvdb-76885-abs-e<episode id>
             tvdb-<series id>-abs-a<abs number>   (only when Sonarr has no TheTVDB id for it)
"""
from __future__ import annotations

import logging
import re
from importlib.resources import files

from flask import Flask, Response, jsonify, request

from . import __version__, orders
from .config import Settings
from .health import health
from .health_page import render as render_health
from .report import ReportStore, overview
from .report_page import render as render_report
from .shows import Show, ShowBuilder, Unavailable
from .showmatch import find_series
from .sonarr import SonarrClient, SonarrError, SonarrUnreachable
from .tmdb import TmdbClient
from .tvmaze import TvmazeClient

FAVICON = (files(__package__) / "favicon.svg").read_bytes()  # shipped inside the package (pyproject package-data)

log = logging.getLogger(__name__)

IDENTIFIER = "tv.plex.agents.custom.episodarr"
TMDB_IMAGE = "https://image.tmdb.org/t/p/original"
SHOW, SEASON, EPISODE = 2, 3, 4

_SHOW_KEY = re.compile(r"^tvdb-(\d+)$")
_SEASON_KEY = re.compile(r"^tvdb-(\d+)-s(\d+)$")
_EP_KEY = re.compile(r"^tvdb-(\d+)-e(\d+)$")
_EP_NUM_KEY = re.compile(r"^tvdb-(\d+)-s(\d+)e(\d+)$")
_ABS_SEASON_KEY = re.compile(r"^tvdb-(\d+)-abs-s(\d+)$")
_ABS_EP_KEY = re.compile(r"^tvdb-(\d+)-abs-e(\d+)$")
_ABS_EP_NUM_KEY = re.compile(r"^tvdb-(\d+)-abs-a(\d+)$")


# ------------------------------------------------------------------ keys and guids

def show_key(tvdb: int) -> str:
    return f"tvdb-{tvdb}"


def season_key(tvdb: int, season: int, absolute: bool = False) -> str:
    if absolute and season != 0:  # specials keep their normal keys in every order
        return f"tvdb-{tvdb}-abs-s{season}"
    return f"tvdb-{tvdb}-s{season}"


def episode_key(tvdb: int, ep: dict, absolute: bool = False) -> str:
    if absolute and ep.get("seasonNumber"):
        if ep.get("tvdbId"):
            return f"tvdb-{tvdb}-abs-e{ep['tvdbId']}"
        return f"tvdb-{tvdb}-abs-a{orders.absolute_number(ep)}"
    if ep.get("tvdbId"):
        return f"tvdb-{tvdb}-e{ep['tvdbId']}"
    return f"tvdb-{tvdb}-s{ep['seasonNumber']}e{ep['episodeNumber']}"


def guid(kind: str, key: str) -> str:
    return f"{IDENTIFIER}://{kind}/{key}"


def parse_key(key: str):
    """-> (kind, series tvdb id, extra, absolute) or (None, None, None, False)."""
    if m := _SHOW_KEY.match(key):
        return "show", int(m.group(1)), None, False
    if m := _SEASON_KEY.match(key):
        return "season", int(m.group(1)), int(m.group(2)), False
    if m := _EP_KEY.match(key):
        return "episode", int(m.group(1)), ("id", int(m.group(2))), False
    if m := _EP_NUM_KEY.match(key):
        return "episode", int(m.group(1)), ("number", (int(m.group(2)), int(m.group(3)))), False
    if m := _ABS_SEASON_KEY.match(key):
        return "season", int(m.group(1)), int(m.group(2)), True
    if m := _ABS_EP_KEY.match(key):
        return "episode", int(m.group(1)), ("id", int(m.group(2))), True
    if m := _ABS_EP_NUM_KEY.match(key):
        return "episode", int(m.group(1)), ("absolute", int(m.group(2))), True
    return None, None, None, False


# ------------------------------------------------------------------ building items

def _image(images, kind):
    for img in images or []:
        if img.get("coverType") == kind and img.get("remoteUrl"):
            return img["remoteUrl"]
    return None


def show_images(show: Show) -> list[dict]:
    """TheTVDB pictures (via Sonarr) first, so Plex makes them the default; TMDB's after them."""
    title = show.series.get("title") or ""
    out = []
    for cover, kind in (("poster", "coverPoster"), ("fanart", "background"), ("clearlogo", "clearLogo")):
        url = _image(show.series.get("images"), cover)
        if url:
            out.append({"type": kind, "url": url, "alt": title})
    images = (show.tmdb_show or {}).get("images") or {}
    for p in (images.get("posters") or [])[:10]:
        out.append({"type": "coverPoster", "url": TMDB_IMAGE + p["file_path"], "alt": title})
    for b in (images.get("backdrops") or [])[:10]:
        out.append({"type": "background", "url": TMDB_IMAGE + b["file_path"], "alt": title})
    return out


def season_poster(show: Show, season: int) -> str | None:
    for s in show.series.get("seasons") or []:
        if s.get("seasonNumber") == season:
            url = _image(s.get("images"), "poster")
            if url:
                return url
    tmdb = show.tmdb_seasons.get(str(season)) or {}
    if tmdb.get("poster_path"):
        return TMDB_IMAGE + tmdb["poster_path"]
    return None


def show_item(show: Show) -> dict:
    s = show.series
    key = show_key(show.tvdb_id)
    item = {
        "ratingKey": key,
        "key": f"/library/metadata/{key}",
        "guid": guid("show", key),
        "type": "show",
        "title": s.get("title") or "",
        "summary": s.get("overview") or "",
    }
    if s.get("year"):
        item["year"] = int(s["year"])
    if s.get("firstAired"):
        item["originallyAvailableAt"] = str(s["firstAired"])[:10]
    ids = [{"id": f"tvdb://{show.tvdb_id}"}]
    if s.get("tmdbId"):
        ids.append({"id": f"tmdb://{s['tmdbId']}"})
    if s.get("imdbId"):
        ids.append({"id": f"imdb://{s['imdbId']}"})
    item["Guid"] = ids
    item["SeasonType"] = orders.season_types(show.episodes)  # the show's Episode ordering menu in Plex
    images = show_images(show)
    if images:
        item["Image"] = images
        poster = next((i["url"] for i in images if i["type"] == "coverPoster"), None)
        art = next((i["url"] for i in images if i["type"] == "background"), None)
        if poster:
            item["thumb"] = poster
        if art:
            item["art"] = art
    # Cast, genres, studio, content rating and theme music are left out on purpose:
    # Plex Series, second in the agent, fills them.
    return item


def season_item(show: Show, season: int, absolute: bool = False) -> dict:
    tvdb = show.tvdb_id
    absolute = absolute and season != 0
    key = season_key(tvdb, season, absolute)
    pkey = show_key(tvdb)
    eps = show.absolute_episodes() if absolute else show.season_episodes(season)
    item = {
        "ratingKey": key,
        "key": f"/library/metadata/{key}",
        "guid": guid("season", key),
        "type": "season",
        "title": "Specials" if season == 0 else f"Season {season}",
        "index": season,
        "parentRatingKey": pkey,
        "parentKey": f"/library/metadata/{pkey}",
        "parentGuid": guid("show", pkey),
        "parentType": "show",
        "parentTitle": show.series.get("title") or "",
        "leafCount": len(eps),
    }
    poster = season_poster(show, season)
    if poster:
        item["thumb"] = poster
    first = min((e["airDate"] for e in eps if e.get("airDate")), default=None) if absolute else \
        next((e.get("airDate") for e in eps if e.get("airDate")), None)
    if first:
        item["originallyAvailableAt"] = first
        item["year"] = int(first[:4])
    return item


def episode_item(show: Show, ep: dict, absolute: bool = False) -> dict:
    """In the Absolute order a regular episode sits in season 1 at its absolute number, with the same text."""
    tvdb = show.tvdb_id
    absolute = absolute and bool(ep["seasonNumber"])
    season = 1 if absolute else ep["seasonNumber"]
    number = orders.absolute_number(ep) if absolute else ep["episodeNumber"]
    key = episode_key(tvdb, ep, absolute)
    skey, pkey = season_key(tvdb, season, absolute), show_key(tvdb)
    # TMDB's fill first, then TVmaze's, which only ever holds what TMDB left.
    fills = [f for f in (show.result.fills.get(ep["id"]), show.backup.fills.get(ep["id"])) if f]
    title = (ep.get("title") or "").strip()
    filled_title = next((f.title for f in fills if f.title), None)
    if filled_title:
        title = filled_title
    if not title:
        title = f"Episode {ep['episodeNumber']}"
    summary = (ep.get("overview") or "").strip() or next((f.summary for f in fills if f.summary), "")
    item = {
        "ratingKey": key,
        "key": f"/library/metadata/{key}",
        "guid": guid("episode", key),
        "type": "episode",
        "title": title,
        # Always sent, even empty, so Plex Series never fills it by its own numbering.
        "summary": summary,
        "index": number,
        "parentIndex": season,
        "parentRatingKey": skey,
        "parentKey": f"/library/metadata/{skey}",
        "parentGuid": guid("season", skey),
        "parentType": "season",
        "parentTitle": "Specials" if season == 0 else f"Season {season}",
        "grandparentRatingKey": pkey,
        "grandparentKey": f"/library/metadata/{pkey}",
        "grandparentGuid": guid("show", pkey),
        "grandparentType": "show",
        "grandparentTitle": show.series.get("title") or "",
    }
    if ep.get("airDate"):
        item["originallyAvailableAt"] = ep["airDate"]
        item["year"] = int(ep["airDate"][:4])
    if ep.get("runtime"):
        item["duration"] = int(ep["runtime"]) * 60000
    if ep.get("tvdbId"):
        item["Guid"] = [{"id": f"tvdb://{ep['tvdbId']}"}]
    thumb = _image(ep.get("images"), "screenshot") or next((f.thumb for f in fills if f.thumb), None)
    if thumb:
        item["thumb"] = thumb
        item["Image"] = [{"type": "snapshot", "url": thumb, "alt": title}]
    return item


# ------------------------------------------------------------------ the app

def create_app(
    settings: Settings,
    sonarr: SonarrClient,
    tmdb: TmdbClient | None,
    reports: ReportStore | None = None,
    builder: ShowBuilder | None = None,
    tvmaze: TvmazeClient | None = None,
) -> Flask:
    app = Flask(__name__)
    reports = reports or ReportStore()

    @app.before_request
    def note_request():
        # Debug level only. The path alone: Plex can send its token in the query string, which is never logged.
        log.debug("request: %s %s", request.method, request.path)
    builder = builder or ShowBuilder(sonarr, tmdb, reports, tvmaze=tvmaze)

    def container(items, offset=0, total=None, extra=None):
        body = {
            "identifier": IDENTIFIER,
            "offset": offset,
            "size": len(items),
            "totalSize": len(items) if total is None else total,
            "Metadata": items,
        }
        if extra:
            body.update(extra)
        return jsonify({"MediaContainer": body})

    def paging(default_size=20):
        def read(name, default):
            raw = request.args.get(name, request.headers.get(name))
            try:
                return int(raw)
            except (TypeError, ValueError):
                return default
        start = max(0, read("X-Plex-Container-Start", 0))
        size = max(0, read("X-Plex-Container-Size", default_size))
        return start, size

    def page(items):
        start, size = paging()
        return container(items[start:start + size], offset=start, total=len(items))

    def wants_children(source=None):
        raw = (source or {}).get("includeChildren", request.args.get("includeChildren"))
        return str(raw).lower() in ("1", "true", "yes")

    def series_for(tvdb: int) -> dict | None:
        return sonarr.series_by_tvdb(tvdb)

    def load(tvdb: int) -> Show | None:
        series = series_for(tvdb)
        return builder.build(series) if series else None

    def asked_order(*sources):
        """The order Plex named (query, or a match's hints), logged at debug level: only its name and value."""
        asked = orders.requested(*sources, request.args)
        if asked:
            log.debug("episode order on %s %s: %s=%r", request.method, request.path, asked[0], asked[1][:60])
        return asked

    def absolute_for(show: Show, *sources) -> bool:
        return orders.wants_absolute(asked_order(*sources), show.episodes, show.series.get("title") or "")

    def seasons_of(show: Show, absolute: bool) -> list[dict]:
        numbers = show.absolute_season_numbers() if absolute else show.season_numbers()
        return [season_item(show, n, absolute) for n in numbers]

    def episodes_of(show: Show, season: int, absolute: bool) -> list[dict]:
        if absolute and season != 0:
            return [episode_item(show, e, True) for e in show.absolute_episodes()]
        return [episode_item(show, e) for e in show.season_episodes(season)]

    def has_season(show: Show, season: int, absolute: bool) -> bool:
        return season in (show.absolute_season_numbers() if absolute else show.season_numbers())

    @app.errorhandler(SonarrUnreachable)
    @app.errorhandler(Unavailable)
    def try_later(exc):
        log.warning("answering 503: %s", exc)
        return jsonify({"error": "try again later", "detail": str(exc)}), 503

    @app.errorhandler(SonarrError)
    def sonarr_setup(exc):
        log.error("Sonarr problem: %s", exc)
        return jsonify({"error": "try again later", "detail": str(exc)}), 503

    def not_found(what="not found"):
        return jsonify({"error": what}), 404

    # ---------------------------------------------------------- description

    @app.get("/")
    def describe():
        schemes = [{"scheme": IDENTIFIER}]
        return jsonify({"MediaProvider": {
            "identifier": IDENTIFIER,
            "title": "Episodarr",
            "version": __version__,
            "Types": [{"type": t, "Scheme": schemes} for t in (SHOW, SEASON, EPISODE)],
            "Feature": [
                {"type": "metadata", "key": "/library/metadata"},
                {"type": "match", "key": "/library/metadata/matches"},
            ],
        }})

    # ---------------------------------------------------------- matching

    def tvdb_from_guid(value) -> int | None:
        if not value:
            return None
        text = str(value)
        if m := re.match(rf"^{re.escape(IDENTIFIER)}://(?:show|season|episode)/tvdb-(\d+)", text):
            return int(m.group(1))
        if m := re.match(r"^tvdb://(\d+)$", text):
            return int(m.group(1))
        return None

    def find_show(hints, title_key) -> dict | None:
        found = look_up_show(hints, title_key)
        if found is None and sonarr.recheck_series():  # maybe added to Sonarr after the saved list was read
            found = look_up_show(hints, title_key)
        return found

    def look_up_show(hints, title_key) -> dict | None:
        for g in (hints.get("guid"), hints.get("parentGuid"), hints.get("grandparentGuid")):
            tvdb = tvdb_from_guid(g)
            if tvdb:
                found = series_for(tvdb)
                if found:
                    return found
        year = hints.get("year")
        try:
            year = int(year) if year else None
        except (TypeError, ValueError):
            year = None
        return find_series(sonarr.series(), hints.get("filename"), hints.get(title_key), year)

    @app.post("/library/metadata/matches")
    def matches():
        hints = request.get_json(silent=True) or request.form.to_dict() or request.args.to_dict()
        log.debug("match hints: %s", hints)
        raw_type = hints.get("type")
        try:
            kind = int(raw_type or 0)
        except (TypeError, ValueError):
            kind = -1
        if raw_type not in (None, "") and kind not in (SHOW, SEASON, EPISODE):
            # A movie, music or other non-TV library is using Episodarr. Answer with an error, not
            # "no match": on an error Plex skips the item and keeps the details it already has.
            log.warning("refused a match for media type %r: Episodarr is for TV libraries only. "
                        "Switch that library back to its usual agent.", raw_type)
            return jsonify({"error": "Episodarr is for TV libraries only"}), 503
        if kind == SHOW:
            series = find_show(hints, "title")
            if not series:
                return container([])
            asked_order(hints)  # logged only: a show match answers the same in every order
            item = show_item(builder.build(series))
            item["score"] = 100
            return container([item])
        if kind == SEASON:
            series = find_show(hints, "parentTitle")
            if not series:
                return container([])
            show = builder.build(series)
            absolute = absolute_for(show, hints)
            try:
                number = int(hints.get("index"))
            except (TypeError, ValueError):
                return container([])
            if not has_season(show, number, absolute):
                return container([])
            item = season_item(show, number, absolute)
            item["score"] = 100
            if wants_children(hints):
                kids = episodes_of(show, number, absolute)
                item["Children"] = {"size": len(kids), "Metadata": kids}
            return container([item])
        if kind == EPISODE:
            series = find_show(hints, "grandparentTitle")
            if not series:
                return container([])
            show = builder.build(series)
            try:
                season, number = int(hints.get("parentIndex")), int(hints.get("index"))
            except (TypeError, ValueError):
                return container([])  # matching an episode by date alone is not offered
            ep = next((e for e in show.episodes if (e["seasonNumber"], e["episodeNumber"]) == (season, number)), None)
            if not ep:
                return container([])
            item = episode_item(show, ep)
            item["score"] = 100
            return container([item])
        return container([])

    # ---------------------------------------------------------- details

    def find_episode(show: Show, extra, absolute: bool = False):
        """An Absolute-order key only finds an episode that still has a number of its own in that order."""
        how, value = extra
        pool = show.absolute_episodes() if absolute else show.episodes
        for e in pool:
            if how == "id" and e.get("tvdbId") == value:
                return e
            if how == "number" and not e.get("tvdbId") and (e["seasonNumber"], e["episodeNumber"]) == value:
                return e
            if how == "absolute" and not e.get("tvdbId") and e.get("absoluteEpisodeNumber") == value:
                return e
        return None

    @app.get("/library/metadata/<key>")
    def details(key):
        kind, tvdb, extra, absolute = parse_key(key)
        if kind is None:
            return not_found("unknown id")
        show = load(tvdb)
        if show is None:
            return not_found()
        if kind == "show":
            item = show_item(show)
            if wants_children():
                kids = seasons_of(show, absolute_for(show))
                item["Children"] = {"size": len(kids), "Metadata": kids}
            return container([item])
        if kind == "season":
            if not has_season(show, extra, absolute):
                return not_found()
            item = season_item(show, extra, absolute)
            if wants_children():
                kids = episodes_of(show, extra, absolute)
                item["Children"] = {"size": len(kids), "Metadata": kids}
            return container([item])
        ep = find_episode(show, extra, absolute)
        return container([episode_item(show, ep, absolute)]) if ep else not_found()

    @app.get("/library/metadata/<key>/children")
    def children(key):
        kind, tvdb, extra, absolute = parse_key(key)
        if kind not in ("show", "season"):
            return not_found("unknown id")
        show = load(tvdb)
        if show is None:
            return not_found()
        if kind == "show":
            return page(seasons_of(show, absolute_for(show)))
        if not has_season(show, extra, absolute):
            return not_found()
        return page(episodes_of(show, extra, absolute))

    @app.get("/library/metadata/<key>/grandchildren")
    def grandchildren(key):
        kind, tvdb, _, _ = parse_key(key)
        if kind != "show":
            return not_found("unknown id")
        show = load(tvdb)
        if show is None:
            return not_found()
        if absolute_for(show):
            return page(episodes_of(show, 0, False) + episodes_of(show, 1, True))
        return page([episode_item(show, e) for e in show.all_episodes()])

    @app.get("/library/metadata/<key>/images")
    def images(key):
        kind, tvdb, extra, absolute = parse_key(key)
        if kind is None:
            return not_found("unknown id")
        show = load(tvdb)
        if show is None:
            return not_found()
        if kind == "show":
            pics = show_images(show)
        elif kind == "season":
            pics = [] if absolute and not has_season(show, extra, True) else season_images(show, extra)
        else:
            ep = find_episode(show, extra, absolute)
            pics = episode_item(show, ep, absolute).get("Image", []) if ep else []
        return jsonify({"MediaContainer": {
            "identifier": IDENTIFIER, "offset": 0, "size": len(pics), "totalSize": len(pics), "Image": pics,
        }})

    def season_images(show: Show, season: int) -> list[dict]:
        """TheTVDB's season poster first (the default), then TMDB's as choices.
        Offering TMDB's matters: Plex drops a locked poster the agent no longer offers."""
        pics = []
        own = season_poster(show, season)
        if own:
            pics.append({"type": "coverPoster", "url": own})
        tmdb_id = show.series.get("tmdbId")
        if tmdb and tmdb_id:
            try:
                for p in tmdb.season_images(tmdb_id, season)[:10]:
                    url = TMDB_IMAGE + p["file_path"]
                    if url != own:
                        pics.append({"type": "coverPoster", "url": url})
            except Exception as exc:  # pictures are optional; never fail the request for them
                log.info("TMDB season pictures unavailable: %s", exc)
        return pics

    @app.get("/library/metadata/<key>/extras")
    def extras(key):
        return container([])

    # ---------------------------------------------------------- health and report

    def wants_html() -> bool:
        # Browsers rank text/html above everything; curl and monitoring tools send */* or ask for JSON.
        accept = request.accept_mimetypes
        return accept["text/html"] > accept["application/json"]

    def health_answer(as_html: bool):
        page_ = health(settings, sonarr, tmdb.check if tmdb else None, tvmaze.check if tvmaze else None)
        code = 200 if page_["status"] == "ok" else 503
        if not as_html:
            return jsonify(page_), code
        shows = reports.all()  # from memory: no second trip to Sonarr
        headline = (overview(shows, tmdb is not None, tvmaze is not None)["headline"] if shows
                    else "No show has been checked yet. Shows appear after Plex refreshes them.")
        return Response(render_health(page_, headline), status=code, mimetype="text/html")

    @app.get("/health")
    def health_page():
        return health_answer(wants_html())

    @app.get("/health.json")
    def health_json():
        return health_answer(False)

    def current_reports() -> list[dict]:
        # Shows removed from Sonarr drop off; if Sonarr can't be read now, keep everything.
        try:
            reports.keep_only({int(s["tvdbId"]) for s in sonarr.series() if s.get("tvdbId")})
        except Exception:  # noqa: BLE001 - the report must still show
            pass
        return reports.all()

    @app.get("/report.json")
    def report_json():
        shows = current_reports()
        return jsonify({"summary": overview(shows, tmdb is not None, tvmaze is not None), "shows": shows})

    @app.get("/favicon.svg")
    def favicon():
        return Response(FAVICON, mimetype="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/report")
    def report_page():
        return Response(render_report(current_reports(), tmdb is not None, tvmaze is not None, request.args.get("q")),
                        mimetype="text/html")

    return app
