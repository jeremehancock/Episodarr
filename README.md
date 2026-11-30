# Episodarr

**Status: working, being tested. Not released yet.**

Episodarr is a custom metadata provider for Plex Media Server (1.43 or newer). It makes Plex number your TV
episodes exactly the way Sonarr names your files, so the file Sonarr calls S10E11 is the episode Plex shows as
S10E11, with that episode's title and summary.

## Why

Plex stops using TheTVDB on 3 December 2026. Its own TV agent then follows TMDB's episode order. For most shows
that's fine, but for some the two databases number episodes differently, or TMDB doesn't have some episodes at
all. Sonarr names files by TheTVDB's numbers, so in those shows Plex would label files as the wrong episodes.

Episodarr gives Plex TheTVDB's numbering, read straight from your Sonarr. You don't need a TheTVDB account or key.

## What it does

- **Numbering, titles, summaries and air dates come from Sonarr.** Every episode Sonarr knows is shown under
  Sonarr's number, including specials TMDB doesn't have.
- **Missing titles, summaries and episode pictures are filled from TMDB** (optional, with a free TMDB key), but
  only when it's safe:
  - the TMDB episode aired on the same day (or one day off, when nothing else is close),
  - the rest of that season's dates agree with TMDB (checked using episodes whose titles are known on both sides),
  - and the episodes around it agree too.

  If any check fails, the gap is left as it is. A wrong title is worse than "Episode 7". Specials are never filled.
- **Cast, genres, theme music and the rest come from Plex's own agent**, placed second in a Plex custom agent.
- **Posters and backgrounds** come from TheTVDB (through Sonarr) by default, with TMDB's offered as choices.
- A **fill report** at `/report` lists every title, summary and picture it filled, with the evidence, and every
  season it refused to fill and why.

## What you need

- Plex Media Server 1.43 or newer.
- Sonarr v4, with an API key (Sonarr > Settings > General > API Key).
- Docker with Docker Compose.
- Optional: a free TMDB API key (themoviedb.org > Settings > API; use the "API Key", not the "Read Access Token").

## Setup

Episodarr comes as a ready-made Docker image, `bozodev/episodarr`. You don't need to download the code.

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
         LOG_LEVEL: info
         PUID: "1000"                       # your user id (run: id -u)
         PGID: "1000"                       # your group id (run: id -g)
       volumes:
         - ./data:/data                     # TMDB cache and saved posters, in a data folder here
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
   If Sonarr runs on the same machine as Episodarr, `SONARR_URL=http://host.docker.internal:8989` works.
   Leave `TMDB_API_KEY=` empty if you don't have one.
4. Start it:
   ```
   docker compose up -d
   ```
5. Check it: open `http://<this machine>:8790/health`. It should say `"status": "ok"`, with Sonarr's version and
   TMDB's state.

If a setting is missing or wrong, the container stops and its log says which one:
`docker logs episodarr`.

**Keep port 8790 on your home network.** Plex can't send a login to a provider, so Episodarr has none. It only
answers read-only requests (show and episode details, `/health`, `/report`), but don't forward the port to the
internet or put it behind a public reverse proxy.

## Updating

In the folder with your `docker-compose.yml`:
```
docker compose pull
docker compose up -d
```
Your settings, TMDB cache and saved posters are kept. Tools that update containers automatically (such as
Watchtower) work too.

To build the image yourself instead, clone this repository, copy `docker-compose.example.yml` to
`docker-compose.yml` and `.env.example` to `.env`, fill in `.env`, and run `docker compose up -d --build`.

**Installed before version 0.2.0?** Early installs kept their data in a Docker volume called `episodarr-data`
instead of a `data` folder. To move it into the folder (your TMDB cache and poster saves come along), in the
folder with your `docker-compose.yml`:

1. Stop Episodarr:
   ```
   docker compose down
   ```
2. Find the volume's full name (it starts with your folder's name, for example `episodarr_episodarr-data`):
   ```
   docker volume ls
   ```
3. Copy its contents into a `data` folder (replace the volume name with yours):
   ```
   docker run --rm --entrypoint cp -v episodarr_episodarr-data:/from -v "$PWD/data":/to bozodev/episodarr:latest -a /from/. /to/
   ```
4. Change `docker-compose.yml` to match the one in Setup: the `PUID` and `PGID` lines, `- ./data:/data` under
   `volumes:`, and no `volumes:` section at the bottom.
5. Start the new version:
   ```
   docker compose pull
   docker compose up -d
   ```
6. Check `/health` says `"status": "ok"` and your saves are in `data/posters`. Then remove the old volume:
   ```
   docker volume rm episodarr_episodarr-data
   ```

## Settings

| Setting | Needed | What it is |
|---|---|---|
| `SONARR_URL` | yes | Sonarr's address, for example `http://192.168.1.50:8989` |
| `SONARR_API_KEY` | yes | Sonarr > Settings > General > API Key |
| `TMDB_API_KEY` | no | Turns on gap-filling and TMDB pictures. Without it, Episodarr uses Sonarr's data only |
| `PORT` | no | Port inside the container, default `8790` |
| `LOG_LEVEL` | no | `debug`, `info` (default), `warning` or `error` |
| `CACHE_DIR` | no | Where TMDB answers are kept for 7 days, default `/data` in the container |
| `PUID`, `PGID` | no | The user and group Episodarr runs as and that owns its `data` folder, default `1000` (use `id -u` and `id -g`) |

Keys never appear in the log, on the health page or on the report.

## Add it to Plex

1. In Plex Web, go to **Settings > Metadata Agents > Add Provider**, enter `http://<machine running Episodarr>:8790`
   and save. **Episodarr** appears in the list. (If Plex runs on the same machine, `http://localhost:8790` works.)
2. Click **Add Agent**, give it a name (for example "Episodarr + Plex"), and add, in this order:
   **Episodarr**, **Plex Series**, **Plex Local Media**.
   If the new agent doesn't appear later, hard-refresh Plex Web (Ctrl+Shift+R).
3. Use the agent for a TV library: choose it when creating a new library, or in an existing library's
   **Edit > Advanced > Agent**.

**TV libraries only.** Never use Episodarr, or an agent that includes it, for a Movies, Music or any other
library. It only knows TV shows, seasons and episodes, and it tells Plex so; on Plex Media Server 1.43.5 a
Movies library's agent list doesn't even offer it. If another library ever uses it anyway,
Episodarr refuses every request from that library and writes "Episodarr is for TV libraries only" in its log
(`docker logs episodarr`), so it never gives movies or music any details. Switch that library back to its usual
Plex agent.

**Before switching an existing library, read this.** Plex keeps watch history on each episode's internal ID.
Changing a library's agent gives every episode a new ID, and Plex moves the watch history to the new IDs. That
works for the library you switch, but any *other* library holding the same shows loses its watch history for
them. Back up Plex first, and don't keep a second library with the same shows while switching.

**Switching also changes posters.** Tested on Plex Media Server 1.43.5:

- **Posters you never chose by hand** change to Episodarr's defaults: TheTVDB's (the same pictures Sonarr saves
  as `poster.jpg` and `seasonNN-poster.jpg`). TMDB's are offered as other choices in Plex's poster picker.
- **Season posters you chose by hand (locked) are lost.** The season then shows the show's poster, or no poster
  at all, and because it is still marked as locked it won't pick up a new one by itself.
- **Show posters you chose by hand** are kept if you picked them from Plex's poster list, but **lost if you
  uploaded them** (the show then has no poster).
- **Until you restore, those shows and seasons look blank or wrong in Plex.** That is expected: the poster keeper
  below puts them all back once the refresh has finished.
- **Episode thumbnails you locked are lost too** (the episode then shows no picture), and the poster keeper does
  not save episode thumbnails. If you locked a whole show to keep it as it was, its episode thumbnails are
  usually locked as well. To fix them after the switch, either pick a picture in each episode's **Edit >
  Poster**, or unlock the episodes' thumbnails and refresh the show. In our test a normal refresh left them
  blank and only a forced refresh picked Episodarr's pictures. Locked text (titles, summaries, dates) is kept.

## Before you switch: keep your posters

The poster keeper is a command inside the Episodarr container. It saves every show and season poster in a
library before the switch and puts the hand-picked ones back afterwards. It needs your Plex address and token
for that run only; they aren't stored anywhere.

1. Give it your Plex token without it landing in your shell history (Plex's support article "Finding an
   authentication token / X-Plex-Token" shows how to find it). Type this and press Enter:
   ```
   read -rs PLEX_TOKEN; export PLEX_TOKEN
   ```
   It shows nothing, not even a prompt: it is waiting for the token. Paste it (it stays hidden) and press Enter.
   To check it worked without showing it, `echo ${#PLEX_TOKEN}` should print a number (the token's length),
   not `0`.
2. Save the posters (this only reads from Plex):
   ```
   docker exec -e PLEX_URL=http://host.docker.internal:32400 -e PLEX_TOKEN episodarr python -m episodarr posters save --library "TV Shows"
   ```
   Use your library's name. If Plex runs on another machine, use its address, for example
   `PLEX_URL=http://192.168.1.50:32400`. `-e PLEX_TOKEN` with no value passes the token you typed in step 1.
   The pictures and a list (`posters.json`) go to `data/posters/<library>/<date-time>/` next to your
   `docker-compose.yml` (the library name in lower case, with `-` for spaces, for example `data/posters/tv-shows`).
3. Switch the library's agent in Plex Web. The agent belongs to the whole library, not to each show:
   - Hover over the library in the sidebar, click its **...** menu, choose **Edit Library**, open **Advanced**,
     set **Agent** to your Episodarr agent (for example "Episodarr + Plex") and click **Save Changes**.
   - Then refresh it: the library's **...** menu > **Refresh All Metadata**. Wait until Plex has finished: the
     activity icon at the top right of Plex Web lists no more "Updating Metadata" items. Plex keeps updating
     shows for a while after the library itself stops showing as refreshing.
4. Put the posters back, in two runs. First a **dry run**, which only lists what it would put back and changes
   nothing:
   ```
   docker exec -e PLEX_URL=http://host.docker.internal:32400 -e PLEX_TOKEN episodarr python -m episodarr posters restore --library "TV Shows" --dry-run
   ```
   If the list looks right, the **real run** (the same command without `--dry-run`) puts them back:
   ```
   docker exec -e PLEX_URL=http://host.docker.internal:32400 -e PLEX_TOKEN episodarr python -m episodarr posters restore --library "TV Shows"
   ```
   If you opened a new terminal since step 1, do step 1 again first.
   It finds each show again by its TheTVDB id (or title and year), uploads the saved poster where the current
   one differs or is broken, and locks it. It ends with counts: changed, already the same, not found, left alone, failed.
   Running it again is safe; the second run changes nothing.

Tested on Plex Media Server 1.43.5 (switching to Episodarr and back): every hand-picked season poster was lost
(some showed the show's poster, some no picture at all), hand-picked show posters were kept unless they had been
uploaded, and `restore` put every one back exactly as saved. Switching back the other way can lose show posters
too; `restore` fixes that the same way. Between the switch and the restore, expect blank or wrong posters on
those shows and seasons.

Options:

- `--all`: also put back posters you never chose by hand, so the library looks exactly as it did before.
- `--from /data/posters/<library>/<date-time>`: use an older save instead of the newest.
- `--dry-run`: works with every action and changes nothing.

### Your saved posters: how long to keep them

Each `save` makes a new folder in `data/posters/<library>/`, named by date and time. It holds a copy of every
show and season poster in the library, typically 100 to 500 KB each: a library of 400 shows and 1,400 seasons
came to about 800 MB. The files belong to your user (`PUID`), so you can look at, copy or delete them like any
other files.

- **Keep the save for a while after switching.** It is your way back: if you switch the library back to its old
  agent, some posters are lost again, and `restore` with the same save puts them back. A couple of weeks is
  usually enough to be sure you're staying.
- **A save is a snapshot of the moment you made it.** Posters you change after the switch aren't in it, and
  `restore` puts back the saved picture wherever the current one differs, so an old save would undo your newer
  choices. Run `restore --dry-run` first and read the list. Before any later switch, make a fresh save rather
  than using an old one.
- **Delete it once you're sure.** In the folder with your `docker-compose.yml`, list your saves:
  ```
  ls data/posters/tv-shows
  ```
  Delete one save by its folder name:
  ```
  rm -r data/posters/tv-shows/<date-time>
  ```
  Or delete every save at once:
  ```
  rm -r data/posters
  ```
  Episodarr itself never needs them; they're only for the poster keeper. Leave the rest of `data` alone: it
  holds the TMDB cache.

## How it handles odd cases

- **Episodes TMDB doesn't have** (for example Arrested Development's "Season 4 Remix" specials): shown normally,
  with Sonarr's titles and summaries.
- **Shows numbered differently on TMDB**: Sonarr's numbers win, always.
- **Two episodes in one file**: Plex shows the file under the first episode, as it always does.
- **Episodarr is down**: Plex keeps what it already has. New episodes get their details once it's back.
- **Sonarr is down**: Episodarr tells Plex to try again later, so nothing already stored is replaced.
- **Shows Sonarr doesn't manage**: Episodarr gets everything from Sonarr, so it can't match a show Sonarr doesn't
  have (it looks a show up by its folder, then by its title and year). In a switched library such a show can end
  up without a poster, summary or episode titles. Before switching, check that every show folder in the library
  is in Sonarr, and add any that aren't. If a folder is a second copy of a show Sonarr does manage (for example a
  colour and a black-and-white version in separate folders), use Plex's **Fix Match** on it and pick the show
  Episodarr offers; lock its title (Edit > Title) if you want to tell the two copies apart.
- **Episodes Sonarr doesn't list** (an extra special or bonus file Sonarr has no episode for): Episodarr has no
  details to give them, so they may show as "Episode N" with no summary. Add the episode in Sonarr if it should
  have them.

## Known limits

- TV libraries only (see "TV libraries only" above). English only.
- Where Episodarr has no picture for an episode, Plex may use one from Plex Series, which picks it by TMDB's
  numbering. On a show numbered differently, that picture could belong to another episode. Titles, summaries and
  which file plays are never affected.
- Plex's custom provider support is new and may change.

## License

GPL-3.0. See [LICENSE](LICENSE).
