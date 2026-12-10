"""Episode orders: the Absolute order next to the normal one (openspec change per-show-episode-orders).

Cowboy Bebop is the example: TheTVDB numbers season 1 in the 1998 broadcast order (S01E13 is Session #1),
and its absolute numbers are the session numbers. The fixture holds public TheTVDB facts only.
"""
import copy
import json
import logging
from urllib.parse import parse_qs, urlparse

import pytest

from conftest import FIXTURES, TEST_KEY, TEST_URL, FakeSonarr
from episodarr import orders
from episodarr.config import load_settings
from episodarr.provider import create_app
from episodarr.report import ReportStore
from episodarr.sonarr import SonarrClient

BEBOP = json.loads((FIXTURES / "sonarr" / "cowboy-bebop.json").read_text())
ABS = "episodarrAbsolute"


class BebopSonarr(FakeSonarr):
    """The usual fixtures plus Cowboy Bebop, whose episodes a test may change."""

    def __init__(self, episodes=None):
        super().__init__()
        self.bebop_episodes = episodes if episodes is not None else copy.deepcopy(BEBOP["episodes"])

    def get(self, url, headers, timeout):
        status, body = super().get(url, headers, timeout)
        parsed = urlparse(url)
        if parsed.path == "/api/v3/series" and status == 200:
            body = body + [copy.deepcopy(BEBOP["series"])]
        if parsed.path == "/api/v3/episode" and parse_qs(parsed.query)["seriesId"] == [str(BEBOP["series"]["id"])]:
            return 200, copy.deepcopy(self.bebop_episodes)
        return status, body


class Env:
    def __init__(self, episodes=None):
        settings = load_settings({"SONARR_URL": TEST_URL, "SONARR_API_KEY": TEST_KEY})
        self.sonarr_http = BebopSonarr(episodes)
        sonarr = SonarrClient(TEST_URL, TEST_KEY, http=self.sonarr_http)
        self.client = create_app(settings, sonarr, None, ReportStore()).test_client()

    def items(self, path):
        resp = self.client.get(path)
        assert resp.status_code == 200, (path, resp.status_code)
        return resp.get_json()["MediaContainer"]["Metadata"]

    def match(self, body):
        return self.client.post("/library/metadata/matches", json=body).get_json()["MediaContainer"]["Metadata"]


@pytest.fixture
def env():
    return Env()


def by_title(kids, start):
    return next(k for k in kids if k["title"].startswith(start))


def edited(change):
    eps = copy.deepcopy(BEBOP["episodes"])
    change(eps)
    return eps


def regular(eps, number):
    return next(e for e in eps if e["seasonNumber"] == 1 and e["episodeNumber"] == number)


# ---------------------------------------------------------------- which shows offer Absolute

def test_cowboy_bebop_offers_both_orders(env):
    (show,) = env.items("/library/metadata/tvdb-76885")
    assert [t["id"] for t in show["SeasonType"]] == ["episodarrAired", ABS]
    assert show["SeasonType"][1]["title"] == "TheTVDB via Sonarr (Absolute)"


def test_top_gear_offers_only_the_normal_order(env):
    (show,) = env.items("/library/metadata/tvdb-74608")
    assert [t["id"] for t in show["SeasonType"]] == ["episodarrAired"]


def test_the_order_list_is_on_the_show_match_too(env):
    (show,) = env.match({"type": 2, "title": "Cowboy Bebop", "year": 1998})
    assert [t["id"] for t in show["SeasonType"]] == ["episodarrAired", ABS]


@pytest.mark.parametrize("change", [
    lambda eps: regular(eps, 5).pop("absoluteEpisodeNumber"),            # a number missing
    lambda eps: regular(eps, 5).update(absoluteEpisodeNumber=6),         # a number used twice
    lambda eps: regular(eps, 26).update(absoluteEpisodeNumber=27),       # a gap (no 26)
    lambda eps: [e.update(absoluteEpisodeNumber=e["absoluteEpisodeNumber"] + 100)
                 for e in eps if e.get("absoluteEpisodeNumber")],         # starts at 101, like The Golden Girls
])
def test_untidy_numbers_offer_only_the_normal_order(change):
    eps = edited(change)
    assert [t["id"] for t in orders.season_types(eps)] == ["episodarrAired"]


def test_a_show_with_only_specials_offers_only_the_normal_order():
    specials = [e for e in BEBOP["episodes"] if e["seasonNumber"] == 0]
    assert [t["id"] for t in orders.season_types(specials)] == ["episodarrAired"]


# ---------------------------------------------------------------- normal order unless Absolute is picked

@pytest.mark.parametrize("query", ["", "?episodeOrder=", "?episodeOrder=episodarrAired", "?episodeOrder=tvdbAiring",
                                   "?episodeOrder=tmdbAiring", "?episodeOrdering=tvdbAbsolute"])
def test_anything_but_absolute_gets_todays_answer(env, query):
    base = env.items("/library/metadata/tvdb-76885?includeChildren=1")
    asked = env.items(f"/library/metadata/tvdb-76885{query}{'&' if query else '?'}includeChildren=1")
    assert asked == base
    assert [s["ratingKey"] for s in base[0]["Children"]["Metadata"]] == ["tvdb-76885-s0", "tvdb-76885-s1"]


def test_deadliest_catch_unchanged_by_a_leftover_order(env):
    base = env.match({"type": 3, "parentTitle": "Deadliest Catch", "index": 10, "includeChildren": 1})
    left = env.match({"type": 3, "parentTitle": "Deadliest Catch", "index": 10, "includeChildren": 1,
                      "episodeOrder": "tvdbAiring"})
    assert left == base
    e11 = next(k for k in left[0]["Children"]["Metadata"] if k["index"] == 11)
    assert e11["title"] == "Blonde Ambition" and e11["ratingKey"].startswith("tvdb-78957-e")


def test_absolute_asked_for_top_gear_gets_the_normal_order(env, caplog):
    base = env.items("/library/metadata/tvdb-74608?includeChildren=1")
    with caplog.at_level(logging.INFO):
        asked = env.items(f"/library/metadata/tvdb-74608?includeChildren=1&episodeOrder={ABS}")
    assert asked == base and asked[0]["Children"]["size"] > 0
    assert "answered in the normal order" in caplog.text


# ---------------------------------------------------------------- Absolute order numbering

def test_absolute_show_lists_specials_and_one_season(env):
    (show,) = env.items(f"/library/metadata/tvdb-76885?includeChildren=1&episodeOrder={ABS}")
    seasons = show["Children"]["Metadata"]
    assert [(s["ratingKey"], s["index"], s["leafCount"]) for s in seasons] == \
        [("tvdb-76885-s0", 0, 4), ("tvdb-76885-abs-s1", 1, 26)]


def test_session_1_is_episode_1(env):
    (season,) = env.items("/library/metadata/tvdb-76885-abs-s1?includeChildren=1")
    kids = season["Children"]["Metadata"]
    assert [k["index"] for k in kids] == list(range(1, 27))
    first = kids[0]
    assert first["title"] == "Session #1: Asteroid Blues"
    assert (first["parentIndex"], first["parentRatingKey"]) == (1, "tvdb-76885-abs-s1")
    for k in kids:  # every session sits at its own number
        assert k["title"].startswith(f"Session #{k['index']}:")


def test_same_text_in_both_orders_with_different_keys(env):
    normal = env.items("/library/metadata/tvdb-76885-s1/children?X-Plex-Container-Size=100")
    absolute = env.items("/library/metadata/tvdb-76885-abs-s1/children?X-Plex-Container-Size=100")
    n, a = by_title(normal, "Session #1:"), by_title(absolute, "Session #1:")
    assert (n["parentIndex"], n["index"]) == (1, 13) and (a["parentIndex"], a["index"]) == (1, 1)
    for field in ("title", "summary", "originallyAvailableAt", "Guid"):
        assert n.get(field) == a.get(field)
    assert n["ratingKey"] != a["ratingKey"] and a["ratingKey"].startswith("tvdb-76885-abs-e")


def test_specials_are_the_same_in_both_orders(env):
    normal = env.items("/library/metadata/tvdb-76885-s0/children")
    (show,) = env.items(f"/library/metadata/tvdb-76885?includeChildren=1&episodeOrder={ABS}")
    special_key = show["Children"]["Metadata"][0]["ratingKey"]
    assert env.items(f"/library/metadata/{special_key}/children") == normal
    assert [k["title"] for k in normal] == ["Mish-Mash Blues", "Session #0", "Cowboy Bebop: The Movie",
                                            "Ein's Summer Vacation"]


@pytest.mark.parametrize("name", ["episodeOrder", "episodeOrdering"])
def test_season_match_in_the_absolute_order(env, name):
    (season,) = env.match({"type": 3, "parentTitle": "Cowboy Bebop", "parentYear": 1998, "index": 1,
                           "includeChildren": 1, name: ABS})
    assert season["ratingKey"] == "tvdb-76885-abs-s1"
    kids = season["Children"]["Metadata"]
    assert season["Children"]["size"] == 26 and kids[0]["title"] == "Session #1: Asteroid Blues"


def test_season_match_for_a_season_absolute_order_doesnt_have(env):
    assert env.match({"type": 3, "parentTitle": "Cowboy Bebop", "index": 2, "includeChildren": 1,
                      "episodeOrder": ABS}) == []


def test_grandchildren_in_the_absolute_order(env):
    kids = env.items(f"/library/metadata/tvdb-76885/grandchildren?X-Plex-Container-Size=100&episodeOrder={ABS}")
    assert [(k["parentIndex"], k["index"]) for k in kids] == [(0, n) for n in range(1, 5)] + [(1, n) for n in range(1, 27)]


def test_absolute_episode_by_key_and_its_pictures(env):
    kids = env.items("/library/metadata/tvdb-76885-abs-s1/children")
    (one,) = env.items(f"/library/metadata/{kids[0]['ratingKey']}")
    assert one == kids[0]
    resp = env.client.get(f"/library/metadata/{kids[0]['ratingKey']}/images")
    assert resp.status_code == 200
    resp = env.client.get("/library/metadata/tvdb-76885-abs-s1/images")
    assert resp.status_code == 200


# ---------------------------------------------------------------- IDs stay put

def test_absolute_ids_are_the_same_after_a_restart():
    first = Env().items("/library/metadata/tvdb-76885-abs-s1/children")
    second = Env().items("/library/metadata/tvdb-76885-abs-s1/children")
    assert [k["ratingKey"] for k in first] == [k["ratingKey"] for k in second]


def test_switching_back_gives_the_normal_ids_again(env):
    before = env.items("/library/metadata/tvdb-76885-s1/children")
    env.items(f"/library/metadata/tvdb-76885?includeChildren=1&episodeOrder={ABS}")
    (show,) = env.items("/library/metadata/tvdb-76885?includeChildren=1&episodeOrder=episodarrAired")
    assert [s["ratingKey"] for s in show["Children"]["Metadata"]] == ["tvdb-76885-s0", "tvdb-76885-s1"]
    assert env.items("/library/metadata/tvdb-76885-s1/children") == before


def test_absolute_key_without_a_tvdb_id_uses_the_absolute_number():
    eps = edited(lambda eps: regular(eps, 13).pop("tvdbId"))  # Session #1 loses its TheTVDB id
    env = Env(eps)
    kids = env.items("/library/metadata/tvdb-76885-abs-s1/children")
    assert kids[0]["ratingKey"] == "tvdb-76885-abs-a1"
    assert env.items("/library/metadata/tvdb-76885-abs-a1")[0]["title"] == "Session #1: Asteroid Blues"


# ---------------------------------------------------------------- the show changes after Absolute was picked

def test_new_episode_without_a_number_is_left_out(caplog):
    def add(eps):
        eps.append({"id": 99999, "seriesId": BEBOP["series"]["id"], "seasonNumber": 1, "episodeNumber": 27,
                    "title": "Session #27", "tvdbId": 1, "hasFile": False, "monitored": False})
    env = Env(edited(add))
    (show,) = env.items("/library/metadata/tvdb-76885")
    assert [t["id"] for t in show["SeasonType"]] == ["episodarrAired"]  # no longer offered in the menu
    with caplog.at_level(logging.INFO):
        kids = env.items("/library/metadata/tvdb-76885-abs-s1/children?X-Plex-Container-Size=100")  # still works
    assert [k["index"] for k in kids] == list(range(1, 27))
    assert "S01E27 has no absolute number" in caplog.text


def test_two_episodes_with_the_same_number_are_both_left_out(caplog):
    env = Env(edited(lambda eps: regular(eps, 15).update(absoluteEpisodeNumber=4)))  # Session #5 says 4 too
    with caplog.at_level(logging.INFO):
        kids = env.items("/library/metadata/tvdb-76885-abs-s1/children?X-Plex-Container-Size=100")
    numbers = [k["index"] for k in kids]
    assert 4 not in numbers and 5 not in numbers and len(numbers) == 24
    assert "shares absolute number 4" in caplog.text
    lost = next(e for e in BEBOP["episodes"] if e.get("absoluteEpisodeNumber") == 4)
    assert env.client.get(f"/library/metadata/tvdb-76885-abs-e{lost['tvdbId']}").status_code == 404


def test_absolute_season_with_no_numbers_left_is_404():
    env = Env(edited(lambda eps: [e.pop("absoluteEpisodeNumber", None) for e in eps]))
    assert env.client.get("/library/metadata/tvdb-76885-abs-s1").status_code == 404
    assert env.client.get("/library/metadata/tvdb-76885-abs-s1/children").status_code == 404


# ---------------------------------------------------------------- logging what Plex sends

def test_order_is_logged_at_debug_without_the_rest_of_the_query(env, caplog):
    with caplog.at_level(logging.DEBUG, logger="episodarr.provider"):
        env.items(f"/library/metadata/tvdb-76885?includeChildren=1&X-Plex-Token=secrettoken123&episodeOrder={ABS}")
    lines = [r.getMessage() for r in caplog.records if "episode order" in r.getMessage()]
    assert lines == [f"episode order on GET /library/metadata/tvdb-76885: episodeOrder='{ABS}'"]
    assert "secrettoken123" not in caplog.text
