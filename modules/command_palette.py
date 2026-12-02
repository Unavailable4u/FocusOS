"""
modules/command_palette.py
--------------------------
Ctrl+K: type to jump to a page, run an action, or find anything you have
written (tasks, expenses, journal entries, Pomodoro notes).

``match_actions`` is plain Python so it can be tested; ``show_command_palette``
builds the dialog.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Sequence

import flet as ft

from modules import shortcuts
from modules.flet_compat import close_dialog, show_dialog
from modules.search import KIND_LABELS, Hit, search_all

_KIND_ICONS = {
    "task": ft.Icons.CHECK_CIRCLE_OUTLINE_ROUNDED,
    "expense": ft.Icons.PAYMENTS_OUTLINED,
    "journal": ft.Icons.BOOK_OUTLINED,
    "note": ft.Icons.STICKY_NOTE_2_OUTLINED,
}


@dataclass(frozen=True)
class PaletteAction:
    label: str
    run: Callable[[], None]
    icon: str = ft.Icons.ARROW_FORWARD_ROUNDED
    hint: str = ""          # e.g. a shortcut, shown on the right


def match_actions(actions: Sequence[PaletteAction], query: str) -> list[PaletteAction]:
    """Actions whose label contains every word of *query*; all of them for a blank query."""
    words = [w for w in (query or "").lower().split() if w]
    return [a for a in actions if all(w in a.label.lower() for w in words)]


def show_command_palette(page: ft.Page, actions: Sequence[PaletteAction],
                         on_hit: Callable[[Hit], None], initial_query: str = "") -> None:
    results = ft.Column(spacing=0, scroll=ft.ScrollMode.AUTO, height=340)
    entries: list[Callable[[], None]] = []      # what Enter runs: the first result

    def _close() -> None:
        close_dialog(page, dialog)

    def _then(fn: Callable[[], None]) -> Callable:
        def handler(e=None) -> None:
            _close()
            fn()
        return handler

    def _tile(icon: str, title: str, subtitle: str, trailing: str, fn: Callable[[], None]) -> ft.Control:
        return ft.ListTile(
            leading=ft.Icon(icon, size=20),
            title=ft.Text(title, size=14, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            subtitle=ft.Text(subtitle, size=11, color="grey500", max_lines=1,
                             overflow=ft.TextOverflow.ELLIPSIS) if subtitle else None,
            trailing=ft.Text(trailing, size=11, color="grey600") if trailing else None,
            dense=True,
            on_click=_then(fn),
        )

    def refill(query: str) -> None:
        entries.clear()
        controls: list[ft.Control] = []
        for action in match_actions(actions, query):
            controls.append(_tile(action.icon, action.label, "", action.hint, action.run))
            entries.append(action.run)
        if len((query or "").strip()) >= 2:
            for hit in search_all(query):
                controls.append(_tile(_KIND_ICONS.get(hit.kind, ft.Icons.SEARCH_ROUNDED), hit.title,
                                      hit.detail, KIND_LABELS.get(hit.kind, ""),
                                      lambda h=hit: on_hit(h)))
                entries.append(lambda h=hit: on_hit(h))
        if not controls:
            controls.append(ft.Container(
                content=ft.Text("Nothing matches.", italic=True, color="grey500"),
                padding=ft.Padding(16, 12, 16, 12)))
        results.controls = controls

    def on_change(e) -> None:
        refill(field.value or "")
        results.update()

    def on_submit(e) -> None:
        if entries:
            first = entries[0]
            _close()
            first()

    field = shortcuts.track_focus(ft.TextField(
        value=initial_query,
        hint_text="Jump to a page, run an action, or search everything…",
        prefix_icon=ft.Icons.SEARCH_ROUNDED,
        autofocus=True,
        border_color="#243142",
        on_change=on_change,
        on_submit=on_submit,
    ))
    refill(initial_query)

    dialog = ft.AlertDialog(
        modal=False,
        content=ft.Column([field, results], spacing=8, width=560, tight=True),
        on_dismiss=lambda e: None,
    )
    show_dialog(page, dialog)
