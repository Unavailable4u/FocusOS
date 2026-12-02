"""
modules/journal/editor/view.py
───────────────────────────────
Read-only (view-mode) rendering for every block type.

Public API
──────────
_render_block_view(block, page, st) -> ft.Control
"""
from __future__ import annotations
import os

import re

import flet as ft
from ...flet_compat import copy_to_clipboard, show_snackbar

from .constants import (
    BG_CARD2, TEXT_DIM, BLOCK_ICONS,
    _detect_file_type, _file_type_label, _parse_markdown_spans,
    _word_count_label,
)
from .utils import _open_file_externally
from .code_output_store import load_saved_output


def _render_block_view(block: dict, page: ft.Page, st: dict) -> ft.Control:
    """
    Render *block* as a read-only widget.

    Parameters
    ----------
    block : dict    — block schema dict (type, content, meta, id)
    page  : ft.Page
    st    : dict    — editor state (used for search_query, font_size)
    """
    btype   = block.get("type", "text")
    content = block.get("content", "")
    meta    = block.get("meta", {})
    bid     = block.get("id", "")

    # ── Text / Markdown ───────────────────────────────────────────────────────
    if btype in ("text", "markdown"):
        return _view_text(content, st)

    # ── Code ──────────────────────────────────────────────────────────────────
    if btype == "code":
        return _view_code(content, meta, page, bid)

    # ── Attachment ────────────────────────────────────────────────────────────
    if btype == "attachment":
        return _view_attachment(content, meta)

    return ft.Text(
        f"[Unknown block type: {btype}]", color="#FF4B4B", size=11, italic=True
    )


# ── Text / Markdown ───────────────────────────────────────────────────────────

def _view_text(content: str, st: dict) -> ft.Control:
    search_query = st.get("search_query", "")

    def _make_search_spans(text: str, query: str) -> list | None:
        if not query:
            return None
        spans = []
        lower_text  = text.lower()
        lower_query = query.lower()
        i = 0
        while i < len(text):
            idx = lower_text.find(lower_query, i)
            if idx == -1:
                spans.append(ft.TextSpan(
                    text[i:],
                    ft.TextStyle(color="white", size=14),
                ))
                break
            if idx > i:
                spans.append(ft.TextSpan(
                    text[i:idx],
                    ft.TextStyle(color="white", size=14),
                ))
            spans.append(ft.TextSpan(
                text[idx:idx + len(query)],
                ft.TextStyle(
                    color="#000000", size=14,
                    bgcolor="#FFD740",
                    weight=ft.FontWeight.BOLD,
                ),
            ))
            i = idx + len(query)
        return spans

    spans = _make_search_spans(content, search_query)
    if spans:
        text_widget = ft.Text(spans=spans, selectable=True)
    elif _has_block_markdown(content):
        # Headings, lists, quotes, tables and fences need a real Markdown
        # renderer; the span parser only handles inline bold/italic/code.
        text_widget = ft.Markdown(
            content,
            selectable=True,
            extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
        )
    else:
        text_widget = ft.Text(
            spans=_parse_markdown_spans(content, base_size=14),
            size=14,
            color="white",
            selectable=True,
        )

    return ft.Container(
        content=ft.Column([
            text_widget,
            ft.Text(
                _word_count_label(content),
                size=10,
                italic=True,
                color="rgba(255,255,255,0.18)",
                text_align=ft.TextAlign.RIGHT,
            ),
        ], spacing=4),
        padding=ft.Padding(0, 4, 0, 4),
    )


_BLOCK_MARKDOWN = re.compile(r"^(#{1,6}\s|[-*+]\s|>\s?|\d+[.)]\s|```|\|.+\|)", re.MULTILINE)


def _has_block_markdown(content: str) -> bool:
    """True if the text has headings, list items, quotes, code fences or table rows."""
    return bool(_BLOCK_MARKDOWN.search(content or ""))


# ── Code ──────────────────────────────────────────────────────────────────────

def _view_code(content: str, meta: dict, page: ft.Page, bid: str = "") -> ft.Control:
    lang = meta.get("language", "")

    def _copy_code(e):
        copy_to_clipboard(page, content)
        show_snackbar(page, "Code copied", bgcolor="#151B25", duration=2000)

    code_box = ft.Container(
        content=ft.Column([
            ft.Row([
                ft.Text(lang or "code", size=10, color=TEXT_DIM),
                ft.Container(expand=True),
                ft.IconButton(
                    icon=ft.Icons.CONTENT_COPY_ROUNDED,
                    icon_size=14,
                    icon_color=TEXT_DIM,
                    tooltip="Copy code",
                    on_click=_copy_code,
                ),
            ]),
            ft.Text(content, selectable=True, size=13, color="#A9DC76"),
        ], spacing=4),
        bgcolor="#0D1117",
        border_radius=8,
        padding=12,
        border=ft.Border(
            top=ft.BorderSide(1, "rgba(255,255,255,0.1)"),
            right=ft.BorderSide(1, "rgba(255,255,255,0.1)"),
            bottom=ft.BorderSide(1, "rgba(255,255,255,0.1)"),
            left=ft.BorderSide(1, "rgba(255,255,255,0.1)"),
        ),
    )

    children: list[ft.Control] = [code_box]

    saved = load_saved_output(bid) if bid else None
    if saved is not None:
        output_items: list[ft.Control] = [
            ft.Text("Output:", size=10, color=TEXT_DIM),
            ft.Text(
                saved["output"],
                size=12, color="#A9DC76",
                selectable=True,
            ),
        ]
        if saved["has_plot"] and os.path.isfile(saved["plot_path"]):
            output_items.append(ft.Image(
                src=saved["plot_path"],
                fit="contain", border_radius=6,
                height=300,
            ))
        children.append(ft.Container(
            content=ft.Column(output_items, spacing=6),
            bgcolor="#0a1a0a", border_radius=6, padding=10,
            border=ft.Border(
                top=ft.BorderSide(1, "#3069F0AE"),
                right=ft.BorderSide(1, "#3069F0AE"),
                bottom=ft.BorderSide(1, "#3069F0AE"),
                left=ft.BorderSide(1, "#3069F0AE"),
            ),
        ))

    return ft.Column(children, spacing=8)


# ── Attachment ────────────────────────────────────────────────────────────────

def _view_attachment(content: str, meta: dict) -> ft.Control:
    if not content:
        return ft.Text(
            "[No file attached]", color="#FF4B4B", size=12, italic=True
        )

    ftype      = _detect_file_type(content)
    type_label = _file_type_label(content)
    fname      = os.path.basename(content)

    def _open_ext(e, path=content):
        _open_file_externally(path)

    if ftype == "image":
        if os.path.isfile(content):
            return ft.Container(
                content=ft.Column([
                    ft.Image(src=content, fit="contain", border_radius=8, expand=True),
                    ft.Text(
                        type_label, size=10, color=TEXT_DIM,
                        text_align=ft.TextAlign.CENTER,
                    ),
                    ft.Text(
                        meta.get("caption", ""), size=11,
                        color=TEXT_DIM, italic=True,
                        text_align=ft.TextAlign.CENTER,
                    ) if meta.get("caption") else ft.Container(),
                ], spacing=6, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.Padding(0, 8, 0, 8),
            )
        return ft.Text(
            f"[Image not found: {fname}]", color="#FF4B4B", size=12, italic=True
        )

    return ft.Container(
        content=ft.Column([
            ft.Row([
                ft.Icon(BLOCK_ICONS["attachment"], size=28, color="#69F0AE"),
                ft.Column([
                    ft.Text(
                        fname, size=13, color="white",
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                    ft.Text(type_label, size=10, color=TEXT_DIM),
                ], spacing=2, expand=True),
                ft.IconButton(
                    icon=ft.Icons.OPEN_IN_NEW_ROUNDED,
                    icon_size=16, icon_color=TEXT_DIM,
                    tooltip="Open",
                    on_click=_open_ext,
                ),
            ], spacing=10),
            ft.Text(meta.get("caption", ""), size=11, color=TEXT_DIM, italic=True)
            if meta.get("caption") else ft.Container(),
        ], spacing=4),
        bgcolor=BG_CARD2,
        border_radius=8,
        padding=12,
        border=ft.Border(
            top=ft.BorderSide(1, "#3069F0AE"),
            right=ft.BorderSide(1, "#3069F0AE"),
            bottom=ft.BorderSide(1, "#3069F0AE"),
            left=ft.BorderSide(1, "#3069F0AE"),
        ),
        on_click=_open_ext,
        ink=True,
        tooltip="Open file",
    )