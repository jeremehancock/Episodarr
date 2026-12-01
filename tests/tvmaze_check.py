"""Measure what TVmaze would add after TMDB (not part of the unit tests).

Needs tests/data/full/full.json.gz: every Sonarr series and episode plus TMDB
data for shows with gaps, saved from a real server (git-ignored).

For every episode with a file that still lacks a title, summary or picture
after today's TMDB matching, it runs the same air-date rules against TVmaze's
episode list for that show (fetched from TVmaze's public API by the TVmaze id
Sonarr stores, saved under tests/data/tvmaze/ and reused) and counts what
TVmaze would fill. Nothing in Episodarr changes, and nothing is sent to Plex
or Sonarr.

Run from the project folder:
    .venv/bin/python tests/tvmaze_check.py                 # every show with gaps left
    .venv/bin/python tests/tvmaze_check.py "Top Gear" ...  # only these shows
"""
import gzip
import json
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from episodarr.airdate import match  # noqa: E402
from episodarr.shows import still_missing  # noqa: E402
from episodarr.titles import is_placeholder, same_title  # noqa: E402
from episodarr.tvmaze import as_seasons  # noqa: E402

DATA = Path(__file__).parent / "data"
SAVED = DATA / "tvmaze"
SAMPLE_SHOWS = 5
SAMPLES = 10
PLURAL = {"title": "titles", "summary": "summaries", "picture": "pictures"}


def tvmaze_episodes(tvmaze_id):
    """TVmaze's episode list for a show, saved and reused. None when TVmaze doesn't have it."""
    path = SAVED / f"show-{tvmaze_id}.json"
    if path.exists():
        return json.loads(path.read_text())
    url = f"https://api.tvmaze.com/shows/{int(tvmaze_id)}/episodes?specials=1"
    request = urllib.request.Request(url, headers={"User-Agent": "Episodarr measurement"})
    body = None
    for attempt in range(2):
        try:
            with urllib.request.urlopen(request, timeout=15) as answer:
                body = json.load(answer)
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                body = []
                break
            if exc.code == 429 and attempt == 0:
                time.sleep(int(exc.headers.get("Retry-After") or 10))
                continue
            raise
    time.sleep(0.5)
    SAVED.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body))
    return body


def main(only):
    data = json.loads(gzip.decompress((DATA / "full" / "full.json.gz").read_bytes()))
    totals = Counter()
    per_show = []
    samples = defaultdict(list)
    disagree = []
    seasons_seen = Counter()
    agree = Counter()
    no_tvmaze = []
    reasons = Counter()
    for show in sorted(data["series"], key=lambda s: s["title"]):
        if only and show["title"] not in only:
            continue
        eps = data["episodes"][str(show["id"])]
        tmdb = data["tmdb"].get(str(show.get("tmdbId")))
        tmdb_fills = match(eps, tmdb["seasons"]).fills if tmdb and tmdb.get("seasons") else {}
        left = {e["id"]: still_missing(e, tmdb_fills.get(e["id"])) for e in eps if e.get("hasFile")}
        left = {k: v for k, v in left.items() if v}
        if not left:
            continue
        totals["shows with gaps left"] += 1
        totals["episodes with gaps left"] += len(left)
        for parts in left.values():
            for part in parts:
                totals[f"{PLURAL[part]} left"] += 1
        if not show.get("tvMazeId"):
            no_tvmaze.append(show["title"])
            continue
        tv = tvmaze_episodes(show["tvMazeId"])
        if not tv:
            no_tvmaze.append(show["title"])
            continue
        result = match(eps, as_seasons(tv))
        for verdict in result.seasons.values():
            seasons_seen["trusted" if verdict.trusted else "not trusted"] += 1
        by_id = {e["id"]: e for e in eps}
        for cand in result.candidates.values():
            ep = by_id[cand.sonarr_id]
            if result.seasons[ep["seasonNumber"]].trusted and not is_placeholder(ep.get("title")) \
                    and not is_placeholder(cand.tmdb_title):
                agree["agree" if same_title(ep["title"], cand.tmdb_title) else "disagree"] += 1
        improved = Counter()
        for sid, parts in left.items():
            fill = result.fills.get(sid)
            if not fill:
                why = result.unmatched.get(sid)
                reasons[why.kind if why is not None else "nothing missing that TVmaze has"] += 1
                continue
            got = set()
            if "title" in parts and fill.title:
                got.add("title")
            if "summary" in parts and fill.summary:
                got.add("summary")
            if "picture" in parts and fill.thumb:
                got.add("picture")
            if not got:
                reasons["TVmaze has nothing better"] += 1
                continue
            improved["episodes"] += 1
            for part in got:
                improved[PLURAL[part]] += 1
            ep = by_id[sid]
            samples[show["title"]].append(
                (ep["seasonNumber"], ep["episodeNumber"], ep.get("title"), fill.evidence.tmdb_title,
                 fill.evidence.date, sorted(got)))
            if not is_placeholder(ep.get("title")) and not same_title(ep["title"], fill.evidence.tmdb_title):
                disagree.append((show["title"], ep["seasonNumber"], ep["episodeNumber"], ep["title"],
                                 fill.evidence.tmdb_title))
        for key, value in improved.items():
            totals["tvmaze fills: " + key] += value
        per_show.append((show["title"], len(left), improved["episodes"], improved["titles"],
                         improved["summaries"], improved["pictures"]))

    print("== Totals")
    for key in sorted(totals):
        print(f"  {key:32} {totals[key]}")
    print(f"  {'seasons trusted / not trusted':32} {seasons_seen['trusted']} / {seasons_seen['not trusted']}")
    compared = agree["agree"] + agree["disagree"]
    if compared:
        print(f"  {'title agreement, trusted seasons':32} {agree['agree']} of {compared} "
              f"({100 * agree['agree'] / compared:.1f}%)")
    print(f"  {'shows not on TVmaze':32} {len(no_tvmaze)} {no_tvmaze}")
    print("\n== Why TVmaze didn't improve the other episodes (shows on TVmaze only)")
    for key, value in reasons.most_common():
        print(f"  {key:32} {value}")
    print("\n== Per show (gaps left after TMDB -> episodes TVmaze improves: titles, summaries, pictures)")
    for row in sorted(per_show, key=lambda r: -r[1]):
        print("  %-45s %4d -> %4d  (%d, %d, %d)" % row)
    print("\n== Samples (Sonarr number, Sonarr title -> TVmaze title, air date, parts filled)")
    biggest = [r[0] for r in sorted(per_show, key=lambda r: -r[1])[:SAMPLE_SHOWS]]
    for title in biggest:
        print(f"  {title}:")
        for s, e, mine, theirs, day, got in samples[title][:SAMPLES]:
            print(f"    S{s:02d}E{e:02d} {mine!r} -> {theirs!r} ({day}) {', '.join(got)}")
    print(f"\n== Fills on episodes whose own title disagrees with the TVmaze episode used: {len(disagree)}")
    for row in disagree:
        print("  %s S%02dE%02d: %r vs TVmaze %r" % row)


if __name__ == "__main__":
    main(set(sys.argv[1:]))
