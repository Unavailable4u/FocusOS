"""
modules/journal/editor/edit_text.py
────────────────────────────────────
Edit-mode renderer for text and markdown blocks.

Public API
──────────
_render_text_edit(block, st, text_fields, mark_dirty) -> ft.Control
"""
from __future__ import annotations

import flet as ft

from .constants import BORDER, ACCENT, _word_count_label


def _render_text_edit(
    block:       dict,
    st:          dict,
    text_fields: dict[str, ft.TextField],
    mark_dirty,
) -> ft.Control:
    bid     = block["id"]
    content = block.get("content", "")

    def _on_change(e):
        block["content"] = e.control.value or ""
        mark_dirty()

    text_field = ft.TextField(
        value=content,
        multiline=True, min_lines=3, max_lines=999,
        expand=True,
        border_color=BORDER,
        focused_border_color=ACCENT,
        bgcolor="#1A2030",
        color="white",
        text_size=st.get("font_size", 14),
        border_radius=8,
        content_padding=ft.Padding(12, 10, 12, 10),
        on_change=_on_change,
        on_focus=lambda e: st.update({"active_bid": bid}),
    )
    text_fields[bid] = text_field

    count_label = ft.Text(
        _word_count_label(content),
        size=10,
        italic=True,
        color="rgba(255,255,255,0.18)",
        text_align=ft.TextAlign.RIGHT,
    )

    return ft.Column([text_field, count_label], spacing=4)
    return ft.Column([text_field, count_label], spacing=4)