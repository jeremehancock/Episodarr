import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
TEST_KEY = "testsonarrkey0123456789abcdef0000"
TEST_URL = "http://sonarr.test:8989"


def load(*parts):
    return json.loads(FIXTURES.joinpath(*parts).read_text())


class FakeSonarr:
    """Answers like Sonarr v4, from the saved fixtures. Records every request."""

    def __init__(self, key=TEST_KEY, status=None):
        self.key = key
        self.calls = []
        self.down = False
        self.fail_status = None
        self.status_body = status or load("sonarr", "system-status.json")

    def get(self, url, headers, timeout):
        self.calls.append(url)
        if self.down:
            raise OSError("ConnectionError")
        if self.fail_status:
            return self.fail_status, None
        if headers.get("X-Api-Key") != self.key:
            return 401, {"error": "Unauthorized"}
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        if parsed.path == "/api/v3/system/status":
            return 200, self.status_body
        if parsed.path == "/api/v3/series":
            series = load("sonarr", "series.json")
            if query.get("includeSeasonImages") != ["true"]:
                for show in series:
                    for season in show["seasons"]:
                        season.pop("images", None)
            return 200, series
        if parsed.path == "/api/v3/episode":
            path = FIXTURES / "sonarr" / f"episodes-{query['seriesId'][0]}.json"
            return (200, json.loads(path.read_text())) if path.exists() else (200, [])
        return 404, None


@pytest.fixture
def fake_sonarr():
    return FakeSonarr()


@pytest.fixture
def series_list():
    return load("sonarr", "series.json")


class FakeTmdb:
    """Answers like TMDB from the saved fixtures. Records every request (key removed)."""

    def __init__(self, key="tmdbtestkey000111222333444555666"):
        self.key = key
        self.calls = []
        self.down = False
        self.status = None

    def get(self, url, headers, timeout):
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        self.calls.append(parsed.path)
        if self.down:
            raise OSError("ConnectionError")
        if self.status:
            return self.status, None
        if query.get("api_key") != [self.key]:
            return 401, {"status_message": "Invalid API key"}
        parts = parsed.path.split("/")[2:]  # after /3/
        if parts == ["configuration"]:
            return 200, {"images": {}}
        if parts[0] == "tv":
            path = FIXTURES / "tmdb" / f"show-{parts[1]}.json"
            if not path.exists():
                return 404, {"status_message": "not found"}
            data = json.loads(path.read_text())
            if len(parts) == 2:
                return 200, data["show"]
            if len(parts) == 5 and parts[2] == "season" and parts[4] == "images":
                return 200, {"posters": [{"file_path": f"/season{parts[3]}-a.jpg"}, {"file_path": f"/season{parts[3]}-b.jpg"}]}
            if len(parts) == 4 and parts[2] == "season":
                season = data["seasons"].get(parts[3])
                return (200, season) if season else (404, None)
        if parts[0] == "find":
            return 200, {"tv_results": [{"id": 45}]} if parts[1] == "74608" else {"tv_results": []}
        return 404, None


class FakeTvmaze:
    """Answers like TVmaze's public API from the saved fixtures. Records every request."""

    def __init__(self):
        self.calls = []
        self.down = False

    def get(self, url, headers, timeout):
        path = urlparse(url).path
        self.calls.append(path)
        if self.down:
            raise OSError("ConnectionError")
        parts = path.strip("/").split("/")
        if parts == ["shows", "1"]:
            return 200, {"id": 1}
        if len(parts) == 3 and parts[0] == "shows" and parts[2] == "episodes":
            saved = FIXTURES / "tvmaze" / f"show-{parts[1]}.json"
            return (200, json.loads(saved.read_text())) if saved.exists() else (404, None)
        return 404, None
