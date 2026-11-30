import re
from pathlib import Path

import episodarr

ROOT = Path(__file__).parent.parent


def test_one_version_everywhere():
    """VERSION drives the Docker image tag and release; the package must say the same."""
    version = (ROOT / "VERSION").read_text().strip()
    pyproject = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(), re.M).group(1)
    assert episodarr.__version__ == version == pyproject
