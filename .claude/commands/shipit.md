---
name: "Shipit"
description: Carry an Episodarr change from built to released - commit, push dev, :dev check, VERSION, archive, PR, resync - without skipping a step
allowed-tools: Bash(git:*), Bash(gh:*), Bash(openspec:*), Bash(.venv/bin/python:*), Bash(docker:*), Bash(curl:*), Read, Edit, Grep, Glob
category: Workflow
tags: [workflow, release, git, openspec]
---

Carry a change the rest of the way: commit, push `dev`, have the owner check the `:dev` image, bump
`VERSION`, archive the OpenSpec change, open the pull request to `main`, and resync `dev` after it is
merged.

Run `/shipit` at any point: it works out where things stand and does the next right thing. Run it again
later and it picks up where it left off. **Do not follow the steps as a fixed sequence.** Detect the
state first, then act.

Talk to the owner in plain English, no em dashes, answer first (their global CLAUDE.md).

## How this project differs from Marquee

- **`openspec/` is git-ignored** (with `PLAN.md`, `RESEARCH.md`, `tests/data/` and
  `.claude/homelab-words.local`): those notes describe the owner's own setup, and the public repo must hold
  nothing about it. So archiving is a local step and is never part of a commit or the pull request. This
  command and the OpenSpec skills (`.agents/skills`, linked from `.claude/skills`) are in the repo, as in
  Marquee.
- **Pushing:** Claude's `git push` and `gh pr create` may be blocked by the session's permission
  checks. If a push or PR command is refused, give the owner the exact command to run themselves as
  `! <command>` (one per code box, expected result on the line after the box) and carry on from
  their result. Never try to get around a refusal.
- The owner merges pull requests on GitHub. Merging `main` publishes `bozodev/episodarr:latest`, so it
  is always their call.
- **The owner's own server runs `:dev` all the time** (owner's choice, 2026-12-01). They are the only
  developer and nothing else changes `dev` (no bots, no scheduled builds), so `:dev` only moves when a push
  is about to be tested, and it equals `:latest` again after each release. So: never tell them to switch
  tags, to `:dev` for a check or back to `:latest` after a release.
- **Because a push to `dev` reaches the owner's real library**, warn them before pushing anything that
  touches episode IDs (ratingKeys, guids), numbering or which file is which episode: watch history hangs
  on those. They may want to switch to `:latest` for that one test. Push only after they answer.

## Step 1: establish state

Run these together and read the answers before doing anything:

```bash
openspec list --json                          # active changes + progress (local notes)
git status --porcelain                        # uncommitted work
git branch --show-current                     # expect: dev
git fetch origin
git log --oneline origin/main..origin/dev     # on dev, not on main
git log --oneline origin/dev..dev             # committed, not pushed
git log --oneline origin/dev..origin/main     # dev behind main?
gh pr list --state open --json number,title,url
cat VERSION && gh release view --json tagName --jq .tagName
gh run list --limit 4                         # latest CI / publish runs
```

## Step 2: pick the next action from the state

| State | Do this |
| --- | --- |
| Not on `dev` | Stop. Say so; the work belongs on `dev`. Never commit to `main`. |
| Active change, tasks incomplete | Stop. Tell the owner to finish the change first (`/openspec-apply-change`). `/shipit` does not write code. |
| Uncommitted changes | Run the homelab gate, the test gate and the docs gate (below), then commit. |
| Commits on `dev` not pushed | Push `dev` (or hand the owner the command). Then make sure `:dev` really published ("Making sure the publish ran", below) and report the result. |
| `:dev` published, change not yet checked | **Run the `:dev` check (below), then ask the owner to confirm.** Nothing is archived or bumped before they say it's good. |
| `:dev` confirmed, `VERSION` equals the latest release tag | **Bump `VERSION` (below).** |
| `:dev` confirmed, `VERSION` bumped, change still active | `openspec archive <change> --yes` (local only, nothing to commit). |
| No active change, `dev` ahead of `main`, no open PR | Run the docs gate once more over `origin/main..dev`, then create the PR (below). |
| PR open, not merged | Stop. Report the URL and wait. Merging is the owner's. |
| PR merged, `dev` behind `main` | Make sure `main`'s publish ran and finished ("Making sure the publish ran"), report what was released, then resync (below). Never resync first. |
| Everything aligned, no active change | Done. Report the final state. |

## The homelab gate

Before any commit, check the staged changes hold nothing about the owner's own setup: server names, home
paths, private addresses, domain names, the secrets file, the owner's show list or an email address.

The words to look for are in `.claude/homelab-words.local`, one per line. That file is git-ignored on purpose,
because publishing the list would publish what it protects. If it's missing (a fresh clone), say the homelab
gate was skipped and ask the owner whether to go on.

```bash
git diff --cached --name-only
git diff --cached | grep -n -i -F -f .claude/homelab-words.local || echo "homelab gate: clean"
```

Example addresses like `192.168.1.50` and the GitHub URL are fine. Anything else that matches: stop and
show the owner.

## The test gate

Before any commit:

```bash
.venv/bin/python -m pytest -q
```

It must pass. If the change touches `Dockerfile`, `docker-start.sh`, `.dockerignore`, the compose
files or how the container starts, also build and start the image locally before pushing, because CI
only sees the image after the push. Use a scratch folder, a fresh `./data` that doesn't exist yet,
and a non-default `PUID`/`PGID`:

```bash
docker build -t episodarr:local-check .
# docker run with SONARR_URL=http://sonarr.invalid:8989, SONARR_API_KEY=k, PUID=1234, PGID=2345,
# -v <scratch>/data:/data, then check: / answers with "identifier", /health is 503, data is owned
# 1234:2345, the server runs as 1234 (stat -c %u /proc/1), `python -m episodarr check` passes,
# the poster keeper stops on "PLEX_URL is not set", no restarts. Remove the container, image and
# scratch folder afterwards.
```

Never commit around a failure. Report it and stop.

## The docs gate

Before committing, check whether the change makes anything in `README.md` stale and fix it in the
**same** commit. Look at everything that changed, not just the last edit:

```bash
git diff --stat origin/main..HEAD; git diff --stat
```

| A change touching... | Re-read and fix... |
| --- | --- |
| Settings (`episodarr/config.py`), the compose files, `.env.example` | README Quick start ("Install it", including the compose text) and the Settings table |
| `Dockerfile`, `docker-start.sh`, how the container starts | README "Install it", Updating, and the `PUID`/`PGID` notes |
| The poster keeper (`episodarr/posters.py`) | README "Switching an existing library" (what changes, the steps) and "The poster keeper" / "Saved posters" |
| What Episodarr answers Plex (`provider.py`, `shows.py`, `airdate.py`, `titles.py`, `tmdb.py`) | README "What Episodarr gives Plex", "How it handles odd cases", "Known limits" and "What changes" |
| `.github/workflows/*` | README "Updating" and anything that names image tags |

Rules:

- If a doc is stale, update it now, in the same commit, matching the README's plain voice.
- If nothing user-facing changed (tests only, internal tidy), say "docs gate: no user-facing change"
  and carry on. Don't invent edits.
- If it's unclear whether something belongs in the README, ask.

## The `:dev` check

After the `:dev` publish succeeds, on the laptop: pull `bozodev/episodarr:dev`, take the compose and
`.env` text straight out of the README's "Install it" (with `:dev` in place of `:latest`, made-up keys, the
owner's `id -u`/`id -g`), start it in a scratch folder and check it is healthy, reports the new
version, runs as that user, owns `data`, answers Plex's description request and has no restarts. Clean
everything up. Then tell the owner what was checked and ask them to try what the change is for. Their
server already runs `:dev`, so they only pull it if their updater hasn't yet; reading their server (even
over the web, read-only) still needs their OK each time, the way they want it done.

## Bumping VERSION

After the owner has confirmed `:dev`, compare `VERSION` with the latest release tag. If they are
equal and `dev` carries commits `main` doesn't, the work is unreleased and needs a bump.

**Never bump silently, and never pick the number alone.** Use the AskUserQuestion tool to offer patch
/ minor / major with the current value and what each would become. Recommend one (a fix is a patch,
a new capability is a minor) but the call is the owner's. Then set the same number in `VERSION`,
`pyproject.toml` and `episodarr/__init__.py` (a test checks they match), run the test gate and commit:

```bash
git commit -m "Version <new>"
```

If `VERSION` still equals the latest tag when `main` is merged, the publish refreshes `:latest` only:
no pinned image, no `v<version>` tag, no release. If the owner says a change shouldn't be released
(docs, tooling), skip the bump and say plainly in the PR that merging refreshes `:latest` only.

## Creating the PR

Never open a PR while an OpenSpec change for that work is still active: archive it first.

```bash
gh pr create --base main --head dev --title "<subject>" --body-file <scratchpad file>
```

Write the body to a scratchpad file. Cover: why (the problem, not the patch), what changed, how it
was verified, and the release impact:

- `VERSION` newer than the latest tag: merging publishes `:latest`, `:<version>`, a `v<version>` tag
  and a GitHub release, and installs that follow `:latest` (with Watchtower or similar) update.
- `VERSION` equals the latest tag: merging refreshes `:latest` only.

End the body with the attribution lines the session gives for pull requests.

## Making sure the publish ran

Publishing is its own workflow (`docker-publish.yml`) that GitHub starts when CI finishes for a push (a
`workflow_run` trigger). GitHub sometimes starts it very late or not at all, and until it does there is
no failed run and no skipped run, nothing. It has happened twice:

- Episodarr, 2026-12-02: one push to `dev`, CI passed, and `Publish :dev` didn't start for about 10
  minutes (it came at last, a minute after one was started by hand).
- Marquee v2.16.2, 2026-12-02: the resync pushed `dev` about a minute after the release merge, two CI runs
  for the same commit finished close together, and only `Publish :dev` followed. `Publish :latest` and the
  GitHub release never ran.

Both happened during a GitHub incident ("Incident with Webhooks and Actions", Actions in major outage, opened
16:26 UTC that day), so the cause was GitHub, not these workflows. When a publish is late, check GitHub's
status and tell the owner what it says:

```bash
curl -s https://www.githubstatus.com/api/v2/summary.json | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['status']['description']); [print(c['name'], c['status']) for c in d['components'] if c['status'] != 'operational']"
```

So never assume a publish ran. After every push that should publish (a push to `dev`, a merge to `main`):

1. Watch that push's CI run to the end: `gh run watch <id> --exit-status`.
2. Wait up to 3 minutes for a publish run created after CI finished (use a Monitor or an until-loop, not
   chained sleeps):
   ```bash
   gh run list --workflow docker-publish.yml --limit 3 --json databaseId,createdAt,status,conclusion,displayTitle
   ```
   Match a run to your push by `createdAt` (after CI finished), never by `headSha` or `headBranch`. A run
   started by another workflow finishing is labelled with `main` and the default branch's latest commit,
   even when it publishes `:dev` for the new `dev` commit. Its `displayTitle` (`Publish :dev` or
   `Publish :latest`) says which tag it publishes; to see the commit it built, read the `ref:` of its
   checkout step in `gh run view <id> --log`. Filtering by your own commit finds nothing and makes a
   publish that already ran look missing (Marquee, 2026-12-08), which invites starting a second one.
3. If none started, start it by hand on the same branch. This is the workflow's own manual override and
   builds the branch's current commit (on `main` with a new `VERSION`, it does the full release):
   ```bash
   gh workflow run docker-publish.yml --ref <dev or main>
   ```
   Only do this when CI passed for the branch's current commit. Tell the owner it was started by hand
   and why. If the automatic one turns up late afterwards, it publishes the same commit again, which is
   harmless (publishes for a branch queue, they never overlap). If the command is refused, hand it to the owner as `! <command>`.
4. Watch the publish to the end, then check the tag really moved: `last_updated` from
   `curl -s https://hub.docker.com/v2/repositories/bozodev/episodarr/tags/<dev or latest>` is after the run
   started. For a release, also `gh release view v<version>`.

Report the tag as published only after step 4.

## Resyncing after a merge

**First, wait for `main`'s publish to finish** (see "Making sure the publish ran": `Publish :latest` and, for a release, the GitHub release). Only then push `dev`. Pushing `dev` right after the merge is what stopped Marquee v2.16.2's release from publishing.

```bash
git checkout dev && git fetch origin && git merge --ff-only origin/main && git push
git fetch origin main:main    # refresh the local main ref without checking it out
```

Merge `origin/main`, not `main`. If `--ff-only` aborts, `dev` has commits `main` lacks: don't force
it, find out what they are and say so.

## Guardrails

- **Never merge a PR**, never push to `main`, never force-push. Open the PR, report the URL, stop.
- **Never bump `VERSION` without asking**, and never archive before the owner has confirmed `:dev`.
- **Never commit with failing tests**, and never commit anything about the owner's own setup.
- **Never commit a user-facing change with a stale README.** Fix it in the same commit, or say
  plainly that nothing user-facing changed.
- If the state is ambiguous, say what is ambiguous and ask. Do not guess.

## Finish

Report: what was done, what is still outstanding, and the one thing the owner needs to do next. If
everything is aligned, show the final state: branches, `VERSION` against the latest release, open
PRs, the last CI and publish runs.
