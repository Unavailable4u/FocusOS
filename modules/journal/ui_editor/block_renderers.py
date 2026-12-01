"""
modules/journal/editor/block_renderers.py
──────────────────────────────────────────
Thin orchestrator — delegates to the editor sub-modules.

Public names are preserved so all existing importers keep working.
"""
from __future__ import annotations

import flet as ft

from ..data import add_block_to_entry, remove_block, move_block_up, move_block_down
from .constants import (
    BG_CARD2, ACCENT, BORDER, TEXT_DIM,
    BLOCK_ICONS, BLOCK_LABELS, BLOCK_TYPES,
)
from .view       import _render_block_view          # noqa: F401  (re-exported)
from .utils      import _open_file_externally, _open_python_path_dialog, _get_settings_label
from .edit_text  import _render_text_edit
from .edit_code  import _render_code_edit
from .edit_attachment import _render_attachment_edit


def _render_block_edit(
    block:       dict,
    page:        ft.Page,
    st:          dict,
    text_fields: dict[str, ft.TextField],
    callbacks:   dict,
) -> ft.Control:
    btype  = block.get("type", "text")
    bid    = block["id"]

    mark_dirty      = callbacks["mark_dirty"]
    rebuild         = callbacks["rebuild"]
    open_picker     = callbacks["open_picker"]
    is_collapsed    = callbacks.get("is_collapsed",    lambda b: False)
    toggle_collapse = callbacks.get("toggle_collapse", lambda b: None)

    # ── Block-level actions ───────────────────────────────────────────────────
    def _del_block(e):
        if len(st["entry"].get("blocks", [])) <= 1:
            return
        remove_block(st["entry"], bid)
        mark_dirty(); rebuild()

    def _mv_up(e):
        move_block_up(st["entry"], bid)
        mark_dirty(); rebuild()

    def _mv_dn(e):
        move_block_down(st["entry"], bid)
        mark_dirty(); rebuild()

    def _swap_blocks(dragged_id: str, target_id: str):
        if dragged_id == target_id:
            return
        blocks_list = st["entry"].get("blocks", [])
        i = next((idx for idx, b in enumerate(blocks_list) if b["id"] == dragged_id), None)
        j = next((idx for idx, b in enumerate(blocks_list) if b["id"] == target_id), None)
        if i is None or j is None:
            return
        blocks_list[i], blocks_list[j] = blocks_list[j], blocks_list[i]
        mark_dirty(); rebuild()

    def _on_drag_accept(e):
        src_control = page.get_control(e.src_id)
        src_id = getattr(src_control, "data", None)
        if src_id:
            _swap_blocks(src_id, bid)

    def _add_block_below(btype_new: str):
        if btype_new == "attachment":
            open_picker(btype_new, bid)
        else:
            add_block_to_entry(st["entry"], btype_new, "", after_id=bid)
            mark_dirty(); rebuild()

    # ── Drag handle ───────────────────────────────────────────────────────────
    drag_handle = ft.Draggable(
        group="blocks",
        content=ft.Container(
            content=ft.Text("⠿", size=14, color=TEXT_DIM),
            padding=ft.Padding(4, 2, 8, 2),
            tooltip="Drag to reorder",
        ),
        data=bid,
    )

    # ── Block toolbar ─────────────────────────────────────────────────────────
    add_menu_items = [
        ft.PopupMenuItem(
            content=ft.Row([
                ft.Icon(BLOCK_ICONS[bt], size=15, color=ACCENT),
                ft.Text(BLOCK_LABELS[bt], color="white", size=13),
            ], spacing=8, tight=True),
            on_click=lambda e, bt=bt: _add_block_below(bt),
        )
        for bt in BLOCK_TYPES
    ]

    _collapsed = is_collapsed(bid)

    collapse_btn = ft.IconButton(
        icon=(
            ft.Icons.CHEVRON_RIGHT_ROUNDED if _collapsed
            else ft.Icons.EXPAND_MORE_ROUNDED
        ),
        icon_size=14, icon_color=TEXT_DIM,
        tooltip="Expand" if _collapsed else "Collapse",
        on_click=lambda e, b=bid: toggle_collapse(b),
    )

    block_toolbar = ft.Row([
        collapse_btn,
        drag_handle,
        ft.Container(
            content=ft.Text(BLOCK_LABELS.get(btype, btype), size=9, color=TEXT_DIM),
            bgcolor="rgba(255,255,255,0.04)",
            border_radius=4,
            padding=ft.Padding(6, 2, 6, 2),
        ),
        ft.Container(expand=True),
        ft.IconButton(ft.Icons.ARROW_UPWARD_ROUNDED,   icon_size=14, icon_color=TEXT_DIM, tooltip="Move block up",   on_click=_mv_up),
        ft.IconButton(ft.Icons.ARROW_DOWNWARD_ROUNDED, icon_size=14, icon_color=TEXT_DIM, tooltip="Move block down", on_click=_mv_dn),
        ft.PopupMenuButton(
            icon=ft.Icons.ADD_CIRCLE_OUTLINE_ROUNDED,
            icon_size=16, icon_color=ACCENT,
            tooltip="Add block below",
            items=add_menu_items,
        ),
        ft.IconButton(ft.Icons.DELETE_OUTLINE_ROUNDED, icon_size=14, icon_color="#60FF4B4B", tooltip="Delete block", on_click=_del_block),
    ], spacing=0)

    # ── Collapsed view ────────────────────────────────────────────────────────
    if _collapsed:
        _preview_raw  = block.get("content", "")
        _preview_text = _preview_raw[:80].replace("\n", " ") + ("…" if len(_preview_raw) > 80 else "")
        collapsed_container = ft.Container(
            content=ft.Column([
                block_toolbar,
                ft.Text(_preview_text, size=12, color="rgba(255,255,255,0.3)", italic=True),
            ], spacing=4),
            bgcolor="#00131923",
            border=ft.Border(
                top=ft.BorderSide(1, "rgba(255,255,255,0.06)"),
                right=ft.BorderSide(1, "rgba(255,255,255,0.06)"),
                bottom=ft.BorderSide(1, "rgba(255,255,255,0.06)"),
                left=ft.BorderSide(1, "rgba(255,255,255,0.06)"),
            ),
            border_radius=10,
            padding=ft.Padding(10, 6, 10, 6),
        )
        return ft.DragTarget(group="blocks", content=collapsed_container, on_accept=_on_drag_accept)

    # ── Delegate to the right content editor ──────────────────────────────────
    if btype in ("text", "markdown"):
        editor = _render_text_edit(block, st, text_fields, mark_dirty)
    elif btype == "code":
        editor = _render_code_edit(block, page, st,
                                   mark_dirty=mark_dirty, rebuild=rebuild)
    elif btype == "attachment":
        # C8: this used to pass ``st`` as well, so mark_dirty arrived twice
        # (TypeError) and no entry containing an attachment could be edited.
        editor = _render_attachment_edit(block, mark_dirty=mark_dirty,
                                         open_picker=open_picker)
    else:
        editor = ft.Text(f"[Unknown block type: {btype}]", color="#FF4B4B", size=11)

    # ── Wrap in DragTarget container ──────────────────────────────────────────
    block_container = ft.Container(
        content=ft.Column([block_toolbar, editor], spacing=6),
        bgcolor="#00131923",
        border=ft.Border(
            top=ft.BorderSide(1, "rgba(255,255,255,0.06)"),
            right=ft.BorderSide(1, "rgba(255,255,255,0.06)"),
            bottom=ft.BorderSide(1, "rgba(255,255,255,0.06)"),
            left=ft.BorderSide(1, "rgba(255,255,255,0.06)"),
        ),
        border_radius=10,
        padding=ft.Padding(10, 8, 10, 8),
    )
    return ft.DragTarget(group="blocks", content=block_container, on_accept=_on_drag_accept)