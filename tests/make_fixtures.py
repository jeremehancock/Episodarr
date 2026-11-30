"""Build the small test fixtures in tests/fixtures/ from real data saved in tests/data/.

tests/data/ holds full answers saved from a real Sonarr and TMDB and is never
committed. This script keeps only the test shows and removes anything specific
to the machine they came from (folder paths become /tv/<show folder>, local
picture addresses and dates added are dropped, system status keeps only the
app name and version).

Run from the project folder:  python tests/make_fixtures.py
"""
import json
import shutil
from pathlib import Path

HERE = Path(__file__).parent
DATA = HERE / "data"
OUT = HERE / "fixtures"

# Sonarr id -> TMDB id for the 7 test shows.
TEST_SHOWS = {72: 45, 260: 60694, 283: 85904, 468: 2612, 294: 1668, 2: 4589, 420: 2304}
# Extra series kept only for show-lookup tests (same names, different years, odd folders).
LOOKUP_ONLY = {
    "Your Friends & Neighbors", "Quantum Leap", "Quantum Leap (2022)", "Night Court",
    "Night Court (2023)", "Avatar: The Last Airbender", "Avatar: The Last Airbender (2024)",
    "Winning Time: The Rise of the Lakers Dynasty",
}
SERIES_DROP = {"added", "tags", "qualityProfileId", "languageProfileId", "rootFolderPath", "statistics", "monitorNewItems"}


def scrub_images(images):
    return [{k: v for k, v in img.items() if k != "url"} for img in images or []]


def scrub_series(show):
    show = {k: v for k, v in show.items() if k not in SERIES_DROP}
    folder = (show.get("path") or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    show["path"] = f"/tv/{folder}"
    show["images"] = scrub_images(show.get("images"))
    seasons = []
    for season in show.get("seasons") or []:
        season = {k: v for k, v in season.items() if k != "statistics"}
        season["images"] = scrub_images(season.get("images"))
        seasons.append(season)
    show["seasons"] = seasons
    return show


def main():
    (OUT / "sonarr").mkdir(parents=True, exist_ok=True)
    (OUT / "tmdb").mkdir(parents=True, exist_ok=True)

    status = json.loads((DATA / "sonarr" / "system-status.json").read_text())
    (OUT / "sonarr" / "system-status.json").write_text(
        json.dumps({"appName": status["appName"], "version": status["version"]}, indent=1)
    )

    series = json.loads((DATA / "sonarr" / "series.json").read_text())
    keep = [scrub_series(s) for s in series if s["id"] in TEST_SHOWS or s["title"] in LOOKUP_ONLY]
    missing = LOOKUP_ONLY - {s["title"] for s in keep}
    if missing:
        raise SystemExit(f"Not found in saved data: {sorted(missing)}")
    (OUT / "sonarr" / "series.json").write_text(json.dumps(keep, indent=1))

    for sonarr_id, tmdb_id in TEST_SHOWS.items():
        episodes = json.loads((DATA / "sonarr" / f"episodes-{sonarr_id}.json").read_text())
        (OUT / "sonarr" / f"episodes-{sonarr_id}.json").write_text(json.dumps(episodes, indent=1))
        shutil.copy(DATA / "tmdb" / f"show-{tmdb_id}.json", OUT / "tmdb" / f"show-{tmdb_id}.json")

    print(f"Wrote {len(keep)} series and {len(TEST_SHOWS)} shows' episodes to {OUT}")


if __name__ == "__main__":
    main()
