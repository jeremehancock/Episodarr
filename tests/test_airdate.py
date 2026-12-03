import json
from pathlib import Path

import pytest

from episodarr.airdate import check_seasons, find_candidates, match

FIX = Path(__file__).parent / "fixtures"
PAIRS = {72: 45, 260: 60694, 283: 85904, 468: 2612, 294: 1668, 2: 4589, 420: 2304}


def real(sonarr_id):
    eps = json.loads((FIX / "sonarr" / f"episodes-{sonarr_id}.json").read_text())
    tmdb = json.loads((FIX / "tmdb" / f"show-{PAIRS[sonarr_id]}.json").read_text())["seasons"]
    return eps, tmdb


# ------------------------------------------------------------ made-up shows

_next_id = iter(range(1, 100000))


def s_ep(season, number, day, title="Episode %d", overview="", thumb=False):
    return {
        "id": next(_next_id), "seasonNumber": season, "episodeNumber": number, "airDate": day,
        "title": title % number if "%d" in title else title, "overview": overview,
        "images": [{"coverType": "screenshot", "remoteUrl": "https://artworks.thetvdb.com/x.jpg"}] if thumb else [],
    }


def t_ep(season, number, day, name=None, overview="TMDB summary", still="/s.jpg"):
    return {"id": next(_next_id), "season_number": season, "episode_number": number, "air_date": day,
            "name": name or f"Real title {season}x{number}", "overview": overview, "still_path": still}


def tmdb(*eps):
    seasons = {}
    for e in eps:
        seasons.setdefault(str(e["season_number"]), {"episodes": []})["episodes"].append(e)
    return seasons


def test_same_day_fills_title_summary_and_thumb():
    eps = [s_ep(1, n, f"2020-01-0{n}") for n in range(1, 5)]
    result = match(eps, tmdb(*[t_ep(1, n, f"2020-01-0{n}") for n in range(1, 5)]))
    fill = result.fills[eps[0]["id"]]
    assert fill.title == "Real title 1x1" and fill.summary == "TMDB summary"
    assert fill.thumb == "https://image.tmdb.org/t/p/original/s.jpg"
    assert result.seasons[1].check == "pattern" and result.seasons[1].trusted


def test_numbers_differ_but_dates_agree():
    # Made-up case from the spec: every TMDB number is one higher (steady pattern).
    eps = [s_ep(10, n, f"2020-02-0{n}") for n in range(1, 6)]
    result = match(eps, tmdb(*[t_ep(10, n + 1, f"2020-02-0{n}") for n in range(1, 6)]))
    s10e03 = next(e for e in eps if e["episodeNumber"] == 3)
    assert result.fills[s10e03["id"]].evidence.tmdb_episode == 4
    assert result.fills[s10e03["id"]].title == "Real title 10x4"


def test_two_tmdb_episodes_on_one_day_are_not_used():
    eps = [s_ep(1, 1, "2020-01-01")]
    cands, why = find_candidates(eps, tmdb(t_ep(1, 1, "2020-01-01"), t_ep(1, 2, "2020-01-01")))
    assert not cands and "2 TMDB regular episodes" in why[eps[0]["id"]]


def test_two_sonarr_episodes_on_one_day_are_not_used():
    eps = [s_ep(1, 1, "2020-01-01"), s_ep(1, 2, "2020-01-01")]
    cands, why = find_candidates(eps, tmdb(t_ep(1, 1, "2020-01-01")))
    assert not cands and all("2 Sonarr regular episodes" in w for w in why.values())


def test_regular_and_special_on_one_day_dont_block_each_other():
    eps = [s_ep(1, 1, "2020-01-01")]
    cands, _ = find_candidates(eps, tmdb(t_ep(1, 1, "2020-01-01"), t_ep(0, 9, "2020-01-01")))
    assert cands[eps[0]["id"]].tmdb_season == 1


def test_regular_never_matches_a_special():
    eps = [s_ep(4, 9, "2020-01-01", "Home at Last")]
    cands, why = find_candidates(eps, tmdb(t_ep(0, 58, "2020-01-01")))
    assert not cands and "no TMDB regular episode" in why[eps[0]["id"]]


def test_one_day_off_only_when_alone():
    eps = [s_ep(1, 1, "2015-02-01")]
    cands, _ = find_candidates(eps, tmdb(t_ep(1, 1, "2015-02-02")))
    assert cands[eps[0]["id"]].how == "one day off"
    cands, _ = find_candidates(eps, tmdb(t_ep(1, 1, "2015-01-31"), t_ep(1, 2, "2015-02-02")))
    assert not cands


def test_one_day_off_cannot_take_another_episodes_same_day_match():
    eps = [s_ep(1, 1, "2015-02-01"), s_ep(1, 2, "2015-02-02")]
    cands, _ = find_candidates(eps, tmdb(t_ep(1, 2, "2015-02-02")))
    assert eps[0]["id"] not in cands and eps[1]["id"] in cands


def test_tmdb_episode_claimed_twice_goes_to_neither():
    eps = [s_ep(1, 1, "2015-02-01"), s_ep(1, 2, "2015-02-03")]
    cands, why = find_candidates(eps, tmdb(t_ep(1, 1, "2015-02-02")))
    assert not cands and "more than one Sonarr episode" in why[eps[0]["id"]]


def test_title_check_blocks_a_season_whose_known_titles_disagree():
    eps = [s_ep(1, n, f"2020-01-0{n}", f"Sonarr title {n} unique words") for n in range(1, 5)]
    eps.append(s_ep(1, 5, "2020-01-05"))  # the gap
    other = [t_ep(1, n, f"2020-01-0{n}", f"Something else entirely {n}") for n in range(1, 6)]
    result = match(eps, tmdb(*other))
    assert not result.seasons[1].trusted and result.seasons[1].check == "title"
    assert eps[-1]["id"] not in result.fills


def test_too_little_evidence_means_no_fill():
    eps = [s_ep(1, 1, "2020-01-01"), s_ep(1, 2, "2020-01-02")]
    result = match(eps, tmdb(t_ep(1, 1, "2020-01-01"), t_ep(1, 2, "2020-01-02")))
    assert result.seasons[1].check == "none" and not result.fills


def test_sonarr_text_is_never_replaced():
    eps = [s_ep(1, n, f"2020-01-0{n}", "Real Sonarr title %d words", "Sonarr summary", thumb=True) for n in range(1, 5)]
    result = match(eps, tmdb(*[t_ep(1, n, f"2020-01-0{n}", f"Real Sonarr title {n} words") for n in range(1, 5)]))
    assert not result.fills


# ------------------------------------------------------------ the owner's real data

def test_thomas_season_5_is_not_trusted():
    eps, t = real(420)
    verdicts = check_seasons(eps, find_candidates(eps, t)[0])
    assert not verdicts[5].trusted


def test_deadliest_catch_season_18_is_not_trusted():
    eps, t = real(468)
    verdicts = check_seasons(eps, find_candidates(eps, t)[0])
    assert not verdicts[18].trusted


def test_top_gear_season_3_not_trusted_season_10_trusted():
    eps, t = real(72)
    verdicts = check_seasons(eps, find_candidates(eps, t)[0])
    assert not verdicts[3].trusted and verdicts[3].check == "pattern"
    assert verdicts[10].trusted


def test_friends_season_6_trusted_by_titles():
    eps, t = real(294)
    verdicts = check_seasons(eps, find_candidates(eps, t)[0])
    assert verdicts[6].trusted and verdicts[6].check == "title"


def test_deadliest_catch_disputed_files_keep_sonarr_titles():
    eps, t = real(468)
    result = match(eps, t)
    for s, n in [(10, 11), (11, 14), (11, 15), (15, 13), (17, 15)]:
        ep = next(e for e in eps if (e["seasonNumber"], e["episodeNumber"]) == (s, n))
        fill = result.fills.get(ep["id"])
        assert fill is None or fill.title is None


# Pairs whose titles differ but which were checked by hand to be the same episode.
SAME_EPISODE_CHECKED = {
    ("May 2, 2021: Covid Vaccines", "Episode 219: Vaccine"),  # Last Week Tonight S08E10
    ("The One Where Monica Gets a Roommate", "Pilot"),  # Friends S01E01
}


def test_specials_are_never_filled():
    eps, t = real(72)
    result = match(eps, t)
    assert not result.seasons[0].trusted
    assert all(f.season != 0 for f in result.fills.values())


@pytest.mark.parametrize("sonarr_id", sorted(PAIRS))
def test_no_wrong_fill_among_known_titles(sonarr_id):
    """Pretend every known title were a placeholder: anything the matcher would then
    fill must be the same episode (by title). This is the zero-wrong-fills check."""
    eps, t = real(sonarr_id)
    candidates, _ = find_candidates(eps, t)
    verdicts = check_seasons(eps, candidates)
    wrong = []
    for ep in eps:
        c = candidates.get(ep["id"])
        if c is None or not verdicts[ep["seasonNumber"]].trusted:
            continue
        from episodarr.titles import is_placeholder, same_title
        if is_placeholder(ep.get("title")) or is_placeholder(c.tmdb_title):
            continue
        if not same_title(ep["title"], c.tmdb_title) and (ep["title"], c.tmdb_title) not in SAME_EPISODE_CHECKED:
            wrong.append((ep["seasonNumber"], ep["episodeNumber"], ep["title"], c.tmdb_title))
    assert len(wrong) <= 0, wrong


# ------------------------------------------------------------ pass 3, neighbours

def _season_with_shift():
    """A season whose known titles agree 90%+ overall, but where TMDB is shifted by one
    for a short stretch around a gap (like Dateline: Secrets Uncovered season 9)."""
    eps, t = [], []
    for n in range(1, 21):
        day = f"2020-03-{n:02d}"
        title = "Episode %d" if n == 15 else f"Story number {n} told well"
        eps.append(s_ep(1, n, day, title))
        tmdb_n = n + 1 if n in (14, 15, 16) else n  # shifted stretch
        t.append(t_ep(1, tmdb_n, day, f"Story number {tmdb_n} told well"))
    return eps, t


def test_neighbour_check_blocks_a_fill_inside_a_shifted_stretch():
    eps, t = _season_with_shift()
    result = match(eps, tmdb(*t))
    assert result.seasons[1].trusted  # 17 of 19 known titles agree: the season check alone passes
    gap = next(e for e in eps if e["episodeNumber"] == 15)
    assert gap["id"] not in result.fills
    assert "neighbour" in result.unmatched[gap["id"]]


def test_neighbour_check_allows_a_fill_with_agreeing_neighbours():
    eps, t = [], []
    for n in range(1, 11):
        day = f"2020-03-{n:02d}"
        eps.append(s_ep(1, n, day, "Episode %d" if n == 5 else f"Story number {n} told well"))
        t.append(t_ep(1, n, day, f"Story number {n} told well"))
    result = match(eps, tmdb(*t))
    gap = next(e for e in eps if e["episodeNumber"] == 5)
    assert result.fills[gap["id"]].title == "Story number 5 told well"


def test_last_week_tonight_still_fully_filled():
    eps, t = real(260)
    result = match(eps, t)
    with_files = {e["id"] for e in eps if e.get("hasFile")}
    filled = sum(1 for f in result.fills.values() if f.title and f.sonarr_id in with_files)
    assert filled == 209


def test_explainable_reasons_change_no_decision():
    """Every saved show matches exactly as before reasons got kinds (match-baseline.json)."""
    from conftest import load
    from episodarr.airdate import Why

    baseline = load("match-baseline.json")
    for sonarr_id, tmdb_id in PAIRS.items():
        r = match(load("sonarr", f"episodes-{sonarr_id}.json"), load("tmdb", f"show-{tmdb_id}.json")["seasons"])
        want = baseline[str(sonarr_id)]
        assert {str(k): [f.title, f.summary, f.thumb] for k, f in r.fills.items()} == want["fills"]
        assert {str(k): str(v) for k, v in r.unmatched.items()} == want["unmatched"]
        assert {str(k): [v.trusted, v.check, v.reason] for k, v in r.seasons.items()} == want["seasons"]
        assert all(isinstance(v, Why) and v.kind for v in r.unmatched.values())


# ------------------------------------------------------------ several episodes on one day

def test_binge_day_paired_by_title_not_order():
    # 48 Hours 2023-09-16: Sonarr and TMDB list the day's two episodes in opposite orders.
    eps = [s_ep(37, 1, "2023-09-16", "The Night of the Idaho Student Murders"),
           s_ep(37, 2, "2023-09-16", "The Gilgo Beach Serial Killings")]
    cands, _ = find_candidates(eps, tmdb(t_ep(37, 1, "2023-09-16", "The Gilgo Beach Serial Killings"),
                                         t_ep(37, 2, "2023-09-16", "The Night of the Idaho Student Murders")))
    assert cands[eps[0]["id"]].tmdb_episode == 2 and cands[eps[1]["id"]].tmdb_episode == 1
    assert {c.how for c in cands.values()} == {"same day, by title"}


def test_last_one_left_is_paired():
    eps = [s_ep(1, 1, "2020-01-01", "Pilot story"), s_ep(1, 2, "2020-01-01", "Second story"),
           s_ep(1, 3, "2020-01-01")]  # "Episode 3"
    cands, _ = find_candidates(eps, tmdb(t_ep(1, 1, "2020-01-01", "Pilot story"),
                                         t_ep(1, 2, "2020-01-01", "Second story"),
                                         t_ep(1, 3, "2020-01-01", "Third story")))
    assert cands[eps[2]["id"]].tmdb_title == "Third story"
    assert cands[eps[2]["id"]].how == "same day, last one left"


def test_last_one_left_needs_the_same_number_both_sides():
    eps = [s_ep(1, 1, "2020-01-01", "Pilot story"), s_ep(1, 2, "2020-01-01")]
    cands, why = find_candidates(eps, tmdb(t_ep(1, 1, "2020-01-01", "Pilot story"),
                                           t_ep(1, 2, "2020-01-01", "Second story"),
                                           t_ep(1, 3, "2020-01-01", "Third story")))
    assert eps[0]["id"] in cands and eps[1]["id"] not in cands
    assert why[eps[1]["id"]].kind == "sonarr_same_day"


def test_last_one_left_not_paired_when_real_titles_disagree():
    eps = [s_ep(1, 1, "2020-01-01", "Pilot story"), s_ep(1, 2, "2020-01-01", "Totally different thing")]
    cands, _ = find_candidates(eps, tmdb(t_ep(1, 1, "2020-01-01", "Pilot story"),
                                         t_ep(1, 2, "2020-01-01", "Second story")))
    assert eps[1]["id"] not in cands


def test_two_left_are_never_guessed():
    # A binge season where every title is "Episode N" (MINDHUNTER, The Winter King).
    eps = [s_ep(1, n, "2017-10-13") for n in range(1, 4)]
    cands, why = find_candidates(eps, tmdb(*[t_ep(1, n, "2017-10-13") for n in range(1, 4)]))
    assert not cands and all(w.kind == "sonarr_same_day" for w in why.values())


def test_a_title_that_fits_two_episodes_pairs_neither():
    eps = [s_ep(1, 1, "2020-01-01", "Reunion"), s_ep(1, 2, "2020-01-01", "Something else here")]
    cands, _ = find_candidates(eps, tmdb(t_ep(1, 1, "2020-01-01", "Reunion"),
                                         t_ep(1, 2, "2020-01-01", "The Reunion")))
    assert eps[0]["id"] not in cands


def test_one_sonarr_episode_among_several_tmdb_ones_by_title():
    eps = [s_ep(5, 12, "2023-08-23", "Reunion")]
    cands, _ = find_candidates(eps, tmdb(t_ep(5, 11, "2023-08-23", "Final Bonfire (2)"),
                                         t_ep(5, 12, "2023-08-23", "The Reunion")))
    assert cands[eps[0]["id"]].tmdb_episode == 12


def test_binge_season_with_real_titles_gets_its_pictures():
    # Ciao House season 2 style: whole season on one day, real titles on both sides, no pictures in Sonarr.
    titles = ["Ciao Again", "It's Nonna Time!", "Get That Bread!", "A Whiff of Mutiny", "School Lunches", "Meow House"]
    eps = [s_ep(2, n, "2024-06-23", titles[n - 1], "Sonarr summary") for n in range(1, 7)]
    result = match(eps, tmdb(*[t_ep(2, n, "2024-06-23", titles[n - 1]) for n in range(1, 7)]))
    assert result.seasons[2].trusted
    assert all(result.fills[e["id"]].thumb and not result.fills[e["id"]].title for e in eps)


def test_titled_ignores_specials_and_placeholders():
    # Harlots: no regular episode has a real title on the site, but a special does.
    eps = [s_ep(1, n, f"2017-03-{n * 7:02d}") for n in range(1, 4)]
    untitled = tmdb(*[t_ep(1, n, f"2017-03-{n * 7:02d}", f"Episode {n}") for n in range(1, 4)],
                    t_ep(0, 1, "2017-12-25", "Christmas Special"))
    assert match(eps, untitled).titled is False
    one_real = tmdb(t_ep(1, 1, "2017-03-07", "Episode 1"), t_ep(1, 2, "2017-03-14", "The Garden Party"))
    assert match(eps, one_real).titled is True


def test_shared_day_records_the_real_titles_that_day():
    # Sister Wives: two episodes on one day, neither pairable by title; TMDB has real titles for both.
    eps = [s_ep(12, n, "2018-01-07") for n in (1, 2)]
    _, why = find_candidates(eps, tmdb(t_ep(12, 1, "2018-01-07", "Kody's Big Decision"),
                                       t_ep(12, 2, "2018-01-07", "Moving Day")))
    titles = why[eps[0]["id"]].facts["titles"]
    assert [t["title"] for t in titles] == ["Kody's Big Decision", "Moving Day"] and titles[0]["date"] == "2018-01-07"
    _, why = find_candidates(eps, tmdb(*[t_ep(12, n, "2018-01-07", f"Episode {n}") for n in (1, 2)]))
    assert why[eps[0]["id"]].facts["titles"] == []


def test_claimed_twice_records_the_title():
    # One TMDB episode a day from two Sonarr episodes: given to neither, but its title is kept for the report.
    eps = [s_ep(1, 1, "2020-01-01"), s_ep(1, 2, "2020-01-03")]
    _, why = find_candidates(eps, tmdb(t_ep(1, 1, "2020-01-02", "The Only One")))
    assert why[eps[0]["id"]].kind == "tmdb_claimed_twice"
    assert why[eps[0]["id"]].facts["titles"][0]["title"] == "The Only One"


# ------------------------------------------------------------ report-only facts (never change a fill)

def _fills(result):
    return {sid: (f.title, f.summary, f.thumb) for sid, f in result.fills.items()}


def test_binge_day_the_site_has_nothing_on():
    # Monster (2022) season 1: ten episodes on one day, and the linked site holds another story of the anthology.
    eps = [s_ep(1, n, "2022-09-21", "Episode One" if n == 1 else f"Title {n}") for n in range(1, 11)]
    other_story = tmdb(*[t_ep(1, n, "2024-09-19") for n in range(1, 10)])
    result = match(eps, other_story)
    why = result.unmatched[eps[0]["id"]]
    assert why.kind == "sonarr_same_day" and why.facts["listed"] == 0
    assert result.seasons_not_listed == {1}
    assert not result.fills


def test_binge_season_the_site_lists_untitled_is_listed():
    # A binge season whose episodes the site lists, untitled (Adolescence-like): the site does list the season.
    eps = [s_ep(1, n, "2025-03-13") for n in range(1, 5)]
    result = match(eps, tmdb(*[t_ep(1, n, "2025-03-13", name=f"Episode {n}") for n in range(1, 5)]))
    assert result.seasons_not_listed == set()
    assert result.unmatched[eps[0]["id"]].facts["listed"] == 4


def test_season_listed_a_day_away_counts_as_listed():
    eps = [s_ep(1, 1, "2020-01-01")]
    assert match(eps, tmdb(t_ep(1, 1, "2020-01-02"))).seasons_not_listed == set()


def test_titled_special_on_the_same_date_is_recorded_but_never_filled():
    # Top Gear S22E08 and TVmaze's "The Big Send Off Special", both on 28 June 2015.
    eps = [s_ep(22, 8, "2015-06-28")]
    special = t_ep(0, 0, "2015-06-28", name="The Big Send Off Special")
    result = match(eps, tmdb(special, t_ep(0, 0, "2015-06-27", name="Day before"), t_ep(0, 0, "2015-06-28",
                                                                                         name="TBA")))
    assert [t["title"] for t in result.special_titles[eps[0]["id"]]] == ["The Big Send Off Special"]
    assert not result.fills and eps[0]["id"] in result.unmatched


def test_titled_special_a_day_away_is_not_recorded():
    eps = [s_ep(22, 8, "2015-06-28")]
    result = match(eps, tmdb(t_ep(0, 0, "2015-06-29", name="The Big Send Off Special")))
    assert result.special_titles == {}


def test_report_facts_never_change_a_fill_on_saved_data():
    # The facts are added beside the reasons; every fill on the saved fixtures must be what the rules alone give.
    from episodarr import airdate
    for sonarr_id in PAIRS:
        eps, seasons = real(sonarr_id)
        with_facts = match(eps, seasons)
        saved = airdate._what_the_source_lists
        airdate._what_the_source_lists = lambda *_: (set(), {})
        try:
            without = match(eps, seasons)
        finally:
            airdate._what_the_source_lists = saved
        assert _fills(with_facts) == _fills(without)
        assert with_facts.unmatched == without.unmatched
