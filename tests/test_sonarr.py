import pytest

from conftest import TEST_KEY, TEST_URL, FakeSonarr
from episodarr.sonarr import NotSonarrV4, SonarrClient, SonarrKeyRejected, SonarrUnreachable


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def client(fake, clock=None, key=TEST_KEY):
    return SonarrClient(TEST_URL, key, http=fake, clock=clock or Clock())


def test_status_accepts_sonarr_v4(fake_sonarr):
    assert client(fake_sonarr).status()["version"].startswith("4.")


@pytest.mark.parametrize(
    "body, words",
    [
        ({"appName": "Radarr", "version": "5.14.0"}, "is Radarr, not Sonarr v4"),
        ({"appName": "Sonarr", "version": "3.0.10"}, "Sonarr 3.0.10 found"),
    ],
)
def test_status_rejects_other_apps_and_versions(body, words):
    with pytest.raises(NotSonarrV4) as err:
        client(FakeSonarr(status=body)).status()
    assert words in str(err.value)


def test_series_includes_season_posters(fake_sonarr):
    shows = client(fake_sonarr).series()
    top_gear = next(s for s in shows if s["tvdbId"] == 74608)
    season_1 = next(s for s in top_gear["seasons"] if s["seasonNumber"] == 1)
    assert any(i["coverType"] == "poster" for i in season_1["images"])
    assert "includeSeasonImages=true" in fake_sonarr.calls[0]


def test_episodes_have_ids_numbers_dates_and_thumbnails(fake_sonarr):
    episodes = client(fake_sonarr).episodes(468)  # Deadliest Catch
    s10e11 = next(e for e in episodes if (e["seasonNumber"], e["episodeNumber"]) == (10, 11))
    assert s10e11["tvdbId"] and s10e11["airDate"] == "2014-07-01"
    assert s10e11["title"] == "Blonde Ambition"
    assert "includeImages=true" in fake_sonarr.calls[0]


def test_series_list_is_reused_for_an_hour(fake_sonarr):
    clock = Clock()
    c = client(fake_sonarr, clock)
    c.series()
    clock.now += 600
    c.series()
    assert len(fake_sonarr.calls) == 1
    clock.now += 3000
    c.series()
    assert len(fake_sonarr.calls) == 2


def test_episode_lists_are_read_fresh_every_time(fake_sonarr):
    # Nobody Wants This, 2026-12-01: an hour-old list kept two new downloads out of a refresh.
    clock = Clock()
    c = client(fake_sonarr, clock)
    c.episodes(72)
    clock.now += 3600
    c.episodes(72)
    assert len(fake_sonarr.calls) == 2


def test_series_recheck_at_most_once_a_minute(fake_sonarr):
    clock = Clock()
    c = client(fake_sonarr, clock)
    c.series()
    assert c.recheck_series() is True
    assert len(fake_sonarr.calls) == 2
    clock.now += 59
    assert c.recheck_series() is False
    assert len(fake_sonarr.calls) == 2
    clock.now += 2
    assert c.recheck_series() is True
    assert len(fake_sonarr.calls) == 3


def test_lookups_by_id(fake_sonarr):
    c = client(fake_sonarr)
    assert c.series_by_tvdb(74608)["title"] == "Top Gear"
    assert c.series_by_id(294)["title"] == "Friends"
    assert c.series_by_tvdb(1) is None
    assert len(fake_sonarr.calls) == 1  # one series list serves all lookups


def test_sonarr_down_is_try_again_later(fake_sonarr):
    fake_sonarr.down = True
    with pytest.raises(SonarrUnreachable):
        client(fake_sonarr).series()


def test_sonarr_server_error_is_try_again_later(fake_sonarr):
    fake_sonarr.fail_status = 503
    with pytest.raises(SonarrUnreachable):
        client(fake_sonarr).episodes(72)


def test_wrong_key_is_reported_without_showing_it(fake_sonarr):
    with pytest.raises(SonarrKeyRejected) as err:
        client(fake_sonarr, key="wrongkey12345").series()
    assert "wrongkey12345" not in str(err.value)


def test_failures_are_not_cached(fake_sonarr):
    c = client(fake_sonarr)
    fake_sonarr.down = True
    with pytest.raises(SonarrUnreachable):
        c.episodes(72)
    fake_sonarr.down = False
    assert c.episodes(72)


def test_test_series_is_off_by_default():
    from episodarr.config import load_settings
    assert load_settings({"SONARR_URL": "http://x:1", "SONARR_API_KEY": "k"}).test_series_file is None


def test_test_series_is_served_alongside_sonarr(fake_sonarr):
    extra = {"series": {"id": 900001, "tvdbId": 75932, "title": "Made Up Show", "path": "/tv/Made Up Show", "seasons": []},
             "episodes": [{"id": 1, "seasonNumber": 1, "episodeNumber": 1, "title": "One"}]}
    c = SonarrClient(TEST_URL, TEST_KEY, http=fake_sonarr, extra=extra)
    assert c.series_by_tvdb(75932)["title"] == "Made Up Show"
    assert c.episodes(900001)[0]["title"] == "One"
    assert c.series_by_tvdb(74608)["title"] == "Top Gear"  # real shows still there
