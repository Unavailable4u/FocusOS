import flet as ft
from datetime import datetime, timedelta
import data_manager as dm
import asyncio
import logging
from .engine import (parse_aggregated_metrics, get_date_range_display_string, get_focus_streak,
                     streak_goal_minutes, get_weekly_summary, evaluate_and_unlock_badges,
                     offset_for_date, anchor_date)
from .timelines import build_chrono_timeline_graph, build_expense_trend_graph, build_monthly_horizontal_focus_graph
from .charts import create_stat_card, build_proportional_share_panel, build_upcoming_goal_pie_panel, build_focus_vs_spending_chart, build_monthly_budget_chart, build_radar_chart
from .streaks import build_streak_heatmap_panel
from ..quotes import get_quote_for_today
from ..flet_compat import close_dialog, show_dialog
from ..date_picker import pick_date

log = logging.getLogger("focusos")

_DASHBOARD_FALLBACK_TITLE = "Comprehensive Performance Dashboard Engine"

# The weekly-wrap banner is a page-level dialog that stays open when the user
# switches tabs, while the dashboard is rebuilt on every visit.  Remember the
# last one so a new visit replaces it instead of stacking a second banner.
_banner_state: dict = {"banner": None}


def _show_weekly_banner(page: ft.Page, banner: ft.Banner) -> None:
    previous = _banner_state["banner"]
    if previous is not None and previous is not banner:
        close_dialog(page, previous)
    _banner_state["banner"] = banner
    show_dialog(page, banner)


def _get_dashboard_title() -> str:
    name = dm.get_settings().get("profile_name", "").strip()
    return f"Welcome back, {name}" if name else _DASHBOARD_FALLBACK_TITLE


def build_dashboard(page: ft.Page):
    current_interval = "Daily"
    time_offset = 0
    currency_symbol = dm.get_currency_symbol()

    dashboard_title_lbl    = ft.Text(_get_dashboard_title(), size=22, weight=ft.FontWeight.W_600, color="#45A29E")
    dashboard_subtitle_lbl = ft.Text("", size=13, color="grey600")
    streak_badge_icon = ft.Icon(ft.Icons.LOCAL_FIRE_DEPARTMENT_ROUNDED, size=14, color="#FFEA00")
    streak_badge_text = ft.Text("", size=12, weight=ft.FontWeight.W_600, color="#FFEA00")
    streak_badge = ft.Row(
        [streak_badge_icon, streak_badge_text],
        spacing=3,
        visible=False,
    )
    quote_lbl = ft.Text("", size=12, italic=True, color="grey500")

    card_focus    = ft.Container(expand=True)
    card_tasks    = ft.Container(expand=True)
    card_expenses = ft.Container(expand=True)
    card_streak   = ft.Container(expand=True)

    chrono_bar_graph         = ft.Container(expand=True)
    expense_bar_graph        = ft.Container(expand=True)
    monthly_horizontal_graph = ft.Container(expand=True)
    streak_heatmap_panel     = ft.Container(expand=True)
    focus_spend_chart        = ft.Container(expand=True)
    radar_chart_panel        = ft.Container(expand=True)

    task_distribution_panel    = ft.Container(expand=True)
    expense_distribution_panel = ft.Container(expand=True)
    goal_pie_panel             = build_upcoming_goal_pie_panel(
        current_interval=current_interval,
        time_offset=time_offset,
    )
    monthly_budget_chart       = ft.Container(expand=True)

    # ── Badge notification label ──────────────────────────────────────────────
    badge_notification_lbl = ft.Text("", size=12, color="#FFD700", italic=True)

    def _show_badge_notification(badge_id: str):
        defn  = dm.BADGE_DEFINITIONS.get(badge_id, {})
        label = defn.get("label", badge_id)
        badge_notification_lbl.value = f"🏅 New badge: {label}!"
        try:
            badge_notification_lbl.update()
        except Exception:
            log.debug("_show_badge_notification: badge_notification_lbl.update() failed", exc_info=True)

        async def _clear_after_delay():
            await asyncio.sleep(8)
            badge_notification_lbl.value = ""
            try:
                badge_notification_lbl.update()
            except Exception:
                log.debug("_clear_after_delay: badge_notification_lbl.update() failed", exc_info=True)

        try:
            page.run_task(_clear_after_delay)
        except Exception:
            log.debug("_show_badge_notification: page.run_task() failed", exc_info=True)

    def repaint_dashboard_ui():
        nonlocal time_offset
        m           = parse_aggregated_metrics(current_interval, time_offset)
        raw_db_data = dm.load_data()

        # ── Badge evaluation ──────────────────────────────────────────────────
        newly_unlocked = evaluate_and_unlock_badges()
        if newly_unlocked:
            _show_badge_notification(newly_unlocked[0])

        dashboard_title_lbl.value = _get_dashboard_title()
        try: dashboard_title_lbl.update()
        except Exception:
            log.debug("repaint_dashboard_ui: dashboard_title_lbl.update() failed", exc_info=True)

        btn_next.disabled   = (time_offset >= 0)
        btn_next.icon_color = "grey700" if (time_offset >= 0) else "#00FFFF"
        try: btn_next.update()
        except Exception:
            log.debug("repaint_dashboard_ui: btn_next.update() failed", exc_info=True)

        display_dates = []
        for d_str in m["target_dates"]:
            try:
                display_dates.append(datetime.strptime(d_str, "%Y-%m-%d").strftime("%Y-%m-%d"))
            except ValueError:
                display_dates.append(d_str)

        dashboard_subtitle_lbl.value = get_date_range_display_string(current_interval, display_dates)
        try: dashboard_subtitle_lbl.update()
        except Exception:
            log.debug("repaint_dashboard_ui: dashboard_subtitle_lbl.update() failed", exc_info=True)

        f_hours, f_mins = divmod(m["total_focus_mins"], 60)
        card_focus.content    = create_stat_card(
            f"FOCUS TIME TRACKED ({current_interval.upper()})",
            f"{f_hours}h {int(f_mins)}m",
            "Productive focus allocation", "#00FFFF")
        tasks_subtitle = f"Active backlog remaining: {m['pending_tasks']}"
        if m["completed_undated"]:
            tasks_subtitle += f"  ·  {m['completed_undated']} done earlier (no date)"
        card_tasks.content    = create_stat_card(
            "TASKS COMPLETED",
            f"{m['completed_tasks']}",
            tasks_subtitle, "#00E676")
        card_expenses.content = create_stat_card(
            "CONSOLIDATED BURNS TALLY",
            f"{currency_symbol}{m['total_expense']:,.2f}",
            "Tracked financial outbounds", "#FF9100")

        # One streak rule for the card, the header badge, the heat-map and the
        # radar: a day counts when focus reaches the daily goal.
        streak    = get_focus_streak()
        goal_mins = int(streak_goal_minutes())
        if streak == 0:
            streak_value    = "0 days"
            streak_subtitle = f"Reach your {goal_mins} min daily goal to start your streak!"
        elif streak == 1:
            streak_value    = "🔥 1 day"
            streak_subtitle = "Streak started — keep it going!"
        else:
            streak_value    = f"🔥 {streak} days"
            streak_subtitle = f"{streak} consecutive days of {goal_mins}+ min focus"
        card_streak.content = create_stat_card(
            "FOCUS STREAK",
            streak_value,
            streak_subtitle, "#FFEA00")

        if streak > 0:
            streak_badge_text.value = f"{streak}-day streak"
            streak_badge.visible    = True
        else:
            streak_badge.visible    = False
        try: streak_badge.update()
        except Exception:
            log.debug("repaint_dashboard_ui: streak_badge.update() failed", exc_info=True)

        show_quote = bool(dm.get_settings().get("show_dashboard_quote", True))
        quote_lbl.visible = show_quote
        quote_lbl.value = f'"{get_quote_for_today(streak)}"' if show_quote else ""
        try: quote_lbl.update()
        except Exception:
            log.debug("repaint_dashboard_ui: quote_lbl.update() failed", exc_info=True)

        chrono_bar_graph.content = build_chrono_timeline_graph(
            current_interval, m["chrono_distribution"], m["target_dates"])
        task_distribution_panel.content = build_proportional_share_panel(
            "Task Category Volume Distribution Share",
            m["task_time_breakdown"], is_currency=False, currency_symbol=currency_symbol)
        expense_distribution_panel.content = build_proportional_share_panel(
            "Capital Resource Cost Proportional Allocation",
            m["category_expense_breakdown"], is_currency=True, currency_symbol=currency_symbol)

        goal_pie_panel.content = build_upcoming_goal_pie_panel(
            current_interval=current_interval,
            time_offset=time_offset,
            target_dates=display_dates,
        ).content

        monthly_budget_chart.content = build_monthly_budget_chart().content

        expense_bar_graph.content = build_expense_trend_graph(
            current_interval, display_dates, raw_db_data.get("expenses", []), currency_symbol=currency_symbol)
        monthly_horizontal_graph.content = build_monthly_horizontal_focus_graph(
            raw_db_data.get("hourly_task_distribution", {}))
        streak_heatmap_panel.content = build_streak_heatmap_panel()

        # ── Radar chart ───────────────────────────────────────────────────────
        radar_chart_panel.content = build_radar_chart(
            current_interval=current_interval,
            time_offset=time_offset,
            target_dates=display_dates,
        ).content

        # ── Focus vs. Spending chart ──────────────────────────────────────────
        focus_spend_chart.content = build_focus_vs_spending_chart(
            num_days=30,
            currency_symbol=currency_symbol,
            current_interval=current_interval,
            time_offset=time_offset,
            target_dates=display_dates,
        )

        try:
            card_focus.update()
            card_tasks.update()
            card_expenses.update()
            card_streak.update()
            chrono_bar_graph.update()
            expense_bar_graph.update()
            monthly_horizontal_graph.update()
            streak_heatmap_panel.update()
            task_distribution_panel.update()
            expense_distribution_panel.update()
            goal_pie_panel.update()
            monthly_budget_chart.update()
            radar_chart_panel.update()
            focus_spend_chart.update()
            dashboard_layout_view.update()
        except Exception:
            log.debug("repaint_dashboard_ui: card_focus.update() failed", exc_info=True)

        _scroll_monthly_graph_to_end()

    def _scroll_monthly_graph_to_end():
        async def _do_scroll():
            await asyncio.sleep(0.15)
            try:
                if (monthly_horizontal_graph.content and
                        hasattr(monthly_horizontal_graph.content, "controls") and
                        len(monthly_horizontal_graph.content.controls) >= 3):
                    inner_scroll_wrapper = monthly_horizontal_graph.content.controls[2]
                    if hasattr(inner_scroll_wrapper, "content") and inner_scroll_wrapper.content:
                        await inner_scroll_wrapper.content.scroll_to(offset=-1, duration=100)
            except Exception:
                log.debug("_do_scroll: ignored error", exc_info=True)

        page.run_task(_do_scroll)

    def interval_changed(e):
        nonlocal current_interval, time_offset
        current_interval = (
            "Daily"   if e.control.selected_index == 0 else
            "Weekly"  if e.control.selected_index == 1 else
            "Monthly"
        )
        time_offset = 0
        repaint_dashboard_ui()

    def step_backward(e):
        nonlocal time_offset
        time_offset -= 1
        repaint_dashboard_ui()

    def step_forward(e):
        nonlocal time_offset
        if time_offset < 0:
            time_offset += 1
            repaint_dashboard_ui()

    def _jump_to_day(selected_day):
        nonlocal time_offset
        # The calendar only offers days up to today, so never go forward.
        time_offset = min(0, offset_for_date(current_interval, selected_day))
        repaint_dashboard_ui()

    def trigger_anchor_calendar(e):
        # The dashboard only looks back (step_forward stops at 0), so the
        # calendar ends today.
        today = datetime.now().date()
        current = anchor_date(current_interval, time_offset)
        pick_date(page, _jump_to_day, current=current,
                  last_date=datetime.combine(today, datetime.min.time()))

    # ── Weekly Summary Banner ─────────────────────────────────────────────────
    def _this_monday() -> str:
        today = datetime.now().date()
        return (today - timedelta(days=today.weekday())).strftime("%Y-%m-%d")

    def _should_show_banner() -> bool:
        last_dismissed = dm.get_settings().get("last_summary_dismissed", "")
        return last_dismissed != _this_monday()

    weekly_banner = ft.Banner(
        bgcolor="#1A2332",
        leading=ft.Icon(ft.Icons.INSIGHTS_ROUNDED, color="#00FFFF", size=32),
        content=ft.Text("", color="white", size=13),
        actions=[
            ft.IconButton(
                icon=ft.Icons.CLOSE_ROUNDED,
                icon_color="#00FFFF",
                icon_size=20,
                on_click=lambda e: _dismiss_banner(e),
            )
        ],
    )

    def _build_banner_text(s: dict) -> str:
        h, m = divmod(int(s["total_focus_mins"]), 60)
        focus_str   = f"{h}h {m}m" if h else f"{m}m"
        top_str     = f"  ·  Top task: {s['top_task']}" if s["top_task"] else ""
        expense_str = (f"{currency_symbol}{s['this_week_expense']:,.0f}"
                       if s["this_week_expense"] else f"{currency_symbol}0")
        return (
            f"📊  Weekly wrap, last week  ({s['week_start']} → {s['week_end']})   "
            f"Focus: {focus_str}{top_str}   "
            f"Burns: {expense_str}   "
            f"Completed tasks: {s['completed_tasks']}"
        )

    def _dismiss_banner(e):
        dm.save_settings({"last_summary_dismissed": _this_monday()})
        close_dialog(page, weekly_banner)

    if _should_show_banner():
        s = get_weekly_summary()
        weekly_banner.content = ft.Text(_build_banner_text(s), color="white", size=13)
        try:
            _show_weekly_banner(page, weekly_banner)
        except Exception:  # noqa: BLE001 - the banner is optional, never block the dashboard
            log.exception("Could not show the weekly summary banner")

    interval_toggle = ft.CupertinoSegmentedButton(
        controls=[
            ft.Text("Daily View",   size=12, weight=ft.FontWeight.W_600, width=80, text_align=ft.TextAlign.CENTER),
            ft.Text("Weekly View",  size=12, weight=ft.FontWeight.W_600, width=80, text_align=ft.TextAlign.CENTER),
            ft.Text("Monthly View", size=12, weight=ft.FontWeight.W_600, width=80, text_align=ft.TextAlign.CENTER),
        ],
        selected_index=0, selected_color="#00FFFF", unselected_color="#1E2631",
        border_color="rgba(255,255,255,0.15)", on_change=interval_changed,
    )

    btn_prev     = ft.IconButton(icon=ft.Icons.KEYBOARD_ARROW_LEFT_ROUNDED,  icon_color="#00FFFF", icon_size=22, on_click=step_backward)
    btn_next     = ft.IconButton(icon=ft.Icons.KEYBOARD_ARROW_RIGHT_ROUNDED, icon_color="grey700", icon_size=22, on_click=step_forward, disabled=True)
    btn_calendar = ft.IconButton(icon=ft.Icons.CALENDAR_MONTH_ROUNDED,       icon_color="#00FFFF", icon_size=22, on_click=trigger_anchor_calendar)

    header_bar = ft.Container(
        content=ft.Row([
            ft.Column([
                dashboard_title_lbl,
                ft.Row([dashboard_subtitle_lbl, streak_badge], spacing=10),
                quote_lbl,
                badge_notification_lbl,
            ], spacing=2),
            ft.Row([btn_prev, btn_calendar, interval_toggle, btn_next], spacing=4, alignment=ft.MainAxisAlignment.END),
        ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
        bgcolor="#1E2631",
        padding=ft.Padding(left=4, right=4, top=10, bottom=10),
    )

    dashboard_scroll_body = ft.Column([
        ft.Container(height=10),
        ft.Row([card_focus, card_tasks, card_expenses, card_streak], spacing=12),
        ft.Container(height=5),
        streak_heatmap_panel,
        ft.Container(height=5),
        monthly_horizontal_graph,
        ft.Container(height=5),
        chrono_bar_graph,
        ft.Container(height=5),
        ft.Row([task_distribution_panel, expense_distribution_panel, goal_pie_panel], spacing=12, alignment=ft.MainAxisAlignment.START),
        ft.Container(height=5),
        radar_chart_panel,
        ft.Container(height=5),
        monthly_budget_chart,
        ft.Container(height=5),
        expense_bar_graph,
        ft.Container(height=5),
        focus_spend_chart,
        ft.Container(height=5),
    ], expand=True, scroll=ft.ScrollMode.ALWAYS)

    dashboard_layout_view = ft.Column(
        [header_bar, dashboard_scroll_body],
        expand=True,
        spacing=0,
    )

    dashboard_layout_view.refresh = repaint_dashboard_ui

    return dashboard_layout_view