import json

import pytest

from conftest import FakeTmdb, load
from episodarr.tmdb import Cache, TmdbClient, TmdbKeyRejected, TmdbUnreachable, need_for

KEY = "tmdbtestkey000111222333444555666"


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def client(fake, cache=None, clock=None, key=KEY):
    return TmdbClient(key, cache or Cache(":memory:"), http=fake, clock=clock or Clock(), sleep=lambda s: None)


def series(sonarr_id):
    return next(s for s in load("sonarr", "series.json") if s["id"] == sonarr_id)


def test_need_for_the_test_shows():
    assert need_for(load("sonarr", "episodes-72.json"), series(72)) == "required"  # Top Gear placeholders
    assert need_for(load("sonarr", "episodes-283.json"), series(283)) == "required"  # Temptation summaries
    assert need_for(load("sonarr", "episodes-294.json"), series(294)) == "optional"  # Friends: 1 thumbnail missing
    assert need_for(load("sonarr", "episodes-2.json"), series(2)) == "no"  # Arrested Development: complete


def test_need_for_ignores_episodes_without_files():
    eps = [{"seasonNumber": 1, "episodeNumber": 1, "title": "Episode 1", "overview": "", "hasFile": False}]
    assert need_for(eps) == "no"


def test_seasons_reads_every_season():
    fake = FakeTmdb()
    seasons = client(fake).seasons(45)
    assert len(seasons) == 35 and seasons["10"]["episodes"]


def test_answers_are_kept_seven_days_in_the_cache_file(tmp_path):
    fake, clock = FakeTmdb(), Clock()
    path = str(tmp_path / "cache" / "episodarr.sqlite")
    client(fake, Cache(path), clock).show(45)
    # A new client (as after a restart) reads the same file.
    client(fake, Cache(path), clock).show(45)
    assert len(fake.calls) == 1
    clock.now += 7 * 24 * 3600 + 1
    client(fake, Cache(path), clock).show(45)
    assert len(fake.calls) == 2


def test_older_answer_used_when_tmdb_is_down():
    fake, clock, cache = FakeTmdb(), Clock(), Cache(":memory:")
    client(fake, cache, clock).show(45)
    clock.now += 8 * 24 * 3600
    fake.down = True
    assert client(fake, cache, clock).show(45)["name"] == "Top Gear"


def test_tmdb_down_with_nothing_cached_is_try_again_later():
    fake = FakeTmdb()
    fake.down = True
    with pytest.raises(TmdbUnreachable):
        client(fake).show(45)


def test_failures_are_not_cached():
    fake = FakeTmdb()
    fake.down = True
    c = client(fake)
    with pytest.raises(TmdbUnreachable):
        c.show(45)
    fake.down = False
    assert c.show(45)


def test_wrong_key():
    with pytest.raises(TmdbKeyRejected) as err:
        client(FakeTmdb(), key="wrongkey999").show(45)
    assert "wrongkey999" not in str(err.value)


def test_too_many_requests_is_retried_then_reported():
    fake = FakeTmdb()
    fake.status = 429
    with pytest.raises(TmdbUnreachable):
        client(fake).show(45)
    assert len(fake.calls) == 3


def test_unknown_show_is_none_not_an_error():
    assert client(FakeTmdb()).show(999999999) is None


def test_find_by_tvdb():
    assert client(FakeTmdb()).find_by_tvdb(74608) == 45
    assert client(FakeTmdb()).find_by_tvdb(1) is None


def test_health_check_states():
    assert client(FakeTmdb()).check() == {"state": "ok"}
    assert client(FakeTmdb(), key="bad").check()["state"] == "key rejected"
    down = FakeTmdb()
    down.down = True
    assert client(down).check()["state"] == "unreachable"


def test_error_messages_never_contain_the_key():
    fake = FakeTmdb()
    fake.status = 500
    with pytest.raises(TmdbUnreachable) as err:
        client(fake).show(45)
    assert KEY not in str(err.value) and "api_key" not in str(err.value)
