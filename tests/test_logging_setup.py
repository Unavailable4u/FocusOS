"""Tests for modules/logging_setup.py (patch 11)."""
import logging
import os

import pytest

from modules import logging_setup
from modules.logging_setup import log_file, setup_logging, shutdown_logging


@pytest.fixture(autouse=True)
def _clean_level(monkeypatch):
    monkeypatch.delenv(logging_setup.LEVEL_ENV, raising=False)
    yield
    shutdown_logging()
    logging.getLogger("focusos").setLevel(logging.NOTSET)


def _ours():
    """The handlers setup_logging added (pytest adds its own capture handlers too)."""
    return [h for h in logging.getLogger("focusos").handlers if getattr(h, "_focusos_handler", False)]


def _flush():
    for h in _ours():
        h.flush()


def _read(data_dir):
    _flush()
    with open(log_file(str(data_dir)), encoding="utf-8") as f:
        return f.read()


def test_creates_the_log_file_in_the_data_folder(tmp_path):
    setup_logging(str(tmp_path), console=False)
    logging.getLogger("focusos.test").info("hello from the test")
    assert os.path.join("logs", "focusos.log") in log_file(str(tmp_path))
    text = _read(tmp_path)
    assert "hello from the test" in text and "INFO" in text and "focusos.test" in text


def test_calling_twice_does_not_duplicate_handlers_or_lines(tmp_path):
    setup_logging(str(tmp_path), console=False)
    setup_logging(str(tmp_path), console=False)
    logging.getLogger("focusos").warning("only once")
    assert len(_ours()) == 1
    assert _read(tmp_path).count("only once") == 1


def test_default_level_is_info(tmp_path):
    setup_logging(str(tmp_path), console=False)
    log = logging.getLogger("focusos.test")
    log.debug("quiet detail")
    log.info("visible detail")
    text = _read(tmp_path)
    assert "visible detail" in text and "quiet detail" not in text


def test_level_comes_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv(logging_setup.LEVEL_ENV, "debug")
    setup_logging(str(tmp_path), console=False)
    logging.getLogger("focusos.test").debug("now visible")
    assert "now visible" in _read(tmp_path)


def test_unknown_level_falls_back_to_info(tmp_path, monkeypatch):
    monkeypatch.setenv(logging_setup.LEVEL_ENV, "LOUD")
    root = setup_logging(str(tmp_path), console=False)
    assert root.level == logging.INFO


def test_exceptions_are_written_with_their_traceback(tmp_path):
    setup_logging(str(tmp_path), console=False)
    try:
        raise ValueError("boom 42")
    except ValueError:
        logging.getLogger("focusos.test").error("it failed", exc_info=True)
    text = _read(tmp_path)
    assert "it failed" in text and "ValueError: boom 42" in text


def test_an_unusable_folder_never_raises(tmp_path):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x")                       # a file where the data folder should be
    setup_logging(str(blocker), console=False)
    assert _ours() == []                          # no file, and the app carries on


def test_shutdown_releases_the_file(tmp_path):
    setup_logging(str(tmp_path), console=False)
    shutdown_logging()
    assert _ours() == []
    os.remove(log_file(str(tmp_path)))            # would fail on Windows if still open


def test_main_starts_file_logging_and_logs_page_errors():
    """The real main() sets logging up, and Flet's page errors reach the log file."""
    import asyncio
    import types

    pytest.importorskip("flet")
    from ui_harness import run_page
    import data_manager as dm
    import main as app

    data = dm.load_data()
    data["settings"]["onboarding_complete"] = True
    dm.save_data(data)

    async def scenario(session, page):
        app.main(page)
        await asyncio.sleep(0.3)
        page.on_error(types.SimpleNamespace(data="boom from the client"))

    run_page(scenario)
    text = _read(dm.get_data_dir())
    assert "Flet page error: boom from the client" in text
