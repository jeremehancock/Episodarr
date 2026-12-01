"""Telling placeholder titles from real ones, and comparing titles while ignoring wording.

Placeholders are what TheTVDB shows when nobody has entered a real title:
"Episode 7", "Episode #12", "Episode Seven", "TBA", "TBD" or nothing.

Wording comparison judges whether a season's air dates can be trusted (the
season title check), and pairs episodes that share an air date. It never
overrides a single same-day match or the episode numbers Sonarr gives.
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

_SPELLED = ("one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|"
            "seventeen|eighteen|nineteen|twenty")
# "Episode 7", "Episode #12", "Episode Seven", "TBA", "TBD"
_PLACEHOLDER = re.compile(rf"^(?:episode\s*#?\s*\d+|episode\s+(?:{_SPELLED})|tba|tbd|to be announced)$", re.I)

_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
_DATE_PREFIX = re.compile(rf"^\s*(?:{_MONTHS})\s+\d{{1,2}},?\s+\d{{4}}\s*[:\-]\s*", re.I)
# A date on the end, as TVmaze gives Quantum Leap: "Honeymoon Express - April 27, 1960".
_DATE_SUFFIX = re.compile(rf"\s*[-–,:(]\s*(?:{_MONTHS})\s+\d{{1,2}},?\s+\d{{4}}\s*\)?\s*$", re.I)
# Where one site puts a name in front of the title: "Top Gear: Apocalypse", "Arc Name - Title".
_SEPARATOR = re.compile(":\\s+|\\s+[-\u2013\u2014]\\s+")  # colon, hyphen, en or em dash
_EPISODE_PREFIX = re.compile(r"^\s*episode\s*#?\s*\d+\s*[:\-]\s*", re.I)
_NUMBER_WORDS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
}
_ROMAN = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6"}
# "(1)", "Part 1", "Pt. 1", "Part One", "- Episode 1", "Episode 1" at the end -> "part 1"
_PART = re.compile(
    r"(?:\(\s*(\d+)\s*\)"
    r"|\b(?:part|pt\.?)\s*(\d+|one|two|three|four|five|six|seven|eight|nine|ten|i{1,3}|iv|v|vi)\b"
    r"|[-:]\s*episode\s*(\d+)\b)",
    re.I,
)


def is_placeholder(title: str | None) -> bool:
    return not (title or "").strip() or bool(_PLACEHOLDER.match(title.strip()))


def _part_number(match: re.Match) -> str:
    raw = next(g for g in match.groups() if g)
    raw = raw.lower()
    return " part " + _NUMBER_WORDS.get(raw, _ROMAN.get(raw, raw)) + " "


def words(title: str | None) -> list[str]:
    """Title -> list of plain lowercase words, with wording differences removed."""
    text = unicodedata.normalize("NFKD", title or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = _DATE_SUFFIX.sub("", text)
    text = _DATE_PREFIX.sub("", text)
    text = _EPISODE_PREFIX.sub("", text)
    text = _PART.sub(_part_number, text)
    text = text.lower().replace("&", " and ")
    text = re.sub(r"['’`]s\b", "", text)  # Ross's -> Ross, Ross' -> Ross
    text = re.sub(r"['’`]", "", text)
    text = re.sub(r"\bseries\b", "season", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return [w for w in text.split() if w not in ("the", "a", "an")]


def _tails(title: str) -> set[str]:
    """The words after each separator (": " or " - "), joined: "Arc: Story - Title" gives
    "story title" and "title". A tail that is only a part number is left out
    ("Christmas Special: Part 1" is not "Part 1")."""
    text = _DATE_SUFFIX.sub("", title or "")
    out = set()
    for sep in _SEPARATOR.finditer(text):
        ws = words(text[sep.end():])
        if any(w.isalpha() and w != "part" for w in ws):  # a real word, not "Part 1" or "7:00am"
            out.add("".join(ws))
    return out


def _parts(ws: list[str]) -> set[str]:
    return {ws[i + 1] for i, w in enumerate(ws[:-1]) if w == "part"}


def same_title(a: str | None, b: str | None) -> bool:
    """True when two real titles name the same episode, ignoring wording."""
    if is_placeholder(a) or is_placeholder(b):
        return False  # a placeholder says nothing about which episode it is
    wa, wb = words(a), words(b)
    if not wa or not wb:
        return False
    pa, pb = _parts(wa), _parts(wb)
    if pa and pb and pa != pb:
        return False  # "Best Of (1)" and "Best Of (2)" are different episodes
    ja, jb = "".join(wa), "".join(wb)
    if ja == jb:
        return True
    # One site puts a name in front: "Top Gear: Apocalypse" vs "Apocalypse",
    # "Jiraiya Ninja Scrolls: The Tale of Naruto the Hero - The Loser Ninja" vs "The Loser Ninja".
    if jb in _tails(a) or ja in _tails(b):
        return True
    shorter, longer = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    # Every word of a 3+ word title appears in the other: "Top Gear: The Races (2)"
    # vs "Top Gear: The Craziest Races - Episode 2 (Italian-Style Heist)".
    if len(shorter) >= 3 and set(shorter) <= set(longer):
        return True
    return SequenceMatcher(None, ja, jb).ratio() >= 0.8
