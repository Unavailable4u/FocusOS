"""
modules/journal/editor/header.py
─────────────────────────────────
Entry header widget for both view and edit mode.

_build_header(st, page, rebuild_fn, mark_dirty_fn) → ft.Control

View mode  — title, date, mood badge, category chips (read-only).
Edit mode  — editable title field, date picker, mood selector, category
             chip grid with add/remove, orphaned-category support.

All mutable state is passed in via *st* and the callback parameters;
nothing is read from module-level globals.
"""
from __future__ import annotations
import logging
from datetime import datetime

import flet as ft
from ...color_utils import with_alpha
from ...flet_compat import show_dialog
from ...date_picker import pick_date

from .constants import (
    BG_CARD, BG_CARD2, ACCENT, BORDER, TEXT_DIM,
)
from ..data import (
    load_categories, add_category, remove_category,
    mood_emoji, mood_word, mood_color, mood_label,
)

log = logging.getLogger("focusos.journal")


def _build_header(
    st:           dict,
    page:         ft.Page,
    rebuild_fn:   callable,
    mark_dirty_fn: callable,
) -> ft.Control:
    """
    Return the header widget appropriate for the current mode in *st*.

    Parameters
    ----------
    st            : dict      — editor state (edit_mode, entry, …)
    page          : ft.Page
    rebuild_fn    : callable  — trigger a full body rebuild
    mark_dirty_fn : callable  — mark the entry as having unsaved changes
    """
    entry    = st["entry"]
    mood_v   = int(entry.get("mood", 3))
    cats     = entry.get("categories", [])
    date_str = entry.get("date", "")

    try:
        disp_date = datetime.strptime(date_str, "%Y-%m-%d").strftime("%A, %B %d %Y")
    except ValueError:
        disp_date = date_str

    # ══════════════════════════════════════════════════════════════════════════
    # VIEW MODE
    # ══════════════════════════════════════════════════════════════════════════
    if not st.get("edit_mode"):
        return ft.Column([
            ft.Text(
                entry.get("title") or disp_date,
                size=26, weight=ft.FontWeight.W_700, color="white",
            ),
            ft.Row([
                ft.Text(disp_date, size=12, color=TEXT_DIM),
                ft.Container(
                    content=ft.Text(
                        f"{mood_emoji(mood_v)} {mood_word(mood_v)}",
                        size=12, color=mood_color(mood_v),
                    ),
                    bgcolor=with_alpha(mood_color(mood_v), 0x1A),
                    border_radius=20,
                    padding=ft.Padding(8, 3, 8, 3),
                ),
            ], spacing=10),
            ft.Row(
                [
                    ft.Container(
                        content=ft.Text(c, size=10, color=ACCENT),
                        bgcolor=with_alpha(ACCENT, 0x12),
                        border=ft.Border(
                            top=ft.BorderSide(1, with_alpha(ACCENT, 0x30)),
                            right=ft.BorderSide(1, with_alpha(ACCENT, 0x30)),
                            bottom=ft.BorderSide(1, with_alpha(ACCENT, 0x30)),
                            left=ft.BorderSide(1, with_alpha(ACCENT, 0x30)),
                        ),
                        border_radius=10,
                        padding=ft.Padding(6, 2, 6, 2),
                    )
                    for c in cats
                ],
                spacing=6, wrap=True,
            ) if cats else ft.Container(),
        ], spacing=6)

    # ══════════════════════════════════════════════════════════════════════════
    # EDIT MODE
    # ══════════════════════════════════════════════════════════════════════════

    # ── Title field ───────────────────────────────────────────────────────────
    title_field = ft.TextField(
        value=entry.get("title", ""),
        hint_text="Entry title…",
        hint_style=ft.TextStyle(color="rgba(255,255,255,0.2)", size=18),
        border_color="transparent",
        focused_border_color=BORDER,
        bgcolor="transparent",
        color="white",
        text_size=22,
        border_radius=4,
        content_padding=ft.Padding(0, 4, 0, 4),
        on_change=lambda e: (
            entry.update({"title": e.control.value}),
            mark_dirty_fn(),
        ),
    )

    # ── Mood selector ─────────────────────────────────────────────────────────
    mood_btns: list[ft.Control] = []
    for i in range(1, 6):
        is_sel = (i == mood_v)
        mood_btns.append(ft.Container(
            content=ft.Text(
                mood_emoji(i),
                size=26 if is_sel else 20,
                color=mood_color(i) if is_sel else "rgba(255,255,255,0.2)",
            ),
            tooltip=mood_label(i),
            ink=True, border_radius=20, padding=4,
            on_click=lambda e, idx=i: (
                entry.update({"mood": idx}),
                mark_dirty_fn(),
                rebuild_fn(),
            ),
        ))

    mood_row_ctrl = ft.Row(
        [ft.Text("Mood:", size=12, color=TEXT_DIM)] + mood_btns,
        spacing=6,
    )

    # ── Category helpers ──────────────────────────────────────────────────────
    def _cat_toggle(cat: str) -> None:
        cats_list = entry.setdefault("categories", [])
        if cat in cats_list:
            cats_list.remove(cat)
        else:
            cats_list.append(cat)
        mark_dirty_fn()
        rebuild_fn()

    def _remove_master_cat(cat_name: str) -> None:
        remove_category(cat_name)
        rebuild_fn()

    def _open_add_category_dialog() -> None:
        name_field = ft.TextField(
            hint_text="New category name…",
            hint_style=ft.TextStyle(color="rgba(255,255,255,0.25)", size=12),
            border_color=BORDER,
            focused_border_color=ACCENT,
            bgcolor=BG_CARD2,
            color="white",
            text_size=13,
            border_radius=6,
            content_padding=ft.Padding(10, 8, 10, 8),
            autofocus=True,
        )
        dlg_ref: list[ft.AlertDialog] = []

        def _confirm(e) -> None:
            name = (name_field.value or "").strip()
            if name:
                add_category(name)
            if dlg_ref:
                dlg_ref[0].open = False
                try:
                    page.update()
                except Exception:
                    log.debug("_confirm: page.update() failed", exc_info=True)
            rebuild_fn()

        def _cancel(e) -> None:
            if dlg_ref:
                dlg_ref[0].open = False
                try:
                    page.update()
                except Exception:
                    log.debug("_cancel: page.update() failed", exc_info=True)

        name_field.on_submit = _confirm

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text(
                "Add Category", color="white", size=14,
                weight=ft.FontWeight.W_600,
            ),
            bgcolor=BG_CARD,
            content=ft.Container(content=name_field, width=320),
            actions=[
                ft.TextButton(
                    "Cancel",
                    style=ft.ButtonStyle(color=TEXT_DIM),
                    on_click=_cancel,
                ),
                ft.ElevatedButton(
                    "Add",
                    bgcolor=ACCENT, color="#000000",
                    style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=8)),
                    on_click=_confirm,
                ),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        dlg_ref.append(dlg)
        show_dialog(page, dlg)

    # ── Category chip builder ─────────────────────────────────────────────────
    def _make_chip(c: str, is_orphan: bool = False) -> ft.Control:
        selected       = c in cats
        is_sel_color   = ACCENT if selected else TEXT_DIM
        is_sel_bgcolor = with_alpha(ACCENT, 0x14) if selected else "rgba(255,255,255,0.04)"
        is_sel_border  = ACCENT if selected else BORDER

        label: ft.Control
        if is_orphan:
            label = ft.Text(
                f"{c} ⚠",
                size=10,
                color="rgba(255,255,255,0.3)" if not selected else with_alpha(ACCENT, 0x80),
                italic=True,
                tooltip="Removed from master list — still tagged on this entry",
            )
        else:
            label = ft.Text(c, size=10, color=is_sel_color)

        del_btn = ft.IconButton(
            icon=ft.Icons.CLOSE_ROUNDED,
            icon_size=10,
            icon_color="#60FF4B4B",
            tooltip=f"Remove '{c}' from master list",
            padding=ft.Padding(0, 0, 0, 0),
            on_click=lambda e, name=c: _remove_master_cat(name),
        )

        def _on_del_hover(e, btn=del_btn):
            btn.icon_color = "#FF4B4B" if e.data == "true" else "#60FF4B4B"
            try:
                btn.update()
            except Exception:
                log.debug("_on_del_hover: btn.update() failed", exc_info=True)

        del_btn.on_hover = _on_del_hover

        return ft.Container(
            content=ft.Row(
                [label, del_btn],
                spacing=0,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                tight=True,
            ),
            bgcolor=is_sel_bgcolor,
            border=ft.Border(
                top=ft.BorderSide(1, is_sel_border),
                right=ft.BorderSide(1, is_sel_border),
                bottom=ft.BorderSide(1, is_sel_border),
                left=ft.BorderSide(1, is_sel_border),
            ),
            border_radius=20,
            padding=ft.Padding(8, 2, 2, 2),
            on_click=lambda e, name=c: _cat_toggle(name),
            ink=True,
        )

    master_cats   = load_categories()
    orphaned_cats = [c for c in cats if c not in master_cats]

    cat_chips: list[ft.Control] = [
        _make_chip(c, is_orphan=False) for c in master_cats
    ]
    cat_chips += [_make_chip(c, is_orphan=True) for c in orphaned_cats]

    add_cat_btn = ft.TextButton(
        "+ New Category",
        style=ft.ButtonStyle(color=ACCENT, padding=ft.Padding(4, 2, 4, 2)),
        on_click=lambda e: _open_add_category_dialog(),
    )

    # ── Date picker ───────────────────────────────────────────────────────────
    def _set_entry_date(day) -> None:
        entry["date"] = day.strftime("%Y-%m-%d")
        mark_dirty_fn()
        rebuild_fn()

    def _open_date_picker(e) -> None:
        try:
            current = datetime.strptime(entry.get("date", ""), "%Y-%m-%d").date()
        except (TypeError, ValueError):
            current = None
        pick_date(page, _set_entry_date, current=current, help_text="Entry date")

    date_btn = ft.TextButton(
        disp_date,
        icon=ft.Icons.CALENDAR_MONTH_ROUNDED,
        style=ft.ButtonStyle(color=TEXT_DIM),
        on_click=_open_date_picker,
    )

    # ── Assemble edit header ──────────────────────────────────────────────────
    return ft.Column([
        title_field,
        ft.Container(height=4),
        date_btn,
        mood_row_ctrl,
        ft.Row(
            cat_chips + [add_cat_btn],
            wrap=True, spacing=6, run_spacing=6,
        ),
    ], spacing=6)
