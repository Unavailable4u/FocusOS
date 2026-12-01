"""
modules/journal/autosave.py
---------------------------
Saves the journal entry being edited when the user leaves it by *any* route.

Before patch 06 the only save-on-exit was the editor's own Back button.  Using
the sidebar, Ctrl+1..6, Ctrl+N or closing the window dropped every unsaved
edit (and an unsaved new entry vanished completely).

The open editor registers a small function here; the app calls
``flush_unsaved()`` before it swaps pages and once more when the process ends.
"""
from __future__ import annotations

import atexit
import logging
from typing import Callable

log = logging.getLogger("focusos.journal")

_flush: Callable[[], bool] | None = None


def register(flush: Callable[[], bool]) -> None:
    """Make *flush* the function for the editor that is now on screen."""
    global _flush
    _flush = flush


def unregister(flush: Callable[[], bool]) -> None:
    """Forget *flush* (only if it is still the current one)."""
    global _flush
    if _flush is flush:
        _flush = None


def flush_unsaved() -> bool:
    """Save the open entry if it has unsaved changes.  Never raises."""
    flush = _flush
    if flush is None:
        return False
    try:
        return bool(flush())
    except Exception:  # noqa: BLE001 - leaving a page must never fail because of this
        log.exception("Could not autosave the journal entry")
        return False


atexit.register(flush_unsaved)
