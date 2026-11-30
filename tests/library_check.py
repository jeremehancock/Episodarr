"""Measure the matcher on a whole library (not part of the unit tests).

Needs tests/data/full/full.json.gz: every Sonarr series and episode plus TMDB
data for shows with gaps, saved from a real server (git-ignored).

Prints what would be filled, and every match in a trusted season where both
sides have real titles that disagree, so a person can judge them.

Run from the project folder:  .venv/bin/python tests/library_check.py
"""
import gzip
import json
from collections import Counter
from pathlib import Path

from episodarr.airdate import match
from episodarr.titles import is_placeholder, same_title

data = json.loads(gzip.decompress((Path(__file__).parent / "data" / "full" / "full.json.gz").read_bytes()))
totals = Counter()
disagree = []
for show in data["series"]:
    eps = data["episodes"][str(show["id"])]
    with_files = [e for e in eps if e.get("hasFile")]
    totals["episodes"] += len(with_files)
    totals["placeholder titles"] += sum(is_placeholder(e.get("title")) for e in with_files)
    totals["empty summaries"] += sum(not (e.get("overview") or "").strip() for e in with_files)
    tmdb = data["tmdb"].get(str(show.get("tmdbId")))
    if not tmdb or not tmdb.get("show"):
        continue
    result = match(eps, tmdb["seasons"])
    ids = {e["id"] for e in with_files}
    by_id = {e["id"]: e for e in eps}
    for fill in result.fills.values():
        if fill.sonarr_id not in ids:
            continue
        totals["titles filled"] += bool(fill.title)
        totals["summaries filled"] += bool(fill.summary)
        totals["thumbnails filled"] += bool(fill.thumb)
        ep = by_id[fill.sonarr_id]
        if not is_placeholder(ep.get("title")) and not same_title(ep["title"], fill.evidence.tmdb_title):
            disagree.append((show["title"], fill.season, fill.episode, ep["title"], fill.evidence.tmdb_title))

for key, value in totals.items():
    print(f"{key:20} {value}")
print(f"\nFills on episodes whose own title disagrees with the TMDB episode used: {len(disagree)}")
for row in disagree:
    print("  %s S%02dE%02d: %r vs TMDB %r" % row)
