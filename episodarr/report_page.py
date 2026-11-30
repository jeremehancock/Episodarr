"""The /report page: the fill report as a plain page anyone can read.

The answer to "does anything need my attention?" comes first, then problems, then
episodes worth a look, then every show with its normal items and fills folded away.
No scripts (folding uses <details>), light and dark, and never a key.
"""
from __future__ import annotations

import time
from html import escape

from .report import NORMAL, PROBLEM, WORTH_A_LOOK, nice_date, overview

OPEN_UP_TO = 10  # a show's "worth a look" list starts open when it is this short

STYLE = """
:root{color-scheme:light dark;--ok:#1a7f37;--look:#9a6700;--bad:#cf222e;--line:#8884;--soft:#8881}
body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:72rem;padding:0 1rem;line-height:1.45}
h1{margin-bottom:.25rem}h2{margin-top:2rem}
.box{border:2px solid var(--line);border-radius:.5rem;padding:1rem 1.25rem;margin:1rem 0}
.box.normal{border-color:var(--ok)}.box.look{border-color:var(--look)}.box.problem{border-color:var(--bad)}
.headline{font-size:1.3rem;font-weight:600;margin:0 0 .5rem}
.tag{display:inline-block;font-size:.8rem;font-weight:600;padding:0 .4rem;border-radius:.25rem;color:#fff}
.tag.normal{background:var(--ok)}.tag.look{background:var(--look)}.tag.problem{background:var(--bad)}
details{border:1px solid var(--line);border-radius:.4rem;padding:.5rem .75rem;margin:.5rem 0}
summary{cursor:pointer;font-weight:600}
table{border-collapse:collapse;width:100%;margin:.5rem 0}
td,th{border-bottom:1px solid var(--line);padding:.3rem .5rem;text-align:left;vertical-align:top}
th{background:var(--soft)}td.ep{white-space:nowrap;font-variant-numeric:tabular-nums}
.muted{opacity:.75}
"""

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
    words = row.get("missing") or []
    return escape(", ".join(words)) if words else ""


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _show_line(r: dict) -> str:
    c = r.get("counts") or {}
    parts = [f"{c.get('filled', 0)} filled"]
    if c.get("worth_a_look"):
        parts.append(f"{c['worth_a_look']} worth a look")
    if c.get("normal"):
        parts.append(f"{c['normal']} left as they were (normal)")
    if c.get("refused_seasons"):
        parts.append(f"{_plural(c['refused_seasons'], 'season')} not trusted (normal)")
    return ", ".join(parts)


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


def _worth(reports: list[dict]) -> str:
    shows = [r for r in reports if (r.get("counts") or {}).get("worth_a_look")]
    if not shows:
        return ""
    out = [f"<h2>{_tag(WORTH_A_LOOK)} Worth a look</h2>",
           "<p>Nothing is broken here. These episodes have a file, but Plex will still show a placeholder title "
           "(like \"Episode 7\" or \"TBA\"), because Sonarr has no real title and Episodarr couldn't safely take one "
           "from TMDB. The usual fix: the title is missing on TheTVDB, where Sonarr gets it. Once someone adds it "
           "there, Sonarr picks it up and the next Plex refresh shows it.</p>"]
    for r in shows:
        rows = [x for x in r["not_filled"] if x["group"] == WORTH_A_LOOK]
        opened = " open" if len(rows) <= OPEN_UP_TO else ""
        out.append(f"<details{opened}><summary>{escape(r['show'])}: {_plural(len(rows), 'episode')}</summary>"
                   "<table><tr><th>Episode</th><th>Plex shows</th><th>Also missing</th><th>Why it wasn't filled</th></tr>")
        for x in rows:
            also = ", ".join(m for m in x.get("missing", []) if m != "title")
            out.append(f"<tr><td class='ep'>{x['episode']}</td><td>{escape(x.get('plex_shows', ''))}</td>"
                       f"<td>{escape(also)}</td><td>{escape(x['explanation'])}</td></tr>")
        out.append("</table></details>")
    return "".join(out)


def _show(r: dict) -> str:
    flag = f" {_tag(PROBLEM)}" if r.get("problem") else ""
    out = [f"<details><summary>{escape(r['show'])}{flag} <span class='muted'>({escape(_show_line(r))})</span></summary>",
           f"<p class='muted'>Last checked {_when(r.get('updated'))}.</p>"]
    if r.get("refused_seasons"):
        out.append(f"<h3>{_tag(NORMAL)} Seasons not trusted</h3><ul>")
        for s in r["refused_seasons"]:
            name = "Specials" if s["season"] == 0 else f"Season {s['season']}"
            out.append(f"<li><strong>{name}</strong>: {escape(s['explanation'])}</li>")
        out.append("</ul>")
    normal = [x for x in r.get("not_filled", []) if x["group"] == NORMAL]
    if normal:
        out.append(f"<h3>{_tag(NORMAL)} Left as they were</h3>"
                   "<p class='muted'>These have real titles. Only a summary or picture is missing, and Episodarr "
                   "couldn't be sure enough to fill it.</p>"
                   "<table><tr><th>Episode</th><th>Title</th><th>Missing</th><th>Why it wasn't filled</th></tr>")
        for x in normal:
            out.append(f"<tr><td class='ep'>{x['episode']}</td><td>{escape(x['sonarr_title'])}</td>"
                       f"<td>{_missing(x)}</td><td>{escape(x['explanation'])}</td></tr>")
        out.append("</table>")
    if r.get("fills"):
        out.append(f"<details><summary>Filled from TMDB ({len(r['fills'])})</summary>"
                   "<table><tr><th>Episode</th><th>What it got</th><th>Season check</th></tr>")
        for f in r["fills"]:
            title = f["new_title"] or f["sonarr_title"]
            out.append(f"<tr><td class='ep'>{f['episode']}</td><td>{escape(title)}: "
                       f"{escape(f.get('explanation', ''))}</td><td>{escape(f.get('season_explanation', ''))}</td></tr>")
        out.append("</table></details>")
    out.append("</details>")
    return "".join(out)


HOW_TO_READ = (
    "<h2>How to read this</h2>"
    "<p>Episodarr gives Plex Sonarr's titles and summaries. When one is missing, it looks on TMDB for the episode "
    "that aired on the same day, and only uses it when that day has exactly one episode on both sites and the rest "
    "of the season agrees. If anything doesn't line up, it leaves the gap alone, because a wrong title is worse than "
    "\"Episode 7\".</p>"
    "<ul><li><strong>Problem</strong>: Episodarr couldn't reach TMDB (or TMDB refused its key), so it couldn't do "
    "its job for that show.</li>"
    "<li><strong>Worth a look</strong>: an episode Plex will show with a placeholder title. Not an error, but "
    "something you can see.</li>"
    "<li><strong>Normal</strong>: Episodarr played safe. A missing summary or picture, a season it didn't trust, "
    "or specials (never filled).</li></ul>"
    "<p class='muted'>The report covers shows Plex has refreshed and is kept across restarts. Shows removed from "
    "Sonarr drop off. The same report as data: <a href='report.json'>report.json</a>.</p>"
)


def render(reports: list[dict], tmdb_on: bool = True) -> str:
    top = overview(reports, tmdb_on)
    lines = "".join(f"<p>{escape(line)}</p>" for line in top["lines"])
    cover = (f"<p class='muted'>Covers {_plural(len(reports), 'show')} Plex has refreshed. Last checked "
             f"{_when(max((r.get('updated') or 0) for r in reports))}.</p>") if reports else ""
    summary = (f"<div class='box {_CLASS[top['status']]}'><p class='headline'>{escape(top['headline'])}</p>"
               f"{lines}{cover}</div>")
    shows = ("<h2>Every show</h2>" + "".join(_show(r) for r in reports)) if reports else ""
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>Episodarr fill report</title><style>{STYLE}</style></head><body>"
            f"<h1>Episodarr fill report</h1>{summary}{_problems(reports)}{_worth(reports)}{shows}{HOW_TO_READ}"
            "</body></html>")
