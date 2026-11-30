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


def main(argv):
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
            f"it can't write to its data folder {folder}. Use the named volume from docker-compose.example.yml "
            f"(episodarr-data:/data), or make the folder you mount there writable by user id {os.getuid()}."
        ) from None


if __name__ == "__main__":
    sys.exit(main(sys.argv))
