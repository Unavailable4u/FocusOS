"""
modules/pomodoro/note_dialog.py
-------------------------------
The "What did you accomplish?" dialog shown when a focus sprint ends.
"""

import logging
from typing import Callable

import flet as ft

import data_manager as dm
from modules import shortcuts
from modules.flet_compat import close_dialog, show_dialog

log = logging.getLogger("focusos.pomodoro")


def show_note_dialog(page: ft.Page, task_name: str, session_id: str,
                     on_done: Callable[[], None]) -> None:
    """Ask for a note, save it if given, then call *on_done* exactly once."""
    note_field = shortcuts.track_focus(ft.TextField(
        label="What did you accomplish?",
        label_style=ft.TextStyle(color="#00FFFF"),
        border_color="rgba(255,255,255,0.3)",
        focused_border_color="#00FFFF",
        multiline=True,
        min_lines=2,
        max_lines=4,
        width=380,
        text_size=13,
        color="#FFFFFF",
        hint_text="e.g. Finished chapter 3 review, drafted the intro…",
        hint_style=ft.TextStyle(color="rgba(255,255,255,0.35)"),
    ))
    finished = {"done": False}

    def _close_and_continue(save: bool):
        if finished["done"]:        # a double click must not run this twice
            return
        finished["done"] = True
        if save:
            note_text = (note_field.value or "").strip()
            if note_text:
                try:
                    dm.add_pomodoro_note(task_name, note_text, session_id=session_id)
                except Exception:  # noqa: BLE001
                    log.exception("Could not save the sprint note")
        shortcuts.release_focus(note_field)
        close_dialog(page, dialog)
        on_done()

    dialog = ft.AlertDialog(
        modal=True,
        bgcolor="#1A2035",
        shape=ft.RoundedRectangleBorder(radius=14),
        title=ft.Row(
            [
                ft.Icon(ft.Icons.EDIT_NOTE_ROUNDED, color="#00FFFF", size=22),
                ft.Text(
                    "Sprint Complete! 🎯",
                    size=16,
                    weight=ft.FontWeight.BOLD,
                    color="#FFFFFF",
                ),
            ],
            spacing=8,
        ),
        content=ft.Column(
            [
                ft.Text(
                    f"Task: {task_name}",
                    size=12,
                    color="rgba(255,255,255,0.55)",
                    italic=True,
                ),
                ft.Container(height=6),
                note_field,
            ],
            tight=True,
            spacing=4,
        ),
        actions=[
            ft.TextButton(
                "Skip",
                style=ft.ButtonStyle(color="rgba(255,255,255,0.45)"),
                on_click=lambda _: _close_and_continue(save=False),
            ),
            ft.FilledButton(
                "Save Note",
                icon=ft.Icons.SAVE_ROUNDED,
                style=ft.ButtonStyle(bgcolor="#00FFFF", color="#11151D"),
                on_click=lambda _: _close_and_continue(save=True),
            ),
        ],
        actions_alignment=ft.MainAxisAlignment.END,
    )

    try:
        show_dialog(page, dialog)
    except Exception:  # noqa: BLE001
        # Never strand the timer: if the dialog cannot be shown, skip the note.
        log.exception("Could not show the sprint note dialog")
        on_done()
