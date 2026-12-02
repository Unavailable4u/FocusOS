"""
modules/pomodoro/history_dialog.py
----------------------------------
"Session history": the latest focus sprints with the note written after each
one and how many times you got distracted. Until now those notes were saved
but never shown anywhere.
"""

from __future__ import annotations

import flet as ft

import data_manager as dm
from modules.flet_compat import close_dialog, show_dialog

_STATUS_LABELS = {"completed": "Completed", "in_progress": "Unfinished", "stopped": "Stopped"}


def _row(item: dict) -> ft.Control:
    when = item["start"].replace("T", " ")[:16]
    facts = [when, f"{item['minutes']} min", _STATUS_LABELS.get(item["status"], item["status"] or "")]
    if item["distractions"]:
        facts.append(f"{item['distractions']} distraction" + ("s" if item["distractions"] != 1 else ""))
    lines: list[ft.Control] = [
        ft.Text(item["task"] or "Untitled", size=14, weight=ft.FontWeight.W_600),
        ft.Text("  ·  ".join(f for f in facts if f), size=11, color="grey500"),
    ]
    lines += [ft.Text(f"“{note}”", size=12, italic=True, color="#B0BEC5", selectable=True)
              for note in item["notes"]]
    return ft.Container(content=ft.Column(lines, spacing=2), padding=ft.Padding(0, 6, 0, 6))


def show_history_dialog(page: ft.Page, limit: int = 40) -> None:
    history = dm.get_session_history(limit)

    def _close(e=None) -> None:
        close_dialog(page, dialog)

    if history:
        body: ft.Control = ft.Column([_row(item) for item in history], spacing=0,
                                     scroll=ft.ScrollMode.AUTO, width=460, height=380)
    else:
        body = ft.Text("No focus sprints yet. Finish one and it will show up here.",
                       color="grey500", italic=True)

    dialog = ft.AlertDialog(
        modal=False,
        title=ft.Text("Session history"),
        content=body,
        actions=[ft.TextButton("Close", on_click=_close)],
        on_dismiss=_close,
    )
    show_dialog(page, dialog)
