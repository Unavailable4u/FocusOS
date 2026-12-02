"""
modules/flet_compat.py
----------------------
Small helpers for the Flet 0.85 APIs that replaced the ones this app was
written against.

    old (removed)                      new (use these helpers)
    ---------------------------------  ----------------------------------
    page.open(dlg) / page.close(dlg)   show_dialog(page, dlg) / close_dialog(page, dlg)
    page.open(ft.SnackBar(...))        show_snackbar(page, "message", ...)
    page.set_clipboard(text)           copy_to_clipboard(page, text)
    (new)                              show_undo_snackbar(page, "Deleted", on_undo)
    control.scroll_to(key=...)         scroll_to_key(control, key)

Why helpers instead of calling Flet directly everywhere: every one of these
calls used to sit inside ``try/except: pass`` blocks, so a wrong API call made
a feature silently do nothing.  The helpers log the real error instead.
"""

from __future__ import annotations

import logging

import flet as ft

log = logging.getLogger("focusos")

_SNACK_BG = "#1E2631"


# ── Dialogs ──────────────────────────────────────────────────────────────────

def show_dialog(page: ft.Page, dialog: ft.DialogControl) -> None:
    """Open an AlertDialog / Banner / SnackBar with ``page.show_dialog``."""
    if getattr(dialog, "open", False):
        return  # already visible; show_dialog would raise RuntimeError
    page.show_dialog(dialog)


def close_dialog(page: ft.Page, dialog: ft.DialogControl) -> None:
    """
    Close one specific dialog.

    Unlike ``page.pop_dialog()`` (which closes whichever dialog is on top, and
    that can be a SnackBar), this always closes the dialog you pass in.  It is
    a no-op if the dialog is already closed.
    """
    if not getattr(dialog, "open", False):
        return
    dialog.open = False
    dialog.update()


# ── Snackbars ────────────────────────────────────────────────────────────────

def show_snackbar(
    page: ft.Page,
    message: str,
    *,
    bgcolor: str = _SNACK_BG,
    color: str = "#FFFFFF",
    duration: int = 3000,
) -> None:
    """Show a short toast message at the bottom of the window."""
    page.show_dialog(
        ft.SnackBar(
            content=ft.Text(message, color=color),
            bgcolor=bgcolor,
            duration=duration,
        )
    )


def show_undo_snackbar(page: ft.Page, message: str, on_undo, *, duration: int = 6000) -> None:
    """
    A toast with an Undo button. *on_undo* runs when it is pressed (at most
    once); the toast closes itself either way.
    """
    state = {"used": False}

    def _undo(e) -> None:
        if state["used"]:
            return
        state["used"] = True
        try:
            on_undo()
        except Exception:  # noqa: BLE001 - never crash the UI over an undo
            log.exception("Undo failed")

    page.show_dialog(
        ft.SnackBar(
            content=ft.Text(message, color="#FFFFFF"),
            bgcolor=_SNACK_BG,
            duration=duration,
            action="Undo",
            on_action=_undo,
        )
    )


# ── Clipboard ────────────────────────────────────────────────────────────────

def copy_to_clipboard(page: ft.Page, text: str) -> None:
    """
    Copy ``text`` to the system clipboard.

    In Flet 0.85 the clipboard is an async service (``ft.Clipboard``), so the
    copy is scheduled on the page's event loop and this function returns
    immediately.  Failures are logged rather than raised.
    """

    async def _copy() -> None:
        # Hold a reference while awaiting: Flet drops a service as soon as
        # nothing in Python refers to it any more.
        clipboard = ft.Clipboard()
        try:
            await clipboard.set(text)
        except Exception:  # noqa: BLE001 - never crash the UI over a copy
            log.exception("Could not copy to the clipboard")

    page.run_task(_copy)


# ── Scrolling ────────────────────────────────────────────────────────────────

def scroll_to_key(control: ft.Control, key: str, duration: int = 300) -> None:
    """
    Scroll a scrollable Column/ListView/Row so the child whose ``key`` equals
    ``key`` is visible.  ``Control.scroll_to`` is async in Flet 0.85, so the
    call is scheduled on the page's event loop.
    """

    async def _scroll() -> None:
        try:
            await control.scroll_to(scroll_key=key, duration=duration)
        except Exception:  # noqa: BLE001 - e.g. the control was rebuilt
            log.debug("scroll_to(%r) failed", key, exc_info=True)

    try:
        page = control.page
    except RuntimeError:
        return  # the control is not on screen (e.g. the editor was rebuilt)
    page.run_task(_scroll)
