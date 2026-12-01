from episodarr.tmdb import Cache
from episodarr.tvmaze import TvmazeClient, TvmazeUnreachable, as_seasons, plain_text

EPISODES = [
    {"id": 1, "name": "Icelandic Volcano", "season": 15, "number": 1, "type": "regular", "airdate": "2010-06-27",
     "summary": "<p>The boys <b>drive</b> to a volcano &amp; back.</p>",
     "image": {"medium": "https://static.tvmaze.com/m.jpg", "original": "https://static.tvmaze.com/o.jpg"},
     "url": "https://www.tvmaze.com/episodes/1/top-gear-15x01"},
    {"id": 2, "name": "Patagonia Special, Part 1", "season": 22, "number": None, "type": "significant_special",
     "airdate": "2014-12-27", "summary": None, "image": None, "url": "https://www.tvmaze.com/episodes/2"},
    {"id": 3, "name": "Race Across St. Petersburg", "season": 22, "number": 1, "type": "regular",
     "airdate": "", "summary": "", "image": None, "url": None},
]


class FakeHttp:
    def __init__(self, answers):
        self.answers = list(answers)
        self.urls = []

    def get(self, url, headers, timeout):
        self.urls.append(url)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class Clock:
    def __init__(self):
        self.now = 1_000_000.0
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def client(answers, clock=None):
    clock = clock or Clock()
    http = FakeHttp(answers)
    return TvmazeClient(Cache(":memory:"), http=http, clock=clock, sleep=clock.sleep), http, clock


def test_plain_text():
    assert plain_text("<p>The couples <b>arrive</b>.</p>") == "The couples arrive."
    assert plain_text("<p>One.</p><p>Two &amp; three.</p>") == "One.\nTwo & three."
    assert plain_text(None) == ""


def test_reshape():
    seasons = as_seasons(EPISODES)
    volcano = seasons["15"]["episodes"][0]
    assert volcano == {"id": 1, "name": "Icelandic Volcano", "overview": "The boys drive to a volcano & back.",
                       "air_date": "2010-06-27", "season_number": 15, "episode_number": 1,
                       "still_url": "https://static.tvmaze.com/o.jpg",
                       "url": "https://www.tvmaze.com/episodes/1/top-gear-15x01"}
    assert seasons["0"]["episodes"][0]["name"] == "Patagonia Special, Part 1"  # specials never meet regulars
    assert seasons["22"]["episodes"][0]["air_date"] is None


def test_seasons_cached_for_a_week():
    tv, http, clock = client([(200, EPISODES)])
    assert "15" in tv.seasons(250)
    clock.now += 6 * 24 * 3600
    assert "15" in tv.seasons(250)
    assert http.urls == ["https://api.tvmaze.com/shows/250/episodes?specials=1"]


def test_stale_answer_used_when_down():
    tv, http, clock = client([(200, EPISODES), OSError("no route")])
    tv.seasons(250)
    clock.now += 8 * 24 * 3600
    assert "15" in tv.seasons(250)
    assert len(http.urls) == 2


def test_down_with_nothing_cached():
    tv, _, _ = client([OSError("no route")])
    try:
        tv.seasons(250)
    except TvmazeUnreachable as exc:
        assert "could not be reached" in str(exc)
    else:
        raise AssertionError("expected TvmazeUnreachable")


def test_not_on_tvmaze():
    tv, _, _ = client([(404, None)])
    assert tv.seasons(999999) is None


def test_rate_limit_waits_once():
    tv, http, clock = client([(429, None), (200, EPISODES)])
    assert "15" in tv.seasons(250)
    assert 10.0 in clock.slept and len(http.urls) == 2


def test_rate_limit_twice_is_unreachable():
    tv, _, _ = client([(429, None), (429, None)])
    try:
        tv.seasons(250)
    except TvmazeUnreachable:
        pass
    else:
        raise AssertionError("expected TvmazeUnreachable")


def test_calls_are_spaced():
    tv, _, clock = client([(200, []), (200, []), (200, [])])
    for show in (1, 2, 3):
        tv.seasons(show)
    assert clock.slept == [1.0, 1.0]


def test_health_check_reused():
    tv, http, clock = client([(200, {"id": 1}), OSError("down")])
    assert tv.check() == {"state": "ok"}
    assert tv.check() == {"state": "ok"} and len(http.urls) == 1
    clock.now += 301
    assert tv.check()["state"] == "unreachable"
