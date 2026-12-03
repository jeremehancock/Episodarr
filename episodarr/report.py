"""The episode data report, TheTVDB first: for every show Plex refreshed, how many episodes
came complete from TheTVDB (through Sonarr), which gaps were filled from TMDB (with the
evidence), and which were left as they were, each with a plain-English reason. A season
is only listed when TMDB wasn't trusted for it and that held an episode back. Shown at
/report. Never holds a key.

Every item is in one of three groups:
- problem: Episodarr couldn't do its job (TMDB unreachable or the key rejected);
- worth a look: an episode Episodarr still sends Plex with a placeholder title, while another site lists a real one;
- normal: everything else (a missing summary or picture, a season TMDB wasn't used for, specials, and
  "Episode N" titles every site checked agrees on, because the show doesn't name its episodes).

The report is kept in the data folder so a restart or an update doesn't empty it.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import date

from .airdate import MIN_AGREEMENT, Fill, MatchResult, SeasonVerdict, Why, _has_thumb
from .titles import is_placeholder

log = logging.getLogger("episodarr")

PROBLEM, WORTH_A_LOOK, NORMAL = "problem", "worth a look", "normal"
NEED = f"{MIN_AGREEMENT:.0%}"

_NUMBERS = {2: "Two", 3: "Three", 4: "Four", 5: "Five", 6: "Six", 7: "Seven", 8: "Eight", 9: "Nine"}


def nice_date(text: str | None) -> str:
    """'2018-01-21' -> '21 January 2018'."""
    try:
        d = date.fromisoformat(text or "")
    except ValueError:
        return text or "an unknown date"
    return f"{d.day} {d:%B %Y}"


def _count(n: int) -> str:
    return _NUMBERS.get(n, str(n))


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


@dataclass
class Backup:
    """What the second backup (TVmaze) did for one show.

    state: "off" (not set up or nothing was left to fill), "checked", "not_on_tvmaze" or "unreachable".
    fills: only the parts still missing after TMDB, by Sonarr episode id."""

    state: str = "off"
    result: MatchResult | None = None
    fills: dict[int, Fill] = field(default_factory=dict)


TVMAZE_PROBLEM = ("TVmaze couldn't be reached, so nothing was filled from it this time. The show was served "
                  "without it, and the next refresh tries again.")


# ------------------------------------------------------------------ wording

def season_text(v: SeasonVerdict) -> str:
    """Why a season wasn't trusted, in plain words."""
    if v.season == 0:
        return "Specials are never filled from TMDB, because the two sites often date them differently."
    if v.check == "title":
        differ = v.compared - v.agreed
        return (f"TMDB and Sonarr disagree on {differ} of the {v.compared} titles they both have, so Episodarr "
                f"doesn't trust TMDB's dates for this season (it needs {NEED} to agree).")
    if v.check == "pattern":
        return (f"Only {v.agreed} of the {v.candidates} episodes that matched by date follow one numbering pattern, "
                f"so Episodarr doesn't trust the matches in this season (it needs {NEED}).")
    if v.candidates == 0:
        return "No episode in this season matched a TMDB episode by date, so there's nothing to check it against."
    return (f"Only {_plural(v.candidates, 'episode')} in this season matched TMDB by date, too few to check "
            f"that the season lines up.")


def _trusted_text(v: SeasonVerdict) -> str:
    if v.check == "title":
        return f"{v.agreed} of the {v.compared} titles both sites have agree"
    return f"{v.agreed} of the {v.candidates} date matches follow one numbering pattern"


def _season_name(number) -> str:
    return "Specials" if number == 0 else f"Season {number}"


def _why_season(why: Why, seasons: dict) -> str:
    number = why.facts.get("season")
    v = seasons.get(number)
    return f"TMDB wasn't used for {_season_name(number).lower()}. " + (season_text(v) if v else "")


def _listed_nothing(w: Why) -> str:
    """Several Sonarr episodes on a day the site lists nothing on (reasons saved before this have no count)."""
    return f"TMDB lists no {_kind_word(w)} on {nice_date(w.facts['date'])}, so there was nothing to match."


def _kind_word(w: Why) -> str:
    """'regular episode' or 'special' when the reason says which kind it looked for (older saved ones don't)."""
    return {"regular": "regular episode", "special": "special"}.get((w.facts or {}).get("episode_kind"), "episode")


# One sentence for every kind of reason in airdate.py. A kind missing here fails a test.
WORDING = {
    "no_air_date": lambda w, s: "Sonarr has no air date for this episode, and Episodarr only matches by date.",
    "sonarr_same_day": lambda w, s: (
        _listed_nothing(w) if w.facts.get("listed") == 0 else
        f"{_count(w.facts['count'])} episodes aired on {nice_date(w.facts['date'])} (a double-episode night or a "
        f"whole season released at once, for example), so the date can't tell them apart. Their titles couldn't "
        f"either, and Episodarr doesn't guess which is which."),
    "tmdb_same_day": lambda w, s: (
        _listed_nothing(w) if w.facts.get("listed") == 0 else
        f"TMDB lists {w.facts['count']} episodes on {nice_date(w.facts['date'])}, and neither the date nor the "
        f"title can say which one this is."),
    "tmdb_near_taken": lambda w, s: (
        f"Nothing aired on {nice_date(w.facts['date'])} on TMDB, and the episodes a day either side are either "
        f"more than one or already matched to other episodes."),
    "tmdb_none_near": lambda w, s: (
        f"TMDB has no {_kind_word(w)} within a day of {nice_date(w.facts['date'])}. It may be missing from TMDB, or TMDB "
        f"has a different date for it."),
    "tmdb_claimed_twice": lambda w, s: (
        "One TMDB episode fits more than one of Sonarr's episodes, so Episodarr gave it to neither."),
    "season_untrusted": _why_season,
    "neighbour_no_match": lambda w, s: (
        f"The episode next to it ({w.facts['neighbour']}) has no TMDB match, so Episodarr can't confirm the "
        f"numbering lines up here."),
    "neighbour_other_pattern": lambda w, s: (
        f"Around this episode, TMDB numbers the episodes differently from Sonarr ({w.facts['neighbour']} lines up "
        f"with a different TMDB episode), so the match may be shifted."),
    "neighbour_title_differs": lambda w, s: (
        f"The episode next to it ({w.facts['neighbour']}) has a different title on TMDB (\"{w.facts['sonarr_title']}\" "
        f"in Sonarr, \"{w.facts['tmdb_title']}\" on TMDB), so the numbering may be shifted here."),
    "no_known_neighbour": lambda w, s: (
        "None of the episodes around it have a title both sites agree on, so there's nothing to confirm the match."),
    "tmdb_nothing_better": lambda w, s: "TMDB has this episode, but it's missing the same things.",
    "no_match": lambda w, s: "Episodarr found no TMDB episode for it.",
    # No TMDB check happened for the show at all (shows.py says which).
    "tmdb_off": lambda w, s: "TMDB isn't set up, so this stays as TheTVDB has it.",
    "not_on_tmdb": lambda w, s: "This show isn't on TMDB, so there was nowhere else to look.",
    "tmdb_no_episodes": lambda w, s: "TMDB has this show but no episode lists for it.",
}
NO_TMDB_KINDS = ("tmdb_off", "not_on_tmdb", "tmdb_no_episodes")

WHAT_TO_DO = ("If it looks right, set the title in Plex yourself (Plex keeps a title you set, even though Episodarr "
              "will keep listing the episode here), or add it on TheTVDB, where Sonarr gets it, so every Plex user "
              "gets it.")
KNOW_IT = ("If you know the title, you can set it in Plex yourself or add it on TheTVDB, where Sonarr gets it, so "
           "every Plex user gets it.")
SPLIT_SHOW = ("A site sometimes lists a show's seasons as separate shows, or doesn't have them, so Episodarr can't "
              "tell whether this episode has a title there.")
SPECIAL_NOTE = ("{site} lists {a_special} that day, {titles}, and Episodarr never pairs a regular episode with a "
                "special.")
NOTHING_THERE = ("sonarr_same_day", "tmdb_same_day", "tmdb_none_near")
SITE_PAGES = {"tmdb": ("TMDB", "https://www.themoviedb.org/tv/{id}"),
              "tvmaze": ("TVmaze", "https://www.tvmaze.com/shows/{id}")}
SHARED_DAY_KINDS = ("sonarr_same_day", "tmdb_same_day", "tmdb_claimed_twice")


def explain(why: Why | str, seasons: dict) -> str:
    kind = getattr(why, "kind", None)
    if kind in WORDING:
        return WORDING[kind](why, seasons)
    return str(why)


def _missing(ep: dict) -> list[str]:
    out = []
    if is_placeholder(ep.get("title")):
        out.append("title")
    if not (ep.get("overview") or "").strip():
        out.append("summary")
    if not _has_thumb(ep):
        out.append("picture")
    return out


def _and(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _fill_text(fill, source: str = "TMDB") -> str:
    c = fill.evidence
    got = [w for w, k in (("a title", "title"), ("a summary", "summary"), ("a picture", "thumb")) if getattr(fill, k)]
    when = {
        "same day": f"aired the same day ({nice_date(c.date)})",
        "same day, by title": (f"aired on {nice_date(c.date)} along with other episodes, and is the only one "
                               f"that day whose title matches"),
        "same day, last one left": (f"aired on {nice_date(c.date)} along with other episodes, and is the only "
                                    f"one left once the others were matched by title"),
    }.get(c.how, f"aired a day apart ({nice_date(c.date)} in Sonarr, {nice_date(c.tmdb_date)} on {source})")
    return (f"Got {_and(got)} from {source}'s S{c.tmdb_season:02d}E{c.tmdb_episode:02d} "
            f"\"{c.tmdb_title}\", which {when}.")


def _as_tvmaze(text: str) -> str:
    """The TMDB sentences hold for TVmaze too: the same rules, run against TVmaze's list."""
    return text.replace("TMDB", "TVmaze")


def _same_reason(a, b) -> bool:
    """Both sources failed for the identical reason (same kind, same episode or date). A season
    reason is never "the same": its explanation depends on that source's own season check."""
    return (getattr(a, "kind", None) == getattr(b, "kind", None) and getattr(a, "kind", None) != "season_untrusted"
            and _facts_but_titles(a) == _facts_but_titles(b))


def _facts_but_titles(why) -> dict:
    """A reason's facts without the titles and the count a source listed (each source has its own). Whether the
    source listed nothing that day is kept, because that changes the sentence."""
    facts = getattr(why, "facts", None) or {}
    out = {k: v for k, v in facts.items() if k not in ("titles", "listed")}
    if "listed" in facts:
        out["listed_nothing"] = facts["listed"] == 0
    return out


def _special_note(sid: int, why, res: MatchResult | None, site: str) -> str:
    """When a site lists no regular episode on or near the date but does list a special with a real title that
    very day (TVmaze's "The Big Send Off Special" on Top Gear S22E08's date), name it. It is never used as the
    episode's title: most same-day specials are extras ("Making Peaky Blinders")."""
    facts = getattr(why, "facts", None) or {}
    kind = getattr(why, "kind", None)
    if res is None or kind not in NOTHING_THERE or (kind != "tmdb_none_near" and facts.get("listed") != 0):
        return ""
    specials = res.special_titles.get(sid) or []
    if not specials:
        return ""
    titles = _and([f"\u201c{s['title']}\u201d" for s in specials])
    a_special = "a special" if len(specials) == 1 else "specials"
    return SPECIAL_NOTE.format(site=site, a_special=a_special, titles=titles)


def _with_note(text: str, note: str) -> str:
    return " ".join(t for t in (text, note) if t)


def _tvmaze_text(sid: int, tmdb_why, backup: Backup | None) -> str:
    """Why TVmaze didn't fill a gap either, or "" when TVmaze is off."""
    if backup is None or backup.state == "off":
        return ""
    if backup.state == "not_on_tvmaze":
        return "This show isn't on TVmaze either."
    if backup.state == "unreachable":
        return "TVmaze couldn't be reached this time."
    why = backup.result.unmatched.get(sid) if backup.result else None
    if why is None:
        return "TVmaze has this episode, but it's missing the same things."
    note = _special_note(sid, why, backup.result, "TVmaze")
    if _same_reason(why, tmdb_why):
        return _with_note("The same goes for TVmaze.", note)
    return _with_note("As for TVmaze: " + _as_tvmaze(explain(why, backup.result.seasons)), note)


def _fill_row(fill, by_id: dict, seasons: dict, source: str) -> dict:
    c = fill.evidence
    row = {
        "episode": f"S{fill.season:02d}E{fill.episode:02d}",
        "sonarr_title": by_id[fill.sonarr_id].get("title") or "",
        "source": source,
        "filled": [k for k in ("title", "summary", "thumb") if getattr(fill, k)],
        "new_title": fill.title,
        "tmdb_episode": f"S{c.tmdb_season:02d}E{c.tmdb_episode:02d}",
        "tmdb_title": c.tmdb_title,
        "date": c.date,
        "tmdb_date": c.tmdb_date,
        "how": c.how,
        "season_check": seasons[fill.season].reason,
        "explanation": _fill_text(fill, "TVmaze" if source == "tvmaze" else "TMDB"),
        "season_explanation": "Season trusted: " + _trusted_text(seasons[fill.season]) + ".",
    }
    if source == "tvmaze":
        row["tvmaze_url"] = c.url
    return row


# ------------------------------------------------------------------ one show

def _held_back_text(season: int, held: list[dict], v: SeasonVerdict, backup: Backup | None = None) -> str:
    shown = [f"{h['episode']} (missing {_and(['a ' + m for m in h['missing']])})" for h in held[:HELD_SHOWN]]
    rest = len(held) - len(shown)
    listed = _and(shown + ([f"{rest} more"] if rest else []))
    verb = "wasn't" if len(held) == 1 else "weren't"
    text = f"{_season_name(season)} kept Sonarr's data. {listed} {verb} filled from TMDB. " + season_text(v)
    tv = backup.result.seasons.get(season) if backup and backup.state == "checked" and backup.result else None
    if tv is not None and not tv.trusted:
        text += " TVmaze wasn't used for it either: " + _as_tvmaze(season_text(tv))
    return text


HELD_SHOWN = 5  # episodes named in a season note before "and N more"

UNTITLED_KINDS = ("tmdb_nothing_better", "sonarr_same_day", "tmdb_same_day")
# The verdict on a row every checked site confirms as untitled. It ends the row, after what each site did and why
# it couldn't fill the gap, so nothing after it reads like a warning.
UNTITLED_END = "So the show most likely doesn't name its episodes. Nothing needs doing."
# What each checked site did, in words; {verb} is singular or plural (one site, or both). "neutral" is a site
# that can neither confirm nor block: it names no episode of the show it's linked to, but none of its seasons
# lines up with Sonarr's, so Episodarr can't say it is the same show.
UNTITLED_SAYS = {
    "match": "{sites} {verb} this episode without a title",
    "day": "{sites} {verb} every episode on {date} without a title",
    "show": "{sites} {have} no title for any of this show's episodes",
    "neutral": ("{sites} {have} no title for any episode of the show Sonarr links to, but {its} dates don't line up "
                "with Sonarr's, so {it_they} can't confirm this one"),
}


def _untitled_outcomes(sid: int, tmdb_why, result: MatchResult | None, backup: Backup | None,
                       special: bool = False) -> list[tuple[str, str]] | None:
    """What each checked source says about the episode having no title: (site, outcome), or None when TVmaze
    couldn't be reached (it couldn't say this time, so nothing is confirmed). Outcomes:
    - "match": its date match passed every check and is untitled;
    - "day": the episode shares its air date with others, and every episode the source lists that day is untitled;
    - "show": it has no real title for any regular episode of the show, and at least one of the show's regular
      seasons passed the season check against it (proof it is the same show);
    - "neutral": it has no real title anywhere, but nothing proves it is the same show (whatever show it is, it
      can't hold this episode's title), so it neither confirms nor blocks;
      "show" and "neutral" never apply to a special, since specials are left out of the whole-show check;
    - "blocks": anything else (a real title somewhere, and this episode wasn't confirmed).
    A source that wasn't checked (no key, show not listed) isn't listed."""
    def outcome(why, res: MatchResult) -> str:
        kind = getattr(why, "kind", None)
        if kind in UNTITLED_KINDS and bool(getattr(why, "facts", {}).get("untitled")):
            return "match" if kind == "tmdb_nothing_better" else "day"
        if not special and not res.titled:
            proven = any(v.trusted for season, v in res.seasons.items() if season != 0)
            return "show" if proven else "neutral"
        return "blocks"

    if backup is not None and backup.state == "unreachable":
        return None
    outcomes = []
    if result is not None:
        outcomes.append(("TMDB", outcome(tmdb_why, result)))
    if backup is not None and backup.state == "checked" and backup.result is not None:
        outcomes.append(("TVmaze", outcome(backup.result.unmatched.get(sid), backup.result)))
    return outcomes


def _untitled_everywhere(sid: int, tmdb_why, result: MatchResult | None, backup: Backup | None,
                         special: bool = False) -> bool:
    """True when no checked source blocks and at least one confirms (see _untitled_outcomes)."""
    outcomes = _untitled_outcomes(sid, tmdb_why, result, backup, special)
    if not outcomes:
        return False
    said = [o for _, o in outcomes]
    return "blocks" not in said and any(o in ("match", "day", "show") for o in said)


def _untitled_text(sid: int, tmdb_why, result: MatchResult | None, backup: Backup | None, ep: dict,
                   special: bool = False) -> str:
    """The opening of a row every checked site confirms (or can't contradict) as untitled, saying what each site
    actually did: "TMDB lists every episode on 21 December 2023 without a title. TVmaze has no title for any
    episode of the show Sonarr links to, but its dates don't line up with Sonarr's, so it can't confirm this one."
    The verdict (UNTITLED_END) is added by the caller at the very end of the row."""
    groups: dict[str, list[str]] = {}
    for site, said in _untitled_outcomes(sid, tmdb_why, result, backup, special) or []:
        groups.setdefault(said, []).append(site)
    parts = []
    for said in ("match", "day", "show", "neutral"):
        sites = groups.get(said)
        if not sites:
            continue
        one = len(sites) == 1
        parts.append(UNTITLED_SAYS[said].format(
            sites=" and ".join(sites), verb="lists" if one else "list", have="has" if one else "have",
            its="its" if one else "their", it_they="it" if one else "they", date=nice_date(ep.get("airDate"))))
    return " ".join(p + "." for p in parts)


def _site_titles(sid: int, tmdb_why, result: MatchResult | None, backup: Backup | None) -> tuple[list[dict], str]:
    """The real titles TMDB and TVmaze list for an episode that Episodarr didn't use, and why, in one
    sentence per source. A source's title counts only when it is the episode's own date match (held
    back by a check) or listed on the episode's own air date (a shared day, or a match two episodes
    claimed). A neighbour's title on another day never counts, and neither does a special listed on a
    regular episode's date: most are extras ("Making Peaky Blinders"), so the row only names it (_special_note)."""
    sources = []
    if result is not None:
        sources.append(("tmdb", "TMDB", result, tmdb_why))
    if backup is not None and backup.state == "checked" and backup.result is not None:
        sources.append(("tvmaze", "TVmaze", backup.result, backup.result.unmatched.get(sid)))
    found, why_text = [], []
    for source, name, res, why in sources:
        titles = []
        cand = res.candidates.get(sid)
        if cand is not None and not is_placeholder(cand.tmdb_title):
            titles = [{"title": cand.tmdb_title, "date": cand.tmdb_date, "url": cand.url}]
        elif getattr(why, "kind", None) in SHARED_DAY_KINDS:
            titles = list(getattr(why, "facts", {}).get("titles") or [])
        if not titles:
            continue
        for t in titles:
            row = {"source": source, "title": t["title"], "date": t.get("date")}
            if source == "tvmaze" and t.get("url"):
                row["url"] = t["url"]
            found.append(row)
        text = explain(why, res.seasons) if why is not None else ""
        if text:
            why_text.append(f"{name}: " + (_as_tvmaze(text) if source == "tvmaze" else text))
    return found, " ".join(why_text)


def _site_pages(site_ids: dict | None) -> dict[str, dict]:
    """The show page Sonarr links to on each site, by source."""
    pages = {}
    for source, show_id in (site_ids or {}).items():
        if show_id and source in SITE_PAGES:
            name, url = SITE_PAGES[source]
            pages[source] = {"source": source, "label": f"{name} show {show_id}", "url": url.format(id=show_id)}
    return pages


def _nothing_listed(ep: dict, why, res: MatchResult, name: str, pages: dict, source: str) -> str | None:
    """What a checked site had when it lists nothing for this episode: its whole season (said with the show page
    Sonarr links to) or its date. None when the site does list something there."""
    season = ep["seasonNumber"]
    if season != 0 and season in res.seasons_not_listed:
        page = pages.get(source)
        where = f"the show Sonarr links to ({page['label']})" if page else "the show Sonarr links to"
        return f"{name} lists no regular episode on any of {_season_name(season).lower()}'s dates under {where}"
    kind = getattr(why, "kind", None)
    facts = getattr(why, "facts", None) or {}
    if kind in ("sonarr_same_day", "tmdb_same_day") and facts.get("listed") == 0:
        return f"{name} lists no regular episode on {nice_date(ep.get('airDate'))}"
    if kind == "tmdb_none_near":
        return f"{name} lists no regular episode within a day of {nice_date(ep.get('airDate'))}"
    return None


def _placeholder_lead(ep: dict, sid: int, tmdb_why, result: MatchResult | None, backup: Backup | None,
                      pages: dict) -> tuple[str, bool]:
    """The opening of a normal placeholder row that no site confirms as untitled: only what the sites Episodarr
    asked actually had. Returns (text, whether it already says why each site didn't fill it)."""
    checked = []
    if result is not None:
        checked.append(("tmdb", "TMDB", result, tmdb_why))
    if backup is not None and backup.state == "checked" and backup.result is not None:
        checked.append(("tvmaze", "TVmaze", backup.result, backup.result.unmatched.get(sid)))
    if not checked:
        return "No other site was checked for this episode, so Episodarr sends TheTVDB's placeholder.", False
    said = [_nothing_listed(ep, why, res, name, pages, source) for source, name, res, why in checked]
    if all(said):
        whole_season = any(" any of " in s for s in said)
        notes = " ".join(n for n in (_special_note(sid, why, res, name) for _, name, res, why in checked) if n)
        return " ".join(t for t in (
            f"The title is missing, and {_and(said)}, so Episodarr sends TheTVDB's placeholder.",
            SPLIT_SHOW if whole_season else "It may be missing there.", notes) if t), True
    names = " or ".join(name for _, name, _, _ in checked)
    return f"Episodarr found no title it could use for this episode on {names}, so it sends TheTVDB's placeholder.", False


def show_report(title: str, tvdb_id: int, episodes: list[dict], result: MatchResult | None = None,
                no_tmdb: str = "no_match", backup: Backup | None = None, site_ids: dict | None = None) -> dict:
    """One show's entry. With no match result (TMDB off, the show not on TMDB, no episode
    lists, or nothing needed), every gap gets the no_tmdb reason. backup is what TVmaze
    filled after TMDB, if it was asked. site_ids are the TMDB and TVmaze show ids Sonarr
    links to ({"tmdb": 299939, "tvmaze": 68626}), for the report's links."""
    pages = _site_pages(site_ids)
    by_id = {e["id"]: e for e in episodes}
    seasons = result.seasons if result else {}
    tv_fills = backup.fills if backup else {}
    tv_seasons = backup.result.seasons if backup and backup.result else {}
    fills = [_fill_row(f, by_id, seasons, "tmdb") for f in (result.fills.values() if result else [])]
    fills += [_fill_row(f, by_id, tv_seasons, "tvmaze") for f in tv_fills.values()]
    fills.sort(key=lambda r: (r["episode"], r["source"] != "tmdb"))
    if result:
        unmatched = result.unmatched
    else:
        unmatched = {e["id"]: Why(no_tmdb, no_tmdb) for e in episodes if e.get("hasFile") and _missing(e)}
    not_filled, held = [], {}
    for sid, why in unmatched.items():
        ep = by_id.get(sid)
        if not (ep and ep.get("hasFile")) or sid in tv_fills:
            continue  # no file, or TVmaze filled it
        missing = _missing(ep)
        placeholder = "title" in missing
        kind = getattr(why, "kind", "no_match")
        tmdb_text = _with_note(explain(why, seasons), _special_note(sid, why, result, "TMDB"))
        reasons = " ".join(t for t in (tmdb_text, _tvmaze_text(sid, why, backup)) if t)
        special_ep = ep["seasonNumber"] == 0
        titles, why_not_used = _site_titles(sid, why, result, backup) if placeholder else ([], "")
        untitled = placeholder and not titles and _untitled_everywhere(sid, why, result, backup, special=special_ep)
        # A normal placeholder leads with the plain answer; every row keeps why each site didn't fill it, unless
        # the lead already says it (the site lists nothing on that date or in that season).
        lead, row_pages = "", []
        if placeholder and not titles:
            if untitled:
                lead = _untitled_text(sid, why, result, backup, ep, special=special_ep)
            else:
                lead, said_why = _placeholder_lead(ep, sid, why, result, backup, pages)
                if said_why:  # keep only the reasons of sites that weren't checked (not on TMDB, TVmaze down)
                    tvmaze_checked = backup is not None and backup.state == "checked"
                    reasons = " ".join(t for t in (explain(why, seasons) if result is None else "",
                                                   "" if tvmaze_checked else _tvmaze_text(sid, why, backup)) if t)
                row_pages = [p for p in pages.values() if p["label"] in lead]
        hint = KNOW_IT if placeholder and not titles and not untitled else ""
        explanation = " ".join(t for t in (lead, reasons, hint, UNTITLED_END if untitled else "") if t)
        row = {
            "episode": f"S{ep['seasonNumber']:02d}E{ep['episodeNumber']:02d}",
            "sonarr_title": ep.get("title") or "",
            "why": str(why),
            "kind": kind,
            "missing": missing,
            "group": WORTH_A_LOOK if titles else NORMAL,
            "explanation": explanation,
        }
        if placeholder:
            # The title Episodarr sends Plex (the name is kept for anyone reading report.json; Episodarr can't
            # see what Plex shows, since a title set by hand in Plex wins).
            row["plex_shows"] = (ep.get("title") or "").strip() or f"Episode {ep['episodeNumber']}"
            if titles:
                row["site_titles"] = titles
                row["why_not_used"] = why_not_used
                row["what_to_do"] = WHAT_TO_DO
            elif untitled:
                row["untitled_everywhere"] = True
            if row_pages:
                row["site_pages"] = row_pages
        not_filled.append(row)
        if kind == "season_untrusted":
            held.setdefault(ep["seasonNumber"], []).append({"episode": row["episode"], "missing": missing})
    not_filled.sort(key=lambda r: r["episode"])
    refused = []
    for v in sorted(seasons.values(), key=lambda v: v.season):
        if v.trusted or v.season not in held:
            continue  # nothing held back: Sonarr's data was all this season needed
        back = sorted(held[v.season], key=lambda h: h["episode"])
        refused.append({"season": v.season, "check": v.check, "reason": v.reason, "group": NORMAL,
                        "held_back": back, "explanation": _held_back_text(v.season, back, v, backup)})
    worth = sum(r["group"] == WORTH_A_LOOK for r in not_filled)
    with_files = sum(1 for e in episodes if e.get("hasFile"))
    from_tmdb = set(result.fills) if result else set()
    from_tvmaze = set(tv_fills) - from_tmdb
    filled = len(from_tmdb) + len(from_tvmaze)
    gaps = filled + len(not_filled)
    return {
        "show": title,
        "tvdb_id": tvdb_id,
        "fills": fills,
        "refused_seasons": refused,
        "not_filled": not_filled,
        "problem": None,
        "counts": {"episodes": with_files, "complete": max(with_files - gaps, 0), "gaps": gaps,
                   "filled": filled, "filled_tmdb": len(from_tmdb), "filled_tvmaze": len(from_tvmaze),
                   "not_filled": len(not_filled), "refused_seasons": len(refused),
                   "worth_a_look": worth, "normal": len(not_filled) - worth},
    }


def listed_seasons(report: dict) -> list[dict]:
    """Seasons worth showing. Entries saved by 0.3.0 listed every untrusted season; skip those."""
    return [s for s in report.get("refused_seasons") or [] if s.get("held_back")]


def has_tvdb_counts(report: dict) -> bool:
    return "episodes" in (report.get("counts") or {})


# ------------------------------------------------------------------ the whole page

def _n(n: int) -> str:
    return f"{n:,}"


def tvdb_line(reports: list[dict]) -> str | None:
    """TheTVDB first: what Plex got, and how much of it TheTVDB had."""
    counted = [r for r in reports if has_tvdb_counts(r)]
    if not counted:
        return None
    episodes = sum(r["counts"]["episodes"] for r in counted)
    complete = sum(r["counts"]["complete"] for r in counted)
    filled = sum(r["counts"]["filled"] for r in counted)
    by_tvmaze = sum(r["counts"].get("filled_tvmaze", 0) for r in counted)
    left = sum(r["counts"]["not_filled"] for r in counted)
    text = f"Plex got {_plural_n(episodes, 'episode')} across {_plural_n(len(counted), 'show')}. "
    if filled + left == 0:
        text += "All of them came complete from TheTVDB (through Sonarr)."
    else:
        if by_tvmaze:
            by_tmdb = filled - by_tvmaze
            where = (f"{_n(by_tmdb)} {'was' if by_tmdb == 1 else 'were'} filled from TMDB, {_n(by_tvmaze)} from "
                     f"TVmaze")
        else:
            where = f"{_n(filled)} {'was' if filled == 1 else 'were'} filled from TMDB"
        text += (f"{_n(complete)} came complete from TheTVDB (through Sonarr). {_n(filled + left)} "
                 f"{'was' if filled + left == 1 else 'were'} missing something there: {where} and {_n(left)} "
                 f"{'was' if left == 1 else 'were'} left as {'it was' if left == 1 else 'they were'}.")
    old = len(reports) - len(counted)
    if old:
        text += (f" {_plural_n(old, 'show')} checked by an older version {'isn' if old == 1 else 'aren'}'t "
                 f"counted until Plex refreshes {'it' if old == 1 else 'them'} again.")
    return text


def _plural_n(n: int, one: str) -> str:
    return f"{_n(n)} {one if n == 1 else one + 's'}"


def overview(reports: list[dict], tmdb_on: bool = True, tvmaze_on: bool = False) -> dict:
    """TheTVDB first, then the answer to "does anything need my attention?"."""
    problems = [r for r in reports if r.get("problem")]
    worth = sum((r.get("counts") or {}).get("worth_a_look", 0) for r in reports)
    filled = sum((r.get("counts") or {}).get("filled", 0) for r in reports)
    normal = sum((r.get("counts") or {}).get("normal", 0) for r in reports)
    seasons = sum(len(listed_seasons(r)) for r in reports)
    if problems:
        headline = f"{_plural(len(problems), 'problem')} {'needs' if len(problems) == 1 else 'need'} your attention."
        status = PROBLEM
    elif worth:
        headline = (f"Nothing is broken. {_plural(worth, 'episode')} {'is' if worth == 1 else 'are'} worth a look: "
                    f"Episodarr sends Plex a placeholder title for {'it' if worth == 1 else 'them'}, but a site lists "
                    f"a real one.")
        status = WORTH_A_LOOK
    else:
        headline = "Nothing needs your attention."
        status = NORMAL
    tvdb = tvdb_line(reports)
    lines = []
    if not tmdb_on and tvmaze_on:
        lines.append("TMDB isn't set up (no TMDB_API_KEY), so only TVmaze fills gaps. Adding a TMDB key would fill "
                     "more.")
    elif not tmdb_on:
        lines.append("TMDB isn't set up (no TMDB_API_KEY), so Episodarr isn't filling anything. That's fine if you "
                     "only want Sonarr's data.")
    if not reports:
        if tmdb_on or tvmaze_on:
            lines.append("No show has been checked yet. Shows appear here after Plex refreshes them.")
    else:
        if tvdb is None:
            lines.append(f"{_plural(filled, 'episode')} filled from TMDB.")
        if normal:
            lines.append(f"{_plural(normal, 'episode')} left as {'it was' if normal == 1 else 'they were'}, because "
                         f"the match wasn't certain or {'TMDB and TVmaze' if tvmaze_on else 'TMDB'} had nothing to "
                         f"add. That's normal: a wrong title is worse than a missing one.")
        if seasons:
            lines.append(f"{_plural(seasons, 'season')} where TMDB wasn't used, so {'its' if seasons == 1 else 'their'} "
                         f"gaps stayed as TheTVDB has them. Also normal; the reasons are below.")
    return {"status": status, "headline": headline, "tvdb": tvdb, "lines": lines, "shows": len(reports),
            "problems": len(problems), "worth_a_look": worth, "filled": filled, "normal": normal,
            "refused_seasons": seasons}


# ------------------------------------------------------------------ keeping it

class ReportStore:
    """The latest report for each show, saved in the data folder (when given a path)
    so a restart or an update doesn't empty it."""

    def __init__(self, path: str | None = None, clock=time.time):
        self._reports: dict[int, dict] = {}
        self._lock = threading.Lock()
        self._clock = clock
        self._path = path
        if path:
            self._load()

    def _load(self) -> None:
        if not os.path.exists(self._path):
            return
        try:
            with open(self._path, encoding="utf-8") as handle:
                data = json.load(handle)
            self._reports = {int(r["tvdb_id"]): r for r in data["shows"]}
        except (OSError, ValueError, KeyError, TypeError):
            self._reports = {}
            try:
                os.replace(self._path, self._path + ".bad")
            except OSError:
                pass
            log.warning("The saved episode data report couldn't be read, so it starts empty (the old file is kept as %s).",
                        os.path.basename(self._path) + ".bad")

    def _write(self) -> None:
        if not self._path:
            return
        tmp = self._path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump({"shows": list(self._reports.values())}, handle)
            os.replace(tmp, self._path)
        except OSError as exc:
            log.warning("Couldn't save the episode data report: %s", exc)

    def save(self, report: dict) -> None:
        with self._lock:
            self._reports[int(report["tvdb_id"])] = {**report, "problem": None, "updated": self._clock()}
            self._write()

    def problem(self, title: str, tvdb_id: int, message: str) -> None:
        """TMDB failed for this show: keep its last good report, marked with the problem."""
        with self._lock:
            old = self._reports.get(int(tvdb_id))
            base = old or {"show": title, "tvdb_id": int(tvdb_id), "fills": [], "refused_seasons": [],
                           "not_filled": [], "counts": {}}
            self._reports[int(tvdb_id)] = {**base, "show": title or base["show"], "problem": message,
                                           "problem_at": self._clock(), "updated": base.get("updated"),
                                           "group": PROBLEM}
            self._write()

    def keep_only(self, tvdb_ids: set[int]) -> None:
        """Drop shows Sonarr no longer has."""
        with self._lock:
            gone = [k for k in self._reports if k not in tvdb_ids]
            for k in gone:
                del self._reports[k]
            if gone:
                self._write()

    def all(self) -> list[dict]:
        with self._lock:
            return sorted(self._reports.values(), key=lambda r: r["show"].lower())
