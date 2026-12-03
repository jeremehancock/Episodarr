"""The /report page: the episode data report as a plain page anyone can read.

TheTVDB first (how much Plex got complete from it), then the answer to "does anything
need my attention?", then problems, episodes worth a look, every show with gaps (normal
items and fills folded away), and the shows complete from TheTVDB folded together.
No scripts (folding uses <details>; the search is a plain form that reloads the page with ?q=),
light and dark, and never a key.
"""
from __future__ import annotations

import re
import time
import unicodedata
from html import escape

from .page_style import ICON_LINK, STYLE
from .report import NORMAL, PROBLEM, WORTH_A_LOOK, has_tvdb_counts, listed_seasons, nice_date, overview


SET_IN_PLEX = ("Episodarr can't see titles you set in Plex yourself. If you've already set one, Plex keeps it "
               "and there's nothing more to do; the episode stays listed here because Episodarr's sources still have "
               "no title it could use.")

MAX_SEARCH = 100
_EPISODE_CODE = re.compile(r"^s(\d{1,4})e(\d{1,4})$")


def searchable(text: str) -> str:
    """Lower case, no accents, apostrophes dropped and other punctuation as spaces: "Grey's Anatomy" -> "greys anatomy"."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub(r"['\u2019`]", "", text)
    return " ".join(re.sub(r"[^0-9a-z]+", " ", text).split())


class Search:
    """What was searched for, and whether a show, an episode row or a season matches it."""

    def __init__(self, query: str):
        self.text = query.strip()[:MAX_SEARCH]
        self.words = searchable(self.text)
        code = _EPISODE_CODE.match(self.words.replace(" ", ""))
        self.code = f"S{int(code.group(1)):02d}E{int(code.group(2)):02d}" if code else None

    def _in(self, *texts) -> bool:
        return bool(self.words) and any(self.words in searchable(t) for t in texts if t)

    def name(self, r: dict) -> bool:
        return self._in(r.get("show"))

    def row(self, x: dict) -> bool:
        """A left-alone row: its episode number or any title it shows."""
        if self.code and x.get("episode") == self.code:
            return True
        return self._in(x.get("episode"), x.get("sonarr_title"), x.get("plex_shows"),
                        *(t.get("title") for t in x.get("site_titles") or []))

    def fill(self, f: dict) -> bool:
        if self.code and f.get("episode") == self.code:
            return True
        return self._in(f.get("episode"), f.get("new_title"), f.get("sonarr_title"))

    def season(self, season: dict) -> bool:
        return bool(self.code) and any(h.get("episode") == self.code for h in season.get("held_back") or [])

    def episodes(self, r: dict) -> bool:
        return (any(self.row(x) for x in r.get("not_filled") or []) or any(self.fill(f) for f in r.get("fills") or [])
                or any(self.season(s) for s in listed_seasons(r)))

    def matches(self, r: dict) -> bool:
        return self.name(r) or (not _complete(r) and self.episodes(r))


def _hit(found: bool) -> str:
    return " class='hit'" if found else ""


def _search_box(search: Search | None, found: int) -> str:
    value = escape(search.text) if search else ""
    form = ("<form class='search' method='get' action='report' role='search'>"
            f"<input type='search' name='q' value='{value}' maxlength='{MAX_SEARCH}' aria-label='Search the report' "
            "placeholder='Show, episode (S22E03) or title'> <button type='submit'>Search</button></form>")
    if not search:
        return form
    shown = f"\u201c{escape(search.text)}\u201d"
    if found:
        line = f"{_plural(found, 'show')} {'matches' if found == 1 else 'match'} {shown}."
    else:
        line = f"Nothing in the report matches {shown}. The report only covers shows Plex has refreshed."
    return f"{form}<p class='found'>{line} <a href='report'>Show everything</a></p>"


_CLASS = {NORMAL: "normal", WORTH_A_LOOK: "look", PROBLEM: "problem"}
_TAG = {NORMAL: "Normal", WORTH_A_LOOK: "Worth a look", PROBLEM: "Problem"}


def _when(ts) -> str:
    if not ts:
        return "not yet"
    t = time.localtime(ts)
    return f"{nice_date(time.strftime('%Y-%m-%d', t))} at {time.strftime('%H:%M', t)}"


def _tag(group: str) -> str:
    return f"<span class='tag {_CLASS[group]}'>{_TAG[group]}</span>"


def _missing(row: dict) -> str:
    """What's missing on TheTVDB, in words: "The title", "The title and picture"."""
    words = row.get("missing") or []
    if not words:
        return ""
    text = words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]
    return escape("The " + text)


def _explanation(row: dict) -> str:
    """A normal row's text, with the show pages it names ("TMDB show 299939") linked."""
    text = escape(row.get("explanation", ""))
    for page in row.get("site_pages") or []:
        label = escape(page.get("label", ""))
        if label and page.get("url"):
            text = text.replace(label, f"<a href='{escape(page['url'])}'>{label}</a>", 1)
    return text


def _site_titles(row: dict) -> str:
    """The titles TMDB and TVmaze list for a worth-a-look episode, each with its site and date (and TVmaze link)."""
    items = []
    for t in row.get("site_titles") or []:
        site = "TVmaze" if t.get("source") == "tvmaze" else "TMDB"
        title = escape(f"\u201c{t['title']}\u201d")
        if t.get("url"):
            title = f"<a href='{escape(t['url'])}'>{title}</a>"
        when = f" on {escape(nice_date(t['date']))}" if t.get("date") else ""
        items.append(f"{site} lists {title}{when}")
    return "<br>".join(items) or "Not recorded (refresh the show to see it)"


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _show_line(r: dict) -> str:
    c = r.get("counts") or {}
    if has_tvdb_counts(r):
        parts = [f"{_plural(c['episodes'], 'episode')}", f"{c['complete']:,} complete from TheTVDB"]
        tmdb, tvmaze = c.get("filled_tmdb", c.get("filled", 0)), c.get("filled_tvmaze", 0)
        if tmdb:
            parts.append(f"{tmdb:,} {'gap' if tmdb == 1 else 'gaps'} filled from TMDB")
        if tvmaze:
            parts.append(f"{tvmaze:,} {'gap' if tvmaze == 1 else 'gaps'} filled from TVmaze")
        worth = c.get("worth_a_look", 0)
        normal = c.get("not_filled", 0) - worth  # "left" counts only the normal ones, so the two add up
        if normal:
            parts.append(f"{normal:,} left as they were")
        if worth:
            parts.append(f"{worth:,} worth a look")
        return ", ".join(parts)
    parts = [f"{c.get('filled', 0)} filled"]  # saved by an older version
    if c.get("worth_a_look"):
        parts.append(f"{c['worth_a_look']} worth a look")
    if c.get("normal"):
        parts.append(f"{c['normal']} left as they were (normal)")
    return ", ".join(parts)


def _complete(r: dict) -> bool:
    return has_tvdb_counts(r) and not r.get("problem") and r["counts"]["gaps"] == 0


def _problems(reports: list[dict]) -> str:
    rows = [r for r in reports if r.get("problem")]
    if not rows:
        return ""
    out = [f"<h2>{_tag(PROBLEM)} Problems</h2>",
           "<p>Episodarr couldn't do its job for these shows. Plex still got Sonarr's data (or was asked to try "
           "again later). The problem clears by itself the next time the show is checked successfully.</p>"]
    for r in rows:
        last = (f" The last successful check was {_when(r.get('updated'))}; its results are kept below."
                if r.get("updated") else "")
        out.append(f"<div class='box problem'><strong>{escape(r['show'])}</strong>: {escape(r['problem'])} "
                   f"<span class='muted'>(at {_when(r.get('problem_at'))}.{last})</span></div>")
    return "".join(out)


def _why_head(tvmaze_on: bool) -> str:
    return "Why TMDB and TVmaze didn't fill it" if tvmaze_on else "Why TMDB didn't fill it"


def _worth(reports: list[dict], tvmaze_on: bool = False, search: Search | None = None) -> str:
    shows = [r for r in reports if (r.get("counts") or {}).get("worth_a_look")]
    if not shows:
        return ""
    out = [f"<h2>{_tag(WORTH_A_LOOK)} Worth a look</h2>",
           "<p>Nothing is broken here. Episodarr sends Plex a placeholder title for these episodes (like "
           "\"Episode 7\" or \"TBA\"), because TheTVDB has none. But " + ("TMDB or TVmaze" if tvmaze_on else "TMDB")
           + " lists a real title on the episode's air date that Episodarr didn't use, because a safety check held it "
           "back. Each row shows that title, why it wasn't used and what you can do, so you can decide whether it's "
           "right.</p><p>" + SET_IN_PLEX + "</p>"]
    for r in shows:
        rows = _worth_rows(r)
        out.append(f"<details{' open' if search else ''}><summary>{escape(r['show'])}: "
                   f"{_plural(len(rows), 'episode')}</summary>{_worth_table(rows, tvmaze_on, search)}</details>")
    return "".join(out)


SHORT = 24  # a cell this short stays on one line, so "Episode 10" never breaks; longer text wraps as usual


def _cell(html: str, plain: str) -> str:
    """A table cell for a title or "Missing on TheTVDB": short text stays on one line (long explanation columns
    otherwise squeeze it to "Episode / 10"), long text still wraps, so a phone never scrolls sideways for it."""
    return f"<td class='nw'>{html}</td>" if len(plain) <= SHORT else f"<td>{html}</td>"


def _missing_cell(row: dict) -> str:
    html = _missing(row)
    return _cell(html, html)  # only fixed words, nothing escaped changes its length much


def _worth_rows(r: dict) -> list[dict]:
    return [x for x in r.get("not_filled", []) if x["group"] == WORTH_A_LOOK]


def _worth_table(rows: list[dict], tvmaze_on: bool, search: Search | None = None) -> str:
    out = ["<table><tr><th>Episode</th><th>Missing on TheTVDB</th><th>Episodarr sends</th><th>The sites list</th>"
           "<th>Why Episodarr didn't use it</th><th>What you can do</th></tr>"]
    for x in rows:
        why = x.get("why_not_used") or x.get("explanation", "")  # older saved rows have only the explanation
        todo = x.get("what_to_do") or x.get("fix", "")
        out.append(f"<tr{_hit(bool(search) and search.row(x))}><td class='ep'>{x['episode']}</td>{_missing_cell(x)}"
                   f"{_cell(escape(x.get('plex_shows', '')), x.get('plex_shows', ''))}<td>{_site_titles(x)}</td>"
                   f"<td>{escape(why)}</td><td>{escape(todo)}</td></tr>")
    out.append("</table>")
    return "".join(out)


def _fill_row(f: dict, search: Search | None = None) -> str:
    title = f["new_title"] or f["sonarr_title"]
    source = "TVmaze" if f.get("source") == "tvmaze" else "TMDB"
    link = (f" <a href='{escape(f['tvmaze_url'])}'>TVmaze page</a>"
            if f.get("source") == "tvmaze" and f.get("tvmaze_url") else "")
    return (f"<tr{_hit(bool(search) and search.fill(f))}><td class='ep'>{f['episode']}</td><td>{source}</td><td>{escape(title)}: "
            f"{escape(f.get('explanation', ''))}{link}</td><td>{escape(f.get('season_explanation', ''))}</td></tr>")


def _show(r: dict, tvmaze_on: bool = False, search: Search | None = None) -> str:
    """One show's entry. In a search it is opened, and the rows that matched are highlighted."""
    flag = f" {_tag(PROBLEM)}" if r.get("problem") else ""
    out = [f"<details{' open' if search else ''}><summary>{escape(r['show'])}{flag} <span class='muted'>({escape(_show_line(r))})</span></summary>",
           f"<p class='muted'>Last checked {_when(r.get('updated'))}.</p>"]
    worth = _worth_rows(r)
    if worth:  # listed here too, so a show's entry holds everything it left (the top section is the quick list)
        out.append(f"<h3>{_tag(WORTH_A_LOOK)} Worth a look</h3>"
                   "<p class='muted'>Episodarr sends a placeholder title for these, but a site lists a real title "
                   "Episodarr didn't use. They're also in the Worth a look list at the top of the page. "
                   + SET_IN_PLEX + "</p>"
                   + _worth_table(worth, tvmaze_on, search))
    seasons = listed_seasons(r)
    if seasons:
        out.append(f"<h3>{_tag(NORMAL)} Seasons where TMDB wasn't used</h3><ul>")
        for s in seasons:
            out.append(f"<li{_hit(bool(search) and search.season(s))}>{escape(s['explanation'])}</li>")
        out.append("</ul>")
    normal = [x for x in r.get("not_filled", []) if x["group"] == NORMAL]
    if normal:
        out.append(f"<h3>{_tag(NORMAL)} Left as they were</h3>"
                   "<p class='muted'>For these, TheTVDB lists no title, summary or picture (the table says which), "
                   + ("and neither TMDB nor TVmaze could" if tvmaze_on else "and TMDB couldn't")
                   + " safely fill it in. A placeholder "
                   "title like \"Episode 3\" doesn't always mean something is missing: some shows don't name their "
                   "episodes. Each such row says what the sites Episodarr checked list for it. When every site lists "
                   "it without a title, nothing needs doing.</p>"
                   "<table><tr><th>Episode</th><th>Title</th><th>Empty on TheTVDB</th>"
                   f"<th>{_why_head(tvmaze_on)}</th></tr>")
        for x in normal:
            out.append(f"<tr{_hit(bool(search) and search.row(x))}><td class='ep'>{x['episode']}</td>"
                       f"{_cell(escape(x['sonarr_title']), x['sonarr_title'])}"
                       f"{_missing_cell(x)}<td>{_explanation(x)}</td></tr>")
        out.append("</table>")
    if r.get("fills"):
        sources = " and TVmaze" if any(f.get("source") == "tvmaze" for f in r["fills"]) else ""
        opened = " open" if search and any(search.fill(f) for f in r["fills"]) else ""
        out.append(f"<details{opened}><summary>Filled from TMDB{sources} ({len(r['fills'])})</summary>"
                   "<table><tr><th>Episode</th><th>From</th><th>What it got</th><th>Season check</th></tr>")
        out.extend(_fill_row(f, search) for f in r["fills"])
        out.append("</table></details>")
    out.append("</details>")
    return "".join(out)


HOW_TO_READ = (
    "<h2>How to read this</h2>"
    "<p>Episodarr gives Plex what TheTVDB has, through Sonarr: titles, summaries and pictures. TMDB is only a backup, "
    "checked for episodes TheTVDB is missing a title, summary or picture for. A show with nothing missing never needs "
    "TMDB, and a season is only mentioned when TMDB wasn't trusted for it and that left an episode's gap unfilled.</p>"
    "<p>When something is missing, Episodarr looks on TMDB for the episode "
    "that aired on the same day, and only uses it when that day has exactly one episode on both sites and the rest "
    "of the season agrees. If anything doesn't line up, it leaves the gap alone, because a wrong title is worse than "
    "\"Episode 7\".</p>"
    "<ul><li><strong>Problem</strong>: Episodarr couldn't reach TMDB{or_tvmaze} (or TMDB refused its key), so it "
    "couldn't do its whole job for that show.</li>"
    "<li><strong>Worth a look</strong>: an episode Episodarr sends with a placeholder title, where TMDB{or_tvmaze} "
    "lists a real title for it that Episodarr didn't use. Not an error: you can decide whether the title is right. "
    "Episodarr can't see titles you set in Plex yourself, so an episode you've already fixed in Plex stays listed."
    "</li>"
    "<li><strong>Normal</strong>: Episodarr played safe. A missing summary or picture, a season TMDB wasn't used for, "
    "specials (never filled), or a placeholder title Episodarr found no usable title for. Each row says what the "
    "sites listed: when every site lists the episode without a title, nothing needs doing; when a site lists nothing "
    "for it, the title may still exist somewhere Episodarr can't see.</li>"
    "<li><strong>Complete</strong>: TheTVDB had everything these shows' episodes need, so there was nothing to fill."
    "</li></ul>"
    "{tvmaze}"
    "<p class='muted'>The report covers shows Plex has refreshed and is kept across restarts. Shows removed from "
    "Sonarr drop off. The same report as data: <a href='report.json'>report.json</a>.</p>"
)


TVMAZE_NOTE = (
    "<p>TVmaze is the second backup, asked only for what TMDB left, with the same rules. Episode data from "
    "<a href='https://www.tvmaze.com/'>TVmaze</a> is used under its CC BY-SA licence, and every gap it filled links "
    "to the TVmaze page it came from.</p>"
)


def render(reports: list[dict], tmdb_on: bool = True, tvmaze_on: bool = False, query: str | None = None) -> str:
    """The page. With a search (query), the summary stays the whole report's and only matching shows are listed."""
    top = overview(reports, tmdb_on, tvmaze_on)
    lines = "".join(f"<p>{escape(line)}</p>" for line in top["lines"])
    cover = (f"<p class='muted'>Covers {_plural(len(reports), 'show')} Plex has refreshed. Last checked "
             f"{_when(max((r.get('updated') or 0) for r in reports))}.</p>") if reports else ""
    tvdb = f"<p>{escape(top['tvdb'])}</p>" if top.get("tvdb") else ""
    summary = (f"<div class='box {_CLASS[top['status']]}'>{tvdb}<p class='headline'>{escape(top['headline'])}</p>"
               f"{lines}{cover}</div>")
    search = Search(query) if query and query.strip() else None
    listed = [r for r in reports if search.matches(r)] if search else reports
    with_gaps = [r for r in listed if not _complete(r)]
    complete = [r for r in listed if _complete(r)]
    shows = ("<h2>Shows with gaps on TheTVDB</h2>" + "".join(_show(r, tvmaze_on, search) for r in with_gaps)
             if with_gaps else "")
    if complete:
        not_needed = "neither TMDB nor TVmaze was" if tvmaze_on else "TMDB wasn't"
        items = "".join(f"<li>{escape(r['show'])}: {_plural(r['counts']['episodes'], 'episode')}</li>" for r in complete)
        shows += (f"<h2><span class='tag normal'>Complete</span> Complete from TheTVDB</h2><details{' open' if search else ''}><summary>Complete from TheTVDB "
                  f"({_plural(len(complete), 'show')})</summary><p class='muted'>Everything these shows' episodes need "
                  f"came from TheTVDB, so {not_needed} needed.</p><ul>{items}</ul></details>")
    found = _search_box(search, len(listed)) if reports else ""
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"{ICON_LINK}"
            f"<title>Episodarr episode data report</title><style>{STYLE}</style></head><body>"
            f"<h1>Episodarr episode data report</h1>{found}{summary}{_problems(listed)}{_worth(listed, tvmaze_on, search)}"
            f"{shows}"
            f"{HOW_TO_READ.replace('{tvmaze}', TVMAZE_NOTE if tvmaze_on else '').replace('{or_tvmaze}', ' or TVmaze' if tvmaze_on else '')}"
            "</body></html>")
