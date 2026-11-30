"""
modules/shortcuts.py
--------------------
Decides when a bare-key shortcut (Space = start/pause) may fire.

Flet's keyboard event does not say which control has focus, so text fields
register themselves with track_focus().  Only one control can hold keyboard
focus at a time, so a single reference is enough.
"""

from __future__ import annotations

from typing import Optional

import flet as ft

_focused: Optional[ft.TextField] = None


def track_focus(field: ft.TextField) -> ft.TextField:
    """Record when *field* has focus.  Existing focus/blur handlers still run."""
    on_focus, on_blur = field.on_focus, field.on_blur

    def _focus(e):
        global _focused
        _focused = field
        if on_focus:
            on_focus(e)

    def _blur(e):
        release_focus(field)
        if on_blur:
            on_blur(e)

    field.on_focus = _focus
    field.on_blur = _blur
    return field


def release_focus(field: Optional[ft.TextField] = None) -> None:
    """
    Forget the focused field.  Call without an argument when the screen changes
    and with the field when its dialog closes: a control that is removed from
    the page may never report that it lost focus.
    """
    global _focused
    if field is None or _focused is field:
        _focused = None


def is_typing() -> bool:
    return _focused is not None


def dialog_is_open(page: ft.Page) -> bool:
    """True while an AlertDialog is on screen (snackbars do not count)."""
    stack = getattr(getattr(page, "_dialogs", None), "controls", None) or []
    return any(isinstance(d, ft.AlertDialog) and d.open for d in stack)


def spacebar_allowed(page: ft.Page) -> bool:
    return not is_typing() and not dialog_is_open(page)
