"""
modules/file_dialogs.py
-----------------------
Path-input dialog replacements for ft.FilePicker (incompatible with Flet 0.85.3
when added to page.overlay).

Public API mirrors the original file_dialogs.py so call sites are unchanged:

    pick_open_file(page, on_result, allowed_extensions=["json"])
    pick_save_path(page, on_result, suggested_name="backup.json")
    pick_open_files(page, on_result)
    pick_image(page, on_result)

Callbacks receive:
    pick_open_file / pick_save_path / pick_image  →  path: str | None
    pick_open_files                               →  paths: list[str]
"""

from __future__ import annotations
import os
import flet as ft


# ---------------------------------------------------------------------------
# Internal helper — single-file path dialog
# ---------------------------------------------------------------------------

def _open_path_dialog(page, on_confirm, title="Select File",
                      label="Full path to file",
                      suggested_name=""):
    """
    Show a modal dialog with a text field for entering a file path.
    Calls on_confirm(path) on success, on_confirm(None) on cancel.
    """
    path_field = ft.TextField(
        label=label,
        value=suggested_name,
        color="#FFFFFF",
        width=420,
        text_size=12,
        border_color="rgba(255,255,255,0.3)",
        focused_border_color="#00FFFF",
    )
    error_text = ft.Text("", color="#FF1744", size=11)

    def _confirm(_):
        p = (path_field.value or "").strip()
        if not p:
            error_text.value = "Please enter a path."
            error_text.update()
            return
        # For save dialogs the file won't exist yet — skip isfile check
        # For open dialogs we validate below (callers that need it pass check=True)
        dialog.open = False
        page.update()
        on_confirm(p)

    def _cancel(_):
        dialog.open = False
        page.update()
        on_confirm(None)

    dialog = ft.AlertDialog(
        modal=True,
        bgcolor="#1A2035",
        shape=ft.RoundedRectangleBorder(radius=14),
        title=ft.Text(title, color="#FFFFFF"),
        content=ft.Column([path_field, error_text], tight=True, spacing=6),
        actions=[
            ft.TextButton("Cancel", on_click=_cancel),
            ft.FilledButton("Confirm", on_click=_confirm),
        ],
    )
    page.overlay.append(dialog)
    dialog.open = True
    page.update()
    


def _open_path_dialog_existing(page, on_confirm, title="Select File",
                                label="Full path to file"):
    """
    Like _open_path_dialog but validates the path exists before confirming.
    Used for open-file dialogs.
    """
    path_field = ft.TextField(
        label=label,
        color="#FFFFFF",
        width=420,
        text_size=12,
        border_color="rgba(255,255,255,0.3)",
        focused_border_color="#00FFFF",
    )
    error_text = ft.Text("", color="#FF1744", size=11)

    def _confirm(_):
        p = (path_field.value or "").strip().strip('"').strip("'")
        if not p or not os.path.isfile(p):
            error_text.value = "File not found."
            error_text.update()
            return
        dialog.open = False
        page.update()
        on_confirm(p)

    def _cancel(_):
        dialog.open = False
        page.update()
        on_confirm(None)

    dialog = ft.AlertDialog(
        modal=True,
        bgcolor="#1A2035",
        shape=ft.RoundedRectangleBorder(radius=14),
        title=ft.Text(title, color="#FFFFFF"),
        content=ft.Column([path_field, error_text], tight=True, spacing=6),
        actions=[
            ft.TextButton("Cancel", on_click=_cancel),
            ft.FilledButton("Confirm", on_click=_confirm),
        ],
    )
    page.overlay.append(dialog)
    dialog.open = True
    page.update()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def pick_open_file(
    page,
    on_result,
    allowed_extensions=None,
):
    """
    Show a path-input dialog for selecting an existing file.

    on_result(path: str | None) — path is absolute file path, or None on cancel.
    allowed_extensions is accepted for API compatibility but not enforced in the dialog.
    """
    ext_hint = (
        f"Allowed: {', '.join('.' + e for e in allowed_extensions)}"
        if allowed_extensions else ""
    )
    label = f"Full path to file  {ext_hint}".strip()
    _open_path_dialog_existing(
        page,
        on_confirm=on_result,
        title="Open File",
        label=label,
    )


def pick_save_path(
    page,
    on_result,
    suggested_name="file.txt",
    allowed_extensions=None,
):
    """
    Show a path-input dialog for choosing a save location.

    on_result(path: str | None) — chosen path, or None on cancel.
    """
    ext_hint = (
        f"Allowed: {', '.join('.' + e for e in allowed_extensions)}"
        if allowed_extensions else ""
    )
    label = f"Save path  {ext_hint}".strip()
    _open_path_dialog(
        page,
        on_confirm=on_result,
        title="Save File",
        label=label,
        suggested_name=suggested_name,
    )


def pick_open_files(
    page,
    on_result,
    allowed_extensions=None,
):
    """
    Show a path-input dialog for entering multiple file paths (one per line).

    on_result(paths: list[str]) — list of valid paths; empty list on cancel.
    """
    path_field = ft.TextField(
        label="Full paths, one per line",
        color="#FFFFFF",
        width=420,
        text_size=12,
        multiline=True,
        min_lines=3,
        max_lines=8,
        border_color="rgba(255,255,255,0.3)",
        focused_border_color="#00FFFF",
    )
    error_text = ft.Text("", color="#FF1744", size=11)

    def _confirm(_):
        raw = (path_field.value or "").strip()
        lines = [l.strip().strip('"').strip("'") for l in raw.splitlines() if l.strip()]
        valid = [p for p in lines if os.path.isfile(p)]
        invalid = [p for p in lines if p and not os.path.isfile(p)]
        if invalid:
            error_text.value = f"Not found: {', '.join(os.path.basename(p) for p in invalid)}"
            error_text.update()
            return
        dialog.open = False
        page.update()
        on_result(valid)

    def _cancel(_):
        dialog.open = False
        page.update()
        on_result([])

    dialog = ft.AlertDialog(
        modal=True,
        bgcolor="#1A2035",
        shape=ft.RoundedRectangleBorder(radius=14),
        title=ft.Text("Attach Files", color="#FFFFFF"),
        content=ft.Column([path_field, error_text], tight=True, spacing=6),
        actions=[
            ft.TextButton("Cancel", on_click=_cancel),
            ft.FilledButton("Confirm", on_click=_confirm),
        ],
    )
    page.overlay.append(dialog)
    dialog.open = True
    page.update()


def pick_image(
    page,
    on_result,
):
    """
    Convenience wrapper for image-only open dialogs.

    on_result(path: str | None)
    """
    pick_open_file(
        page,
        on_result=on_result,
        allowed_extensions=["jpg", "jpeg", "png", "gif", "webp", "bmp"],
    )