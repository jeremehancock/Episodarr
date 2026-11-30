import pytest

from episodarr.showmatch import by_folder, by_title, find_series, split_title_year


def title_of(show):
    return show and (show["title"], show["year"])


@pytest.mark.parametrize(
    "filename, expected",
    [
        ("Top Gear/Season 10/Top Gear - S10E01.mkv", ("Top Gear", 2002)),
        # Plex and Sonarr may see different paths; only folder names count.
        ("/data/media/tv-3/Deadliest Catch/Season 10/x.mkv", ("Deadliest Catch", 2005)),
        ("Friends/Season 01/Friends - S01E01.mkv", ("Friends", 1994)),
        # Folder names that differ from the title.
        ("Avatar- The Last Airbender/Season 1/x.mkv", ("Avatar: The Last Airbender", 2005)),
        ("Avatar - The Last Airbender (2024)/Season 1/x.mkv", ("Avatar: The Last Airbender (2024)", 2024)),
        ("Quantum Leap (2022)/Season 1/x.mkv", ("Quantum Leap (2022)", 2022)),
        ("Quantum Leap/Season 1/x.mkv", ("Quantum Leap", 1989)),
        # ID tags in folder names are ignored.
        ("Top Gear {tvdb-74608}/Season 10/x.mkv", ("Top Gear", 2002)),
    ],
)
def test_by_folder(series_list, filename, expected):
    assert title_of(by_folder(series_list, filename)) == expected


def test_unknown_folder_is_no_match(series_list):
    assert by_folder(series_list, "Some Show Sonarr Doesnt Have/Season 1/x.mkv") is None
    assert by_folder(series_list, None) is None


@pytest.mark.parametrize(
    "title, year, expected",
    [
        ("Top Gear", 2002, ("Top Gear", 2002)),
        ("Top Gear (2002)", None, ("Top Gear", 2002)),
        ("Last Week Tonight with John Oliver", None, ("Last Week Tonight with John Oliver", 2014)),
        ("Thomas the Tank Engine and Friends", None, ("Thomas the Tank Engine & Friends", 1984)),
        ("Quantum Leap", 2022, ("Quantum Leap (2022)", 2022)),
        ("Quantum Leap", 1989, ("Quantum Leap", 1989)),
        ("Night Court", 2023, ("Night Court (2023)", 2023)),
        ("Friends", 1994, ("Friends", 1994)),  # not "Your Friends & Neighbors"
    ],
)
def test_by_title(series_list, title, year, expected):
    assert title_of(by_title(series_list, title, year)) == expected


@pytest.mark.parametrize(
    "title, year",
    [
        ("Quantum Leap", None),  # two shows, no year: too close to call
        ("Top Gear", 1977),  # same name, clearly a different show
        ("Some Show Sonarr Doesnt Have", None),
        ("", None),
    ],
)
def test_by_title_refuses_to_guess(series_list, title, year):
    assert by_title(series_list, title, year) is None


def test_folder_wins_over_title(series_list):
    show = find_series(series_list, filename="Quantum Leap (2022)/Season 1/x.mkv", title="Quantum Leap", year=1989)
    assert title_of(show) == ("Quantum Leap (2022)", 2022)


def test_title_used_when_folder_unknown(series_list):
    show = find_series(series_list, filename="Renamed Folder/Season 1/x.mkv", title="Friends", year=1994)
    assert title_of(show) == ("Friends", 1994)


def test_split_title_year():
    assert split_title_year("Top Gear (2002)") == ("Top Gear", 2002)
    assert split_title_year("Friends") == ("Friends", None)
