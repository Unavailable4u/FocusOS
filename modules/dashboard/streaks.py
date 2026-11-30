import flet as ft
from datetime import datetime, timedelta

from modules.glass_theme import create_glass_card
from modules.dashboard import engine

CELL_SIZE     = 13
CELL_GAP      = 3
DAYS_PER_WEEK = 7
LOOKBACK_DAYS = 365

DAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

EMPTY_CELL_COLOR  = "rgba(255,255,255,0.08)"
EMPTY_CELL_BORDER = "rgba(255,255,255,0.13)"
TODAY_BORDER      = "#00FFFF"

INTENSITY_RAMP = [
    "#0D3D39",
    "#155F58",
    "#1E8C7E",
    "#28BEA8",
    "#3FE0C5",
]


def _color_for_day(minutes: float, pct: float):
    if minutes <= 0:
        return None
    if pct >= 100: return INTENSITY_RAMP[4]
    if pct >= 75:  return INTENSITY_RAMP[3]
    if pct >= 50:  return INTENSITY_RAMP[2]
    if pct >= 25:  return INTENSITY_RAMP[1]
    return INTENSITY_RAMP[0]


def _day_minutes_lookup(num_days: int) -> dict:
    data   = engine.dm.load_data()
    dist   = data.get("hourly_task_distribution", {})
    today  = datetime.now().date()
    result = {}
    for offset in range(num_days - 1, -1, -1):
        day_str = (today - timedelta(days=offset)).strftime("%Y-%m-%d")
        result[day_str] = engine._day_total_minutes(dist, day_str)
    return result


def _build_cell(date_str: str, minutes: float, pct: float, is_today: bool) -> ft.Container:
    color = _color_for_day(minutes, pct)
    try:
        pretty = datetime.strptime(date_str, "%Y-%m-%d").strftime("%b %d, %Y")
    except ValueError:
        pretty = date_str

    tip = (f"{pretty}\nNo focus logged" if minutes <= 0
           else f"{pretty}\n{int(minutes)}m logged · {pct:.0f}% of goal")

    if color is None:
        bs = ft.BorderSide(1, EMPTY_CELL_BORDER)
        if is_today:
            bs = ft.BorderSide(1.5, TODAY_BORDER)
        return ft.Container(
            width=CELL_SIZE, height=CELL_SIZE,
            bgcolor=EMPTY_CELL_COLOR,
            border_radius=2,
            border=ft.Border(bs, bs, bs, bs),
            tooltip=tip,
        )
    else:
        bs_today = ft.BorderSide(1.5, TODAY_BORDER)
        bs_norm  = ft.BorderSide(0, "transparent")
        bs       = bs_today if is_today else bs_norm
        return ft.Container(
            width=CELL_SIZE, height=CELL_SIZE,
            bgcolor=color,
            border_radius=2,
            border=ft.Border(bs, bs, bs, bs),
            tooltip=tip,
        )


def _build_heatmap_grid(num_days: int) -> ft.Control:
    completion_map = engine.get_daily_completion_map(num_days)
    minutes_map    = _day_minutes_lookup(num_days)
    today_str      = datetime.now().date().strftime("%Y-%m-%d")

    dates = list(completion_map.keys())
    if dates:
        pad = datetime.strptime(dates[0], "%Y-%m-%d").weekday()
    else:
        pad = 0
    padded = [None] * pad + dates

    weeks = [padded[i:i + DAYS_PER_WEEK] for i in range(0, len(padded), DAYS_PER_WEEK)]

    month_headers = []
    last_month    = ""
    for week in weeks:
        real = [d for d in week if d is not None]
        lbl  = ""
        if real:
            try:
                lbl = datetime.strptime(real[0], "%Y-%m-%d").strftime("%b")
            except ValueError:
                lbl = ""
        if lbl and lbl != last_month:
            last_month = lbl
            month_headers.append(ft.Container(
                width=CELL_SIZE, height=15,
                content=ft.Text(lbl, size=10, color="#8E9AA6", weight=ft.FontWeight.W_600),
                clip_behavior=ft.ClipBehavior.HARD_EDGE,
            ))
        else:
            month_headers.append(ft.Container(width=CELL_SIZE, height=15))

    week_cols = []
    for week in weeks:
        cells = []
        for date_str in week:
            if date_str is None:
                bs = ft.BorderSide(1, "rgba(255,255,255,0.05)")
                cells.append(ft.Container(
                    width=CELL_SIZE, height=CELL_SIZE,
                    bgcolor="rgba(255,255,255,0.03)",
                    border_radius=2,
                    border=ft.Border(bs, bs, bs, bs),
                ))
            else:
                cells.append(_build_cell(
                    date_str,
                    minutes_map.get(date_str, 0),
                    completion_map.get(date_str, 0),
                    is_today=(date_str == today_str),
                ))
        week_cols.append(ft.Column(controls=cells, spacing=CELL_GAP, tight=True))

    grid = ft.Column([
        ft.Row(controls=month_headers, spacing=CELL_GAP, tight=True),
        ft.Row(controls=week_cols,     spacing=CELL_GAP, tight=True),
    ], spacing=CELL_GAP, tight=True)

    scrollable = ft.Container(
        content=ft.Row([grid], scroll=ft.ScrollMode.ADAPTIVE),
        expand=True,
    )

    day_col = ft.Column([
        ft.Container(height=15 + CELL_GAP),
        *[ft.Container(
            height=CELL_SIZE,
            content=ft.Text(lbl, size=10, color="#8E9AA6", weight=ft.FontWeight.W_500),
            alignment=ft.Alignment(1, 0),
        ) for lbl in DAY_LABELS],
    ], spacing=CELL_GAP, tight=True)

    return ft.Row([
        ft.Container(content=day_col, width=30),
        scrollable,
    ], spacing=8, expand=True, vertical_alignment=ft.CrossAxisAlignment.START)


def _build_legend() -> ft.Row:
    steps = [
        (EMPTY_CELL_COLOR, "None"),
        (INTENSITY_RAMP[0], "1–24%"),
        (INTENSITY_RAMP[1], "25–49%"),
        (INTENSITY_RAMP[2], "50–74%"),
        (INTENSITY_RAMP[3], "75–99%"),
        (INTENSITY_RAMP[4], "100%+"),
    ]
    bs_e = ft.BorderSide(1, EMPTY_CELL_BORDER)
    swatches = [ft.Text("Less", size=10, color="grey600")]
    for color, label in steps:
        bs = bs_e if color == EMPTY_CELL_COLOR else ft.BorderSide(0, "transparent")
        swatches.append(ft.Container(
            width=CELL_SIZE, height=CELL_SIZE,
            bgcolor=color, border_radius=2,
            border=ft.Border(bs, bs, bs, bs),
            tooltip=label,
        ))
    swatches.append(ft.Text("More", size=10, color="grey600"))
    return ft.Row(controls=swatches, spacing=5,
                  alignment=ft.MainAxisAlignment.START)


def _build_focus_dna_panel(num_days: int) -> ft.Container:
    completion_map = engine.get_daily_completion_map(num_days)
    minutes_map    = _day_minutes_lookup(num_days)

    weekday_mins   = [0.0] * 7
    weekday_days   = [0]   * 7
    for date_str, mins in minutes_map.items():
        try:
            wd = datetime.strptime(date_str, "%Y-%m-%d").weekday()
            weekday_mins[wd]  += mins
            weekday_days[wd]  += 1
        except ValueError:
            pass

    weekday_avg = [
        weekday_mins[i] / weekday_days[i] if weekday_days[i] > 0 else 0
        for i in range(7)
    ]

    max_avg     = max(weekday_avg) if any(a > 0 for a in weekday_avg) else 1
    best_idx    = weekday_avg.index(max(weekday_avg))
    worst_active = [(i, weekday_avg[i]) for i in range(7) if weekday_avg[i] > 0]
    worst_idx   = min(worst_active, key=lambda x: x[1])[0] if worst_active else None

    total_mins  = sum(minutes_map.values())
    total_hours = total_mins / 60

    active_days = sum(1 for m in minutes_map.values() if m > 0)
    consistency = int((active_days / num_days) * 100) if num_days > 0 else 0

    streak      = engine.calculate_focus_streak()

    DAY_SHORT   = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
    BAR_H       = 56
    BAR_W       = 22
    BAR_CLR     = "#1E8C7E"
    BEST_CLR    = "#3FE0C5"

    bars = []
    for i, avg in enumerate(weekday_avg):
        h     = max(2, int((avg / max_avg) * BAR_H)) if avg > 0 else 2
        color = BEST_CLR if i == best_idx else BAR_CLR
        empty_h = BAR_H - h
        bar_col = ft.Column([
            ft.Container(height=empty_h, bgcolor="transparent"),
            ft.Container(
                width=BAR_W, height=h,
                bgcolor=color,
                border_radius=ft.BorderRadius(top_left=3, top_right=3,
                                              bottom_left=0, bottom_right=0),
                tooltip=f"{DAY_LABELS[i]}\nAvg: {int(avg)}m/day",
            ),
            ft.Text(DAY_SHORT[i], size=8, color="#8E9AA6",
                    text_align=ft.TextAlign.CENTER, width=BAR_W),
        ], spacing=2, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
           tight=True)
        bars.append(bar_col)

    bar_chart = ft.Column([
        ft.Text("Avg Focus / Weekday", size=10, color="#8E9AA6",
                weight=ft.FontWeight.W_600),
        ft.Container(height=4),
        ft.Row(controls=bars, spacing=4,
               alignment=ft.MainAxisAlignment.CENTER),
    ], spacing=0, horizontal_alignment=ft.CrossAxisAlignment.CENTER)

    def _chip(icon, label, value, color):
        return ft.Container(
            content=ft.Column([
                ft.Row([
                    ft.Icon(icon, size=13, color=color),
                    ft.Text(label, size=9, color="grey600"),
                ], spacing=4),
                ft.Text(value, size=15, weight=ft.FontWeight.BOLD, color=color),
            ], spacing=2, horizontal_alignment=ft.CrossAxisAlignment.START),
            bgcolor="rgba(255,255,255,0.04)",
            border_radius=8,
            padding=ft.Padding(10, 8, 10, 8),
            expand=True,
        )

    best_label  = DAY_LABELS[best_idx] if any(a > 0 for a in weekday_avg) else "—"
    worst_label = DAY_LABELS[worst_idx] if worst_idx is not None else "—"

    chips_row1 = ft.Row([
        _chip(ft.Icons.BOLT_ROUNDED,         "Total Hours",   f"{total_hours:.1f}h",       "#00FFFF"),
        _chip(ft.Icons.LOCAL_FIRE_DEPARTMENT_ROUNDED, "Streak", f"{streak}d",              "#FF6B35"),
    ], spacing=6)
    chips_row2 = ft.Row([
        _chip(ft.Icons.PERCENT_ROUNDED,      "Consistency",   f"{consistency}%",           "#00E676"),
        _chip(ft.Icons.STAR_ROUNDED,         "Best Day",      best_label,                  "#FFD740"),
    ], spacing=6)

    worst_row = ft.Row([
        ft.Container(
            content=ft.Row([
                ft.Icon(ft.Icons.TRENDING_DOWN_ROUNDED, size=12, color="#FF9100"),
                ft.Text("Weakest active day", size=9, color="grey600"),
                ft.Text(worst_label, size=11,
                        weight=ft.FontWeight.W_700, color="#FF9100"),
            ], spacing=6),
            bgcolor="rgba(255,145,0,0.07)",
            border_radius=8,
            padding=ft.Padding(10, 6, 10, 6),
            expand=True,
        )
    ])

    return ft.Container(
        content=ft.Column([
            ft.Text("Focus DNA", size=12,
                    weight=ft.FontWeight.W_700, color="#FFFFFF"),
            ft.Divider(height=8, color="rgba(255,255,255,0.06)"),
            bar_chart,
            ft.Container(height=8),
            chips_row1,
            ft.Container(height=4),
            chips_row2,
            ft.Container(height=4),
            worst_row,
        ], spacing=0),
        bgcolor="rgba(255,255,255,0.025)",
        border_radius=10,
        padding=ft.Padding(14, 12, 14, 12),
        width=260,
        border=ft.Border(
            ft.BorderSide(1, "rgba(255,255,255,0.07)"),
            ft.BorderSide(1, "rgba(255,255,255,0.07)"),
            ft.BorderSide(1, "rgba(255,255,255,0.07)"),
            ft.BorderSide(1, "rgba(255,255,255,0.07)"),
        ),
    )


def _build_badge_shelf_inline() -> ft.Container:
    """Badge shelf content for embedding inside the streak heatmap card."""
    import data_manager as dm
    unlocked = dm.get_unlocked_badges()
    if not unlocked:
        return ft.Container(
            content=ft.Row([
                ft.Icon(ft.Icons.EMOJI_EVENTS_OUTLINED, size=13, color="grey600"),
                ft.Text("No badges yet — keep going!", size=11,
                        color="grey600", italic=True),
            ], spacing=6),
            bgcolor="rgba(255,255,255,0.03)",
            border_radius=8,
            padding=ft.Padding(12, 8, 12, 8),
        )
    chips = []
    for bid in unlocked:
        defn = dm.BADGE_DEFINITIONS.get(bid, {})
        chips.append(ft.Container(
            content=ft.Row([
                ft.Text(defn.get("icon", "🏅"), size=16),
                ft.Text(defn.get("label", bid), size=11,
                        color="#E0E0E0", weight=ft.FontWeight.W_500),
            ], spacing=5),
            bgcolor="rgba(255,255,255,0.06)",
            border_radius=20,
            padding=ft.Padding(9, 4, 11, 4),
            tooltip=defn.get("desc", ""),
        ))
    return ft.Container(
        content=ft.Column([
            ft.Row([
                ft.Icon(ft.Icons.EMOJI_EVENTS_ROUNDED, size=13, color="#FFD740"),
                ft.Text("Achievements", size=11, color="#8E9AA6",
                        weight=ft.FontWeight.W_600),
            ], spacing=5),
            ft.Container(height=4),
            ft.Row(chips, spacing=6, wrap=True),
        ], spacing=0),
        bgcolor="rgba(255,255,255,0.03)",
        border_radius=8,
        padding=ft.Padding(12, 8, 12, 8),
    )


def build_streak_heatmap_panel(num_days: int = LOOKBACK_DAYS) -> ft.Container:
    streak = engine.calculate_focus_streak()
    streak_label = f"{streak} day{'s' if streak != 1 else ''}"

    heatmap_section = ft.Column([
        ft.Row([
            ft.Column([
                ft.Text("Focus Streak & Goal Completion",
                        size=13, weight=ft.FontWeight.W_600, color="#FFFFFF"),
                ft.Text(f"Past {num_days} days  ·  cyan border = today",
                        size=9, color="grey600", italic=True),
            ], spacing=2),
            ft.Container(
                content=ft.Row([
                    ft.Icon(ft.Icons.LOCAL_FIRE_DEPARTMENT_ROUNDED,
                            size=15, color="#FF6B35"),
                    ft.Text(streak_label, size=12,
                            weight=ft.FontWeight.W_700, color="#FF6B35"),
                ], spacing=4),
                bgcolor="rgba(255,107,53,0.12)",
                border_radius=20,
                padding=ft.Padding(10, 4, 12, 4),
            ),
        ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
        ft.Divider(height=8, color="rgba(255,255,255,0.05)"),
        ft.Container(height=6),
        ft.Container(
            content=_build_heatmap_grid(num_days),
            alignment=ft.Alignment(-1, 0),
        ),
        ft.Container(height=10),
        _build_legend(),
        ft.Container(height=10),
        _build_badge_shelf_inline(),
        ft.Container(height=2),
    ], spacing=4, expand=True)

    dna_panel = _build_focus_dna_panel(num_days)

    content = ft.Row([
        heatmap_section,
        ft.Container(width=12),
        dna_panel,
    ], expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH)

    return create_glass_card(content, theme_name=None, expand=True, height=340)