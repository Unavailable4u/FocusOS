import flet as ft
import flet_charts as fch
from datetime import datetime

import data_manager as dm
from modules.color_palette import get_unified_color
from modules.glass_theme import create_glass_card, get_active_glass_theme
from modules.dashboard import engine


def _uniform_border():
    """Returns a 4-side 1px faint border — used on inner sub-containers."""
    s = ft.BorderSide(1, "rgba(255,255,255,0.05)")
    return ft.Border(s, s, s, s)


def create_stat_card(title, value, subtitle, color):
    content = ft.Column(
        [
            ft.Row(
                [
                    ft.Container(width=4, height=14, bgcolor=color, border_radius=2),
                    ft.Text(title, size=11, color="#8E9AA6", weight=ft.FontWeight.W_600),
                ],
                spacing=6,
            ),
            ft.Container(height=1),
            ft.Text(value, size=24, weight=ft.FontWeight.BOLD, color=color),
            ft.Text(subtitle, size=10, color="grey600"),
        ],
        spacing=2,
        alignment=ft.MainAxisAlignment.CENTER,
    )
    return create_glass_card(content, theme_name=None, expand=True)


def build_proportional_share_panel(
    title,
    allocation_dict,
    is_currency=False,
    currency_symbol="৳",
):
    segments = []
    legend_items = []
    total_volume = sum(allocation_dict.values()) if allocation_dict else 0.0

    sorted_items = sorted(allocation_dict.items(), key=lambda x: str(x[0]).strip().lower())

    for name, val in sorted_items:
        share     = (val / total_volume) if total_volume > 0 else 0.0
        seg_color = get_unified_color(name)

        if val > 0:
            tooltip_str = (
                f"{name}: {currency_symbol}{val:,.2f}"
                if is_currency
                else f"{name}: {int(val)}m"
            )
            legend_str = (
                f"{name} ({currency_symbol}{val:,.0f})"
                if is_currency
                else f"{name} ({int(share * 100)}%)"
            )

            segments.append(
                ft.Container(
                    expand=max(1, int(share * 100)),
                    height=18,
                    bgcolor=seg_color,
                    tooltip=tooltip_str,
                )
            )
            legend_items.append(
                ft.Row(
                    [
                        ft.Container(width=8, height=8, bgcolor=seg_color, border_radius=2),
                        ft.Text(legend_str, size=11, color="#8E9AA6"),
                    ],
                    spacing=6,
                )
            )

    has_data   = total_volume > 0 and len(segments) > 0
    display_row = (
        ft.Row(controls=segments, spacing=2)
        if has_data
        else ft.Row([ft.Container(expand=True, height=18, bgcolor="rgba(255,255,255,0.02)")])
    )

    content = ft.Column(
        [
            ft.Text(title, size=13, weight=ft.FontWeight.W_600, color="#FFFFFF"),
            ft.Divider(height=10, color="rgba(255,255,255,0.05)"),
            ft.Container(height=4),
            ft.Container(
                content=display_row,
                border_radius=6,
                clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            ),
            ft.Container(height=8),
            ft.Container(
                content=ft.Column(
                    controls=[
                        ft.Row(
                            controls=(
                                legend_items
                                if legend_items
                                else [
                                    ft.Text(
                                        "No records tracked on this date.",
                                        size=11,
                                        color="grey600",
                                        italic=True,
                                    )
                                ]
                            ),
                            wrap=True,
                            spacing=12,
                            run_spacing=8,
                        )
                    ],
                    scroll=ft.ScrollMode.ADAPTIVE,
                ),
                alignment=ft.Alignment(-1, -1),
                expand=True,
                height=110,
            ),
        ]
    )
    return create_glass_card(content, theme_name=None, expand=True, height=220)


def build_upcoming_goal_pie_panel(
    current_interval: str = "Daily",
    time_offset: int = 0,
    target_dates: list = None,
):
    """
    Focus-goal completion panel.
    - Donut: aggregate done vs remaining for the selected interval/dates.
    - Subtitle: shows actual minutes, % and gap.
    - Mini trend bars: per-day % completion for the selected window,
      with an AVG line, so Weekly and Monthly give historical context.
    Syncs with the dashboard date picker via current_interval + time_offset.
    """
    from modules.dashboard.engine import get_goal_completion_by_date, get_target_dates

    goals      = dm.get_goals()
    daily_goal = goals.get("daily_focus_minutes", 0) or 0

    if target_dates is None:
        target_dates = get_target_dates(current_interval, time_offset)

    # ── No-goal fallback ─────────────────────────────────────────────────────
    if daily_goal <= 0:
        content = ft.Column([
            ft.Text("Focus Goal", size=13, weight=ft.FontWeight.W_600, color="#FFFFFF"),
            ft.Divider(height=8, color="rgba(255,255,255,0.05)"),
            ft.Container(
                content=ft.Column([
                    ft.Icon(ft.Icons.FLAG_ROUNDED, size=40, color="#45A29E"),
                    ft.Text("Set a daily goal in Settings",
                            size=12, color="grey600", weight=ft.FontWeight.W_500,
                            text_align=ft.TextAlign.CENTER),
                ], alignment=ft.MainAxisAlignment.CENTER,
                   horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                   spacing=6),
                expand=True, alignment=ft.Alignment(0, 0),
            ),
        ])
        return create_glass_card(content, theme_name=None, expand=True, height=280)

    # ── Aggregate across all dates in the window ──────────────────────────────
    day_data     = get_goal_completion_by_date(target_dates, daily_goal)
    n_days       = max(len(target_dates), 1)
    total_done   = sum(d["done_mins"] for d in day_data)
    total_goal   = daily_goal * n_days
    agg_pct      = min(100, int((total_done / total_goal) * 100)) if total_goal > 0 else 0
    # The per-day average covers only days that have happened: the current week
    # or month still has days to come, and those are not "0%" yet.
    today_str    = datetime.now().date().strftime("%Y-%m-%d")
    past_days    = [d for d in day_data if d["date"] <= today_str]
    avg_pct      = int(sum(d["pct"] for d in past_days) / len(past_days)) if past_days else 0

    # Interval label
    if current_interval == "Daily":
        panel_title  = "Today's Focus Goal"
        donut_label  = f"{agg_pct}%"
        subtitle_top = f"{int(total_done)}m of {int(daily_goal)}m"
        subtitle_bot = (
            f"Goal met 🎉" if agg_pct >= 100
            else f"{int(daily_goal - total_done)}m remaining"
        )
    elif current_interval == "Weekly":
        panel_title  = "Weekly Focus Goal"
        donut_label  = f"{agg_pct}%"
        subtitle_top = f"{int(total_done)}m of {int(total_goal)}m  ·  avg {avg_pct}%/day"
        subtitle_bot = (
            "Week goal met 🎉" if agg_pct >= 100
            else f"{int(total_goal - total_done)}m remaining this week"
        )
    else:
        panel_title  = "Monthly Focus Goal"
        donut_label  = f"{agg_pct}%"
        subtitle_top = f"{int(total_done)}m of {int(total_goal)}m  ·  avg {avg_pct}%/day"
        subtitle_bot = (
            "Month goal met 🎉" if agg_pct >= 100
            else f"{int(total_goal - total_done)}m remaining this month"
        )

    # ── Donut chart ───────────────────────────────────────────────────────────
    chart_done      = total_done
    chart_remaining = max(0.0, total_goal - total_done)
    sections = []
    if chart_done > 0:
        sections.append(fch.PieChartSection(value=chart_done, title="", color="#00FFFF", radius=36))
    if chart_remaining > 0:
        sections.append(fch.PieChartSection(value=chart_remaining, title="", color="#1E2A3A", radius=36))
    if not sections:
        sections.append(fch.PieChartSection(value=1, title="", color="#1E2A3A", radius=36))
    donut = fch.PieChart(sections=sections, sections_space=2, center_space_radius=32, height=120, width=120)
    label_color = "#00E676" if agg_pct >= 100 else "#00FFFF"
    donut_with_label = ft.Stack([
        ft.Container(content=donut, alignment=ft.Alignment(0, 0)),
        ft.Container(
            content=ft.Text(donut_label, size=17, weight=ft.FontWeight.BOLD, color=label_color),
            alignment=ft.Alignment(0, 0),
        ),
    ], height=120, width=120)

    # ── Legend ────────────────────────────────────────────────────────────────
    legend = ft.Row([
        ft.Row([
            ft.Container(width=8, height=8, bgcolor="#00FFFF", border_radius=2),
            ft.Text("Done", size=10, color="#8E9AA6"),
        ], spacing=4),
        ft.Row([
            ft.Container(width=8, height=8, bgcolor="#1E2A3A", border_radius=2),
            ft.Text("Remaining", size=10, color="#8E9AA6"),
        ], spacing=4),
    ], spacing=14, alignment=ft.MainAxisAlignment.CENTER)

    # ── Mini trend bars (per-day %) ──────────────────────────────────────────
    # Only show when interval is Weekly or Monthly (or Daily with time travel)
    trend_bars = []
    if len(day_data) > 1:
        max_pct = 100
        BAR_H   = 40
        for d in day_data:
            pct  = d["pct"]
            bh   = max(2, int((pct / max_pct) * BAR_H))
            try:
                lbl = datetime.strptime(d["date"], "%Y-%m-%d").strftime("%d")
            except ValueError:
                lbl = d["date"][-2:]
            bar_color = "#00E676" if pct >= 100 else ("#FFD740" if pct >= 70 else "#00FFFF")
            trend_bars.append(ft.Column([
                ft.Container(
                    width=14, height=bh, bgcolor=bar_color, border_radius=2,
                    tooltip=f"{d['date']}: {pct}%  ({d['done_mins']}m)",
                ),
                ft.Text(lbl, size=7, color="#8E9AA6", text_align=ft.TextAlign.CENTER, width=14),
            ], spacing=2, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
               alignment=ft.MainAxisAlignment.END))

        # AVG bar
        avg_bh = max(2, int((avg_pct / max_pct) * BAR_H))
        trend_bars.append(ft.Column([
            ft.Container(
                width=14, height=avg_bh,
                bgcolor="rgba(255,213,79,0.2)",
                border=ft.Border(
                    ft.BorderSide(1, "#FFD54F"), ft.BorderSide(1, "#FFD54F"),
                    ft.BorderSide(1, "#FFD54F"), ft.BorderSide(1, "#FFD54F"),
                ),
                border_radius=2,
                tooltip=f"Average: {avg_pct}%",
            ),
            ft.Text("AVG", size=7, color="#FFD54F", text_align=ft.TextAlign.CENTER, width=14),
        ], spacing=2, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
           alignment=ft.MainAxisAlignment.END))

        trend_section = ft.Column([
            ft.Text(
                "Daily % · 100% = goal met" if current_interval != "Daily" else "",
                size=9, color="grey600", italic=True,
            ),
            ft.Container(
                content=ft.Row(
                    controls=trend_bars,
                    spacing=3,
                    alignment=ft.MainAxisAlignment.CENTER,
                    scroll=ft.ScrollMode.ADAPTIVE,
                ),
                height=BAR_H + 18,
                padding=ft.Padding(0, 4, 0, 0),
            ),
        ], spacing=2)
    else:
        trend_section = ft.Container()   # single-day: no trend bars needed

    # ── Final card layout ─────────────────────────────────────────────────────
    content = ft.Column([
        ft.Text(panel_title, size=13, weight=ft.FontWeight.W_600, color="#FFFFFF"),
        ft.Divider(height=6, color="rgba(255,255,255,0.05)"),
        # Donut + text side-by-side so text is never hidden behind the chart
        ft.Row([
            donut_with_label,
            ft.Column([
                ft.Text(subtitle_top, size=11, color="grey400"),
                ft.Text(subtitle_bot, size=11, color=label_color, weight=ft.FontWeight.W_600),
                ft.Container(height=4),
                legend,
            ], spacing=4, alignment=ft.MainAxisAlignment.CENTER,
               expand=True),
        ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ft.Container(height=4),
        trend_section,
    ], spacing=4)

    card = create_glass_card(content, theme_name=None, expand=True, height=280)
    card.visible = True
    return card

def build_focus_vs_spending_chart(
    num_days: int = 30,
    currency_symbol: str = "৳",
    current_interval: str = "Daily",
    time_offset: int = 0,
    target_dates: list = None,
) -> ft.Container:
    """
    Dual-axis bar chart: side-by-side cyan (focus mins) and orange (spend)
    bars for each date in the selected interval window.
    Bars use expand=True so they always fill the full panel width.
    Grid lines at 25/50/75/100% help with readability.
    Includes an AVG bar pair for weekly/monthly views.
    Syncs with the dashboard interval toggle.
    """
    from .engine import get_focus_vs_spending_by_day, get_target_dates

    GRAPH_H   = 160
    FOCUS_CLR = "#00FFFF"
    SPEND_CLR = "#FF9100"
    AVG_CLR   = "#FFD54F"
    GRID_CLR  = "rgba(255,255,255,0.05)"

    if target_dates is None:
        target_dates = get_target_dates(current_interval, time_offset)

    # Get data for target dates only
    # Ask for the period's own dates: a past week or month is outside "the last
    # 30 days", and used to fall back to showing today's numbers under it.
    rows = get_focus_vs_spending_by_day(dates=target_dates)

    all_focus = [r["focus_mins"] for r in rows]
    all_spend = [r["spend"]      for r in rows]
    max_focus = max(all_focus) if any(f > 0 for f in all_focus) else 1
    max_spend = max(all_spend) if any(s > 0 for s in all_spend) else 1

    nz_focus  = [f for f in all_focus if f > 0]
    nz_spend  = [s for s in all_spend if s > 0]
    avg_focus = sum(nz_focus) / len(nz_focus) if nz_focus else 0
    avg_spend = sum(nz_spend) / len(nz_spend) if nz_spend else 0

    # No-data guard
    if all(f == 0 for f in all_focus) and all(s == 0 for s in all_spend):
        return ft.Container(
            content=ft.Column([
                ft.Text(
                    f"Focus vs. Spending — {current_interval}",
                    size=13, weight=ft.FontWeight.W_600, color="#FFFFFF",
                ),
                ft.Container(
                    content=ft.Text("No data yet", size=13, color="grey600",
                                    italic=True, text_align=ft.TextAlign.CENTER),
                    alignment=ft.Alignment(0, 0), expand=True,
                ),
            ], spacing=6),
            bgcolor="#151A22", border_radius=10, padding=16, height=240,
        )

    def _bar_pair(focus_mins, spend_amt, label, is_avg=False):
        f_h = max(2, int((focus_mins / max_focus) * GRAPH_H)) if focus_mins > 0 else 0
        s_h = max(2, int((spend_amt  / max_spend)  * GRAPH_H)) if spend_amt  > 0 else 0

        def _bar(h, color, tip, is_avg_bar=False):
            spacer = ft.Container(expand=True, bgcolor="transparent")
            if h == 0:
                bar = ft.Container(height=2, bgcolor="transparent")
            elif is_avg_bar:
                bar = ft.Container(
                    height=h,
                    bgcolor="rgba(255,213,79,0.15)",
                    border=ft.Border(
                        ft.BorderSide(1, AVG_CLR), ft.BorderSide(1, AVG_CLR),
                        ft.BorderSide(1, AVG_CLR), ft.BorderSide(1, AVG_CLR),
                    ),
                    border_radius=3,
                    tooltip=tip,
                )
            else:
                bar = ft.Container(
                    height=h, bgcolor=color, border_radius=3, tooltip=tip,
                )
            return ft.Column([spacer, bar], spacing=0, expand=True,
                             alignment=ft.MainAxisAlignment.END)

        return ft.Column([
            ft.Row([
                _bar(f_h, FOCUS_CLR,
                     f"{label}\nFocus: {int(focus_mins)}m",
                     is_avg_bar=is_avg),
                _bar(s_h, SPEND_CLR,
                     f"{label}\nSpend: {currency_symbol}{spend_amt:,.0f}",
                     is_avg_bar=is_avg),
            ], spacing=2, expand=True),
            ft.Text(
                label, size=8,
                color=AVG_CLR if is_avg else "#8E9AA6",
                weight=ft.FontWeight.BOLD,
                text_align=ft.TextAlign.CENTER,
            ),
        ], spacing=3, expand=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER)

    # Build bar columns — one expand=True per date so they fill the width evenly
    day_columns = []
    for row in rows:
        try:
            lbl = datetime.strptime(row["date"], "%Y-%m-%d").strftime(
                "%d" if current_interval in ("Weekly", "Monthly") else "%H:%M"
            )
        except ValueError:
            lbl = row["date"][-2:]
        day_columns.append(_bar_pair(row["focus_mins"], row["spend"], lbl))

    # AVG bar for multi-day views
    if len(rows) > 1 and (avg_focus > 0 or avg_spend > 0):
        day_columns.append(_bar_pair(avg_focus, avg_spend, "AVG", is_avg=True))

    # Grid lines (drawn as a Stack behind the bars)
    grid_lines = ft.Stack([
        ft.Column([
            ft.Container(height=1, bgcolor=GRID_CLR),
            ft.Container(expand=True),
            ft.Container(height=1, bgcolor=GRID_CLR),
            ft.Container(expand=True),
            ft.Container(height=1, bgcolor=GRID_CLR),
            ft.Container(expand=True),
            ft.Container(height=1, bgcolor=GRID_CLR),
        ], spacing=0, expand=True),
        ft.Row(controls=day_columns, spacing=4, expand=True,
               alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
    ], expand=True)

    # Y-axis scale labels (25% / 50% / 75% / 100%)
    y_axis = ft.Column([
        ft.Text("100%", size=7, color="grey600"),
        ft.Container(expand=True),
        ft.Text("75%",  size=7, color="grey600"),
        ft.Container(expand=True),
        ft.Text("50%",  size=7, color="grey600"),
        ft.Container(expand=True),
        ft.Text("25%",  size=7, color="grey600"),
    ], spacing=0, height=GRAPH_H + 20)

    legend = ft.Row([
        ft.Row([
            ft.Container(width=10, height=10, bgcolor=FOCUS_CLR, border_radius=2),
            ft.Text("Focus (min)", size=11, color=FOCUS_CLR),
        ], spacing=5),
        ft.Row([
            ft.Container(width=10, height=10, bgcolor=SPEND_CLR, border_radius=2),
            ft.Text(f"Spend ({currency_symbol})", size=11, color=SPEND_CLR),
        ], spacing=5),
        ft.Row([
            ft.Container(width=10, height=10,
                         bgcolor="rgba(255,213,79,0.15)",
                         border=ft.Border(
                             ft.BorderSide(1, AVG_CLR), ft.BorderSide(1, AVG_CLR),
                             ft.BorderSide(1, AVG_CLR), ft.BorderSide(1, AVG_CLR),
                         ), border_radius=2),
            ft.Text("Average", size=11, color=AVG_CLR),
        ], spacing=5),
    ], spacing=16)

    subtitle = (
        "Today"   if current_interval == "Daily"
        else ("7-Day Window" if current_interval == "Weekly" else "30-Day Window")
    )

    return ft.Container(
        content=ft.Column([
            ft.Row([
                ft.Text("Focus vs. Spending", size=13,
                        weight=ft.FontWeight.W_600, color="#FFFFFF"),
                ft.Text(subtitle, size=10, color="#45A29E"),
            ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
            ft.Divider(height=10, color="rgba(255,255,255,0.05)"),
            legend,
            ft.Container(height=6),
            ft.Row([
                y_axis,
                ft.Container(
                    content=ft.Row(
                        controls=[grid_lines],
                        expand=True,
                    ),
                    expand=True,
                    height=GRAPH_H + 20,
                ),
            ], spacing=8, expand=True),
        ], spacing=0),
        bgcolor="#151A22",
        padding=16,
        border_radius=10,
        expand=True,
        border=ft.Border(
            ft.BorderSide(1, "rgba(255,255,255,0.05)"),
            ft.BorderSide(1, "rgba(255,255,255,0.05)"),
            ft.BorderSide(1, "rgba(255,255,255,0.05)"),
            ft.BorderSide(1, "rgba(255,255,255,0.05)"),
        ),
    )


def build_monthly_budget_chart() -> ft.Container:
    """
    Dashboard Monthly Budget Tracker — identical to the expense page tracker:
      • Category color dot  ·  name  ·  spent/budget (real %)  ·  ⚠ OVER BUDGET
      • ft.ProgressBar (not a Stack) — uncapped so over-budget shows full red bar
      • Overall monthly budget row at the top (if a global budget is set)
      • Extra dashboard feature: each bar is subdivided into date segments
        (one mini-segment per day that has spend in that category this month),
        rendered as a Row of proportionally-sized colored sub-bars inside the
        progress track, so you can see which days drove the spend.
    """
    from modules.color_palette import get_expense_color

    goals            = dm.get_goals()
    monthly_budget   = goals.get("monthly_expense_budget", 0) or 0
    category_budgets = goals.get("category_budgets", {})
    currency_symbol  = dm.get_currency_symbol()

    # ── Load this month's expenses ────────────────────────────────────────────
    data         = dm.load_data()
    month_prefix = datetime.now().strftime("%Y-%m")
    expenses     = [
        e for e in data.get("expenses", [])
        if str(e.get("date", "")).startswith(month_prefix)
    ]

    # Totals per category
    cat_spend: dict[str, float] = {}
    # Per-category, per-date spend for the segment bars
    cat_date_spend: dict[str, dict[str, float]] = {}
    month_spend = 0.0
    for exp in expenses:
        try:
            amt = float(exp.get("amount", 0))
        except (ValueError, TypeError):
            continue
        cat  = str(exp.get("category", "Other")).strip()
        date = str(exp.get("date", "")).strip()
        month_spend += amt
        cat_spend[cat] = cat_spend.get(cat, 0.0) + amt
        cat_date_spend.setdefault(cat, {})
        cat_date_spend[cat][date] = cat_date_spend[cat].get(date, 0.0) + amt

    def _bar_color(ratio: float) -> str:
        if ratio >= 1.0: return "#FF1744"
        if ratio >= 0.8: return "#FF9100"
        return "#00E676"

    def _build_segmented_bar(cat: str, spent: float, budget: float) -> ft.Control:
        """
        Horizontal bar subdivided by date.
        Each date's segment width is proportional to its share of `budget`
        (not just of `spent`), so the overall filled length always equals
        min(spent/budget, 1.0) of the track — matching ft.ProgressBar value.
        Over-budget: the bar fills fully (ratio clamped to 1.0 for width).
        All filled segments share the single status color (green/orange/red)
        based on the category's overall spent/budget ratio — segmentation by
        date is purely structural (visual separators between days), not a
        second color channel.
        """
        date_map  = cat_date_spend.get(cat, {})
        bar_color = _bar_color(spent / budget if budget > 0 else 0)

        if not date_map or budget <= 0:
            # Plain bar — no date data yet
            ratio = min(spent / budget, 1.0) if budget > 0 else 0.0
            return ft.ProgressBar(
                value=ratio, color=bar_color,
                bgcolor="rgba(255,255,255,0.08)",
                height=8, border_radius=4,
            )

        # Build segments ordered by date
        sorted_dates = sorted(date_map.keys())
        total_track  = budget   # track represents full budget width
        segments     = []

        for i, d in enumerate(sorted_dates):
            amt      = date_map[d]
            seg_w    = min(amt / total_track, 1.0)   # fraction of full track
            seg_expand = max(1, int(seg_w * 1000))   # expand units (integer)
            try:
                day_num = datetime.strptime(d, "%Y-%m-%d").strftime("%-d")
            except ValueError:
                day_num = d[-2:].lstrip("0") or d[-2:]
            tip = f"{d}  {currency_symbol}{amt:,.0f}"
            segments.append(ft.Container(
                expand=seg_expand,
                height=8,
                bgcolor=bar_color,
                tooltip=tip,
                border_radius=ft.BorderRadius(
                    top_left=4  if i == 0 else 0,
                    bottom_left=4 if i == 0 else 0,
                    top_right=4  if i == len(sorted_dates) - 1 else 0,
                    bottom_right=4 if i == len(sorted_dates) - 1 else 0,
                ),
            ))

        # Remaining track (unspent up to budget, or 0 if over)
        filled_ratio = min(spent / budget, 1.0)
        remaining    = max(0.0, 1.0 - filled_ratio)
        if remaining > 0:
            segments.append(ft.Container(
                expand=max(1, int(remaining * 1000)),
                height=8,
                bgcolor="rgba(255,255,255,0.08)",
                border_radius=ft.BorderRadius(
                    top_left=0, bottom_left=0, top_right=4, bottom_right=4,
                ),
            ))

        return ft.Container(
            content=ft.Row(controls=segments, spacing=1),
            height=8,
            border_radius=4,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        )

    rows = []

    # ── Overall monthly budget row ────────────────────────────────────────────
    if monthly_budget > 0:
        o_ratio = month_spend / monthly_budget if monthly_budget > 0 else 0
        o_color = _bar_color(o_ratio)
        o_pct   = int(o_ratio * 100)
        o_status = (f"{currency_symbol}{int(month_spend):,} / "
                    f"{currency_symbol}{int(monthly_budget):,}  ({o_pct}%)"
                    + ("  ⚠ OVER BUDGET" if month_spend > monthly_budget else ""))
        rows.append(ft.Container(
            content=ft.Column([
                ft.Row([
                    ft.Row([
                        ft.Container(width=10, height=10,
                                     bgcolor="#45A29E", border_radius=2),
                        ft.Text("Overall Monthly Budget", size=12,
                                color="#E0E0E0", weight=ft.FontWeight.W_600,
                                expand=True),
                    ], spacing=6),
                    ft.Text(o_status, size=11, color=o_color,
                            weight=ft.FontWeight.W_500),
                ], spacing=6),
                ft.ProgressBar(
                    value=min(o_ratio, 1.0),
                    color=o_color,
                    bgcolor="rgba(255,255,255,0.08)",
                    height=6, border_radius=3,
                ),
            ], spacing=5),
            padding=ft.Padding(0, 4, 0, 4),
        ))
        rows.append(ft.Divider(height=6, color="rgba(255,255,255,0.06)"))

    # ── Per-category rows (matching expense page exactly) ─────────────────────
    cats = list(data.get("categories",
                         ["Study", "Food", "Transport", "Other"]))

    has_cat_rows = False
    for cat in cats:
        budget = category_budgets.get(cat, 0)
        if not budget or budget <= 0:
            continue
        has_cat_rows = True
        spent  = cat_spend.get(cat, 0.0)
        ratio  = spent / budget
        color  = _bar_color(ratio)
        pct    = int(ratio * 100)          # real %, may exceed 100

        status_text = (
            f"{currency_symbol}{int(spent):,} / {currency_symbol}{int(budget):,}"
            f"  ({pct}%)"
            + ("  ⚠ OVER BUDGET" if spent > budget else "")
        )

        rows.append(ft.Container(
            content=ft.Column([
                ft.Row([
                    ft.Row([
                        ft.Container(width=10, height=10,
                                     bgcolor=get_expense_color(cat),
                                     border_radius=2),
                        ft.Text(cat, size=12, color="#E0E0E0",
                                weight=ft.FontWeight.W_600, expand=True),
                    ], spacing=6),
                    ft.Text(status_text, size=11, color=color,
                            weight=ft.FontWeight.W_500),
                ], spacing=6),
                _build_segmented_bar(cat, spent, budget),
            ], spacing=5),
            padding=ft.Padding(0, 4, 0, 4),
        ))

    # ── No-budget fallback ────────────────────────────────────────────────────
    if not rows and not has_cat_rows:
        content = ft.Column([
            ft.Text("Monthly Budget Tracker", size=13,
                    weight=ft.FontWeight.W_600, color="#FFFFFF"),
            ft.Divider(height=8, color="rgba(255,255,255,0.05)"),
            ft.Container(
                content=ft.Column([
                    ft.Icon(ft.Icons.ACCOUNT_BALANCE_WALLET_OUTLINED,
                            size=36, color="#45A29E"),
                    ft.Text("Set budgets in Expenses → Settings",
                            size=12, color="grey600",
                            text_align=ft.TextAlign.CENTER),
                ], alignment=ft.MainAxisAlignment.CENTER,
                   horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                   spacing=6),
                expand=True, alignment=ft.Alignment(0, 0),
            ),
        ])
        return create_glass_card(content, theme_name=None, expand=True, height=200)

    # ── Segment legend (dashboard-only extra) ─────────────────────────────────
    segment_legend = ft.Row([
        ft.Icon(ft.Icons.INFO_OUTLINE_ROUNDED, size=11, color="grey600"),
        ft.Text("Bar segments = individual days this month",
                size=10, color="grey600", italic=True),
    ], spacing=4)

    content = ft.Column([
        ft.Row([
            ft.Text("Monthly Budget Tracker", size=13,
                    weight=ft.FontWeight.W_600, color="#FFFFFF"),
            ft.Text(datetime.now().strftime("%B %Y"), size=10, color="#45A29E"),
        ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
        ft.Divider(height=8, color="rgba(255,255,255,0.05)"),
        ft.Column(rows, spacing=6, scroll=ft.ScrollMode.ADAPTIVE),
        ft.Container(height=4),
        segment_legend,
    ])
    return create_glass_card(content, theme_name=None, expand=True)


def build_radar_chart(
    current_interval: str = "Daily",
    time_offset: int = 0,
    target_dates: list = None,
) -> ft.Container:
    """
    Hexagonal radar / capability chart — 6 axes, polygon fill, dot markers.
    Mirrors the MLBB Statistics capability graph style.
    Responds to current_interval / time_offset exactly like other charts.
    """
    import math
    import base64
    from modules.dashboard.engine import get_radar_scores, get_target_dates

    if target_dates is None:
        target_dates = get_target_dates(current_interval, time_offset)

    scores = get_radar_scores(current_interval, time_offset, target_dates)

    AXES = [
        ("Focus",       scores["focus"],       "#00FFFF"),
        ("Tasks",       scores["tasks"],        "#00E676"),
        ("Consistency", scores["consistency"],  "#FFD740"),
        ("Budget",      scores["budget"],       "#FF9100"),
        ("Variety",     scores["variety"],      "#E040FB"),
        ("Journal",     scores["journal"],      "#FF5252"),
    ]
    N        = len(AXES)
    CX, CY   = 130, 130
    R_MAX    = 95
    SVG_W    = 260
    SVG_H    = 310

    def _point(angle_deg: float, r: float):
        rad = math.radians(angle_deg - 90)
        return CX + r * math.cos(rad), CY + r * math.sin(rad)

    angles = [i * (360 / N) for i in range(N)]

    # ── Grid rings ────────────────────────────────────────────────────────────
    grid_rings = []
    for level in [0.25, 0.50, 0.75, 1.00]:
        pts     = [_point(a, R_MAX * level) for a in angles]
        pts_str = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
        opacity = "0.25" if level < 1.0 else "0.45"
        grid_rings.append(
            f'<polygon points="{pts_str}" fill="none" '
            f'stroke="rgba(100,180,220,{opacity})" stroke-width="1"/>'
        )

    # ── Axis lines ────────────────────────────────────────────────────────────
    axis_lines = []
    for a in angles:
        x2, y2 = _point(a, R_MAX)
        axis_lines.append(
            f'<line x1="{CX}" y1="{CY}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="rgba(100,180,220,0.3)" stroke-width="1"/>'
        )

    # ── Filled polygon ────────────────────────────────────────────────────────
    score_pts = [_point(angles[i], R_MAX * AXES[i][1]) for i in range(N)]
    score_str = " ".join(f"{x:.1f},{y:.1f}" for x, y in score_pts)
    filled_poly = (
        f'<polygon points="{score_str}" '
        f'fill="rgba(0,200,255,0.18)" stroke="rgba(255,255,255,0.75)" stroke-width="2" stroke-linejoin="round"/>'
    )

    # ── Dot markers ───────────────────────────────────────────────────────────
    dots = []
    for i, (label, score, color) in enumerate(AXES):
        px, py = score_pts[i]
        dots.append(
            f'<circle cx="{px:.1f}" cy="{py:.1f}" r="7" '
            f'fill="{color}" fill-opacity="0.25" stroke="{color}" stroke-width="1.5"/>'
        )
        dots.append(
            f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3.5" fill="{color}"/>'
        )

    # ── Axis labels ───────────────────────────────────────────────────────────
    labels = []
    LABEL_R = R_MAX + 20
    for i, (label, score, color) in enumerate(AXES):
        lx, ly   = _point(angles[i], LABEL_R)
        pct      = int(score * 100)
        dy_extra = 4 if ly > CY + R_MAX * 0.6 else 0
        labels.append(
            f'<text x="{lx:.1f}" y="{ly + dy_extra:.1f}" '
            f'text-anchor="middle" dominant-baseline="middle" '
            f'font-family="Courier New, monospace" font-size="9" '
            f'font-weight="bold" fill="{color}">{label}</text>'
        )
        labels.append(
            f'<text x="{lx:.1f}" y="{ly + dy_extra + 11:.1f}" '
            f'text-anchor="middle" dominant-baseline="middle" '
            f'font-family="Courier New, monospace" font-size="8" '
            f'fill="rgba(255,255,255,0.55)">{pct}%</text>'
        )

    centre_dot = f'<circle cx="{CX}" cy="{CY}" r="3" fill="rgba(0,200,255,0.6)"/>'

    svg_body = "\n".join(grid_rings + axis_lines + [filled_poly] + dots + labels + [centre_dot])
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{SVG_W}" height="{SVG_H}" viewBox="0 0 {SVG_W} {SVG_H}">'
        f'<rect width="{SVG_W}" height="{SVG_H}" fill="transparent"/>'
        f'{svg_body}'
        f'</svg>'
    )

    svg_b64  = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    data_uri = f"data:image/svg+xml;base64,{svg_b64}"

    subtitle_map = {
        "Daily":   "Today's Performance",
        "Weekly":  "Weekly Performance",
        "Monthly": "Monthly Performance",
    }
    subtitle = subtitle_map.get(current_interval, "Performance")

    legend_items = []
    for label, score, color in AXES:
        legend_items.append(ft.Row([
            ft.Container(width=8, height=8, bgcolor=color, border_radius=2),
            ft.Text(f"{label}  {int(score * 100)}%", size=10, color="#8E9AA6"),
        ], spacing=4))

    content = ft.Column([
        ft.Row([
            ft.Text("Capability Radar", size=13,
                    weight=ft.FontWeight.W_600, color="#FFFFFF"),
            ft.Text(subtitle, size=10, color="#45A29E"),
        ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
        ft.Divider(height=8, color="rgba(255,255,255,0.05)"),
        ft.Container(
            content=ft.Image(
                src=data_uri,
                width=SVG_W,
                height=SVG_H,
            ),
            alignment=ft.Alignment(0, 0),
        ),
        ft.Container(height=4),
        ft.Row(legend_items, wrap=True, spacing=12, run_spacing=4),
    ], spacing=4)

    return create_glass_card(content, theme_name=None, expand=True)