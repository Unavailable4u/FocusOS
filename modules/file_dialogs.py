"""
modules/file_dialogs.py
-----------------------
File pickers.

Uses Flet's native file picker (``ft.FilePicker``, an async service in Flet
0.85).  If the native picker cannot be used - for example on Linux without
zenity, or in a browser - it falls back to a dialog where you type the path.

Public API (unchanged, so call sites did not need to change):

    pick_open_file(page, on_result, allowed_extensions=["json"])
    pick_save_path(page, on_result, suggested_name="backup.json")
    pick_open_files(page, on_result)
    pick_image(page, on_result)

Callbacks receive:
    pick_open_file / pick_save_path / pick_image  ->  path: str | None
    pick_open_files                               ->  paths: list[str]
"""

from __future__ import annotations
import logging
import os
import flet as ft

from .flet_compat import close_dialog, show_dialog

log = logging.getLogger("focusos")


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
        close_dialog(page, dialog)
        on_confirm(p)

    def _cancel(_):
        close_dialog(page, dialog)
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
    show_dialog(page, dialog)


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
        close_dialog(page, dialog)
        on_confirm(p)

    def _cancel(_):
        close_dialog(page, dialog)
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
    show_dialog(page, dialog)


# ---------------------------------------------------------------------------
# Native picker (with fallback)
# ---------------------------------------------------------------------------

def _native_available(page) -> bool:
    """The native picker needs a desktop window; browsers/mobile use the fallback."""
    if page.web:
        return False
    platform = page.platform          # None until the client reports it
    return platform is None or not platform.is_mobile()


def _run_native(page, picker_call, on_done, fallback):
    """
    Run ``picker_call(picker)`` (a coroutine function taking an ft.FilePicker)
    on the page's event loop and pass its result to ``on_done``.  If anything
    goes wrong, log it and call ``fallback()`` so the user can still type a path.
    """
    async def _task():
        picker = ft.FilePicker()   # keep this reference alive while awaiting
        try:
            result = await picker_call(picker)
        except Exception:  # noqa: BLE001 - e.g. zenity missing on Linux
            log.exception("Native file picker failed; using the path dialog")
            fallback()
            return
        on_done(result)

    page.run_task(_task)


def _custom_filter(allowed_extensions):
    """FilePicker only applies extensions to FilePickerFileType.CUSTOM."""
    if allowed_extensions:
        return ft.FilePickerFileType.CUSTOM, list(allowed_extensions)
    return ft.FilePickerFileType.ANY, None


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

    def _fallback():
        _open_path_dialog_existing(
            page,
            on_confirm=on_result,
            title="Open File",
            label=label,
        )

    if not _native_available(page):
        _fallback()
        return

    file_type, exts = _custom_filter(allowed_extensions)

    async def _call(picker):
        return await picker.pick_files(
            dialog_title="Open File",
            file_type=file_type,
            allowed_extensions=exts,
        )

    _run_native(
        page, _call,
        on_done=lambda files: on_result(files[0].path if files else None),
        fallback=_fallback,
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

    def _fallback():
        _open_path_dialog(
            page,
            on_confirm=on_result,
            title="Save File",
            label=label,
            suggested_name=suggested_name,
        )

    if not _native_available(page):
        _fallback()
        return

    file_type, exts = _custom_filter(allowed_extensions)

    async def _call(picker):
        # On desktop this only returns the chosen path; callers write the file.
        return await picker.save_file(
            dialog_title="Save File",
            file_name=suggested_name,
            file_type=file_type,
            allowed_extensions=exts,
        )

    _run_native(page, _call, on_done=on_result, fallback=_fallback)


def pick_open_files(
    page,
    on_result,
    allowed_extensions=None,
):
    """
    Show a path-input dialog for entering multiple file paths (one per line).

    on_result(paths: list[str]) — list of valid paths; empty list on cancel.
    """
    if _native_available(page):
        file_type, exts = _custom_filter(allowed_extensions)

        async def _call(picker):
            return await picker.pick_files(
                dialog_title="Attach Files",
                file_type=file_type,
                allowed_extensions=exts,
                allow_multiple=True,
            )

        _run_native(
            page, _call,
            on_done=lambda files: on_result([f.path for f in files if f.path]),
            fallback=lambda: pick_open_files_by_path(page, on_result),
        )
        return
    pick_open_files_by_path(page, on_result)


def pick_open_files_by_path(page, on_result):
    """Fallback for pick_open_files: type one path per line."""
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
        close_dialog(page, dialog)
        on_result(valid)

    def _cancel(_):
        close_dialog(page, dialog)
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
    show_dialog(page, dialog)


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