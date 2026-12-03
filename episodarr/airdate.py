"""Filling placeholder titles, empty summaries and missing thumbnails from TMDB, by air date.

Two passes (design decision 5):

Pass 1, candidates. For every Sonarr episode (not only the gaps, so the checks
have evidence), look for the one TMDB episode of the same kind (regular or
special) that aired the same day. With no same-day episode, one day either side
is allowed when exactly one TMDB episode is in that window and it isn't another
episode's same-day match. A TMDB episode claimed by two Sonarr episodes is dropped.

When several episodes share a day (a whole season released at once, or a double
episode), the date alone can't pair them, so titles do: a Sonarr episode is
paired with the one TMDB episode that day whose title agrees with it, when no
other episode that day agrees with either of them. When every other episode of
that day is paired this way and both sides have the same number that day, the
one left on each side is paired too, unless both have real titles that disagree.
Episode order is never used (48 Hours lists one day's two episodes in opposite
orders in Sonarr and TMDB).

Pass 2, season checks. A season is trusted when, among candidates where both
sides have real titles, at least 3 can be compared and 90% agree (title check);
or, when fewer than 3 can be compared, at least 3 candidates exist and 90% share
one numbering offset (pattern check). Untrusted seasons get no fills.

Pass 3, neighbours. Each fill must also agree with its nearest neighbours: the
episodes around it must have date matches with the same numbering offset, and
the nearest two with real titles on each side must agree. A season-wide 90% can
hide a short shifted stretch (Dateline: Secrets Uncovered season 9 on real data).

Specials (season 0) are never filled: on real data their dates disagree between
the two databases too often.

The air date never decides numbering or which file is which episode; it only
decides where missing text and pictures may come from.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from .titles import is_placeholder, same_title

MIN_COMPARED = 3
MIN_AGREEMENT = 0.9
TMDB_IMAGE = "https://image.tmdb.org/t/p/original"


class Why(str):
    """Why an episode wasn't filled. It reads as today's short evidence text (kept in
    /report.json and the log), and also carries a fixed kind and the facts behind it,
    so the report can explain it in plain words (report.py's wording table)."""

    kind: str
    facts: dict

    def __new__(cls, kind: str, detail: str, **facts):
        obj = super().__new__(cls, detail)
        obj.kind = kind
        obj.facts = facts
        return obj


@dataclass
class Candidate:
    sonarr_id: int
    season: int
    episode: int
    tmdb_season: int
    tmdb_episode: int
    tmdb_id: int
    date: str  # the Sonarr air date
    tmdb_date: str
    how: str  # "same day", "one day off", "same day, by title" or "same day, last one left"
    tmdb_title: str
    tmdb_summary: str
    tmdb_still: str | None
    url: str | None = None  # the source's web page for this episode (TVmaze), for the report's credit


@dataclass
class SeasonVerdict:
    season: int
    trusted: bool
    check: str  # "title", "pattern" or "none"
    compared: int = 0
    agreed: int = 0
    candidates: int = 0
    share: float | None = None  # agreement or pattern share
    reason: str = ""


@dataclass
class Fill:
    sonarr_id: int
    season: int
    episode: int
    title: str | None = None
    summary: str | None = None
    thumb: str | None = None
    evidence: Candidate | None = None


@dataclass
class MatchResult:
    fills: dict[int, Fill] = field(default_factory=dict)  # by Sonarr episode id
    seasons: dict[int, SeasonVerdict] = field(default_factory=dict)
    candidates: dict[int, Candidate] = field(default_factory=dict)
    unmatched: dict[int, Why] = field(default_factory=dict)  # Sonarr id -> why (gaps only)
    # Whether the source has a real title for any regular (non-special) episode of the show. Defaults to
    # true, the safe answer: the report only treats a source as untitled when match() found it so.
    titled: bool = True
    # For the report only (no check reads these, so they never change a fill):
    # Sonarr's regular seasons where the source lists no regular episode on any of the season's air dates, a day
    # either side included (Monster season 1 against a TVmaze show that holds another story of the anthology).
    seasons_not_listed: set[int] = field(default_factory=set)
    # Specials with a real title the source lists on a regular episode's own air date, by Sonarr id (Top Gear
    # S22E08 and TVmaze's "The Big Send Off Special"). Same day only, never a day either side.
    special_titles: dict[int, list[dict]] = field(default_factory=dict)


def _kind(season_number: int) -> str:
    return "special" if season_number == 0 else "regular"


def _tmdb_episodes(tmdb_seasons: dict) -> list[dict]:
    out = []
    for season in (tmdb_seasons or {}).values():
        for ep in (season or {}).get("episodes") or []:
            if isinstance(ep, dict) and ep.get("air_date") and ep.get("id") is not None:
                out.append(ep)
    return out


def _day(text: str, delta: int) -> str:
    return (date.fromisoformat(text) + timedelta(days=delta)).isoformat()


def _needs(ep: dict) -> bool:
    return is_placeholder(ep.get("title")) or not (ep.get("overview") or "").strip() or not _has_thumb(ep)


def _has_thumb(ep: dict) -> bool:
    return any(i.get("coverType") == "screenshot" and i.get("remoteUrl") for i in ep.get("images") or [])


def _pair_shared_day(mine: list[dict], theirs: list[dict]) -> dict[int, tuple[dict, str]]:
    """Pair the Sonarr and TMDB episodes of one day that has several on either side.

    By title first: a pair needs titles that agree, and neither side may agree with
    anything else that day. Then, when exactly one episode is left on each side and
    both sides had the same number that day, those two are paired, unless both have
    real titles (which then disagree, or they'd have paired by title).
    """
    if not theirs:
        return {}
    agrees = {
        ep["id"]: [t for t in theirs if same_title(ep.get("title"), t.get("name"))] for ep in mine
    }
    taken_by: Counter = Counter(t["id"] for found in agrees.values() for t in found)
    paired: dict[int, tuple[dict, str]] = {}
    for ep in mine:
        found = agrees[ep["id"]]
        if len(found) == 1 and taken_by[found[0]["id"]] == 1:
            paired[ep["id"]] = (found[0], "same day, by title")
    used = {t["id"] for t, _ in paired.values()}
    left_mine = [ep for ep in mine if ep["id"] not in paired]
    left_theirs = [t for t in theirs if t["id"] not in used]
    if len(mine) == len(theirs) and len(left_mine) == 1 and len(left_theirs) == 1:
        ep, tm = left_mine[0], left_theirs[0]
        if is_placeholder(ep.get("title")) or is_placeholder(tm.get("name")):
            paired[ep["id"]] = (tm, "same day, last one left")
    return paired


def _title_fact(ep: dict) -> dict:
    """A source episode's title, date and page link (TVmaze has one), as the report shows it."""
    return {"title": (ep.get("name") or "").strip(), "date": ep.get("air_date"), "url": ep.get("url")}


def find_candidates(sonarr_episodes: list[dict], tmdb_seasons: dict) -> tuple[dict[int, Candidate], dict[int, Why]]:
    """Pass 1. Returns (candidates by Sonarr id, reasons for Sonarr episodes with no candidate)."""
    tmdb_by_day: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for ep in _tmdb_episodes(tmdb_seasons):
        tmdb_by_day[(_kind(ep.get("season_number") or 0), ep["air_date"])].append(ep)

    sonarr_days = Counter(
        (_kind(e["seasonNumber"]), e["airDate"]) for e in sonarr_episodes if e.get("airDate")
    )

    found: dict[int, tuple[dict, dict, str]] = {}
    why: dict[int, Why] = {}
    shared_days: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for ep in sonarr_episodes:
        day = ep.get("airDate")
        if not day:
            why[ep["id"]] = Why("no_air_date", "no air date in Sonarr")
            continue
        kind = _kind(ep["seasonNumber"])
        same = tmdb_by_day.get((kind, day), [])
        if sonarr_days[(kind, day)] > 1 or len(same) > 1:
            shared_days[(kind, day)].append(ep)  # several on one day: paired by title below
            continue
        if len(same) == 1:
            found[ep["id"]] = (ep, same[0], "same day")
            continue
        near = tmdb_by_day.get((kind, _day(day, -1)), []) + tmdb_by_day.get((kind, _day(day, 1)), [])
        if len(near) == 1 and not sonarr_days[(kind, near[0]["air_date"])]:
            found[ep["id"]] = (ep, near[0], "one day off")
        elif near:
            why[ep["id"]] = Why("tmdb_near_taken", f"{len(near)} TMDB {kind} episodes within a day of {day}, or taken",
                               count=len(near), date=day)
        else:
            why[ep["id"]] = Why("tmdb_none_near", f"no TMDB {kind} episode within a day of {day}", date=day, episode_kind=kind)

    for (kind, day), mine in shared_days.items():
        theirs = tmdb_by_day.get((kind, day), [])
        paired = _pair_shared_day(mine, theirs)
        # Whichever episode of that day it is, none has a title here (a binge season of "Episode N").
        untitled = bool(theirs) and all(is_placeholder(t.get("name")) for t in theirs)
        # The real titles the source lists that day, for the report: whichever this episode is, it may be one.
        titles = [_title_fact(t) for t in theirs if not is_placeholder(t.get("name"))]
        for ep in mine:
            if ep["id"] in paired:
                tm, how = paired[ep["id"]]
                found[ep["id"]] = (ep, tm, how)
            elif len(mine) > 1:
                why[ep["id"]] = Why("sonarr_same_day", f"{len(mine)} Sonarr {kind} episodes on {day}",
                                   count=len(mine), date=day, untitled=untitled, titles=titles, listed=len(theirs),
                                   episode_kind=kind)
            else:
                why[ep["id"]] = Why("tmdb_same_day", f"{len(theirs)} TMDB {kind} episodes on {day}",
                                   count=len(theirs), date=day, untitled=untitled, titles=titles, listed=len(theirs),
                                   episode_kind=kind)

    # One-to-one: a TMDB episode claimed twice is given to neither.
    claims = Counter(t["id"] for _, t, _ in found.values())
    candidates: dict[int, Candidate] = {}
    for sid, (ep, tm, how) in found.items():
        if claims[tm["id"]] > 1:
            why[sid] = Why("tmdb_claimed_twice", "the same TMDB episode fits more than one Sonarr episode",
                           titles=[] if is_placeholder(tm.get("name")) else [_title_fact(tm)])
            continue
        still = tm.get("still_path")
        candidates[sid] = Candidate(
            sonarr_id=sid,
            season=ep["seasonNumber"],
            episode=ep["episodeNumber"],
            tmdb_season=tm.get("season_number") or 0,
            tmdb_episode=tm.get("episode_number") or 0,
            tmdb_id=tm["id"],
            date=ep["airDate"],
            tmdb_date=tm["air_date"],
            how=how,
            tmdb_title=(tm.get("name") or "").strip(),
            tmdb_summary=(tm.get("overview") or "").strip(),
            # TMDB gives a path on its image host; TVmaze gives a full link.
            tmdb_still=tm.get("still_url") or ((TMDB_IMAGE + still) if still else None),
            url=tm.get("url"),
        )
    return candidates, why


def check_seasons(sonarr_episodes: list[dict], candidates: dict[int, Candidate]) -> dict[int, SeasonVerdict]:
    """Pass 2."""
    by_id = {e["id"]: e for e in sonarr_episodes}
    per_season: dict[int, list[Candidate]] = defaultdict(list)
    for c in candidates.values():
        per_season[c.season].append(c)
    seasons = sorted({e["seasonNumber"] for e in sonarr_episodes})

    verdicts = {}
    for season in seasons:
        cands = per_season.get(season, [])
        if season == 0:
            # Tested on real data: specials' dates disagree between the two databases
            # too often (Top Gear "Best of (2)" dated like TMDB's "Best of (1)").
            verdicts[0] = SeasonVerdict(
                0, False, "none", candidates=len(cands),
                reason="specials are never filled from TMDB (their dates are too unreliable)",
            )
            continue
        comparable = [
            c for c in cands
            if not is_placeholder(by_id[c.sonarr_id].get("title")) and not is_placeholder(c.tmdb_title)
        ]
        if len(comparable) >= MIN_COMPARED:
            agreed = sum(same_title(by_id[c.sonarr_id]["title"], c.tmdb_title) for c in comparable)
            share = agreed / len(comparable)
            ok = share >= MIN_AGREEMENT
            verdicts[season] = SeasonVerdict(
                season, ok, "title", compared=len(comparable), agreed=agreed, candidates=len(cands), share=share,
                reason=f"{agreed} of {len(comparable)} known titles agree ({share:.0%})"
                + ("" if ok else f", below {MIN_AGREEMENT:.0%}"),
            )
        elif len(cands) >= MIN_COMPARED:
            offsets = Counter((c.tmdb_season - c.season, c.tmdb_episode - c.episode) for c in cands)
            (best, n), = offsets.most_common(1)
            share = n / len(cands)
            ok = share >= MIN_AGREEMENT
            verdicts[season] = SeasonVerdict(
                season, ok, "pattern", compared=len(comparable), agreed=n, candidates=len(cands), share=share,
                reason=f"{n} of {len(cands)} date matches follow one numbering pattern ({share:.0%})"
                + ("" if ok else f", below {MIN_AGREEMENT:.0%}"),
            )
        else:
            verdicts[season] = SeasonVerdict(
                season, False, "none", compared=len(comparable), candidates=len(cands),
                reason=f"only {len(cands)} date matches, too few to check",
            )
    return verdicts


NEIGHBOURS = 2  # known neighbours checked on each side of a fill


def _offset(c: Candidate) -> tuple[int, int]:
    return (c.tmdb_season - c.season, c.tmdb_episode - c.episode)


def neighbour_check(
    season_eps: list[dict], index: int, candidates: dict[int, Candidate], by_title_check: bool
) -> Why | None:
    """Pass 3, for one episode about to be filled. Returns None if it passes, else the reason.

    Walking outward on each side within the Sonarr season, every episode passed
    must have a date match with the same numbering offset, and the first
    NEIGHBOURS episodes with real titles on both sides must agree. This catches
    a local shift (Dateline season 9) that a season-wide 90% can hide. In a
    season trusted by its titles, at least one agreeing neighbour must be found.
    """
    me = candidates[season_eps[index]["id"]]
    seen = 0
    for step in (-1, 1):
        j, found = index + step, 0
        while 0 <= j < len(season_eps) and found < NEIGHBOURS:
            nb = season_eps[j]
            c = candidates.get(nb["id"])
            label = f"S{nb['seasonNumber']:02d}E{nb['episodeNumber']:02d}"
            if c is None:
                return Why("neighbour_no_match", f"neighbour {label} has no date match", neighbour=label)
            if _offset(c) != _offset(me):
                return Why("neighbour_other_pattern", f"neighbour {label} follows a different numbering pattern",
                           neighbour=label)
            if not is_placeholder(nb.get("title")) and not is_placeholder(c.tmdb_title):
                if not same_title(nb["title"], c.tmdb_title):
                    return Why("neighbour_title_differs",
                               f"neighbour {label}'s title disagrees ({nb['title']!r} vs {c.tmdb_title!r})",
                               neighbour=label, sonarr_title=nb["title"], tmdb_title=c.tmdb_title)
                found += 1
            j += step
        seen += found
    if by_title_check and not seen:
        return Why("no_known_neighbour", "no neighbour with a known title to confirm it")
    return None


def _titled(tmdb_seasons: dict) -> bool:
    """True when any regular-season episode the source lists has a real title. Specials are left
    out: sites often name them ("Christmas Special") even for shows that don't name episodes."""
    return any(
        not is_placeholder(ep.get("name"))
        for number, season in (tmdb_seasons or {}).items()
        if str(number) != "0"
        for ep in (season or {}).get("episodes") or []
    )


def _what_the_source_lists(sonarr_episodes: list[dict], tmdb_seasons: dict) -> tuple[set[int], dict[int, list[dict]]]:
    """Report-only facts: (Sonarr regular seasons the source lists nothing for on any of their dates, a day either
    side included; titled specials the source lists on each regular episode's own air date)."""
    regular_days, specials_by_day = set(), defaultdict(list)
    for ep in _tmdb_episodes(tmdb_seasons):
        if _kind(ep.get("season_number") or 0) == "regular":
            regular_days.add(ep["air_date"])
        elif not is_placeholder(ep.get("name")):
            specials_by_day[ep["air_date"]].append(ep)
    dates: dict[int, set[str]] = defaultdict(set)
    special_titles: dict[int, list[dict]] = {}
    for ep in sonarr_episodes:
        day = ep.get("airDate")
        if ep["seasonNumber"] == 0 or not day:
            continue
        dates[ep["seasonNumber"]].add(day)
        if specials_by_day.get(day):
            special_titles[ep["id"]] = [_title_fact(t) for t in specials_by_day[day]]
    not_listed = {
        season for season, days in dates.items()
        if not any(_day(d, delta) in regular_days for d in days for delta in (-1, 0, 1))
    }
    return not_listed, special_titles


def match(sonarr_episodes: list[dict], tmdb_seasons: dict) -> MatchResult:
    """Run all three passes and decide the fills for one show."""
    candidates, why = find_candidates(sonarr_episodes, tmdb_seasons)
    verdicts = check_seasons(sonarr_episodes, candidates)
    not_listed, special_titles = _what_the_source_lists(sonarr_episodes, tmdb_seasons)
    result = MatchResult(seasons=verdicts, candidates=candidates, titled=_titled(tmdb_seasons),
                         seasons_not_listed=not_listed, special_titles=special_titles)
    ordered = sorted(sonarr_episodes, key=lambda e: (e["seasonNumber"], e["episodeNumber"]))
    by_season: dict[int, list[dict]] = defaultdict(list)
    for ep in ordered:
        by_season[ep["seasonNumber"]].append(ep)
    position = {ep["id"]: i for eps in by_season.values() for i, ep in enumerate(eps)}
    for ep in ordered:
        if not _needs(ep):
            continue
        cand = candidates.get(ep["id"])
        if cand is None:
            result.unmatched[ep["id"]] = why.get(ep["id"]) or Why("no_match", "no match")
            continue
        verdict = verdicts[ep["seasonNumber"]]
        if not verdict.trusted:
            result.unmatched[ep["id"]] = Why("season_untrusted", f"season {ep['seasonNumber']} not trusted: {verdict.reason}",
                                             season=ep["seasonNumber"])
            continue
        problem = neighbour_check(
            by_season[ep["seasonNumber"]], position[ep["id"]], candidates, verdict.check == "title"
        )
        if problem:
            result.unmatched[ep["id"]] = problem
            continue
        fill = Fill(ep["id"], ep["seasonNumber"], ep["episodeNumber"], evidence=cand)
        if is_placeholder(ep.get("title")) and not is_placeholder(cand.tmdb_title):
            fill.title = cand.tmdb_title
        if not (ep.get("overview") or "").strip() and cand.tmdb_summary:
            fill.summary = cand.tmdb_summary
        if not _has_thumb(ep) and cand.tmdb_still:
            fill.thumb = cand.tmdb_still
        if fill.title or fill.summary or fill.thumb:
            result.fills[ep["id"]] = fill
        else:
            result.unmatched[ep["id"]] = Why("tmdb_nothing_better", "TMDB has nothing better for this episode",
                                             untitled=is_placeholder(cand.tmdb_title))
    return result
