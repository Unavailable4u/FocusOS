"""
modules/page_cache.py  (fix 09)
-------------------------------
Keeps a built page alive when the user switches tabs, so coming back to it is
instant and keeps its scroll position, filters and search text.

A page is reused only while what it shows can not have changed. Each page is
stamped when it is stored with:

  * data_manager.data_revision() - changes on every save, and when data.json
    is replaced behind the app's back, so edits, a restored backup, a new
    theme or a new focus minute all retire it;
  * today's date - so a page left open past midnight is rebuilt.

A stale page is dropped and built again. That is never wrong, only slower.
Pages that hold their own working state (the journal editor, the Pomodoro
timer, Settings) are simply not listed in *keep*, so they are always rebuilt.

This module imports no UI code, so it can be tested without Flet.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Callable, Hashable, Iterable

import data_manager as dm


def _current_stamp() -> tuple:
    return (dm.data_revision(), date.today().isoformat())


class PageCache:
    def __init__(self, keep: Iterable[Hashable],
                 stamp: Callable[[], Any] = _current_stamp):
        self._keep = frozenset(keep)
        self._stamp = stamp
        self._pages: dict[Hashable, tuple[Any, Any]] = {}

    def get(self, key: Hashable):
        """The stored page for *key*, or None if there is none or it is stale."""
        entry = self._pages.get(key)
        if entry is None:
            return None
        page, stamp = entry
        if stamp != self._stamp():
            del self._pages[key]
            return None
        return page

    def put(self, key: Hashable, page: Any) -> None:
        """Stores *page*, stamped with the data it was built from. Call it after
        the page has finished building and painting (including any save that
        building caused). Keys not in *keep* are ignored."""
        if key in self._keep:
            self._pages[key] = (page, self._stamp())

    def drop(self, key: Hashable | None = None) -> None:
        """Forgets one page, or all of them when *key* is None."""
        if key is None:
            self._pages.clear()
        else:
            self._pages.pop(key, None)

    def __contains__(self, key: Hashable) -> bool:
        return self.get(key) is not None
