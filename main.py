import flet as ft
import asyncio
from datetime import datetime
import logging
import sys
import os

# Secure runtime environment pathing parameters
ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
if ROOT_DIR not in sys.path:
    sys.path.append(ROOT_DIR)

from modules.pomodoro.pomodoro import build_pomodoro
from modules.pomodoro import controller as pomodoro_controller
from modules import color_palette
from modules import shortcuts
from modules.page_cache import PageCache
from modules.flet_compat import show_snackbar
from modules.tasks import build_tasks, check_overdue_tasks_and_notify
from modules.expenses import build_expenses
from modules.dashboard import build_dashboard
from modules.journal import build_journal, flush_unsaved as flush_journal
from modules.settings import build_settings
from modules.command_palette import PaletteAction, show_command_palette
from modules.pomodoro.history_dialog import show_history_dialog
from modules.search import Hit
from modules.glass_theme import (
    SIDEBAR,
    apply_saved_theme,
    register_themed,
    register_wallpaper_container,
    sidebar_background,
    update_background_wallpaper,
)
from modules.logging_setup import setup_logging
from modules.theme import ACCENT, BORDER, DANGER

import data_manager as dm
from modules.onboarding import show_onboarding_if_needed

log = logging.getLogger("focusos")


def main(page: ft.Page):
    import traceback
    setup_logging(dm.get_data_dir())
    page.on_error = lambda e: log.error("Flet page error: %s", e.data)

    # Bootstrap the database (creates it with the default goals shape and runs
    # the legacy migrations) before anything else touches the data layer.
    try:
        dm.initialize_db()
    except Exception:
        log.critical("Could not initialise the database; the app cannot start", exc_info=True)
        return

    # Use the glass theme the user saved last time.  Without this the app
    # always opened in the default theme until they visited Settings.
    apply_saved_theme()

    page.title            = "FocusOS - Advanced Productivity Dashboard"
    page.theme_mode       = ft.ThemeMode.DARK
    page.window.width     = 1280
    page.window.height    = 800
    page.window.resizable = True

    content_area = ft.Container(expand=True, padding=15)

    # ── Glass sidebar colour ──────────────────────────────────────────────────
    _sidebar_bg = sidebar_background()

    # ── Pomodoro toggle ref ───────────────────────────────────────────────────
    _pomodoro_toggle = {"fn": None}

    # ── Pages kept alive between tab switches (fix 09) ────────────────────────
    # Dashboard (0), Tasks (2) and Expenses (3) are the heavy pages and only
    # show saved data, so they are reused until the data changes or the day
    # rolls over. Pomodoro, Journal and Settings hold their own working state
    # and are always built fresh.
    page_cache = PageCache(keep={0, 2, 3})

    # ── Navigation core ───────────────────────────────────────────────────────
    def _navigate_to(index: int):
        """Build and display the page for *index*; update the rail highlight."""
        _leave_page()
        cached = page_cache.get(index)
        if cached is not None:
            content_area.content = cached
            content_area.update()
            return
        try:
            if index == 0:
                # Build the dashboard layout but do NOT let it self-paint yet.
                layout = build_dashboard(page)
                content_area.content = layout
                # Mount into the live page tree first.
                content_area.update()
                # Now that widgets are mounted, trigger the first paint.
                if hasattr(layout, "refresh"):
                    layout.refresh()
                color_palette.flush_color_assignments()
                page_cache.put(index, layout)    # stamped after any save the build made
                # Return early — content_area is already updated above.
                return

            elif index == 1:
                layout, toggle_fn = build_pomodoro(page)
                content_area.content = layout
                _pomodoro_toggle["fn"] = toggle_fn
            elif index == 2:
                content_area.content = build_tasks(page, on_focus_task=switch_to_pomodoro_with_task)
            elif index == 3:
                content_area.content = build_expenses(page)
            elif index == 4:
                content_area.content = build_journal(page)
            elif index == 5:
                try:
                    content_area.content = build_settings(page)
                except Exception:
                    err = traceback.format_exc()
                    log.error("Settings page failed to build:\n%s", err)
                    content_area.content = ft.Text(
                        err, color=DANGER, size=11, selectable=True
                    )

            content_area.update()
            color_palette.flush_color_assignments()
            page_cache.put(index, content_area.content)

        except Exception as exc:
            # Surface any build error as a visible message instead of silent fail
            log.error("Page %s failed to build", index, exc_info=True)
            content_area.content = ft.Text(
                f"Error loading page {index}:\n{exc}",
                color=DANGER, size=13,
            )
            content_area.update()

    # ── Task → Pomodoro deep link (P12-T1) ──────────────────────────────────
    def switch_to_pomodoro_with_task(task_title: str):
        """
        Called by the "Focus on this" button on a task tile (modules/tasks.py).
        Selects *task_title* on the Pomodoro timer, then switches to that tab
        through the same _navigate_to() path the sidebar rail uses, which keeps
        the spacebar wiring and error handling in one place.
        """
        applied = pomodoro_controller.request_task(task_title)

        sidebar_rail.selected_index = 1
        sidebar_rail.update()
        _navigate_to(1)

        if not applied:
            show_snackbar(page, f"A sprint is in progress. \"{task_title}\" is next; "
                                "press Reset to switch now.", duration=5000)

    def _leave_page():
        """Forget everything that belongs to the page about to be replaced."""
        flush_journal()                 # save an open journal entry (patch 06)
        pomodoro_controller.detach_view()
        shortcuts.release_focus()
        _pomodoro_toggle["fn"] = None

    # ── Navigation handler (rail on_change) ───────────────────────────────────
    def nav_change(e):
        _navigate_to(e.control.selected_index)

    # ── Keyboard shortcuts ────────────────────────────────────────────────────
    def on_keyboard_event(e: ft.KeyboardEvent):
        key   = e.key
        ctrl  = e.ctrl
        shift = e.shift
        alt   = e.alt

        # Ignore modified Space presses — only bare Space, and never while the
        # user is typing in a text field or answering a dialog.
        if key == " " and not ctrl and not shift and not alt:
            fn = _pomodoro_toggle.get("fn")
            if fn is not None and shortcuts.spacebar_allowed(page):
                fn()
            return

        # Bare D on the Pomodoro page logs a distraction (same guard as Space).
        if key.upper() == "D" and not ctrl and not shift and not alt:
            if _pomodoro_toggle.get("fn") is not None and shortcuts.spacebar_allowed(page):
                pomodoro_controller.get_controller().log_distraction()
            return

        # Ctrl+K → command palette
        if ctrl and not shift and not alt and key.upper() == "K":
            open_command_palette()
            return

        if not ctrl or shift or alt:
            return

        # Ctrl+1…6 → nav tabs 0…5
        if key in ("1", "2", "3", "4", "5", "6"):
            target = int(key) - 1
            sidebar_rail.selected_index = target
            sidebar_rail.update()
            _navigate_to(target)
            return

        # Ctrl+N → Tasks, or Expenses if already on Tasks
        if key.upper() == "N":
            current = sidebar_rail.selected_index
            target  = 3 if current == 2 else 2
            sidebar_rail.selected_index = target
            sidebar_rail.update()
            _navigate_to(target)
            return

    page.on_keyboard_event = on_keyboard_event

    # ── Always-on-top pin button ──────────────────────────────────────────────
    _pinned = {"value": False}

    def toggle_pin(e):
        _pinned["value"] = not _pinned["value"]
        page.window.always_on_top = _pinned["value"]
        pin_btn.icon       = (ft.Icons.PUSH_PIN_ROUNDED
                              if _pinned["value"]
                              else ft.Icons.PUSH_PIN_OUTLINED)
        pin_btn.icon_color = ACCENT if _pinned["value"] else "grey600"
        pin_btn.tooltip    = ("Unpin window" if _pinned["value"]
                              else "Pin window on top")
        page.update()

    pin_btn = ft.IconButton(
        icon=ft.Icons.PUSH_PIN_OUTLINED,
        icon_color="grey600",
        icon_size=18,
        tooltip="Pin window on top",
        on_click=toggle_pin,
    )

    sidebar_footer = ft.Container(
        content=pin_btn,
        alignment=ft.alignment.Alignment(0, 0),
        padding=ft.Padding(0, 0, 0, 8),
    )

    # ── Global search ─────────────────────────────────────────────────────────
    def open_hit(hit: Hit) -> None:
        """Take the user to the record a search hit points at."""
        _leave_page()
        if hit.kind == "task":
            page_cache.drop(2)          # a filtered view is not the page to reuse
            sidebar_rail.selected_index = 2
            content_area.content = build_tasks(page, initial_query=hit.title,
                                               on_focus_task=switch_to_pomodoro_with_task)
        elif hit.kind == "expense":
            page_cache.drop(3)
            sidebar_rail.selected_index = 3
            content_area.content = build_expenses(page, initial_query=hit.title)
        else:
            index = 4 if hit.kind == "journal" else 1
            sidebar_rail.selected_index = index
            sidebar_rail.update()
            _navigate_to(index)
            if hit.kind == "note":
                show_history_dialog(page)
            return
        content_area.update()
        sidebar_rail.update()
        page.update()

    def go_to(index: int):
        def run() -> None:
            sidebar_rail.selected_index = index
            sidebar_rail.update()
            _navigate_to(index)
        return run

    def palette_actions() -> list[PaletteAction]:
        pages = [("Dashboard", ft.Icons.DASHBOARD_ROUNDED), ("Pomodoro", ft.Icons.TIMER_ROUNDED),
                 ("Tasks", ft.Icons.CHECKLIST_ROUNDED), ("Expenses", ft.Icons.PAYMENTS_ROUNDED),
                 ("Journal", ft.Icons.BOOK_ROUNDED), ("Settings", ft.Icons.SETTINGS_ROUNDED)]
        actions = [PaletteAction(f"Go to {name}", go_to(i), icon, f"Ctrl+{i + 1}")
                   for i, (name, icon) in enumerate(pages)]

        def start_or_pause() -> None:
            pomodoro_controller.get_controller().toggle()
            go_to(1)()

        actions += [
            PaletteAction("Start or pause the timer", start_or_pause, ft.Icons.PLAY_ARROW_ROUNDED, "Space"),
            PaletteAction("Log a distraction", pomodoro_controller.get_controller().log_distraction,
                          ft.Icons.NOTIFICATIONS_PAUSED_ROUNDED, "D"),
            PaletteAction("Show session history", lambda: show_history_dialog(page), ft.Icons.HISTORY_ROUNDED),
        ]
        return actions

    def open_command_palette(initial_query: str = "") -> None:
        show_command_palette(page, palette_actions(), open_hit, initial_query)

    def global_search_submit(e):
        query = (global_search_field.value or "").strip()
        if query:
            global_search_field.value = ""
            global_search_field.update()
            open_command_palette(query)

    global_search_field = ft.TextField(
        hint_text="Search (Ctrl+K)",
        hint_style=ft.TextStyle(color="rgba(255,255,255,0.25)", size=10),
        border_color=BORDER,
        prefix_icon=ft.Icons.TRAVEL_EXPLORE_ROUNDED,
        text_size=11,
        content_padding=ft.Padding(8, 4, 8, 4),
        on_submit=global_search_submit,
    )
    shortcuts.track_focus(global_search_field)

    sidebar_search = ft.Container(
        content=ft.Column([global_search_field], spacing=2),
        padding=ft.Padding(8, 10, 8, 6),
    )

    # ── Navigation rail ───────────────────────────────────────────────────────
    sidebar_rail = ft.NavigationRail(
        selected_index=0,
        label_type=ft.NavigationRailLabelType.ALL,
        min_width=100,
        bgcolor=_sidebar_bg,
        height=420,
        destinations=[
            ft.NavigationRailDestination(
                icon=ft.Icons.DASHBOARD_ROUNDED,
                label="Dashboard",
            ),
            ft.NavigationRailDestination(
                icon=ft.Icons.SHIELD_ROUNDED,
                label="Pomodoro",
            ),
            ft.NavigationRailDestination(
                icon=ft.Icons.ASSIGNMENT_ROUNDED,
                label="Tasks",
            ),
            ft.NavigationRailDestination(
                icon=ft.Icons.ACCOUNT_BALANCE_WALLET_ROUNDED,
                label="Expenses",
            ),
            ft.NavigationRailDestination(
                icon=ft.Icons.MENU_BOOK_ROUNDED,
                label="Journal",
            ),
            ft.NavigationRailDestination(
                icon=ft.Icons.SETTINGS_ROUNDED,
                label="Settings",
            ),
        ],
        on_change=nav_change,
    )

    # ── Sidebar container ─────────────────────────────────────────────────────
    sidebar_column = ft.Container(
        content=ft.Column(
            [sidebar_search, sidebar_rail, ft.Container(expand=True), sidebar_footer],
            spacing=0,
            expand=True,
        ),
        bgcolor=_sidebar_bg,
        width=100,
    )

    # The sidebar follows the glass theme live (see Settings → Glass theme).
    register_themed(sidebar_rail, SIDEBAR)
    register_themed(sidebar_column, SIDEBAR)

    main_layout_frame = ft.Container(
        content=ft.Row(
            [
                sidebar_column,
                ft.VerticalDivider(width=1, color="rgba(255,255,255,0.05)"),
                content_area,
            ],
            expand=True,
        ),
        bgcolor=None,
        expand=True,
    )

    # Wire up the wallpaper system: this frame is the background target
    register_wallpaper_container(main_layout_frame)

    # page.add MUST come before any content_area.update() calls — the widget
    # tree must be mounted first or updates are silently dropped.
    page.add(main_layout_frame)

    # ── Floating mini-timer overlay (P12-T3) ─────────────────────────────────
    # Build the pill widget. bottom/right positioning only works inside a
    # ft.Stack, so we wrap the pill in an expand=True Stack and append that
    # to page.overlay AFTER all other overlay items (audio, pickers, etc.)
    # are added by the modules themselves — this keeps them unaffected.
    mini_timer_text = ft.Text(
        "",
        size=13,
        color=ACCENT,
        weight=ft.FontWeight.W_600,
        font_family="Courier New",
    )
    mini_timer_pill = ft.Container(
        content=mini_timer_text,
        bgcolor="rgba(17,21,29,0.88)",
        border_radius=20,
        padding=ft.Padding(16, 8, 16, 8),
        border=ft.Border(
            ft.BorderSide(1, "rgba(0,255,255,0.3)"),
            ft.BorderSide(1, "rgba(0,255,255,0.3)"),
            ft.BorderSide(1, "rgba(0,255,255,0.3)"),
            ft.BorderSide(1, "rgba(0,255,255,0.3)"),
        ),
        visible=False,
        bottom=16,
        right=16,
    )
    mini_timer_stack = ft.Stack(
        [mini_timer_pill],
        expand=True,
    )
    page.overlay.append(mini_timer_stack)

    def refresh_mini_timer():
        # Called by the Pomodoro controller's loop; redraws only on a change.
        text, visible = pomodoro_controller.get_mini_timer_text()
        if (text, visible) == (mini_timer_text.value, mini_timer_pill.visible):
            return
        mini_timer_text.value = text
        mini_timer_pill.visible = visible
        try:
            mini_timer_pill.update()
        except RuntimeError:  # not mounted yet
            pass

    pomodoro_controller.add_listener(refresh_mini_timer)

    # ── Data recovery / migration notice (fix 01) ─────────────────────────────
    # data_manager never overwrites a damaged data.json; it restores the newest
    # backup and leaves a message here. Checked every second so a recovery that
    # happens mid-session is reported too.
    def show_recovery_notice_if_any():
        notice = dm.pop_recovery_notice()
        if not notice:
            return

        def _close(e):
            page.pop_dialog()

        def _open_folder(e):
            dm.open_data_folder()

        page.show_dialog(ft.AlertDialog(
            modal=True,
            title=ft.Text("Your data is safe"),
            content=ft.Text(notice, size=13, selectable=True),
            actions=[
                ft.TextButton("Open data folder", on_click=_open_folder),
                ft.FilledButton("OK", on_click=_close),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        ))

    async def _poll_recovery_notice():
        while True:
            await asyncio.sleep(1)
            try:
                show_recovery_notice_if_any()
            except Exception:
                log.exception("Recovery notice check failed")

    page.run_task(_poll_recovery_notice)
    # ── End mini-timer overlay ────────────────────────────────────────────────

    # ── Overdue reminder (once a day, at launch) ──────────────────────────────
    def _remind_about_overdue_tasks() -> None:
        today = datetime.now().strftime("%Y-%m-%d")
        if dm.get_settings().get("last_overdue_reminder") == today:
            return
        count = check_overdue_tasks_and_notify()
        if count:
            dm.save_settings({"last_overdue_reminder": today})
            show_snackbar(page, f"{count} task{'s are' if count != 1 else ' is'} overdue. "
                                "Open Tasks and choose Today to see what needs attention.", duration=6000)

    # ── Post-mount startup ────────────────────────────────────────────────────
    def _launch():
        """
        Called by show_onboarding_if_needed once the wizard is done (or
        immediately on repeat launches when onboarding is already complete).

        Everything that touches content_area lives here so it only runs
        AFTER page.add() has mounted the widget tree.
        """
        # Load the dashboard into the now-mounted content_area.
        # _navigate_to(0) handles: build → mount → paint, in that order.
        _remind_about_overdue_tasks()       # before the first page, so its cache stays fresh
        _navigate_to(0)

        # Restore a previously-chosen wallpaper, if one was saved
        try:
            settings = dm.get_settings()
        except AttributeError:
            settings = {}
        bg_path = (settings.get("background_image_path")
                   if isinstance(settings, dict)
                   else getattr(settings, "background_image_path", None))
        if bg_path:
            update_background_wallpaper(bg_path)


    # Show the onboarding wizard on first launch; calls _launch when done.
    # On subsequent launches it is a no-op and calls _launch immediately.
    show_onboarding_if_needed(page, on_complete=_launch)


if __name__ == "__main__":
    ft.run(main)