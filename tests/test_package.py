import re
from pathlib import Path

import episodarr

ROOT = Path(__file__).parent.parent


def test_one_version_everywhere():
    """VERSION drives the Docker image tag and release; the package must say the same."""
    version = (ROOT / "VERSION").read_text().strip()
    pyproject = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(), re.M).group(1)
    assert episodarr.__version__ == version == pyproject


def test_favicon_ships_inside_the_package():
    """The Docker image installs the package, so the icon must be package data, not a loose file."""
    pyproject = (ROOT / "pyproject.toml").read_text()
    assert 'episodarr = ["favicon.svg"]' in pyproject
    assert (ROOT / "episodarr" / "favicon.svg").read_text().lstrip().startswith("<svg")
    assert (ROOT / "assets" / "logo.svg").read_text().lstrip().startswith("<svg")  # the README's logo
