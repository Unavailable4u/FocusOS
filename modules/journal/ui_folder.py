"""
modules/journal/ui_folder.py
────────────────────────────
The journal folder list — the landing page of the Journal tab.
Shows all entries as cards with search, filter, and a New Entry button.

DELETE BUG — ROOT CAUSE AND FIX
─────────────────────────────────
The original _confirm_delete used a helper called _card_matches_id() that
walked card.content.controls (a ft.Column child list) looking for a
del_confirm ft.Row whose .data attribute matched the target entry_id.

That heuristic broke silently for two reasons:

  1. The child list position of del_confirm is not fixed — a card with no
     categories omits one ft.Container(), shifting every subsequent child
     down by one index.  The walk could land on the wrong child and return
     False for every card.

  2. Flet does not guarantee that .data on a child control round-trips
     through the widget tree after the first page.update(); it is a
     user-land attribute that can be None if the control was rebuilt.

Fix: _entry_card() now sets card.data = entry_id directly on the outermost
ft.Container, and _confirm_delete() filters with:

    cards_column.controls = [
        c for c in cards_column.controls
        if getattr(c, "data", None) != entry_id
    ]

This is a single reliable attribute lookup with no child traversal.

data.py note
────────────
delete_entry() in data.py was already correct: it calls dm.load_data(),
filters the list by "id", calls dm.save_data() only when something was
removed, and returns a bool.  No changes to storage logic were needed.
"""
from __future__ import annotations
import logging
import flet as ft
from ..color_utils import with_alpha
from ..flet_compat import show_dialog, show_snackbar
from datetime import datetime, timedelta, date as date_type
from typing import Callable

from .data import (
    delete_entry, search_entries, get_display_title, get_preview_text,
    load_categories, load_all_entries, mood_emoji, mood_word, mood_color,
)
from .templates import entries_on_this_day, template_choices

log = logging.getLogger("focusos.journal")

# ── Color constants ───────────────────────────────────────────────────────────
BG_PAGE   = "#0B0E14"
BG_CARD   = "#111722"
BG_CARD2  = "#151B25"
ACCENT    = "#00FFFF"
BORDER    = "rgba(255,255,255,0.08)"
TEXT_DIM  = "#8E9AA6"

_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def build_folder_page(
    page: ft.Page,
    on_open_entry: Callable[[str, bool], None],   # (entry_id, edit_mode)
    on_new_entry:  Callable[..., None],            # (template_key: str | None = None)
) -> ft.Control:
    """
    Returns the folder list view.

    Parameters
    ----------
    on_open_entry : callable(entry_id: str, edit_mode: bool)
        Called when user clicks a card (edit_mode=False) or the edit icon (True).
    on_new_entry : callable(template: str | None = None)
        Called when user clicks "+ New Entry" (no argument) or picks a template.
    """

    # ── State ─────────────────────────────────────────────────────────────────
    state = {
        "query":             "",
        "category":          "",
        "date_filter": {
            "mode":      "all",
            "from_date": None,
            "to_date":   None,
        },
        "confirm_delete_id": None,
    }

    # ── Helpers: compute date bounds from filter state ────────────────────────
    def _resolve_date_bounds() -> tuple[str, str]:
        f     = state["date_filter"]
        mode  = f["mode"]
        today = datetime.now().date()

        if mode == "today":
            s = today.strftime("%Y-%m-%d")
            return s, s
        if mode == "week":
            monday = today - timedelta(days=today.weekday())
            return monday.strftime("%Y-%m-%d"), today.strftime("%Y-%m-%d")
        if mode == "month":
            return today.strftime("%Y-%m-01"), today.strftime("%Y-%m-%d")
        if mode == "year":
            return today.strftime("%Y-01-01"), today.strftime("%Y-%m-%d")
        if mode in ("custom", "month_jump"):
            fd = f["from_date"]
            td = f["to_date"]
            return (
                fd.strftime("%Y-%m-%d") if fd else "",
                td.strftime("%Y-%m-%d") if td else "",
            )
        return "", ""   # "all"

    # ── Active-filter label ───────────────────────────────────────────────────
    def _filter_label() -> str:
        f    = state["date_filter"]
        mode = f["mode"]
        if mode == "all":    return "All Time"
        if mode == "today":  return "Today"
        if mode == "week":   return "This Week"
        if mode == "month":  return "This Month"
        if mode == "year":   return "This Year"
        if mode in ("custom", "month_jump"):
            fd = f["from_date"]
            td = f["to_date"]
            try:
                from_s = fd.strftime("%b %-d") if fd else "…"
            except ValueError:
                from_s = fd.strftime("%b %d").lstrip("0") if fd else "…"
            try:
                to_s   = td.strftime("%b %-d") if td else "…"
            except ValueError:
                to_s   = td.strftime("%b %d").lstrip("0") if td else "…"
            return f"{from_s} – {to_s}"
        return ""

    # ── Active filter indicator widget ────────────────────────────────────────
    filter_label_text = ft.Text("", size=11, color=ACCENT, italic=True)
    filter_bar        = ft.Row(
        [ft.Icon(ft.Icons.FILTER_ALT_ROUNDED, size=13, color=ACCENT),
         filter_label_text],
        spacing=4,
        visible=False,
    )

    def _update_filter_bar():
        lbl   = _filter_label()
        is_all = state["date_filter"]["mode"] == "all"
        filter_label_text.value = lbl
        filter_bar.visible = not is_all
        try:
            filter_label_text.update()
            filter_bar.update()
        except Exception:
            log.debug("_update_filter_bar: filter_label_text.update() failed", exc_info=True)

    # ── Custom-range dialog ───────────────────────────────────────────────────
    def _open_custom_range_dialog():
        err_text = ft.Text("", size=11, color="#FF4B4B")

        from_field = ft.TextField(
            label="From (YYYY-MM-DD)",
            label_style=ft.TextStyle(color=TEXT_DIM, size=11),
            hint_text="e.g. 2024-01-01",
            hint_style=ft.TextStyle(color="rgba(255,255,255,0.2)", size=12),
            border_color=BORDER, focused_border_color=ACCENT,
            bgcolor=BG_CARD2, color="white",
            text_size=13, border_radius=6,
            content_padding=ft.Padding(10, 8, 10, 8),
        )
        to_field = ft.TextField(
            label="To (YYYY-MM-DD)",
            label_style=ft.TextStyle(color=TEXT_DIM, size=11),
            hint_text="e.g. 2024-12-31",
            hint_style=ft.TextStyle(color="rgba(255,255,255,0.2)", size=12),
            border_color=BORDER, focused_border_color=ACCENT,
            bgcolor=BG_CARD2, color="white",
            text_size=13, border_radius=6,
            content_padding=ft.Padding(10, 8, 10, 8),
        )

        dlg_ref: list[ft.AlertDialog] = []

        def _close_dlg():
            if dlg_ref:
                dlg_ref[0].open = False
                try: page.update()
                except Exception:
                    log.debug("_close_dlg: page.update() failed", exc_info=True)

        def _confirm(e):
            from_raw = (from_field.value or "").strip()
            to_raw   = (to_field.value   or "").strip()
            try:
                fd = datetime.strptime(from_raw, "%Y-%m-%d").date() if from_raw else None
                td = datetime.strptime(to_raw,   "%Y-%m-%d").date() if to_raw   else None
            except ValueError:
                err_text.value = "Invalid date — use YYYY-MM-DD format."
                try: err_text.update()
                except Exception:
                    log.debug("_confirm: err_text.update() failed", exc_info=True)
                return
            if fd and td and fd > td:
                err_text.value = "'From' date must not be after 'To' date."
                try: err_text.update()
                except Exception:
                    log.debug("_confirm: err_text.update() failed", exc_info=True)
                return
            state["date_filter"] = {"mode": "custom", "from_date": fd, "to_date": td}
            date_range_dd.value = "custom"
            try: date_range_dd.update()
            except Exception:
                log.debug("_confirm: date_range_dd.update() failed", exc_info=True)
            _close_dlg()
            _update_filter_bar()
            _refresh_month_bar()
            _reload_cards()

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Custom Date Range", color="white", size=14,
                          weight=ft.FontWeight.W_600),
            bgcolor=BG_CARD,
            content=ft.Container(
                content=ft.Column([from_field, to_field, err_text],
                                  spacing=10, tight=True),
                width=340,
            ),
            actions=[
                ft.TextButton("Cancel",
                              style=ft.ButtonStyle(color=TEXT_DIM),
                              on_click=lambda e: _close_dlg()),
                ft.ElevatedButton(
                    "Apply",
                    bgcolor=ACCENT, color="#000000",
                    style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=8)),
                    on_click=_confirm,
                ),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        dlg_ref.append(dlg)
        show_dialog(page, dlg)

    # ── Date-range dropdown ───────────────────────────────────────────────────
    date_range_dd = ft.Dropdown(
        value="all",
        options=[
            ft.dropdown.Option("all",    "All Time"),
            ft.dropdown.Option("today",  "Today"),
            ft.dropdown.Option("week",   "This Week"),
            ft.dropdown.Option("month",  "This Month"),
            ft.dropdown.Option("year",   "This Year"),
            ft.dropdown.Option("custom", "Custom Range…"),
        ],
        border_color=BORDER,
        bgcolor=BG_CARD2,
        color="white",
        text_size=12,
        width=155,
        height=40,
        content_padding=ft.Padding(10, 0, 0, 0),
    )

    def _on_date_range_change(e):
        val = date_range_dd.value or "all"
        if val == "custom":
            _open_custom_range_dialog()
            return
        state["date_filter"] = {"mode": val, "from_date": None, "to_date": None}
        _update_filter_bar()
        _refresh_month_bar()
        _reload_cards()

    date_range_dd.on_select = _on_date_range_change

    # ── Month-jump bar ────────────────────────────────────────────────────────
    month_bar = ft.Row(spacing=4, scroll=ft.ScrollMode.AUTO)
    _current_month = datetime.now().month

    def _refresh_month_bar():
        now  = datetime.now()
        year = now.year
        f    = state["date_filter"]

        active_month: int | None = None
        if f["mode"] == "month_jump":
            fd = f.get("from_date")
            if fd:
                active_month = fd.month

        chips = []
        for m in range(1, 13):
            is_current = (m == _current_month)
            is_active  = (m == active_month)

            if is_active:
                bg     = with_alpha(ACCENT, 0x22)
                border = ACCENT
                color  = ACCENT
            elif is_current:
                bg     = "rgba(255,255,255,0.07)"
                border = "rgba(255,255,255,0.20)"
                color  = "white"
            else:
                bg     = "rgba(255,255,255,0.03)"
                border = BORDER
                color  = TEXT_DIM

            import calendar
            last_day = calendar.monthrange(year, m)[1]
            fd = date_type(year, m, 1)
            td = date_type(year, m, last_day)

            def _on_month_click(e, fd=fd, td=td, m=m):
                state["date_filter"] = {
                    "mode":      "month_jump",
                    "from_date": fd,
                    "to_date":   td,
                }
                date_range_dd.value = "custom"
                try: date_range_dd.update()
                except Exception:
                    log.debug("_on_month_click: date_range_dd.update() failed", exc_info=True)
                _update_filter_bar()
                _refresh_month_bar()
                _reload_cards()

            chips.append(ft.Container(
                content=ft.Text(_MONTHS[m - 1], size=11, color=color),
                bgcolor=bg,
                border=ft.Border(
                    top=ft.BorderSide(1, border),
                    right=ft.BorderSide(1, border),
                    bottom=ft.BorderSide(1, border),
                    left=ft.BorderSide(1, border),
                ),
                border_radius=6,
                padding=ft.Padding(8, 3, 8, 3),
                on_click=_on_month_click,
                ink=True,
                tooltip=f"{_MONTHS[m-1]} {year}",
            ))

        month_bar.controls = chips
        try: month_bar.update()
        except Exception:
            log.debug("_refresh_month_bar: month_bar.update() failed", exc_info=True)

    # ── Widgets declared early ────────────────────────────────────────────────
    search_field = ft.TextField(
        hint_text="Search journals…",
        hint_style=ft.TextStyle(color="rgba(255,255,255,0.25)", size=13),
        prefix_icon=ft.Icons.SEARCH_ROUNDED,
        border_color=BORDER,
        focused_border_color=ACCENT,
        bgcolor=BG_CARD2,
        color="white",
        text_size=13,
        height=42,
        border_radius=10,
        content_padding=ft.Padding(12, 0, 12, 0),
        expand=True,
    )
    cards_column = ft.Column(spacing=10, expand=True)
    result_count = ft.Text("", size=11, color=TEXT_DIM)

    # ── Category chips ────────────────────────────────────────────────────────
    category_chips_row = ft.Row(wrap=True, spacing=6, run_spacing=6)

    def _make_cat_chip(cat: str) -> ft.Container:
        selected = (state["category"] == cat)
        return ft.Container(
            content=ft.Text(cat, size=11,
                            color=ACCENT if selected else TEXT_DIM),
            bgcolor=with_alpha(ACCENT, 0x18) if selected else "rgba(255,255,255,0.04)",
            border=ft.Border(
                top=ft.BorderSide(1, ACCENT if selected else BORDER),
                right=ft.BorderSide(1, ACCENT if selected else BORDER),
                bottom=ft.BorderSide(1, ACCENT if selected else BORDER),
                left=ft.BorderSide(1, ACCENT if selected else BORDER),
            ),
            border_radius=20,
            padding=ft.Padding(10, 4, 10, 4),
            on_click=_make_cat_click(cat),
            ink=True,
        )

    def _make_cat_click(cat: str):
        def click(e):
            state["category"] = "" if state["category"] == cat else cat
            _refresh_chips()
            _reload_cards()
        return click

    def _refresh_chips():
        cats = load_categories()
        chips = [_make_cat_chip("All")]
        for c in cats:
            chips.append(_make_cat_chip(c))
        category_chips_row.controls = chips
        try: category_chips_row.update()
        except Exception:
            log.debug("_refresh_chips: category_chips_row.update() failed", exc_info=True)

    # ── Snackbar helper ───────────────────────────────────────────────────────
    def _show_snack(message: str, color: str = "#00FFFF") -> None:
        show_snackbar(page, message, bgcolor=BG_CARD2, duration=2500)

    # ── Entry card builder ────────────────────────────────────────────────────
    def _entry_card(entry: dict) -> ft.Container:
        entry_id   = entry["id"]
        title      = get_display_title(entry)
        preview    = get_preview_text(entry)
        date_str   = entry.get("date", "")
        mood_v     = int(entry.get("mood", 3))
        cats       = entry.get("categories", [])
        files      = entry.get("attachments", [])
        n_blocks   = len(entry.get("blocks", []))

        try:
            disp_date = datetime.strptime(date_str, "%Y-%m-%d").strftime("%b %d, %Y")
        except ValueError:
            disp_date = date_str

        cat_row = ft.Row(
            [ft.Container(
                content=ft.Text(c, size=9, color=ACCENT),
                bgcolor=with_alpha(ACCENT, 0x12),
                border=ft.Border(
                    top=ft.BorderSide(1, with_alpha(ACCENT, 0x30)),
                    right=ft.BorderSide(1, with_alpha(ACCENT, 0x30)),
                    bottom=ft.BorderSide(1, with_alpha(ACCENT, 0x30)),
                    left=ft.BorderSide(1, with_alpha(ACCENT, 0x30)),
                ),
                border_radius=10,
                padding=ft.Padding(6, 2, 6, 2),
            ) for c in cats[:4]],
            spacing=4, wrap=False,
        )

        meta_row_items: list[ft.Control] = [
            ft.Text(disp_date, size=11, color=TEXT_DIM),
        ]
        if n_blocks > 1:
            meta_row_items.append(
                ft.Text(f"  ·  {n_blocks} sections", size=11, color=TEXT_DIM)
            )
        if files:
            meta_row_items.append(
                ft.Text(f"  ·  📎 {len(files)}", size=11, color="#69F0AE")
            )

        del_confirm = ft.Row(
            [
                ft.Text("Delete this entry?", size=12, color="#FF4B4B", expand=True),
                ft.TextButton("Yes, delete", style=ft.ButtonStyle(color="#FF4B4B"),
                              on_click=lambda e, eid=entry_id: _confirm_delete(eid)),
                ft.TextButton("Cancel",      style=ft.ButtonStyle(color=TEXT_DIM),
                              on_click=lambda e: _cancel_delete()),
            ],
            visible=(state["confirm_delete_id"] == entry_id),
        )
        del_confirm.data = entry_id

        def _make_open_click(eid=entry_id):
            def click(e): on_open_entry(eid, False)
            return click

        def _make_edit_click(eid=entry_id):
            def click(e): on_open_entry(eid, True)
            return click

        def _make_del_click(eid=entry_id):
            def click(e):
                state["confirm_delete_id"] = eid
                _reload_cards()
            return click

        card = ft.Container(
            # entry_id is stored directly on the card so _confirm_delete can
            # remove it with a simple getattr(c, "data", None) == entry_id
            # check instead of walking the child widget tree.
            data=entry_id,
            content=ft.Column([
                ft.Row([
                    ft.Text(title, size=14, weight=ft.FontWeight.W_600,
                            color="white", expand=True,
                            overflow=ft.TextOverflow.ELLIPSIS, max_lines=1),
                    ft.Container(
                        content=ft.Text(
                            f"{mood_emoji(mood_v)} {mood_word(mood_v)}",
                            size=11, color=mood_color(mood_v),
                        ),
                        bgcolor=with_alpha(mood_color(mood_v), 0x1A),
                        border_radius=20,
                        padding=ft.Padding(8, 3, 8, 3),
                    ),
                ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                ft.Row(meta_row_items, spacing=0),
                ft.Container(height=4),
                ft.Text(preview, size=12, color=TEXT_DIM,
                        max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                ft.Container(height=4) if cats else ft.Container(),
                cat_row if cats else ft.Container(),
                ft.Divider(height=10, color=BORDER),
                ft.Row([
                    ft.TextButton(
                        "Open",
                        icon=ft.Icons.OPEN_IN_NEW_ROUNDED,
                        style=ft.ButtonStyle(color=ACCENT),
                        on_click=_make_open_click(),
                    ),
                    ft.TextButton(
                        "Edit",
                        icon=ft.Icons.EDIT_ROUNDED,
                        style=ft.ButtonStyle(color="#69F0AE"),
                        on_click=_make_edit_click(),
                    ),
                    ft.Container(expand=True),
                    ft.IconButton(
                        icon=ft.Icons.DELETE_OUTLINE_ROUNDED,
                        icon_size=18, icon_color="#40FF4B4B",
                        tooltip="Delete entry",
                        on_click=_make_del_click(),
                    ),
                ], spacing=0),
                del_confirm if state["confirm_delete_id"] == entry_id else ft.Container(),
            ], spacing=4),
            bgcolor=BG_CARD,
            border_radius=12,
            padding=16,
            border=ft.Border(
                top=ft.BorderSide(1, BORDER),
                right=ft.BorderSide(1, BORDER),
                bottom=ft.BorderSide(1, BORDER),
                left=ft.BorderSide(1, BORDER),
            ),
            on_click=_make_open_click(),
            ink=True,
        )
        return card

    # ── Delete handlers ───────────────────────────────────────────────────────
    def _confirm_delete(entry_id: str) -> None:
        """
        Called when the user taps "Yes, delete" on a card's confirmation row.

        THE FIX
        ───────
        The old code used _card_matches_id() to find the card by walking its
        Column children looking for a del_confirm Row whose .data matched.
        That walk had two failure modes:

          1. Variable child count — cards without categories omit a
             ft.Container(), shifting every subsequent sibling down one
             position.  The walker landed on the wrong child → False.

          2. Stale .data — Flet can return None for user-land attributes on
             controls that have been through a rebuild cycle.

        The fix is trivial: _entry_card() stores entry_id directly on the
        outermost ft.Container via card.data = entry_id.  The removal filter
        here is a single getattr() call that cannot go wrong.
        """
        log.debug("_confirm_delete: entry_id=%r", entry_id)

        try:
            success = delete_entry(entry_id)
        except Exception:
            log.error("delete_entry raised unexpectedly", exc_info=True)
            success = False

        state["confirm_delete_id"] = None

        if success:
            # Optimistic UI: drop the card immediately so removal feels instant.
            # card.data was set in _entry_card() — this lookup is reliable.
            cards_column.controls = [
                c for c in cards_column.controls
                if getattr(c, "data", None) != entry_id
            ]
            try:
                cards_column.update()
            except Exception:
                log.debug("_confirm_delete: cards_column.update() failed", exc_info=True)

            # Full reload so entry count, sort order, and result_count are fresh.
            _reload_cards()
            _show_snack("Entry deleted")
        else:
            _reload_cards()
            _show_snack(
                "⚠ Could not delete entry — check the console for details",
                color="#FF4B4B",
            )

    def _cancel_delete() -> None:
        state["confirm_delete_id"] = None
        _reload_cards()

    # ── Load / reload card list ───────────────────────────────────────────────
    def _reload_cards():
        date_from, date_to = _resolve_date_bounds()
        cat = "" if state["category"] == "All" else state["category"]
        entries = search_entries(
            query=state["query"],
            category=cat,
            date_from=date_from,
            date_to=date_to,
        )
        cards_column.controls = [_entry_card(e) for e in entries]
        result_count.value = (
            f"{len(entries)} entr{'y' if len(entries) == 1 else 'ies'}"
        )
        try:
            cards_column.update()
            result_count.update()
        except Exception:
            log.debug("_reload_cards: cards_column.update() failed", exc_info=True)

    # ── Search handler ────────────────────────────────────────────────────────
    def on_search_change(e):
        state["query"] = search_field.value or ""
        _reload_cards()

    search_field.on_change = on_search_change

    new_entry_btn = ft.ElevatedButton(
        "New Entry",
        icon=ft.Icons.ADD_ROUNDED,
        bgcolor=ACCENT,
        color="#000000",
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10)),
        on_click=lambda e: on_new_entry(),
    )

    # Start from a template: the same New Entry, with a title and prompts filled in.
    template_menu = ft.PopupMenuButton(
        icon=ft.Icons.ARROW_DROP_DOWN_ROUNDED,
        tooltip="Start from a template",
        items=[
            ft.PopupMenuItem(content=label, on_click=lambda e, key=key: on_new_entry(key))
            for key, label in template_choices() if key != "blank"
        ],
    )

    # "On this day": entries written on today's date in earlier years.
    def _on_this_day_card() -> ft.Control:
        found = entries_on_this_day(load_all_entries())
        if not found:
            return ft.Container(height=0)
        rows = [
            ft.TextButton(
                f"{e['date'][:4]}  ·  {e.get('title') or 'Untitled'}",
                on_click=lambda ev, entry_id=e["id"]: on_open_entry(entry_id, False),
            )
            for e in found[:4]
        ]
        return ft.Container(
            content=ft.Column(
                [ft.Text("On this day", size=12, weight=ft.FontWeight.W_600, color=ACCENT), *rows],
                spacing=0,
            ),
            bgcolor="rgba(255,255,255,0.04)", border_radius=10,
            padding=ft.Padding(12, 8, 12, 8), margin=ft.Margin(0, 0, 0, 8),
        )

    # ── Build and return layout ───────────────────────────────────────────────
    _refresh_chips()
    _refresh_month_bar()
    _reload_cards()

    header = ft.Row([
        ft.Column([
            ft.Text("📓  Journal", size=22, weight=ft.FontWeight.W_700, color=ACCENT),
            result_count,
        ], spacing=2),
        ft.Row([new_entry_btn, template_menu], spacing=0),
    ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
       vertical_alignment=ft.CrossAxisAlignment.START)

    toolbar = ft.Row([
        search_field,
        ft.Column([
            date_range_dd,
            filter_bar,
        ], spacing=3, horizontal_alignment=ft.CrossAxisAlignment.END),
    ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.START)

    month_row_label = ft.Text(
        f"{datetime.now().year}",
        size=10, color=TEXT_DIM,
    )

    return ft.Column([
        ft.Container(content=header, padding=ft.Padding(0, 0, 0, 10)),
        toolbar,
        ft.Container(height=6),
        ft.Row([month_row_label, month_bar], spacing=8,
               vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ft.Container(height=6),
        category_chips_row,
        ft.Container(height=8),
        _on_this_day_card(),
        ft.Column(
            [cards_column],
            expand=True,
            scroll=ft.ScrollMode.ALWAYS,
        ),
    ], expand=True, spacing=0)