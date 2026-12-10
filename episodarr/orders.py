"""Episode orders a show can be served in (Plex: show > Edit > Advanced > Episode ordering).

Plex lists the orders a show answer offers (its SeasonType list), and sends the one the user picked back as
`episodeOrder` on the show request. It then fetches seasons and episodes by key alone, so the Absolute order
has its own keys (see provider.py). The normal order is today's: nothing changes for a show unless someone
picks Absolute for it.

Absolute order: every regular episode in season 1, numbered by Sonarr's absolute number (TheTVDB's).
It is only offered when those numbers run tidily from 1 to the number of regular episodes, because TheTVDB's
absolute numbers are sometimes untidy (gaps, or a first episode numbered 101), and an order built from them
would put episodes on numbers nobody's files use.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

# Plex's own ids for TheTVDB's orders (its old built-in TheTVDB agent used them). Plex's Episode ordering menu
# only lists a provider's orders under ids it knows: new ids such as "episodarrAbsolute" were stored but never
# shown (tested on Plex 1.43, 2026-12-10). A show left on one of these ids by the old agent gets that order.
AIRED_ID = "tvdbAiring"
ABSOLUTE_ID = "tvdbAbsolute"

SEASON_TYPES = {
    AIRED_ID: {"id": AIRED_ID, "source": "tvdb", "tag": "Aired", "title": "TheTVDB via Sonarr (Aired)"},
    ABSOLUTE_ID: {"id": ABSOLUTE_ID, "source": "tvdb", "tag": "Absolute", "title": "TheTVDB via Sonarr (Absolute)"},
}

# Plex's docs use both spellings; Plex 1.43.5 was seen sending the first.
PARAM_NAMES = ("episodeOrder", "episodeOrdering")


def _regular(episodes: list[dict]) -> list[dict]:
    return [e for e in episodes if e.get("seasonNumber", 0) > 0]


def _number(ep: dict) -> int | None:
    n = ep.get("absoluteEpisodeNumber")
    return n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else None


def absolute_offered(episodes: list[dict]) -> bool:
    """True when the regular episodes' absolute numbers are exactly 1..N, none missing or repeated."""
    regular = _regular(episodes)
    if not regular:
        return False
    numbers = [_number(e) for e in regular]
    if any(n is None for n in numbers):
        return False
    return sorted(numbers) == list(range(1, len(regular) + 1))


def season_types(episodes: list[dict]) -> list[dict]:
    """The orders to list for a show: the normal order always, Absolute when its numbers are tidy."""
    out = [dict(SEASON_TYPES[AIRED_ID])]
    if absolute_offered(episodes):
        out.append(dict(SEASON_TYPES[ABSOLUTE_ID]))
    return out


def requested(*sources) -> tuple[str, str] | None:
    """(parameter name, value) of the first order Plex named in any source (query args, match hints), or None."""
    for source in sources:
        if not hasattr(source, "get"):
            continue
        for name in PARAM_NAMES:
            value = source.get(name)
            if value not in (None, ""):
                return name, str(value).strip()
    return None


def wants_absolute(asked: tuple[str, str] | None, episodes: list[dict], title: str = "") -> bool:
    """Whether to answer in the Absolute order. Anything else (no order, the normal order, an order Episodarr
    Episodarr doesn't offer such as `tvdbDvd` or `tmdbAiring`) gets the normal order, never an empty answer."""
    if not asked:
        return False
    if asked[1] != ABSOLUTE_ID:
        return False
    if not absolute_offered(episodes):
        log.info("%s: the Absolute order was asked for, but Sonarr's absolute numbers for it aren't complete and "
                 "tidy, so it was answered in the normal order", title or "a show")
        return False
    return True


def absolute_episodes(episodes: list[dict], title: str = "") -> list[dict]:
    """The regular episodes that have a number of their own in the Absolute order, sorted by it.
    An episode with no absolute number, or sharing one, is left out and logged: never placed on a guess."""
    regular = _regular(episodes)
    counts: dict[int, int] = {}
    for e in regular:
        n = _number(e)
        if n is not None:
            counts[n] = counts.get(n, 0) + 1
    kept, left = [], []
    for e in regular:
        n = _number(e)
        (kept if n is not None and counts[n] == 1 else left).append(e)
    for e in left:
        n = _number(e)
        why = "has no absolute number in Sonarr" if n is None else f"shares absolute number {n} with another episode"
        log.info("%s S%02dE%02d %s, so it is left out of the Absolute order", title or "a show",
                 e.get("seasonNumber", 0), e.get("episodeNumber", 0), why)
    return sorted(kept, key=_number)


def absolute_number(ep: dict) -> int:
    n = _number(ep)
    if n is None:
        raise ValueError("episode has no absolute number")
    return n
