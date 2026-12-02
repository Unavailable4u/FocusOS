"""
modules/journal/editor/page.py
───────────────────────────────
Main entry point for the journal entry editor / viewer.

Public surface
──────────────
    build_editor_page(page, entry, initial_edit_mode, on_back) → ft.Control

Responsibilities kept here (everything else delegated to sibling modules)
──────────────────────────────────────────────────────────────────────────
* Own the *st* state dict and pass it into every sub-builder.
* _mark_dirty() / _save() / _switch_mode() lifecycle helpers.
* _rebuild_body() — reassembles body_col from header + blocks + toolbar rows.
* _open_file_picker_for_block() — bridges flet file-picker into block edits.
* Navigation bar construction.
"""
from __future__ import annotations
import asyncio
import logging
import os
from typing import Callable

import flet as ft

from ..data import (
    save_entry, get_display_title,
    add_block_to_entry,
    mood_word, mood_emoji,
)
from .. import autosave
from ..attachments import copy_into_journal, prune_unreferenced
from ...file_dialogs import pick_open_file, pick_save_path
from ...flet_compat import scroll_to_key, show_snackbar
from .constants import ACCENT, BG_CARD2, BORDER, TEXT_DIM, _detect_file_type
from .header import _build_header
from .toolbar import _build_format_toolbar, _build_outline_panel
from .block_renderers import _render_block_view, _render_block_edit

log = logging.getLogger("focusos.journal")

_BIG_FILE_BYTES = 20 * 1024 * 1024    # say so when a copy may take a moment


def build_editor_page(
    page:              ft.Page,
    entry:             dict,
    initial_edit_mode: bool,
    on_back:           Callable,
) -> ft.Control:
    """
    Return the full editor / viewer page for one journal entry.

    Parameters
    ----------
    page              : ft.Page
    entry             : dict  — new-format entry (from data.py)
    initial_edit_mode : bool  — True = open directly in edit mode
    on_back           : callable() — navigates back to the folder list
    """

    # ── Mutable editor state ──────────────────────────────────────────────────
    # st is the single source of truth passed into every sub-builder.
    # The two private keys _rebuild and _mark_dirty let toolbar.py trigger
    # these without a circular import.
    st: dict = {
        "edit_mode":      initial_edit_mode,
        "entry":          entry,
        "dirty":          False,
        "font_size":      14,
        "active_bid":     None,
        "collapsed":      {},    # bid -> bool; reset whenever entry changes
        "search_query":   "",
        "search_visible": False,
        "outline_visible": False,
        "_build":         0,     # bumped on every rebuild, see _rebuild_body
        # Back-references injected after the helpers are defined (see below).
        "_rebuild":       None,
        "_mark_dirty":    None,
    }

    # Registry of live text fields keyed by block id.
    text_fields: dict[str, ft.TextField] = {}

    # Persistent body column — only its .controls list is replaced on rebuild.
    body_col = ft.Column(spacing=12, expand=True, scroll=ft.ScrollMode.ALWAYS)

    # Persistent layout row — holds [body_col] or [body_col, outline_panel].
    # Its .controls list is replaced on every rebuild so Flet keeps one node.
    _layout_row = ft.Row(
        [body_col],
        spacing=12,
        expand=True,
        vertical_alignment=ft.CrossAxisAlignment.START,
    )

    # Status labels in the nav bar.
    mode_label = ft.Text("", size=11, color=TEXT_DIM)
    save_label = ft.Text("", size=11, color="#69F0AE")

    # ── Lifecycle helpers ─────────────────────────────────────────────────────
    def _mark_dirty() -> None:
        st["dirty"]      = True
        save_label.value = "● unsaved changes"
        try:
            save_label.update()
        except Exception:
            log.debug("_mark_dirty: save_label.update() failed", exc_info=True)

    def _save(e=None) -> None:
        save_entry(st["entry"])
        st["dirty"]      = False
        try:
            prune_unreferenced(st["entry"])   # copies of removed attachments
        except Exception:  # noqa: BLE001 - housekeeping must never block a save
            log.exception("Could not clean up unused attachment copies")
        save_label.value = "✓ Saved"
        try:
            save_label.update()
        except Exception:
            log.debug("_save: save_label.update() failed", exc_info=True)

    def _switch_mode(edit: bool) -> None:
        st["edit_mode"]  = edit
        mode_label.value = "Edit Mode" if edit else "View Mode"
        try:
            mode_label.update()
        except Exception:
            log.debug("_switch_mode: mode_label.update() failed", exc_info=True)
        _rebuild_body()

    # Inject back-references into st so toolbar.py can call them via st keys.
    st["_mark_dirty"] = _mark_dirty

    # ── File picker for attachment blocks ─────────────────────────────────────
    def _open_file_picker_for_block(
        btype:        str,
        after_id,            # str | None
        existing_bid: str | None = None,
    ) -> None:
        async def _attach(path: str) -> None:
            stored = path
            try:
                if os.path.getsize(path) > _BIG_FILE_BYTES:
                    _snack("Copying the file into your journal…")
                # Off the UI thread: copying a big video must not freeze the app.
                stored = await asyncio.to_thread(copy_into_journal, path, st["entry"]["id"])
            except OSError as ex:
                log.warning("Could not copy %s into the journal: %s", path, ex)
                _snack("Could not copy the file, so the entry links to the original "
                       f"instead ({ex.strerror or ex}).", "#FFB74D")

            if existing_bid:
                for b in st["entry"].get("blocks", []):
                    if b["id"] == existing_bid:
                        b["content"] = stored
                        break
                else:
                    return
            else:
                add_block_to_entry(st["entry"], btype, stored, after_id=after_id)
            _mark_dirty()
            _rebuild_body()

        def on_result(path: str) -> None:
            if path:
                page.run_task(_attach, path)

        pick_open_file(page, on_result=on_result, allowed_extensions=None)

    # ── Collapse helpers ──────────────────────────────────────────────────────
    def _is_collapsed(bid: str) -> bool:
        return st["collapsed"].get(bid, False)

    def _toggle_collapse(bid: str) -> None:
        st["collapsed"][bid] = not st["collapsed"].get(bid, False)
        _rebuild_body()

    # ── callbacks dict passed to block_renderers ──────────────────────────────
    callbacks: dict = {
        "mark_dirty":       _mark_dirty,
        "rebuild":          lambda: _rebuild_body(),
        "open_picker":      _open_file_picker_for_block,
        "is_collapsed":     _is_collapsed,
        "toggle_collapse":  _toggle_collapse,
    }

    # ── Body rebuild ──────────────────────────────────────────────────────────
    def _rebuild_body() -> None:
        text_fields.clear()
        # Block wrappers get a key so the outline can scroll to them.  The key
        # must be new on every rebuild: Flet 0.85 treats a control whose key
        # matches one from the previous build as "frozen", and everything inside
        # it (text fields, the Run button, language dropdown) then raises
        # "Frozen controls cannot be updated" on its next change.
        st["_build"] += 1
        build = st["_build"]
        controls: list[ft.Control] = []

        # ── Search bar (view mode only) ───────────────────────────────────────
        if not st["edit_mode"] and st["search_visible"]:
            query = st["search_query"]
            match_count = sum(
                block.get("content", "").lower().count(query.lower())
                for block in st["entry"].get("blocks", [])
                if block.get("type") in ("text", "markdown") and query
            )
            count_color = (
                "#FF4B4B"
                if match_count == 0 and query
                else TEXT_DIM
            )
            search_bar = ft.Container(
                content=ft.Row([
                    ft.TextField(
                        value=query,
                        hint_text="Search in entry…",
                        bgcolor=BG_CARD2,
                        color="white",
                        border_color=ACCENT,
                        border_radius=8,
                        text_size=13,
                        height=38,
                        expand=True,
                        prefix_icon=ft.Icons.SEARCH_ROUNDED,
                        content_padding=ft.Padding(10, 0, 10, 0),
                        on_change=lambda e: (
                            st.update({"search_query": e.control.value}),
                            _rebuild_body(),
                        ),
                        autofocus=True,
                    ),
                    ft.Text(
                        f"{match_count} matches" if query else "",
                        size=11,
                        color=count_color,
                    ),
                ], spacing=10),
                padding=ft.Padding(0, 0, 0, 8),
            )
            controls.append(search_bar)

        controls.append(_build_header(st, page, _rebuild_body, _mark_dirty))
        controls.append(ft.Divider(height=16, color=BORDER))

        if st["edit_mode"]:
            controls.append(_build_format_toolbar(st, text_fields, page))
            controls.append(ft.Container(height=4))

        blocks = st["entry"].get("blocks", [])
        for i, block in enumerate(blocks):
            if st["edit_mode"]:
                rendered = _render_block_edit(block, page, st, text_fields, callbacks)
            else:
                rendered = _render_block_view(block, page, st)
            # Wrap in a keyed Container so body_col.scroll_to() can find it.
            controls.append(ft.Container(content=rendered, key=f"block_{build}_{i}"))

        body_col.controls = controls
        try:
            body_col.update()
        except Exception:
            log.debug("_rebuild_body: body_col.update() failed", exc_info=True)

        # ── Rebuild the outer layout if the outline panel is toggled ──────────
        def _scroll_to_block(idx: int) -> None:
            scroll_to_key(body_col, f"block_{build}_{idx}", duration=300)

        if st["outline_visible"]:
            _layout_row.controls = [
                ft.Container(content=body_col, expand=True),
                _build_outline_panel(blocks, _scroll_to_block),
            ]
        else:
            _layout_row.controls = [body_col]

        try:
            _layout_row.update()
        except Exception:
            log.debug("_rebuild_body: _layout_row.update() failed", exc_info=True)

    # Inject _rebuild now that the function is defined.
    st["_rebuild"] = _rebuild_body

    # ── Snackbar helper ───────────────────────────────────────────────────────
    def _snack(msg: str, color: str = "white") -> None:
        show_snackbar(page, msg, bgcolor=BG_CARD2, color=color)
        try:
            page.update()
        except Exception:
            log.debug("_snack: page.update() failed", exc_info=True)

    # ── Export entry as Markdown ──────────────────────────────────────────────
    def _export_entry(e=None) -> None:
        entry = st["entry"]
        lines: list[str] = []

        title = entry.get("title") or entry.get("date", "Entry")
        lines.append(f"# {title}\n")
        lines.append(f"**Date:** {entry.get('date', '')}  ")
        lines.append(
            f"**Mood:** {mood_word(entry.get('mood', 3))} "
            f"{mood_emoji(entry.get('mood', 3))}  "
        )
        cats = entry.get("categories", [])
        if cats:
            lines.append(f"**Categories:** {', '.join(cats)}  ")
        lines.append("\n---\n")

        for block in entry.get("blocks", []):
            btype   = block.get("type", "text")
            content = block.get("content", "")
            meta    = block.get("meta", {})

            if btype in ("text", "markdown"):
                lines.append(content + "\n")
            elif btype == "code":
                lang = meta.get("language", "")
                lines.append(f"```{lang}\n{content}\n```\n")
            elif btype == "attachment":
                fname   = os.path.basename(content)
                caption = meta.get("caption", "")
                ftype   = _detect_file_type(content)
                if ftype == "image":
                    lines.append(f"![{caption or fname}]({content})\n")
                else:
                    lines.append(
                        f"[{fname}]({content})"
                        + (f" — {caption}" if caption else "")
                        + "\n"
                    )

        md_text   = "\n".join(lines)
        suggested = title.replace(" ", "_").replace("/", "_") + ".md"

        def _on_path(path: str) -> None:
            if not path:
                return
            final = path if path.endswith(".md") else path + ".md"
            try:
                with open(final, "w", encoding="utf-8") as f:
                    f.write(md_text)
                _snack("Exported: " + os.path.basename(final), "#69F0AE")
            except Exception as ex:
                _snack(f"Export failed: {ex}", "#FF4B4B")

        pick_save_path(page, on_result=_on_path, suggested_name=suggested)

    # ── Navigation bar ────────────────────────────────────────────────────────
    edit_toggle_btn = ft.IconButton(
        icon=(
            ft.Icons.EDIT_ROUNDED
            if not initial_edit_mode
            else ft.Icons.VISIBILITY_ROUNDED
        ),
        icon_color=ACCENT,
        icon_size=20,
        tooltip=(
            "Switch to edit mode"
            if not initial_edit_mode
            else "Switch to view mode"
        ),
    )

    def _toggle_mode(e) -> None:
        new_edit = not st["edit_mode"]
        _switch_mode(new_edit)
        edit_toggle_btn.icon = (
            ft.Icons.VISIBILITY_ROUNDED if new_edit else ft.Icons.EDIT_ROUNDED
        )
        edit_toggle_btn.tooltip = (
            "Switch to view mode" if new_edit else "Switch to edit mode"
        )
        edit_toggle_btn.update()

    edit_toggle_btn.on_click = _toggle_mode

    save_btn = ft.ElevatedButton(
        "Save",
        icon=ft.Icons.SAVE_ROUNDED,
        bgcolor=ACCENT,
        color="#000000",
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=8)),
        on_click=_save,
    )

    def _flush_if_dirty() -> bool:
        """Save unsaved edits; used when the user leaves by any route but Back."""
        if not st["dirty"]:
            return False
        _save()
        return True

    autosave.register(_flush_if_dirty)

    def _back_clicked(e) -> None:
        _flush_if_dirty()
        autosave.unregister(_flush_if_dirty)
        on_back()

    search_toggle_btn = ft.IconButton(
        icon=ft.Icons.SEARCH_ROUNDED,
        icon_color=ACCENT,
        icon_size=20,
        tooltip="Search in entry",
        on_click=lambda e: (
            st.update({
                "search_visible": not st["search_visible"],
                "search_query":   "",
            }),
            _rebuild_body(),
        ),
    )

    nav_bar = ft.Container(
        content=ft.Row(
            [
                ft.IconButton(
                    icon=ft.Icons.ARROW_BACK_ROUNDED,
                    icon_color=ACCENT,
                    icon_size=22,
                    tooltip="Back to journal list",
                    on_click=_back_clicked,
                ),
                ft.Text(
                    get_display_title(st["entry"]),
                    size=14, color="white",
                    weight=ft.FontWeight.W_600,
                    expand=True,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
                mode_label,
                save_label,
                search_toggle_btn,
                ft.IconButton(
                    icon=ft.Icons.DOWNLOAD_ROUNDED,
                    icon_color=TEXT_DIM,
                    icon_size=18,
                    tooltip="Export as Markdown",
                    on_click=_export_entry,
                ),
                ft.IconButton(
                    icon=ft.Icons.FORMAT_LIST_BULLETED_ROUNDED,
                    icon_color=TEXT_DIM,
                    icon_size=18,
                    tooltip="Toggle outline",
                    on_click=lambda e: (
                        st.update({"outline_visible": not st["outline_visible"]}),
                        _rebuild_body(),
                    ),
                ),
                edit_toggle_btn,
                save_btn,
            ],
            spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        bgcolor=BG_CARD2,
        padding=ft.Padding(8, 8, 8, 8),
        border=ft.Border(bottom=ft.BorderSide(1, BORDER)),
    )

    # ── Initial render ────────────────────────────────────────────────────────
    _switch_mode(initial_edit_mode)

    return ft.Column([
        nav_bar,
        ft.Container(
            content=_layout_row,
            expand=True,
            padding=ft.Padding(24, 16, 24, 24),
        ),
    ], expand=True, spacing=0)