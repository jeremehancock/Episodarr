"""The /health page as a browser sees it: is Episodarr working, and if not, what to do.

Programs get the same facts as JSON (see provider.py). No scripts, light and dark, never a key.
"""
from __future__ import annotations

from html import escape

from .health import TMDB_OFF
from .page_style import ICON_LINK, STYLE


def _tag(cls: str, text: str) -> str:
    return f"<span class='tag {cls}'>{text}</span>"


def _row(name: str, tag: str, say: str) -> str:
    return f"<tr><th>{escape(name)}</th><td>{tag}</td><td>{escape(say)}</td></tr>"


def _part_tag(state: str) -> str:
    if state == "ok":
        return _tag("normal", "Working")
    if state == TMDB_OFF:
        return _tag("off", "Off")
    return _tag("problem", "Problem")


def _tvmaze_tag(state: str) -> str:
    # TVmaze is optional: shown, but never a red "Problem".
    if state == "ok":
        return _tag("normal", "Working")
    if state == "unreachable":
        return _tag("look", "Can't be reached")
    return _tag("off", "Off" if state == "off" else "Not checked")


def render(page: dict, report_headline: str | None = None) -> str:
    """page is what health() returns; report_headline is the report's own answer, if any."""
    sonarr, tmdb = page["sonarr"], page["tmdb"]
    if page["status"] == "ok":
        box = "<div class='box normal'><p class='headline'>Everything is working.</p></div>"
    else:
        broken = [part["say"] for part in (sonarr, tmdb) if part["state"] not in ("ok", TMDB_OFF)]
        lines = "".join(f"<p>{escape(line)}</p>" for line in broken)
        box = f"<div class='box problem'><p class='headline'>Something needs fixing.</p>{lines}</div>"
    table = ("<table><tr><th>Part</th><th>State</th><th>What it means</th></tr>"
             + _row("Episodarr", _tag("normal", "Working"), f"Version {page['version']}.")
             + _row("Sonarr", _part_tag(sonarr["state"]), sonarr["say"])
             + _row("TMDB", _part_tag(tmdb["state"]), tmdb["say"])
             + (_row("TVmaze", _tvmaze_tag(page["tvmaze"]["state"]), page["tvmaze"]["say"]) if "tvmaze" in page else "")
             + "</table>")
    report = (f"<h2>Episode data report</h2><p>{escape(report_headline)} <a href='report'>Open the report</a>.</p>"
              if report_headline else "<h2>Episode data report</h2><p><a href='report'>Open the report</a>.</p>")
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"{ICON_LINK}"
            f"<title>Episodarr health</title><style>{STYLE}</style></head><body>"
            f"<h1>Episodarr health</h1>{box}{table}{report}"
            "<p class='muted'>The same facts as data, for programs: <a href='health.json'>health.json</a>.</p>"
            "</body></html>")
