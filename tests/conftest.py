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
    dm._close_conn()
    dm._forget_cache()
    yield
    dm._close_conn()        # release the scratch database before the next test
    dm._forget_cache()


@pytest.fixture(autouse=True)
def _fresh_glass_theme():
    """Theme and colour choices are module state: start and finish every test clean."""
    from modules import color_palette
    try:
        from modules import glass_theme
    except ImportError:          # flet is not installed; nothing to reset
        glass_theme = None

    def _reset():
        color_palette._pending.clear()
        if glass_theme is not None:
            glass_theme.reset_active_theme()
            glass_theme._themed.clear()

    _reset()
    yield
    _reset()
