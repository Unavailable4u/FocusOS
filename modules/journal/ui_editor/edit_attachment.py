"""
modules/journal/editor/edit_attachment.py
──────────────────────────────────────────
Edit-mode renderer for attachment blocks.

Handles the file-picker row, image preview, and caption field.

Public API
──────────
_render_attachment_edit(block, mark_dirty, open_picker) -> ft.Control
"""
from __future__ import annotations
import os

import flet as ft
from ...color_utils import with_alpha

from .constants import BORDER, ACCENT, BG_CARD2, TEXT_DIM, BLOCK_ICONS
from .constants import _detect_file_type, _file_type_label
from .utils import _open_file_externally


def _render_attachment_edit(
    block:       dict,
    mark_dirty,
    open_picker,
) -> ft.Control:
    """
    Build the content editor for an attachment block.

    Parameters
    ----------
    block       : dict  — block schema dict (mutated on caption change)
    mark_dirty  : fn()  — called whenever content changes
    open_picker : fn(btype, after_id, existing_bid=None)
                        — opens the OS file picker
    """
    bid     = block["id"]
    content = block.get("content", "")
    meta    = block.setdefault("meta", {})

    fname      = os.path.basename(content) if content else "(none)"
    ftype      = _detect_file_type(content) if content else None
    is_image   = ftype == "image" and content and os.path.isfile(content)
    type_label = _file_type_label(content) if content else "No file chosen"

    items: list[ft.Control] = [
        ft.Icon(BLOCK_ICONS["attachment"], size=28, color=ACCENT),
        ft.Column([
            ft.Text(
                fname,
                size=12,
                color="white" if content else TEXT_DIM,
                italic=not bool(content),
                overflow=ft.TextOverflow.ELLIPSIS,
            ),
            ft.Text(type_label, size=10, color=TEXT_DIM),
        ], spacing=2, expand=True),
        ft.OutlinedButton(
            "Choose File",
            icon=ft.Icons.UPLOAD_FILE_ROUNDED,
            style=ft.ButtonStyle(
                color=ACCENT,
                side=ft.BorderSide(1, with_alpha(ACCENT, 0x40)),
                shape=ft.RoundedRectangleBorder(radius=8),
            ),
            on_click=lambda e: open_picker("attachment", None, bid),
        ),
    ]

    if content and os.path.isfile(content):
        items.append(ft.IconButton(
            icon=ft.Icons.OPEN_IN_NEW_ROUNDED,
            icon_size=16, icon_color=TEXT_DIM,
            tooltip="Open",
            on_click=lambda e, p=content: _open_file_externally(p),
        ))

    preview = (
        ft.Image(src=content, height=120, fit="contain", border_radius=6)
        if is_image else ft.Container()
    )

    caption_field = ft.TextField(
        value=meta.get("caption", ""),
        hint_text="Caption (optional)…",
        hint_style=ft.TextStyle(color="rgba(255,255,255,0.2)", size=11),
        border_color=BORDER, bgcolor=BG_CARD2, color="white",
        text_size=12, height=36, border_radius=6,
        content_padding=ft.Padding(10, 0, 10, 0),
        on_change=lambda e: (
            block["meta"].update({"caption": e.control.value}),
            mark_dirty(),
        ),
    )

    return ft.Column([
        ft.Container(
            content=ft.Row(items, spacing=8),
            bgcolor=BG_CARD2, border_radius=8, padding=10,
            border=ft.Border(
                top=ft.BorderSide(1, BORDER),
                right=ft.BorderSide(1, BORDER),
                bottom=ft.BorderSide(1, BORDER),
                left=ft.BorderSide(1, BORDER),
            ),
        ),
        preview,
        caption_field,
    ], spacing=6)