"""
modules/logging_setup.py
------------------------
One place that decides where FocusOS log messages go.

* A rotating file, ``<data dir>/logs/focusos.log`` (1 MB x 3 files), so a failure
  seen by a user can be diagnosed afterwards.
* The console (stderr) while running from a terminal.
* Level is INFO, or whatever ``FOCUSOS_LOG_LEVEL`` says (DEBUG, WARNING, ...).

Call :func:`setup_logging` once at start-up.  It is safe to call again: handlers
are never added twice, and it never raises - logging must not stop the app.
"""
from __future__ import annotations

import logging
import logging.handlers
import os
import sys

ROOT_LOGGER = "focusos"
LOG_DIRNAME = "logs"
LOG_FILENAME = "focusos.log"
LEVEL_ENV = "FOCUSOS_LOG_LEVEL"

_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_MARK = "_focusos_handler"


def log_dir(data_dir: str) -> str:
    return os.path.join(data_dir, LOG_DIRNAME)


def log_file(data_dir: str) -> str:
    return os.path.join(log_dir(data_dir), LOG_FILENAME)


def _level_from_env(default: int = logging.INFO) -> int:
    name = os.environ.get(LEVEL_ENV, "").strip().upper()
    level = logging.getLevelName(name) if name else default
    return level if isinstance(level, int) else default


def setup_logging(data_dir: str, *, console: bool = True) -> logging.Logger:
    """Configure the ``focusos`` logger and return it."""
    root = logging.getLogger(ROOT_LOGGER)
    root.setLevel(_level_from_env())

    for handler in list(root.handlers):          # re-running replaces, never stacks
        if getattr(handler, _MARK, False):
            root.removeHandler(handler)
            handler.close()

    formatter = logging.Formatter(_FORMAT)

    if console:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(formatter)
        setattr(stream, _MARK, True)
        root.addHandler(stream)

    try:
        os.makedirs(log_dir(data_dir), exist_ok=True)
        rotating = logging.handlers.RotatingFileHandler(
            log_file(data_dir), maxBytes=1_000_000, backupCount=3, encoding="utf-8",
        )
        rotating.setFormatter(formatter)
        setattr(rotating, _MARK, True)
        root.addHandler(rotating)
    except OSError as exc:                       # read-only folder, full disk...
        root.warning("Log file unavailable (%s); logging to the console only", exc)

    return root


def shutdown_logging() -> None:
    """Close the file handler (tests, and Windows, which cannot delete open files)."""
    root = logging.getLogger(ROOT_LOGGER)
    for handler in list(root.handlers):
        if getattr(handler, _MARK, False):
            root.removeHandler(handler)
            handler.close()
