"""Commands run inside the container:

    python -m episodarr check
        Check the settings and exit 1 with a plain message if one is wrong. The container runs
        this before starting the web server, so a mistake stops it cleanly.

    python -m episodarr posters save|restore --library "TV Shows" [...]
        The poster keeper: save a TV library's posters before switching its agent and put them
        back afterwards. See `python -m episodarr posters --help`.
"""
import os
import sys

from .config import ConfigError, load_settings

USAGE = 'usage: python -m episodarr check\n       python -m episodarr posters save|restore --library "<name>"'


def run_as_owner(env=os.environ, getuid=os.getuid, setgid=os.setgid, setuid=os.setuid, setgroups=os.setgroups):
    """`docker exec` runs commands as root. Switch to PUID:PGID first, so files the poster keeper
    saves belong to the same user as the data folder (the container's start-up does the same)."""
    if getuid() != 0:
        return
    try:
        uid, gid = int(env.get("PUID") or 1000), int(env.get("PGID") or 1000)
    except ValueError:
        raise SystemExit("PUID and PGID must be numbers (use the output of id -u and id -g).")
    if uid == 0 or gid == 0:
        raise SystemExit("PUID and PGID must not be 0 (root).")
    setgroups([])
    setgid(gid)
    setuid(uid)
    os.environ["HOME"] = "/tmp"


def main(argv):
    run_as_owner()
    if argv[1:2] == ["posters"]:
        from . import posters
        return posters.main(argv[2:])
    if argv[1:] != ["check"]:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        settings = load_settings(os.environ)
        writable(settings.cache_dir)
    except ConfigError as exc:
        print(f"Episodarr cannot start: {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


def writable(folder):
    """Episodarr keeps its TMDB cache and saved posters here, so it must be able to write to it."""
    probe = os.path.join(folder, ".write-test")
    try:
        os.makedirs(folder, exist_ok=True)
        with open(probe, "w"):
            pass
        os.remove(probe)
    except OSError:
        raise ConfigError(
            f"it can't write to its data folder {folder} as user {os.getuid()}. Check that PUID and PGID in "
            f"docker-compose.yml are your own (id -u and id -g) and that the folder you mount at /data is on a "
            f"drive that allows changing owners."
        ) from None


if __name__ == "__main__":
    sys.exit(main(sys.argv))
