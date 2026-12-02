from episodarr.report import ReportStore
from episodarr.shows import ShowBuilder


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class StubSonarr:
    """Sonarr as seen by ShowBuilder: an episode list that can gain files between refreshes."""

    def __init__(self, with_files):
        self.with_files, self.calls = with_files, 0

    def episodes(self, series_id):
        self.calls += 1
        return [{"id": n, "seasonNumber": 3, "episodeNumber": n, "title": f"Title {n}", "overview": "Text",
                 "airDate": "2026-10-22", "hasFile": n <= self.with_files,
                 "images": [{"coverType": "screenshot", "remoteUrl": "https://example.invalid/x.jpg"}]}
                for n in range(1, 11)]


SERIES = {"id": 391, "tvdbId": 450093, "title": "Nobody Wants This", "seasons": []}


def setup():
    clock, sonarr, reports = Clock(), StubSonarr(8), ReportStore()
    return clock, sonarr, reports, ShowBuilder(sonarr, None, reports, clock=clock)


def counted(reports):
    (entry,) = [r for r in reports.all() if r["show"] == "Nobody Wants This"]
    return entry["counts"]["episodes"]


def test_one_refresh_shares_one_build():
    clock, sonarr, reports, builder = setup()
    builder.build(SERIES)
    clock.now += 30  # the seasons and episodes of the same refresh
    builder.build(SERIES)
    assert sonarr.calls == 1


def test_a_later_refresh_sees_new_downloads():
    # 2026-12-01: S03E08 and S03E09 imported at 20:08, refresh at 20:14 still counted 28.
    clock, sonarr, reports, builder = setup()
    builder.build(SERIES)
    assert counted(reports) == 8
    sonarr.with_files = 10
    clock.now += 120
    builder.build(SERIES)
    assert sonarr.calls == 2 and counted(reports) == 10
