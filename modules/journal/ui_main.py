"""
modules/journal/ui_main.py
──────────────────────────
Top-level router for the Journal module.
Owns the transition between:
  • Folder list  (ui_folder.py)
  • Entry editor / viewer  (ui_editor.py)

Exposes build_journal(page) — the function main.py calls.
"""
from __future__ import annotations
import logging
import flet as ft
from .data import load_all_entries, build_new_entry
from .ui_folder import build_folder_page
from .ui_editor import build_editor_page

log = logging.getLogger("focusos.journal")


def build_journal(page: ft.Page) -> ft.Control:
    """
    Returns the full Journal tab content.
    Manages a simple two-level navigation stack:
      Level 0 — Folder list
      Level 1 — Entry editor / viewer
    """

    # ── Navigation state ──────────────────────────────────────────────────────
    # We use a single ft.Column with one child at a time so Flet's
    # expand/scroll behaviour is consistent. Swapping the child triggers
    # a full rebuild of the visible page.

    nav_stack = ft.Column(expand=True, spacing=0)

    def _show_folder():
        """Navigate to the folder list page."""
        folder_page = build_folder_page(
            page=page,
            on_open_entry=_show_entry,
            on_new_entry=_new_entry,
        )
        nav_stack.controls = [folder_page]
        try:
            nav_stack.update()
        except Exception:
            log.debug("_show_folder: nav_stack.update() failed", exc_info=True)

    def _show_entry(entry_id: str, edit_mode: bool):
        """Navigate to the editor/viewer for an existing entry."""
        # Load the live entry from storage — no save happens here.
        entries = load_all_entries()
        entry   = next((e for e in entries if e["id"] == entry_id), None)
        if entry is None:
            _show_folder()
            return

        editor_page = build_editor_page(
            page=page,
            entry=entry,
            initial_edit_mode=edit_mode,
            on_back=_show_folder,
        )
        nav_stack.controls = [editor_page]
        try:
            nav_stack.update()
        except Exception:
            log.debug("_show_entry: nav_stack.update() failed", exc_info=True)

    def _new_entry(template: str | None = None):
        """
        Create a blank entry and open the editor in edit mode.

        BUG 1 FIX: The entry is NOT saved to disk here.  Pre-saving caused an
        empty entry to appear in the folder list every time the user clicked
        "+ New Entry" — even when they immediately went back without writing
        anything.

        Instead, the editor is responsible for saving:
          • When the user clicks the Save button (explicit save).
          • When the user clicks Back and st["dirty"] is True (auto-save on exit).
        If the user goes back without making any changes, nothing is written to
        disk and the entry count stays the same.
        """
        entry = build_new_entry(template=template)
        # Do NOT call save_entry(entry) here.
        editor_page = build_editor_page(
            page=page,
            entry=entry,
            initial_edit_mode=True,
            on_back=_show_folder,
        )
        nav_stack.controls = [editor_page]
        try:
            nav_stack.update()
        except Exception:
            log.debug("_new_entry: nav_stack.update() failed", exc_info=True)

    # ── Initial render: start at the folder list ──────────────────────────────
    _show_folder()
    return nav_stack