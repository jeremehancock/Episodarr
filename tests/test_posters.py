"""The poster keeper, against a fake Plex that behaves like Plex Media Server 1.43 on an agent switch:
show posters survive, locked season posters are replaced by the show's poster and stay locked."""
import json
import os
from urllib.parse import parse_qs, urlparse

import pytest

from episodarr import posters
from episodarr.__main__ import main as cli_main

TOKEN = "faketoken-abc123"
URL = "http://plex.test:32400"


class FakePlex:
    """3 shows x 2 seasons in library "TV Shows" (key 5); one show poster and two season posters locked.
    Records every request so tests can prove `save` and dry runs only read."""

    def __init__(self):
        self.calls = []
        self.items = {}  # ratingKey -> dict
        self.pictures = {}  # thumb path -> bytes
        self._next = 100
        shows = [("Alpha", 2001, 111), ("Bravo", 2005, 222), ("Charlie", 2010, None)]
        for title, year, tvdb in shows:
            show = self._add(type="show", title=title, year=year,
                             guid=f"plex://show/{title.lower()}",
                             Guid=[{"id": f"tvdb://{tvdb}"}] if tvdb else [])
            for n in (1, 2):
                self._add(type="season", title=f"Season {n}", index=n, parentRatingKey=show["ratingKey"],
                          parentTitle=title)
        alpha, bravo = self.show("Alpha"), self.show("Bravo")
        self.lock(alpha)
        self.lock(self.season("Alpha", 2))
        self.lock(self.season("Bravo", 1))
        self.down = False
        self.bad_token = False

    # -- building the library
    def _add(self, **fields):
        rk = str(self._next)
        self._next += 1
        item = {"ratingKey": rk, "Field": [], **fields}
        self.items[rk] = item
        self._set_picture(item, f"picture of {fields['title']} {fields.get('parentTitle', '')} #{rk}".encode())
        return item

    def _set_picture(self, item, data):
        path = f"/library/metadata/{item['ratingKey']}/thumb/{len(self.pictures)}"
        self.pictures[path] = data
        item["thumb"] = path

    def lock(self, item):
        if not any(f["name"] == "thumb" for f in item["Field"]):
            item["Field"].append({"name": "thumb", "locked": True})

    def show(self, title):
        return next(i for i in self.items.values() if i["type"] == "show" and i["title"] == title)

    def season(self, title, n):
        show = self.show(title)
        return next(i for i in self.items.values()
                    if i["type"] == "season" and i["parentRatingKey"] == show["ratingKey"] and i["index"] == n)

    def picture(self, item):
        return self.pictures[item["thumb"]]

    def locked(self, item):
        return posters.poster_locked(item)

    def switch(self):
        """What Plex does on an agent switch: new internal numbers here (to prove we don't rely on them),
        new guids, show posters kept, locked season posters replaced by the show's poster (still locked)."""
        old = self.items
        self.items, remap = {}, {}
        for rk, item in old.items():
            new_rk = str(int(rk) + 1000)
            remap[rk] = new_rk
            self.items[new_rk] = dict(item, ratingKey=new_rk)
        for item in self.items.values():
            if item["type"] == "show":
                item["guid"] = f"tv.plex.agents.custom.episodarr://show/{item['title'].lower()}"
            else:
                item["parentRatingKey"] = remap[item["parentRatingKey"]]
                if self.locked(item):
                    item["thumb"] = self.items[item["parentRatingKey"]]["thumb"]

    def changing_calls(self):
        return [c for c in self.calls if c[0] != "GET"]

    # -- the Http protocol posters.Plex uses
    def request(self, method, url, headers, body):
        self.calls.append((method, url))
        if self.down:
            raise posters.PosterError("Plex could not be reached (URLError). Check PLEX_URL.")
        if headers.get("X-Plex-Token") != TOKEN or self.bad_token:
            return 401, b""
        u = urlparse(url)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        path = u.path
        if method == "GET" and path == "/library/sections":
            return 200, _mc(Directory=[{"key": "5", "title": "TV Shows", "type": "show"},
                                       {"key": "6", "title": "Movies", "type": "movie"}])
        if method == "GET" and path == "/library/sections/5/all":
            kind = "show" if q["type"] == "2" else "season"
            return 200, _mc(Metadata=[_listing(i) for i in self.items.values() if i["type"] == kind])
        if method == "GET" and path.startswith("/library/metadata/") and path.count("/") == 3:
            return 200, _mc(Metadata=[self.items[path.rsplit("/", 1)[1]]])
        if method == "GET" and path in self.pictures:
            return 200, self.pictures[path]
        if method == "POST" and path.endswith("/posters"):
            item = self.items[path.split("/")[3]]
            self._set_picture(item, body)
            return 200, b""
        if method == "PUT" and path == "/library/sections/5/all":
            assert q["thumb.locked"] == "1"
            self.lock(self.items[q["id"]])
            return 200, b""
        return 404, b""


def _mc(**content):
    return json.dumps({"MediaContainer": content}).encode()


def _listing(item):
    """The library listing leaves out Field (locks), like Plex does."""
    return {k: v for k, v in item.items() if k != "Field"}


@pytest.fixture
def plex():
    return FakePlex()


def run(plex, tmp_path, *args):
    out = []
    code = posters.main(list(args), env={}, say=out.append,
                        plex=posters.Plex(URL, TOKEN, http=plex), root=str(tmp_path))
    return code, "\n".join(out)


def saved_folder(tmp_path):
    base = tmp_path / "tv-shows"
    (only,) = os.listdir(base)
    return base / only


# ------------------------------------------------------------------ save

def test_save_writes_every_poster_and_changes_nothing(plex, tmp_path):
    code, out = run(plex, tmp_path, "save", "--library", "TV Shows")
    assert code == 0
    folder = saved_folder(tmp_path)
    data = json.loads((folder / "posters.json").read_text())
    entries = data["entries"]
    assert len(entries) == 9
    assert sum(e["locked"] for e in entries) == 3
    assert len([f for f in os.listdir(folder) if f.endswith(".jpg")]) == 9
    assert plex.changing_calls() == []
    assert "3 show and 6 season posters, 3 of them locked" in out


def test_save_names_shows_by_tvdb_id_or_title_and_year(plex, tmp_path):
    run(plex, tmp_path, "save", "--library", "TV Shows")
    entries = json.loads((saved_folder(tmp_path) / "posters.json").read_text())["entries"]
    alpha = next(e for e in entries if e["kind"] == "show" and e["show_title"] == "Alpha")
    charlie = next(e for e in entries if e["kind"] == "show" and e["show_title"] == "Charlie")
    assert (alpha["tvdb"], alpha["show_year"], alpha["locked"]) == (111, 2001, True)
    assert (charlie["tvdb"], charlie["show_year"]) == (None, 2010)
    pic = (saved_folder(tmp_path) / alpha["file"]).read_bytes()
    assert pic == plex.picture(plex.show("Alpha"))


def test_save_dry_run_writes_nothing(plex, tmp_path):
    code, out = run(plex, tmp_path, "save", "--library", "TV Shows", "--dry-run")
    assert code == 0
    assert not (tmp_path / "tv-shows").exists()
    assert plex.changing_calls() == []
    assert "Would save 9 posters" in out


# ------------------------------------------------------------------ restore

def test_restore_after_switch_puts_back_locked_season_posters(plex, tmp_path):
    before = {n: plex.picture(plex.season(*n)) for n in [("Alpha", 2), ("Bravo", 1), ("Alpha", 1)]}
    run(plex, tmp_path, "save", "--library", "TV Shows")
    plex.switch()
    assert plex.picture(plex.season("Alpha", 2)) == plex.picture(plex.show("Alpha"))  # lost, like real Plex
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert code == 0
    assert plex.picture(plex.season("Alpha", 2)) == before[("Alpha", 2)]
    assert plex.picture(plex.season("Bravo", 1)) == before[("Bravo", 1)]
    assert plex.locked(plex.season("Alpha", 2)) and plex.locked(plex.season("Bravo", 1))
    assert "Changed 2, already the same 1, not found 0, left alone (not locked) 6, failed 0." in out


def test_show_poster_kept_by_plex_is_already_the_same(plex, tmp_path):
    run(plex, tmp_path, "save", "--library", "TV Shows")
    plex.switch()
    plex.calls.clear()
    run(plex, tmp_path, "restore", "--library", "TV Shows")
    alpha_rk = plex.show("Alpha")["ratingKey"]
    assert not any(alpha_rk in url for method, url in plex.changing_calls())


def test_unlocked_posters_only_with_all(plex, tmp_path):
    run(plex, tmp_path, "save", "--library", "TV Shows")
    original = plex.picture(plex.season("Charlie", 1))
    plex.switch()
    plex._set_picture(plex.season("Charlie", 1), b"a different picture from the new agent")
    run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert plex.picture(plex.season("Charlie", 1)) != original
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows", "--all")
    assert code == 0
    assert plex.picture(plex.season("Charlie", 1)) == original
    assert plex.locked(plex.season("Charlie", 1))


def test_broken_poster_after_switch_is_put_back(plex, tmp_path):
    """Seen on Plex 1.43.5: a locked season whose poster had been uploaded points at a missing picture
    after a switch (Plex answers 404 for it)."""
    before = plex.picture(plex.season("Alpha", 2))
    run(plex, tmp_path, "save", "--library", "TV Shows")
    plex.switch()
    plex.season("Alpha", 2)["thumb"] = "/library/metadata/gone/thumb/1"
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert code == 0
    assert plex.picture(plex.season("Alpha", 2)) == before
    assert "putting back: Alpha (2001), season 2" in out


def test_restore_twice_changes_nothing_the_second_time(plex, tmp_path):
    run(plex, tmp_path, "save", "--library", "TV Shows")
    plex.switch()
    run(plex, tmp_path, "restore", "--library", "TV Shows")
    plex.calls.clear()
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert plex.changing_calls() == []
    assert "Changed 0, already the same 3" in out


def test_removed_show_is_not_found(plex, tmp_path):
    run(plex, tmp_path, "save", "--library", "TV Shows")
    plex.switch()
    bravo = plex.show("Bravo")
    for rk in [k for k, i in plex.items.items() if k == bravo["ratingKey"] or i.get("parentRatingKey") == bravo["ratingKey"]]:
        del plex.items[rk]
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows", "--dry-run")
    assert "not found: Bravo (2005), season 1" in out
    assert "not found 1" in out
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert code == 0
    assert "Changed 1, already the same 1, not found 1" in out


def test_restore_dry_run_changes_nothing(plex, tmp_path):
    run(plex, tmp_path, "save", "--library", "TV Shows")
    plex.switch()
    plex.calls.clear()
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows", "--dry-run")
    assert code == 0
    assert plex.changing_calls() == []
    assert "would put back: Alpha (2001), season 2" in out
    assert "Would change 2" in out


def test_show_without_tvdb_id_found_by_title_and_year(plex, tmp_path):
    plex.lock(plex.season("Charlie", 2))
    original = plex.picture(plex.season("Charlie", 2))
    run(plex, tmp_path, "save", "--library", "TV Shows")
    plex.switch()
    run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert plex.picture(plex.season("Charlie", 2)) == original


def test_restore_from_a_chosen_folder(plex, tmp_path):
    run(plex, tmp_path, "save", "--library", "TV Shows")
    first = saved_folder(tmp_path)
    plex.switch()
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows", "--from", str(first))
    assert code == 0
    assert f"Using the posters saved in {first}" in out


def test_restore_without_a_save(plex, tmp_path):
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert code == 1
    assert "run `posters save` first" in out


# ------------------------------------------------------------------ errors and the token

def test_missing_token(tmp_path):
    out = []
    code = posters.main(["save", "--library", "TV Shows"], env={"PLEX_URL": URL}, say=out.append, root=str(tmp_path))
    assert code == 1
    assert "PLEX_TOKEN is not set" in out[-1]
    assert "authentication token" in out[-1]


def test_missing_url(tmp_path):
    out = []
    code = posters.main(["save", "--library", "TV Shows"], env={"PLEX_TOKEN": TOKEN}, say=out.append, root=str(tmp_path))
    assert code == 1
    assert "PLEX_URL is not set" in out[-1]


def test_wrong_token_never_printed(plex, tmp_path):
    plex.bad_token = True
    code, out = run(plex, tmp_path, "save", "--library", "TV Shows")
    assert code == 1
    assert "rejected the token" in out
    assert TOKEN not in out


def test_plex_down(plex, tmp_path):
    plex.down = True
    code, out = run(plex, tmp_path, "save", "--library", "TV Shows")
    assert code == 1
    assert "could not be reached" in out
    assert TOKEN not in out


def test_unknown_and_wrong_kind_library(plex, tmp_path):
    code, out = run(plex, tmp_path, "save", "--library", "Cartoons")
    assert code == 1 and 'No library called "Cartoons"' in out
    code, out = run(plex, tmp_path, "save", "--library", "Movies")
    assert code == 1 and '"Movies" is not a TV library' in out


def test_token_goes_only_in_a_header(plex, tmp_path):
    run(plex, tmp_path, "save", "--library", "TV Shows")
    assert all(TOKEN not in url for _, url in plex.calls)


def test_command_line_routes_to_posters(capsys):
    assert cli_main(["episodarr", "posters", "save", "--library", "X"]) == 1  # no PLEX_URL in the test env
    assert "PLEX_URL is not set" in capsys.readouterr().out


@pytest.fixture(autouse=True)
def _no_plex_env(monkeypatch):
    monkeypatch.delenv("PLEX_URL", raising=False)
    monkeypatch.delenv("PLEX_TOKEN", raising=False)
