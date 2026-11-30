import json
from pathlib import Path

import pytest

from episodarr.titles import is_placeholder, same_title, words

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("title", ["Episode 7", "Episode #12", "episode 3", "TBA", "TBD", "", None, "  "])
def test_placeholders(title):
    assert is_placeholder(title)


@pytest.mark.parametrize(
    "title",
    ["Episode IV", "Episode One", "The Episode", "Episode 7: The Return", "Pilot", "Episodes", "The 100th Episode"],
)
def test_real_titles_are_not_placeholders(title):
    assert not is_placeholder(title)


def test_every_placeholder_in_saved_data_is_episode_n_style():
    # On the real Sonarr data, everything we call a placeholder must look like one,
    # and nothing that looks like "Episode <number>" may slip through.
    seen = set()
    for path in sorted((FIXTURES / "sonarr").glob("episodes-*.json")):
        for ep in json.loads(path.read_text()):
            title = (ep.get("title") or "").strip()
            if is_placeholder(title):
                seen.add(title.split()[0].lower() if title else "")
    assert seen <= {"episode", "tba", "tbd", ""}


@pytest.mark.parametrize(
    "a, b",
    [
        ("Best Of (1)", "Best Of - Episode 1"),
        ("The One with Ross' Denial", "The One with Ross's Denial"),
        ("Best of Series 17 and 18 (1)", "Best of Season 17 and 18 (1)"),
        ("February 14, 2021: Next Pandemic", "Episode 210: The Next Pandemic"),
        ("Air Bud Pt. II", "Air Bud (2)"),
        ("Final Bonfire (1)", "The Final Bonfire, Part 1"),
        ("Top Gear: The Races (2)", "Top Gear: The Craziest Races - Episode 2 (Italian-Style Heist)"),
        ("Last Damn Arctic Storm", "Last D* Arctic Storm"),
        ("Gordon & the Gremlin", "Gordon and the Gremlin"),
    ],
)
def test_wording_differences_agree(a, b):
    assert same_title(a, b) and same_title(b, a)


@pytest.mark.parametrize(
    "a, b",
    [
        ("One Hell of a Story to Tell", "Five Souls on Board"),  # Deadliest Catch S18E03
        ("Brother in the Bight", "Sons of Legacy"),  # Deadliest Catch S18E06
        ("Gordon & the Gremlin", "A Better View For Gordon"),  # Thomas S05E06 vs TMDB S05E03
        ("Baa!", "Bye George!"),  # Thomas S05E08 vs TMDB S05E07
        ("Toby & the Flood", "Haunted Henry"),
        ("Best Of (1)", "Best Of (2)"),
        ("Polar Challenge", "Polar Special"),
        ("Episode 3", "Episode 3"),  # placeholders are never evidence
    ],
)
def test_different_episodes_disagree(a, b):
    assert not same_title(a, b)


def test_words_strips_prefixes_and_parts():
    assert words("February 14, 2021: Next Pandemic") == ["next", "pandemic"]
    assert words("Air Bud Pt. III") == ["air", "bud", "part", "3"]
