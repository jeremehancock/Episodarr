"""The poster keeper, against a fake Plex that behaves like Plex Media Server 1.43 on an agent switch:
show posters and backgrounds survive, locked season posters are replaced by the show's poster and stay
locked, locked episode thumbnails point at a missing picture."""
import hashlib
import json
import os
from urllib.parse import parse_qs, urlparse

import pytest

from episodarr import posters
from episodarr.__main__ import main as cli_main

TOKEN = "faketoken-abc123"
URL = "http://plex.test:32400"


class FakePlex:
    """3 shows x 2 seasons x 2 episodes in library "TV Shows" (key 5). Every show and season has a poster
    and a background, every episode a thumbnail. Locked: one show poster, two season posters. Records every
    request so tests can prove `save` and dry runs only read."""

    def __init__(self, shows=(("Alpha", 2001, 111), ("Bravo", 2005, 222), ("Charlie", 2010, None))):
        self.calls = []
        self.items = {}  # ratingKey -> dict
        self.pictures = {}  # picture path -> bytes
        self._next = 100
        for title, year, tvdb in shows:
            show = self._add(type="show", title=title, year=year,
                             guid=f"plex://show/{title.lower()}",
                             Guid=[{"id": f"tvdb://{tvdb}"}] if tvdb else [])
            for n in (1, 2):
                season = self._add(type="season", title=f"Season {n}", index=n, parentRatingKey=show["ratingKey"],
                                   parentTitle=title)
                for e in (1, 2):
                    self._add(type="episode", title=f"{title} {n}x{e}", index=e, parentIndex=n,
                              parentRatingKey=season["ratingKey"], grandparentRatingKey=show["ratingKey"],
                              grandparentTitle=title)
        if any(s[0] == "Alpha" for s in shows):
            self.lock(self.show("Alpha"))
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
        if fields["type"] != "episode":
            self._set_picture(item, f"background of {fields['title']} #{rk}".encode(), "art")
        return item

    def _set_picture(self, item, data, field="thumb"):
        path = f"/library/metadata/{item['ratingKey']}/{field}/{len(self.pictures)}"
        self.pictures[path] = data
        item[field] = path

    def lock(self, item, field="thumb"):
        if not any(f["name"] == field for f in item["Field"]):
            item["Field"].append({"name": field, "locked": True})

    def show(self, title):
        return next(i for i in self.items.values() if i["type"] == "show" and i["title"] == title)

    def season(self, title, n):
        show = self.show(title)
        return next(i for i in self.items.values()
                    if i["type"] == "season" and i["parentRatingKey"] == show["ratingKey"] and i["index"] == n)

    def episode(self, title, n, e):
        show = self.show(title)
        return next(i for i in self.items.values() if i["type"] == "episode"
                    and i["grandparentRatingKey"] == show["ratingKey"] and i["parentIndex"] == n and i["index"] == e)

    def picture(self, item, field="thumb"):
        return self.pictures.get(item[field])

    def locked(self, item, field="thumb"):
        return posters.field_locked(item, field)

    def switch(self):
        """What Plex does on an agent switch: new internal numbers here (to prove we don't rely on them),
        new guids, show posters and backgrounds kept, locked season posters replaced by the show's poster
        (still locked), locked episode thumbnails pointing at a missing picture (404)."""
        old = self.items
        self.items, remap = {}, {}
        for rk, item in old.items():
            new_rk = str(int(rk) + 1000)
            remap[rk] = new_rk
            self.items[new_rk] = dict(item, ratingKey=new_rk, Field=list(item["Field"]))
        for item in self.items.values():
            if item["type"] == "show":
                item["guid"] = f"tv.plex.agents.custom.episodarr://show/{item['title'].lower()}"
                continue
            item["parentRatingKey"] = remap[item["parentRatingKey"]]
            if item["type"] == "episode":
                item["grandparentRatingKey"] = remap[item["grandparentRatingKey"]]
                if self.locked(item):
                    item["thumb"] = f"/library/metadata/{item['ratingKey']}/thumb/missing"
            elif self.locked(item):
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
            kind = {"2": "show", "3": "season", "4": "episode"}[q["type"]]
            return 200, _mc(Metadata=[_listing(i) for i in self.items.values() if i["type"] == kind])
        if method == "GET" and path.startswith("/library/metadata/") and path.count("/") == 3:
            item = self.items[path.rsplit("/", 1)[1]]
            return 200, _mc(Metadata=[{k: v for k, v in item.items() if k != "uploads"}])
        if method == "GET" and path in self.pictures:
            return 200, self.pictures[path]
        if method == "POST" and path.endswith(("/posters", "/arts")):
            # Like Plex 1.43.5: an upload becomes a choice named after its SHA-1, is selected and locked,
            # except that a picture uploaded to this item before is NOT selected again.
            item = self.items[path.split("/")[3]]
            field = "art" if path.endswith("/arts") else "thumb"
            name = f"upload://{'posters' if field == 'thumb' else 'art'}/{hashlib.sha1(body).hexdigest()}"
            seen = item.setdefault("uploads", {})
            again = name in seen
            seen[name] = body
            if not again:
                self._set_picture(item, body, field)
            self.lock(item, field)
            return 200, b""
        if method == "PUT" and path.startswith("/library/metadata/") and path.endswith(("/poster", "/art")):
            item = self.items[path.split("/")[3]]
            self._set_picture(item, item["uploads"][q["url"]], "thumb" if path.endswith("/poster") else "art")
            return 200, b""
        if method == "PUT" and path == "/library/sections/5/all":
            (locked,) = [k for k in q if k.endswith(".locked")]
            item = self.items[q["id"]]
            assert q["type"] == {"show": "2", "season": "3", "episode": "4"}[item["type"]]
            field = locked.split(".")[0]
            if q[locked] == "1":
                self.lock(item, field)
            else:
                item["Field"] = [f for f in item["Field"] if f["name"] != field]
            return 200, b""
        return 404, b""


def _mc(**content):
    return json.dumps({"MediaContainer": content}).encode()


def _listing(item):
    """The library listing leaves out Field (locks), like Plex does."""
    return {k: v for k, v in item.items() if k not in ("Field", "uploads")}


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


def saved(tmp_path):
    return json.loads((saved_folder(tmp_path) / "posters.json").read_text())


# ------------------------------------------------------------------ save

def test_save_writes_every_picture_and_changes_nothing(plex, tmp_path):
    code, out = run(plex, tmp_path, "save", "--library", "TV Shows")
    assert code == 0
    data = saved(tmp_path)
    assert data["version"] == 2
    by = {c: [e for e in data["entries"] if posters.category(e["kind"], e["field"]) == c] for c in posters.CATEGORIES}
    assert (len(by["posters"]), len(by["backgrounds"]), len(by["episode thumbnails"])) == (9, 9, 12)
    assert sum(e["locked"] for e in by["posters"]) == 3
    files = [f for _, _, fs in os.walk(saved_folder(tmp_path)) for f in fs if f.endswith(".jpg")]
    assert len(files) == 30
    assert plex.changing_calls() == []
    assert "Posters: saved 9 (3 locked)." in out and "Episode thumbnails: saved 12 (0 locked)." in out


def test_save_names_shows_by_tvdb_id_or_title_and_year(plex, tmp_path):
    run(plex, tmp_path, "save", "--library", "TV Shows")
    entries = saved(tmp_path)["entries"]
    alpha = next(e for e in entries if e["kind"] == "show" and e["field"] == "thumb" and e["show_title"] == "Alpha")
    charlie = next(e for e in entries if e["kind"] == "show" and e["show_title"] == "Charlie")
    assert (alpha["tvdb"], alpha["show_year"], alpha["locked"]) == (111, 2001, True)
    assert (charlie["tvdb"], charlie["show_year"]) == (None, 2010)
    assert (saved_folder(tmp_path) / alpha["file"]).read_bytes() == plex.picture(plex.show("Alpha"))
    ep = next(e for e in entries if e["kind"] == "episode" and e["show_title"] == "Bravo"
              and (e["season"], e["episode"]) == (2, 1))
    assert (saved_folder(tmp_path) / ep["file"]).read_bytes() == plex.picture(plex.episode("Bravo", 2, 1))


def test_save_locked_only(plex, tmp_path):
    plex.lock(plex.season("Charlie", 1), "art")
    plex.lock(plex.episode("Bravo", 1, 2))
    code, out = run(plex, tmp_path, "save", "--library", "TV Shows", "--locked-only")
    entries = saved(tmp_path)["entries"]
    assert code == 0 and len(entries) == 5 and all(e["locked"] for e in entries)
    assert saved(tmp_path)["locked_only"] is True


def test_save_dry_run_writes_nothing(plex, tmp_path):
    code, out = run(plex, tmp_path, "save", "--library", "TV Shows", "--dry-run")
    assert code == 0
    assert not (tmp_path / "tv-shows").exists()
    assert plex.changing_calls() == []
    assert "Posters: would save 9 (3 locked)." in out


def test_unreadable_picture_is_counted_and_the_save_carries_on(plex, tmp_path):
    plex.episode("Alpha", 1, 1)["thumb"] = "/library/metadata/gone/thumb/1"
    code, out = run(plex, tmp_path, "save", "--library", "TV Shows")
    assert code == 1  # a script notices
    assert "could not read Alpha (2001), S01E01 (thumbnail)" in out
    assert "Episode thumbnails: saved 11 (0 locked), 1 could not be read." in out
    assert len(saved(tmp_path)["entries"]) == 29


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
    assert "Posters: changed 2, already the same 7, not found 0, failed 0." in out
    assert "Backgrounds: changed 0, already the same 9" in out


def test_show_poster_kept_by_plex_is_already_the_same(plex, tmp_path):
    run(plex, tmp_path, "save", "--library", "TV Shows")
    plex.switch()
    plex.calls.clear()
    run(plex, tmp_path, "restore", "--library", "TV Shows")
    alpha_rk = plex.show("Alpha")["ratingKey"]
    assert not any(f"/{alpha_rk}/" in url or f"id={alpha_rk}" in url for method, url in plex.changing_calls())


def test_unlocked_pictures_restored_by_default_and_locked(plex, tmp_path):
    run(plex, tmp_path, "save", "--library", "TV Shows")
    original = plex.picture(plex.season("Charlie", 1))
    plex.switch()
    plex._set_picture(plex.season("Charlie", 1), b"a different picture from the new agent")
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows", "--locked-only")
    assert plex.picture(plex.season("Charlie", 1)) != original
    assert "left alone (not locked) 6" in out
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert code == 0
    assert plex.picture(plex.season("Charlie", 1)) == original
    assert plex.locked(plex.season("Charlie", 1))


def test_old_all_option_still_accepted(plex, tmp_path):
    run(plex, tmp_path, "save", "--library", "TV Shows")
    code, _ = run(plex, tmp_path, "restore", "--library", "TV Shows", "--all")
    assert code == 0


def test_no_lock_puts_back_without_locking(plex, tmp_path):
    run(plex, tmp_path, "save", "--library", "TV Shows")
    original = plex.picture(plex.season("Charlie", 1))
    plex.switch()
    plex._set_picture(plex.season("Charlie", 1), b"a different picture from the new agent")
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows", "--no-lock")
    assert code == 0
    # Plex locks an uploaded picture by itself, so --no-lock has to unlock it again.
    assert plex.picture(plex.season("Charlie", 1)) == original and not plex.locked(plex.season("Charlie", 1))
    assert "a later metadata refresh may replace them" in out


def test_a_picture_uploaded_before_is_selected_again(plex, tmp_path):
    """Seen on Plex 1.43.5 when switching a library back: the restored show poster was already one of the
    item's uploads, so Plex kept it as a choice but went on showing a missing picture."""
    original = plex.picture(plex.show("Bravo"))
    run(plex, tmp_path, "save", "--library", "TV Shows")
    plex._set_picture(plex.show("Bravo"), b"the new agent's poster")
    run(plex, tmp_path, "restore", "--library", "TV Shows")  # first upload of the saved picture
    assert plex.picture(plex.show("Bravo")) == original
    plex.show("Bravo")["thumb"] = "/library/metadata/gone/thumb/2"  # lost again on the switch back
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert code == 0 and plex.picture(plex.show("Bravo")) == original
    plex.calls.clear()
    run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert plex.changing_calls() == []


def test_backgrounds_restored_to_their_own_field(plex, tmp_path):
    original = plex.picture(plex.season("Bravo", 2), "art")
    run(plex, tmp_path, "save", "--library", "TV Shows")
    plex.switch()
    plex._set_picture(plex.season("Bravo", 2), b"the new agent's background", "art")
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert plex.picture(plex.season("Bravo", 2), "art") == original
    assert plex.locked(plex.season("Bravo", 2), "art") and not plex.locked(plex.season("Bravo", 2), "thumb")
    assert plex.picture(plex.season("Bravo", 2)) != original  # the poster wasn't touched
    assert "put back: Bravo (2005), season 2 (background)" in out
    assert "Backgrounds: changed 1, already the same 8" in out


def test_locked_episode_thumbnails_lost_in_a_switch_come_back(plex, tmp_path):
    """Like Arrested Development: the whole show's episode thumbnails were locked and went blank."""
    for n in (1, 2):
        for e in (1, 2):
            plex.lock(plex.episode("Bravo", n, e))
    before = {(n, e): plex.picture(plex.episode("Bravo", n, e)) for n in (1, 2) for e in (1, 2)}
    run(plex, tmp_path, "save", "--library", "TV Shows")
    plex.switch()
    assert plex.picture(plex.episode("Bravo", 1, 1)) is None  # missing picture, like real Plex
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert code == 0
    for (n, e), pic in before.items():
        assert plex.picture(plex.episode("Bravo", n, e)) == pic and plex.locked(plex.episode("Bravo", n, e))
    assert "Episode thumbnails: changed 4, already the same 8" in out
    plex.calls.clear()
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert plex.changing_calls() == [] and "Episode thumbnails: changed 0, already the same 12" in out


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
    assert "put back: Alpha (2001), season 2 (poster)" in out


def test_restore_twice_changes_nothing_the_second_time(plex, tmp_path):
    run(plex, tmp_path, "save", "--library", "TV Shows")
    plex.switch()
    run(plex, tmp_path, "restore", "--library", "TV Shows")
    plex.calls.clear()
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert plex.changing_calls() == []
    assert "Posters: changed 0, already the same 9" in out


def test_removed_show_is_not_found(plex, tmp_path):
    run(plex, tmp_path, "save", "--library", "TV Shows")
    plex.switch()
    bravo = plex.show("Bravo")["ratingKey"]
    for rk in [k for k, i in plex.items.items()
               if bravo in (k, i.get("parentRatingKey"), i.get("grandparentRatingKey"))]:
        del plex.items[rk]
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows", "--dry-run")
    assert "not found: Bravo (2005), season 1 (poster)" in out
    assert "Posters: would change 1, already the same 5, not found 3" in out
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert code == 0
    assert "Posters: changed 1, already the same 5, not found 3" in out
    assert "Episode thumbnails: changed 0, already the same 8, not found 4" in out


def test_restore_dry_run_changes_nothing(plex, tmp_path):
    run(plex, tmp_path, "save", "--library", "TV Shows")
    plex.switch()
    plex.calls.clear()
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows", "--dry-run")
    assert code == 0
    assert plex.changing_calls() == []
    assert "would put back: Alpha (2001), season 2 (poster)" in out
    assert "Posters: would change 2" in out


def test_show_without_tvdb_id_found_by_title_and_year(plex, tmp_path):
    plex.lock(plex.season("Charlie", 2))
    original = plex.picture(plex.season("Charlie", 2))
    run(plex, tmp_path, "save", "--library", "TV Shows")
    plex.switch()
    run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert plex.picture(plex.season("Charlie", 2)) == original


def test_two_shows_sharing_a_tvdb_id_keep_their_own_pictures(tmp_path):
    """Like the two Spider-Noir copies (B&W and Full Hue), both TheTVDB 450033."""
    plex = FakePlex(shows=(("Noir (B&W)", 2025, 450033), ("Noir (Full Hue)", 2025, 450033)))
    for title in ("Noir (B&W)", "Noir (Full Hue)"):
        plex.lock(plex.season(title, 1))
    before = {t: plex.picture(plex.season(t, 1)) for t in ("Noir (B&W)", "Noir (Full Hue)")}
    assert before["Noir (B&W)"] != before["Noir (Full Hue)"]
    run(plex, tmp_path, "save", "--library", "TV Shows")
    assert len(saved(tmp_path)["entries"]) == 2 * (2 + 4 + 4)  # nothing overwritten
    plex.switch()
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert code == 0 and "not found" not in out.replace("not found 0", "")
    for t, pic in before.items():
        assert plex.picture(plex.season(t, 1)) == pic


def test_a_0_2_0_save_still_restores(plex, tmp_path):
    """0.2.0 wrote posters only, named tvdb-<id>[-sN].jpg, with no version in posters.json."""
    alpha_s2 = plex.season("Alpha", 2)
    folder = tmp_path / "tv-shows" / "20261130-192800"
    folder.mkdir(parents=True)
    (folder / "tvdb-111-s2.jpg").write_bytes(plex.picture(alpha_s2))
    entry = {"kind": "season", "show_title": "Alpha", "show_year": 2001, "tvdb": 111, "season": 2, "locked": True,
             "file": "tvdb-111-s2.jpg", "fingerprint": posters.fingerprint(plex.picture(alpha_s2))}
    (folder / "posters.json").write_text(json.dumps({"library": "TV Shows", "saved": "x", "entries": [entry]}))
    before = plex.picture(alpha_s2)
    plex.switch()
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert code == 0 and plex.picture(plex.season("Alpha", 2)) == before
    assert "made by Episodarr 0.2.0" in out and "Posters: changed 1" in out


def test_restore_from_a_chosen_folder(plex, tmp_path):
    run(plex, tmp_path, "save", "--library", "TV Shows")
    first = saved_folder(tmp_path)
    plex.switch()
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows", "--from", str(first))
    assert code == 0
    assert f"Using the pictures saved in {first}" in out


def test_restore_without_a_save(plex, tmp_path):
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert code == 1
    assert "run `posters save` first" in out


def test_a_save_cut_short_is_never_restored(plex, tmp_path):
    (tmp_path / "tv-shows" / "20991231-000000" / "episodes").mkdir(parents=True)  # no posters.json
    run(plex, tmp_path, "save", "--library", "TV Shows")
    code, out = run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert code == 0 and "20991231" not in out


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
    plex.switch()
    run(plex, tmp_path, "restore", "--library", "TV Shows")
    assert all(TOKEN not in url for _, url in plex.calls)


def test_command_line_routes_to_posters(capsys):
    assert cli_main(["episodarr", "posters", "save", "--library", "X"]) == 1  # no PLEX_URL in the test env
    assert "PLEX_URL is not set" in capsys.readouterr().out


@pytest.fixture(autouse=True)
def _no_plex_env(monkeypatch):
    monkeypatch.delenv("PLEX_URL", raising=False)
    monkeypatch.delenv("PLEX_TOKEN", raising=False)
