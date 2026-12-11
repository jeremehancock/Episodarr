# Episodarr

> [!NOTE]
> I built Episodarr for my own Plex server, to keep my TV episodes in TheTVDB's order once Plex no longer uses
> TheTVDB. It works well on my library, but it hasn't been tried on many others, so there may be edge cases I
> haven't run into. If something looks wrong, please [open an issue](https://github.com/jeremehancock/Episodarr/issues).

Episodarr makes Plex number your TV episodes exactly the way Sonarr names your files. The file Sonarr calls
S10E11 is the episode Plex shows as S10E11, with that episode's title and summary. It runs as a small Docker
container that Plex asks for show and episode details (a "custom metadata provider", Plex Media Server 1.43 or
newer).

**It's for you if** you use Sonarr and Plex together and want Plex's episode numbers to match your files. From 3
December 2026 Plex no longer uses TheTVDB, and its own TV agent follows TMDB's episode order. For most shows
that's fine, but for some the two databases number episodes differently or TMDB is missing episodes, so Plex
labels files as the wrong episodes. Episodarr gives Plex TheTVDB's numbering straight from your Sonarr (no
TheTVDB account or key needed).

**On this page:** [Quick start](#quick-start) ·
[Switching an existing library](#switching-an-existing-library) · [Reference](#reference)

## Quick start

### 1. What you need

- Plex Media Server 1.43 or newer.
- Sonarr v4 and its API key (Sonarr > Settings > General > API Key).
- Docker with Docker Compose.
- Optional: a free TMDB API key, to fill missing titles, summaries and pictures (themoviedb.org > Settings >
  API; use the "API Key", not the "Read Access Token"). TVmaze, the second backup, needs no key.

### 2. Install it

1. Make a folder for it and go into it:
   ```
   mkdir episodarr
   cd episodarr
   ```
2. Create a file called `docker-compose.yml` in that folder with this in it:
   ```yaml
   services:
     episodarr:
       image: bozodev/episodarr:latest
       container_name: episodarr
       restart: unless-stopped
       ports:
         - "8790:8790"
       environment:
         SONARR_URL: ${SONARR_URL:?set SONARR_URL, for example http://192.168.1.50:8989}
         SONARR_API_KEY: ${SONARR_API_KEY:?set SONARR_API_KEY (Sonarr > Settings > General > API Key)}
         TMDB_API_KEY: ${TMDB_API_KEY:-}    # optional: fills missing titles, summaries and pictures
         TVMAZE_ENABLED: ${TVMAZE_ENABLED:-true}   # the second backup; false turns it off
         LOG_LEVEL: info
         PUID: "1000"                       # your user id (run: id -u)
         PGID: "1000"                       # your group id (run: id -g)
       volumes:
         - ./data:/data                     # TMDB cache, episode report and saved posters, in a data folder here
       # Lets SONARR_URL=http://host.docker.internal:8989 reach a Sonarr on this same machine.
       extra_hosts:
         - "host.docker.internal:host-gateway"
   ```
   Set `PUID` and `PGID` to what `id -u` and `id -g` print for you. Episodarr makes its `data` folder belong to
   that user, so you can open, back up and delete what's in it like any other folder. It never runs as root.
3. Create a file called `.env` next to it with your values:
   ```
   SONARR_URL=http://192.168.1.50:8989
   SONARR_API_KEY=your-sonarr-api-key
   TMDB_API_KEY=your-tmdb-api-key
   ```
   If Sonarr runs on the same machine as Episodarr, use `SONARR_URL=http://host.docker.internal:8989`.
   Leave `TMDB_API_KEY=` empty if you don't have one.
4. Start it:
   ```
   docker compose up -d
   ```
5. Check it: open `http://<this machine>:8790/health` in a browser. A green box should say "Everything is working.",
   with a row each for Episodarr, Sonarr, TMDB and TVmaze saying what their state means (TMDB shows "Off" if you left its key
   empty, which is fine). If something is wrong the box is red and says what to check. Programs and monitoring tools
   get the same facts as JSON from `/health` (or always from `/health.json`): `"status": "ok"`, and an answer code of
   200, or 503 when something is wrong. If a setting is missing, the container stops and `docker logs episodarr`
   says which one.

### 3. Add it to Plex

1. In Plex Web, go to **Settings > Metadata Agents > Add Provider**, enter `http://<machine running Episodarr>:8790`
   and save. **Episodarr** appears in the list. If Plex runs on the same machine, use `http://localhost:8790`.
2. Click **Add Agent**, give it a name (for example "Episodarr + Plex"), and add, in this order: **Episodarr**,
   **Plex Series**, **Plex Local Media**. Plex Series, second, adds cast, genres and theme music. If the new agent
   doesn't appear, hard-refresh Plex Web (Ctrl+Shift+R).
3. **A new TV library:** choose the agent when you create the library, and you're done.
   **An existing TV library:** follow [Switching an existing library](#switching-an-existing-library) instead
   of just changing the agent.

**TV libraries only.** Never use Episodarr, or an agent that includes it, for Movies, Music or any other
library. Plex doesn't offer it there, and if a library ever uses it anyway, Episodarr refuses every request
from it (its log says "Episodarr is for TV libraries only"), so it never gives movies or music any details.

## Switching an existing library

Switching a library you've used for a while changes more than the numbering. Read **what changes** first, then
follow the steps.

### What changes

- **Watch history moves with the library.** Plex gives every episode a new ID and moves the watch history to
  it. Any *other* library holding the same shows loses its watch history for them, so don't keep a second
  library with the same shows while switching.
- **Pictures you chose by hand are lost until you put them back:**
  - Season posters you chose (locked) show the show's poster or nothing.
  - Show posters you uploaded show nothing (ones picked from Plex's poster list are kept).
  - Episode thumbnails you locked show nothing. If you locked a whole show, its thumbnails are usually locked
    too.

  The poster keeper (steps 4 and 8) saves every poster, background and episode thumbnail before the switch
  and puts them back after it.
- **Posters you never chose** change to Episodarr's defaults (TheTVDB's, the ones Sonarr saves as `poster.jpg`
  and `seasonNN-poster.jpg`). TMDB's are offered as other choices in Plex's poster picker. The poster keeper
  puts your old ones back too, unless you tell it to restore only the ones you chose (`--locked-only`).
- **Titles and summaries** become TheTVDB's wording (small differences like "Can I Have a Mother?" with a
  question mark). Text you locked is kept.
- **Shows Sonarr doesn't manage** get nothing from Episodarr; they keep the details they already have, but get
  no updates.

### Steps

1. **Back up Plex** (its data folder, or however you normally back it up), so you can go back completely.
2. **Check every show folder in the library is in Sonarr**, and add any that aren't.
3. **Give the poster keeper your Plex token** for this terminal session, without it landing in your shell
   history (Plex's support article "Finding an authentication token / X-Plex-Token" shows how to find it):
   ```
   read -rs PLEX_TOKEN; export PLEX_TOKEN
   ```
   It shows nothing, not even a prompt: it is waiting for the token. Paste it (it stays hidden) and press Enter.
   `echo ${#PLEX_TOKEN}` should then print a number (the token's length), not `0`.
4. **Save the pictures** (this only reads from Plex). Use your library's name, and if Plex runs on another
   machine, its address instead of `host.docker.internal` (for example `http://192.168.1.50:32400`):
   ```
   docker exec -e PLEX_URL=http://host.docker.internal:32400 -e PLEX_TOKEN episodarr python -m episodarr posters save --library "TV Shows"
   ```
   It saves every show and season poster and background, and every episode thumbnail. On a big library this
   takes a while and a few GB (see [Saved posters](#saved-posters)); it prints progress as it goes. It ends
   with a line each for posters, backgrounds and episode thumbnails: how many it saved and how many were
   locked. They go to `data/posters/<library>/<date-time>/`, for example `data/posters/tv-shows/`.
5. **Switch the agent.** The agent belongs to the whole library: hover over the library in Plex Web's sidebar,
   click its **...** menu, choose **Edit Library**, open **Advanced**, set **Agent** to your Episodarr agent and
   click **Save Changes**. Leave the other options as they are.
6. **Refresh it:** the library's **...** menu > **Refresh All Metadata**.
7. **Wait until Plex has finished:** the activity icon at the top right of Plex Web lists no more "Updating
   Metadata" items. Plex keeps updating shows for a while after the library stops showing as refreshing.
   Hand-picked posters look blank or wrong until the next step.
8. **Put the posters back,** first as a dry run that only lists what it would do:
   ```
   docker exec -e PLEX_URL=http://host.docker.internal:32400 -e PLEX_TOKEN episodarr python -m episodarr posters restore --library "TV Shows" --dry-run
   ```
   If the list looks right, run it for real (the same command without `--dry-run`):
   ```
   docker exec -e PLEX_URL=http://host.docker.internal:32400 -e PLEX_TOKEN episodarr python -m episodarr posters restore --library "TV Shows"
   ```
   It puts back every picture that changed and locks it, so Plex's next refresh can't replace it again. It
   ends with a line each for posters, backgrounds and episode thumbnails: changed, already the same, not
   found, failed. Running it again is safe. In a new terminal, do step 3 again first.
9. **Keep the poster save for a couple of weeks** (see [Saved posters](#saved-posters)), then delete it.

**Going back:** set the library's agent back to the one it had (for example **Plex Series**), refresh it, and
run step 8 again with the same save. Switching back can lose show posters too; the restore fixes them.

## Reference

### What Episodarr gives Plex

- **Numbering, titles, summaries and air dates from Sonarr.** Every episode Sonarr knows is shown under
  Sonarr's number, including specials TMDB doesn't have.
- **Missing titles, summaries and episode pictures from TMDB** (with a TMDB key; a title counts as missing when it's
  only a placeholder like "Episode 7", "Episode Seven" or "TBA"), only when it's safe: the TMDB
  episode aired on the same day (or one day off when nothing else is close), the rest of that season's dates
  agree, and the episodes around it agree too. When several episodes aired on one day, their titles decide which
  is which (see "How it handles odd cases"). If any check fails, the gap stays as it is, because a wrong
  title is worse than "Episode 7". Specials are never filled.
- **What TMDB couldn't fill, from TVmaze** (on by default, no key needed), with exactly the same checks against
  TVmaze's own episode list. TMDB's fill always comes first; TVmaze only fills what's still missing. If TVmaze can't
  be reached, shows are served without it and Plex is never asked to wait for it.
- **Posters and backgrounds** from TheTVDB (through Sonarr), with TMDB's offered as choices.
- **Cast, genres, theme music and the rest** come from Plex Series, second in the agent.
- **An Absolute episode order** you can pick per show in Plex, for shows whose absolute numbers in Sonarr run
  tidily from 1 (see [Episode orders](#episode-orders)). Every show stays in the normal order unless you pick it.
- **An episode data report** at `/report` that says how much came complete from TheTVDB, what TMDB and TVmaze filled, and
  whether anything needs your attention, with a reason for every gap it left alone (see
  [The episode data report](#the-episode-data-report)).

### Settings

| Setting | Needed | What it is |
|---|---|---|
| `SONARR_URL` | yes | Sonarr's address, for example `http://192.168.1.50:8989` |
| `SONARR_API_KEY` | yes | Sonarr > Settings > General > API Key |
| `TMDB_API_KEY` | no | Turns on gap-filling and TMDB pictures. Without it, only TVmaze fills gaps (or nothing, if TVmaze is off too) |
| `TVMAZE_ENABLED` | no | `true` (default) or `false`. `false` means TVmaze is never asked for anything |
| `PUID`, `PGID` | no | The user and group Episodarr runs as and that owns its `data` folder, default `1000` (use `id -u` and `id -g`) |
| `PORT` | no | Port inside the container, default `8790` |
| `LOG_LEVEL` | no | `debug`, `info` (default), `warning` or `error`. `debug` also logs each request Plex makes (the address only, never its token) |
| `CACHE_DIR` | no | Episodarr's data folder: TMDB and TVmaze answers (kept for 7 days) and the episode data report, default `/data` in the container |

Keys never appear in the log, on the health page or on the report.

**Keep port 8790 on your home network.** Plex can't send a login to a provider, so Episodarr has none. It only
answers read-only requests (show and episode details, `/health`, `/report`), but don't forward the port to the
internet or put it behind a public reverse proxy.

### Updating

In the folder with your `docker-compose.yml`:
```
docker compose pull
docker compose up -d
```
Your settings, TMDB and TVmaze caches, episode data report and saved posters are kept. Tools that update containers automatically (such as
Watchtower) work too.

**Updating to 0.9.0 or later from an earlier version:** if you want to use the new
[Absolute episode order](#episode-orders) on a show, refresh that show's metadata once first (or the whole library).
Plex keeps the list of orders it saved for a show at its last refresh, so until then the show's **Episode ordering**
menu won't list Episodarr's orders. Nothing else needs doing: shows you don't pick an order for stay exactly as they
were.

To build the image yourself instead, clone this repository, copy `docker-compose.example.yml` to
`docker-compose.yml` and `.env.example` to `.env`, fill in `.env`, and run `docker compose up -d --build`.

### The episode data report

Open `http://<server>:8790/report` in a browser. Episodarr gives Plex what TheTVDB has (through Sonarr). TMDB is
only a backup for episodes TheTVDB is missing a title, summary or picture for, and TVmaze a second backup for what
TMDB couldn't fill. The report reads the same way. The box at the top starts with TheTVDB, for example: "Plex got
4,210 episodes across 86 shows. 4,150 came complete from TheTVDB (through Sonarr). 60 were missing something there:
48 were filled from TMDB, 5 from TVmaze and 7 were left as they were."
A search box at the top finds a show, an episode (`S22E03`) or a title ("peugeot" finds "History of Peugeot"), ignoring capitals, accents and punctuation; it opens the matching shows and highlights the matching rows, and a search can be bookmarked (`/report?q=top+gear`).
Then it answers the question that matters: "Nothing needs your attention.", "Nothing is broken. 3 episodes are worth
a look", or "1 problem needs your attention." Below it, everything is in one of three groups:

| Group | What it means | What to do |
|---|---|---|
| **Problem** | Episodarr couldn't do its job for a show: TMDB couldn't be reached or refused the key, or TVmaze couldn't be reached. Plex got Sonarr's data (or was asked to try again later, never because of TVmaze). | Check `/health` and `TMDB_API_KEY`. It clears by itself the next time the show is checked successfully. |
| **Worth a look** | An episode with a file that Episodarr sends Plex with a placeholder title, like "Episode 7" or "TBA", where TMDB or TVmaze lists a real title for it on its air date that Episodarr didn't use, because a safety check held it back. The row shows that title (with a link for TVmaze), why it wasn't used, and what's missing. Nothing is broken. | If the title looks right, set it in Plex yourself (Plex keeps a title you set), or add it on TheTVDB, where Sonarr gets it, so the next refresh shows it for everyone. Episodarr can't see titles set in Plex, so an episode you fixed there stays listed; that's expected. |
| **Normal** | Episodarr played safe: a summary or picture it couldn't be sure of, a season TMDB wasn't used for, or specials (never filled). Also a placeholder title Episodarr found no usable title for; the row says what each site listed. Where the sites confirm it has no title there either, the row says the show most likely doesn't name its episodes (many British dramas and streaming series), and what each site listed. Where a site lists nothing on the episode's date, or nothing in its whole season under the show Sonarr links to (linked in the row), the title may still exist elsewhere: some sites list each season of an anthology as a separate show. A special the site lists that same day is named in the row but never used as the episode's title. | Usually nothing: a wrong title is worse than a missing one. If you know the missing title, set it in Plex yourself or add it on TheTVDB. |

Each show with something missing on TheTVDB has its own line, for example "Sister Wives (212 episodes, 150 complete
from TheTVDB, 48 gaps filled from TMDB, 3 gaps filled from TVmaze, 9 left as they were, 2 worth a look)". Opening a
show lists everything it left: its worth-a-look episodes first (they're also in the list at the top), then the normal
ones. Every episode left alone says what's
missing on TheTVDB and why TMDB (and TVmaze) didn't fill it, for example: "Two episodes aired on 7 January 2018 (a double-episode night or a whole season released at once,
for example), so the date can't tell them apart. Their titles couldn't either, and Episodarr doesn't guess which is
which." When there was no TMDB check at all, it says
so: TMDB isn't set up, the show isn't on TMDB, or TMDB has no episode lists for it. TVmaze's part says why it
couldn't help either (for example "This show isn't on TVmaze either.").

A season is only mentioned when TMDB wasn't trusted for it and that left an episode's gap unfilled, for example:
"Season 9 kept Sonarr's data. S09E05 (missing a picture) wasn't filled from TMDB. TMDB and Sonarr disagree on 1 of
the 8 titles they both have, so Episodarr doesn't trust TMDB's dates for this season (it needs 90% to agree)." The
episodes it filled are folded away under each show, with the source (TMDB or TVmaze), and the episode and date
each one came from. Every TVmaze fill links to the TVmaze page it came from. Shows with
nothing missing on TheTVDB are folded together at the end, under "Complete from TheTVDB".

The report covers the shows Plex has refreshed, with or without a TMDB key. A show's line is updated each time Plex
refreshes it, from Sonarr as it is at that moment, so after a new download a refresh of the show counts it straight
away. It's saved in the data folder
(`report.json`), so restarts and updates keep it, and shows you remove from Sonarr drop off. Shows last checked by
0.3.0 aren't in the TheTVDB totals until Plex refreshes them again. `/report.json` is the same report as data (its `plex_shows` field is the title Episodarr sends, not what Plex shows).

### The poster keeper

A command inside the container: `python -m episodarr posters save|restore --library "<name>"`, run with
`docker exec` as in [the switching steps](#steps). It needs `PLEX_URL` and `PLEX_TOKEN` for that run only; they
aren't stored anywhere.

- `save` saves every show's and season's poster and background, and every episode's thumbnail (locked or not),
  noting which ones you had locked. It only reads from Plex.
- `restore` finds each show again by its TheTVDB ID (or title and year, which also tells apart two shows that
  share an ID), each season by its number and each episode by its season and episode number. It uploads the
  saved picture wherever the current one differs or is broken, and locks it.

Options:

- `--locked-only`: only the pictures you had locked (chosen by hand). With `save` it makes a much smaller save;
  with `restore` it leaves every picture you never chose as the new agent made it.
- `--no-lock` (restore): put pictures back without locking them. A later metadata refresh may then replace them.
- `--from /data/posters/<library>/<date-time>`: use an older save instead of the newest.
- `--dry-run`: works with every action and changes nothing.

#### Saved posters

Each `save` makes a new folder in `data/posters/<library>/`, named by date and time, with a copy of every
picture, in `shows/`, `seasons/` and `episodes/`. The files belong to your user (`PUID`). Make sure there's
room first:

Measured on a library of 420 shows, 1,430 seasons and 19,000 episodes (Plex on the same machine):

- Posters: about 0.8 GB (100 to 500 KB each).
- Backgrounds: about 0.9 GB (around 0.5 MB each).
- Episode thumbnails: about 1.3 GB (around 70 KB each).
- So about 3 GB in all. `save` took a little over 2 minutes, and `restore --dry-run` about the same.
  `save --locked-only` keeps only the pictures you chose by hand, usually a small fraction of that.

- **Keep a save for a while after switching.** It is your way back: switching back loses some posters again,
  and `restore` with the same save puts them back. A couple of weeks is usually enough.
- **A save is a snapshot.** Posters you change after the switch aren't in it, and `restore` puts back the saved
  picture wherever the current one differs, so an old save would undo newer choices. Run `restore --dry-run`
  first, and make a fresh save before any later switch.
- **Episodes are found by their numbers.** Switching to Episodarr keeps every episode's number (it serves
  Sonarr's), so this is safe. If you restore after switching to an agent that numbers episodes differently,
  thumbnails go to whichever episode now has that number.
- **Delete it once you're sure,** in the folder with your `docker-compose.yml`: list saves with
  `ls data/posters/tv-shows`, delete one with `rm -r data/posters/tv-shows/<date-time>`, or all of them with
  `rm -r data/posters`. Leave the rest of `data` alone: it holds the TMDB cache.

### Episode orders

Some shows are best watched in a different order from the one they first aired in. Cowboy Bebop is an example:
its first TV run skipped and reordered sessions, so in TheTVDB's normal order "Asteroid Blues" (Session #1) is
S01E13. Episodarr can offer a second order, **Absolute**, which numbers a show's episodes straight through from
its absolute numbers in Sonarr, so Session #1 is S01E01.

- **Which shows get it:** any show whose regular episodes all have an absolute number in Sonarr, running from 1
  to the number of episodes with none missing or repeated. Most anime does; many other shows don't, and those
  only offer the normal order.
- **Nothing changes unless you pick it.** Every show stays in the normal order, exactly as before, until you
  choose Absolute for that one show.
- **How to pick it:**
  1. After updating Episodarr, refresh the show's metadata once (or the whole library). Until then the menu still
     lists the orders Plex saved for the show before, often Plex Series' ones, and none of Episodarr's.
  2. In Plex, open the show, then **Edit > Advanced > Episode ordering**, choose
     **TheTVDB via Sonarr (Absolute)** and save.
  3. Saving refreshes the show on its own. If the episodes still show the old numbers, refresh it once more.
- **Your file names must match the order.** Plex decides where each file goes from its name and folder before it
  asks Episodarr anything, and no provider can change that. Picking Absolute does nothing useful until the files
  are named by absolute number. Rename them before you pick the order (see
  [File names for the Absolute order](#file-names-for-the-absolute-order)).
- **In the Absolute order:** all regular episodes sit in season 1, numbered by absolute number, with the same
  titles, summaries, air dates and pictures as in the normal order. Specials stay in season 0, unchanged.
- **Watch history doesn't survive a switch.** The episodes get new IDs in the other order, and Plex moves the
  watched marks by its own rules: in testing they landed on different episodes, and switching back did not put
  them back. This applies to everyone the show is shared with, and to the same show in any other library that
  uses Episodarr. Pick the order before anyone starts watching, or be ready to fix watched marks by hand.
- **Switching back:** pick the normal order again, rename the files back, and refresh.

#### File names for the Absolute order

What Plex does with each kind of name once a show is in the Absolute order (tested on Plex 1.43.6 with a
four-season show, JUJUTSU KAISEN, whose season 2 starts at absolute episode 25):

| File | Where Plex puts it |
|---|---|
| `Season 2/JUJUTSU KAISEN - S02E01 - 025 - Hidden Inventory.mkv` | **Wrong.** When a name has an SxxEyy, Plex uses it and ignores the other number. The Absolute order has no season 2, so this shows as a blank "Episode 1" |
| `Season 2/JUJUTSU KAISEN - 025 - Hidden Inventory.mkv` | **Wrong.** Plex takes the season from the folder, so this becomes S02E25, which the Absolute order doesn't have |
| `JUJUTSU KAISEN - 025 - Hidden Inventory.mkv` (no season folder) | **Right:** S01E25, with its title, summary and picture |
| `Season 1/JUJUTSU KAISEN - S01E25 - Hidden Inventory.mkv` | **Right:** S01E25 |

So a name works when it carries the absolute number and nothing that points to another season: the absolute
number alone with no season folder, or `S01E` followed by the absolute number. A one-season show can keep its
`Season 1` folder. Cowboy Bebop, for example:
`Season 1/Cowboy Bebop - S01E13 - Asteroid Blues.mkv` becomes `Season 1/Cowboy Bebop - 001 - Asteroid Blues.mkv`.

- **Who needs to rename:** every show you switch whose episode numbers differ from its absolute numbers. That is
  any show with more than one season, and one-season shows whose orders differ, like Cowboy Bebop.
- **Who doesn't:** files already named as in the "Right" rows. And a one-season show whose episode numbers already
  equal its absolute numbers needs nothing, but for that show both orders are the same, so picking Absolute changes
  nothing.
- **Only rename shows you switch.** Names by absolute number only match in the normal order where the numbers
  happen to agree. In testing, a show left in the normal order with `JUJUTSU KAISEN - 025 - ...` got S01E25, which
  the normal order doesn't have, so no episode after season 1 got Episodarr's details.

#### Sonarr naming for each order

Sonarr has two name formats in **Settings > Media Management**: the **Standard Episode Format** for most shows and
the **Anime Episode Format** for shows whose **Series Type** is Anime. Which one you need depends on the order the
show uses in Plex:

| Show in Sonarr | Order in Plex | Name format | Example |
|---|---|---|---|
| Any show, anime or not | Normal (the default) | Season and episode number (`S{season:00}E{episode:00}`), as Sonarr's own formats do out of the box. An absolute number after it does no harm: Plex ignores it | `Season 2/JUJUTSU KAISEN - S02E01 - Hidden Inventory.mkv` or `Season 2/JUJUTSU KAISEN - S02E01 - 025 - Hidden Inventory.mkv` |
| Series Type Anime | Absolute | Anime Episode Format with the absolute number and no season or episode number, for example `{Series Title} - {absolute:000} - {Episode Title}`. For a show with more than one season, also turn off the show's **Season Folder** option | `JUJUTSU KAISEN - 025 - Hidden Inventory.mkv` |
| Any other Series Type | Absolute | Not possible in Sonarr: it only writes the absolute number for Anime-type shows (a `{absolute}` in the Standard format is left out of the name). Keep these shows in the normal order | |

Things to know before you change Sonarr's naming:

- **The Anime format covers every Anime-type show in Sonarr.** If all of them use the Absolute order, or have one
  season whose episode numbers already equal their absolute numbers, use the absolute-only format. If you keep
  any Anime-type show with more than one season in the normal order, no one Anime format suits both: keep the
  season and episode format and rename the files of the Absolute shows by hand instead.
- **Names you change by hand don't stay changed.** Sonarr names new downloads and upgrades by its own format, and
  its Rename button puts hand-renamed files back to that format. Rename new files for that show by hand too, and
  don't press Rename for it.
- **Check Sonarr's rename preview** (the show's Preview Rename) before renaming, and refresh the show in Plex after.

### How it handles odd cases

- **Episodes TMDB doesn't have** (for example Arrested Development's "Season 4 Remix" specials): shown normally,
  with Sonarr's titles and summaries.
- **Shows numbered differently on TMDB:** Sonarr's numbers win, always.
- **Two episodes in one file:** Plex shows the file under the first episode, as it always does.
- **Several episodes on one day** (a double-episode night, or a whole season released at once): the date can't tell
  them apart, so titles do. An episode is matched to the one TMDB episode that day whose title agrees with it
  ("Final Bonfire - Part 1" and "Final Bonfire (1)"). If that leaves exactly one episode on each side, and both
  sides list the same number that day, those two are matched too. Episode order is never used, because the
  databases sometimes list one day's episodes in a different order. Where titles can't settle it (a binge season
  where every title is "Episode N", for example), nothing is filled.
- **Episodarr is down:** Plex keeps what it already has. New episodes get their details once it's back.
- **Sonarr is down:** Episodarr tells Plex to try again later, so nothing already stored is replaced.
- **TVmaze is down:** shows are served with Sonarr's and TMDB's data, the report lists the show as a problem until
  its next good check, and the health page stays green (TVmaze's row says it can't be reached).
- **Shows Sonarr doesn't manage:** Episodarr finds shows by their folder, then by title and year, so it can't
  match a show Sonarr doesn't have. An existing one keeps the details it has; a new one gets none. Add it to
  Sonarr: a show added there matches on Plex's next try, no restart needed.
- **Just downloaded or renamed in Sonarr:** a Plex refresh of the show reads Sonarr as it is at that moment, so new
  episodes and fixed titles show up straight away.
- **Episodes Sonarr doesn't list** (an extra special or bonus file): Episodarr has no details for them, so they
  may show as "Episode N" with no summary. Add the episode in Sonarr if it should have them.

### Known limits

- TV libraries only. English only.
- One Sonarr only. If you run a second Sonarr (for 4K or anime, for example), Episodarr only knows the shows in
  the one `SONARR_URL` points to. Shows that are only in the other one get no details from it.
- Where TheTVDB, TMDB and TVmaze all only have "Episode N" for an episode, that's what Plex shows, even if Plex Series
  had a real title from Plex's own data.
- Where Episodarr has no picture for an episode, Plex may use one from Plex Series, which picks it by TMDB's
  numbering. On a show numbered differently, that picture could belong to another episode. Titles, summaries and
  which file plays are never affected.
- Episodarr looks only at the TMDB and TVmaze shows Sonarr links to. Where a site lists each season of an anthology
  as a separate show (Sonarr has one show with several seasons), only the season that show holds can be filled from
  that site. The report says when a site lists nothing for a season and links the show it checked.
- Plex's custom provider support is new and may change.

## License

GPL-3.0. See [LICENSE](LICENSE).

## Credits

Episode titles, summaries and pictures that TheTVDB and TMDB don't have can come from
[TVmaze](https://www.tvmaze.com/), used under its [CC BY-SA](https://creativecommons.org/licenses/by-sa/4.0/)
licence. Every gap filled from TVmaze links to its TVmaze page in the episode data report. Gaps can also be filled
from [TMDB](https://www.themoviedb.org/). Episodarr uses the TMDB API but is not endorsed or certified by TMDB.

## AI Disclosure

This project was created with the help of AI.
