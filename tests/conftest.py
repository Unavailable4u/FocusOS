import os
import sys

import pytest

# Make `import data_manager` work when pytest runs from the repo root.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import data_manager as dm  # noqa: E402


@pytest.fixture(autouse=True)
def _never_touch_real_data(tmp_path_factory, monkeypatch):
    """
    Point the data file, the project folder and the launch folder at a scratch
    directory, so no test can read, write or migrate a developer's own data.
    """
    safe = tmp_path_factory.mktemp("isolated")
    monkeypatch.setattr(dm, "_PROJECT_DIR", str(safe))
    monkeypatch.setattr(dm, "DATA_FILE", str(safe / "data.json"))
    monkeypatch.chdir(safe)
