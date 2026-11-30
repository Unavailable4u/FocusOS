"""
modules/journal/editor/utils.py
────────────────────────────────
Shared utility helpers used across block renderer modules.

Public API
──────────
_get_settings_label(lang)          — short label for the code-settings button
_open_python_path_dialog(page, rebuild_fn, lang)
                                   — AlertDialog for interpreter / compiler path
_open_file_externally(path)        — open a file with the OS default app
"""
from __future__ import annotations
import os

import flet as ft

from .constants import BORDER, ACCENT, BG_CARD2, TEXT_DIM
from .code_runner import (
    get_python_path, get_custom_runners,
    set_python_path, set_custom_runners,
)


# ── Settings label ────────────────────────────────────────────────────────────

def _get_settings_label(lang: str) -> str:
    """Return a short label for the settings button reflecting the active language."""
    runners = get_custom_runners()
    if lang == "python":
        path = get_python_path()
        return f"Python Path: {os.path.basename(path)}"
    elif lang in runners and runners[lang]:
        return f"{lang} Path: {os.path.basename(runners[lang])}"
    else:
        return f"Set {lang} compiler path"


# ── Python-path / compiler-path settings dialog ───────────────────────────────

def _open_python_path_dialog(
    page: ft.Page,
    rebuild_fn,
    lang: str = "python",
) -> None:
    """
    Show an AlertDialog for editing the interpreter/compiler path for *lang*.

    The dialog title, path hint, and pre-filled value all reflect the language
    that was active in the dropdown when the settings button was clicked.
    """
    if lang == "python":
        dialog_title = "Python Interpreter Path"
        path_hint    = "e.g. D:/Python313/python.exe or /usr/bin/python3"
        current_path = get_python_path()
    else:
        dialog_title = f"{lang} Compiler Path"
        path_hint    = f"e.g. C:/path/to/{lang}.exe"
        current_path = get_custom_runners().get(lang, "")

    path_field = ft.TextField(
        value=current_path,
        hint_text=path_hint,
        hint_style=ft.TextStyle(color="rgba(255,255,255,0.25)", size=11),
        border_color=BORDER, focused_border_color=ACCENT,
        bgcolor=BG_CARD2, color="white",
        text_size=12, border_radius=6,
        content_padding=ft.Padding(10, 8, 10, 8),
    )

    runners_text = "\n".join(
        f"{l}={cmd}" for l, cmd in get_custom_runners().items()
    )
    runners_field = ft.TextField(
        value=runners_text,
        hint_text=(
            "node=C:/Program Files/nodejs/node.exe\n"
            "bash=C:/Git/bin/bash.exe"
        ),
        hint_style=ft.TextStyle(color="rgba(255,255,255,0.25)", size=11),
        multiline=True, min_lines=3, max_lines=8,
        border_color=BORDER, focused_border_color=ACCENT,
        bgcolor=BG_CARD2, color="white",
        text_size=12, border_radius=6,
        content_padding=ft.Padding(10, 8, 10, 8),
    )

    dlg_ref: list[ft.AlertDialog] = []

    def _on_save(e):
        new_path = path_field.value.strip()
        if lang == "python":
            set_python_path(new_path)
        else:
            existing = get_custom_runners()
            existing[lang] = new_path
            set_custom_runners(existing)

        new_runners: dict[str, str] = {}
        for line in (runners_field.value or "").splitlines():
            line = line.strip()
            if "=" in line:
                lang_key, _, cmd_val = line.partition("=")
                lang_key = lang_key.strip().lower()
                cmd_val  = cmd_val.strip()
                if lang_key and cmd_val:
                    new_runners[lang_key] = cmd_val
        set_custom_runners(new_runners)

        if dlg_ref:
            dlg_ref[0].open = False
            try:
                page.update()
            except Exception:
                pass
        rebuild_fn()

    def _on_cancel(e):
        if dlg_ref:
            dlg_ref[0].open = False
            try:
                page.update()
            except Exception:
                pass

    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text(
            dialog_title, color="white", size=15,
            weight=ft.FontWeight.W_600,
        ),
        bgcolor="#111722",
        content=ft.Container(
            content=ft.Column([
                ft.Text(f"{dialog_title}:", size=12, color=TEXT_DIM),
                path_field,
                ft.Container(height=4),
                ft.Text(
                    "You can also set paths for other languages below.\n"
                    "Format: language=command  (one per line)",
                    size=11, color=TEXT_DIM, italic=True,
                ),
                runners_field,
            ], spacing=8, tight=True),
            width=480,
        ),
        actions=[
            ft.TextButton(
                "Cancel",
                style=ft.ButtonStyle(color=TEXT_DIM),
                on_click=_on_cancel,
            ),
            ft.ElevatedButton(
                "Save",
                bgcolor=ACCENT, color="#000000",
                style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=8)),
                on_click=_on_save,
            ),
        ],
        actions_alignment=ft.MainAxisAlignment.END,
    )
    dlg_ref.append(dlg)
    if dlg not in page.overlay:
        page.overlay.append(dlg)
    dlg.open = True
    try:
        page.update()
    except Exception:
        pass


# ── Open file with OS default application ─────────────────────────────────────

def _open_file_externally(path: str) -> None:
    import subprocess
    import platform
    try:
        if platform.system() == "Windows":
            os.startfile(path)
        elif platform.system() == "Darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception:
        pass