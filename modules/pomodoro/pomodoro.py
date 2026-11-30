import flet as ft
import logging
import math
import sys
import os
from datetime import datetime

try:
    # Flet 0.85 moved Audio out of the core package: pip install flet-audio
    import flet_audio as fta
except ImportError:
    fta = None

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(os.path.dirname(CURRENT_DIR))
if PROJECT_ROOT not in sys.path:
    sys.path.append(PROJECT_ROOT)

import data_manager as dm
from modules import shortcuts
from modules.glass_theme import GLASS_THEMES, create_glass_card
from modules.color_palette import get_task_color
from modules.flet_compat import close_dialog, show_dialog, show_snackbar
from .clock_face import generate_precision_radial_clock
from .controller import find_task_id, get_controller
from .engine import DEFAULT_TASK, FOCUS, LONG_BREAK, Durations

log = logging.getLogger("focusos")

# Page preferences kept across tab switches (the timer lives in the controller).
_view_state: dict = {
    "active_view": "Bars",
    "active_theme": "Glass Cyan",
    "sound_enabled": False,
    "sound_src": "None",
    "custom_sound_path": None,
    "custom_sound_name": None,
}

# ── Ambient sound constants ──────────────────────────────────────────────────
AMBIENT_SOUNDS = {
    "None":        None,
    "Rain":        "assets/sounds/rain.mp3",
    "White Noise": "assets/sounds/white_noise.mp3",
    "Lo-fi":       "assets/sounds/lofi.mp3",
}

# The live ambient-audio service.  Module level on purpose: the Pomodoro page
# is rebuilt on every tab switch, but the sound must keep playing.
_ambient: dict = {"audio": None}


def _get_task_color(task_name, data=None):
    try:
        if data is None:
            data = dm.load_data()
        db_tasks = [t["title"] for t in data.get("tasks", [])]
    except Exception:
        db_tasks = []
    return get_task_color(task_name, all_known_tasks=db_tasks)


def _push(control) -> None:
    """Send a control's changes to the window, if it is on screen."""
    try:
        control.update()
    except RuntimeError:  # not mounted (yet)
        pass


def _apply(control, **values) -> None:
    """Set properties on a control and redraw it only if something changed."""
    changed = False
    for name, value in values.items():
        if getattr(control, name) != value:
            setattr(control, name, value)
            changed = True
    if changed:
        _push(control)


class _View:
    """What the controller needs from the page that is on screen."""

    def __init__(self, render, show_durations, refresh_analytics):
        self.render = render
        self.show_durations = show_durations
        self.refresh_analytics = refresh_analytics


def build_pomodoro(page: ft.Page):
    controller = get_controller()
    timer = controller.timer
    controller.detach()          # the previous copy of this page is gone
    controller.sync_defaults()
    state = _view_state
    data_now = dm.load_data()
    task_colors: dict = {}       # looked up once per task, not once per second

    def task_color(task_name):
        if task_name not in task_colors:
            task_colors[task_name] = _get_task_color(task_name)
        return task_colors[task_name]

    # ── Ambient sound helpers ────────────────────────────────────────────────

    def _resolve_sound_file(src: str) -> str:
        """Path on disk for a sound source (bundled sounds are repo-relative)."""
        return src if os.path.isabs(src) else os.path.join(PROJECT_ROOT, src)

    def _sound_unavailable(reason: str) -> None:
        """Turn ambient sound off again and tell the user why."""
        state["sound_enabled"] = False
        sound_toggle.value = False
        try:
            sound_toggle.update()
        except RuntimeError:  # the Pomodoro page is not on screen right now
            pass
        show_snackbar(page, reason, bgcolor="#7A1F1F", duration=5000)

    async def _sync_ambient_audio():
        """
        Make the audio player match state["sound_enabled"] / state["sound_src"].

        Runs on the page's event loop: flet_audio.Audio is an async service, and
        a service only attaches to the page when it is created from page context.
        """
        old = _ambient["audio"]
        _ambient["audio"] = None
        if old is not None:
            try:
                await old.pause()
            except Exception:  # noqa: BLE001 - the old player may already be gone
                log.debug("Could not pause the previous ambient sound", exc_info=True)

        if not state["sound_enabled"]:
            return
        src = AMBIENT_SOUNDS.get(state["sound_src"])
        if not src:
            return
        if fta is None:
            _sound_unavailable("Ambient sound needs the flet-audio package: "
                               "pip install flet-audio==0.85.3")
            return
        if not os.path.isfile(_resolve_sound_file(src)):
            _sound_unavailable(f"Sound file not found: {src}")
            return
        _ambient["audio"] = fta.Audio(
            src=src,
            autoplay=True,
            volume=0.6,
            release_mode=fta.ReleaseMode.LOOP,   # ambient sound repeats until switched off
        )

    def _apply_sound_state():
        page.run_task(_sync_ambient_audio)

    def on_sound_toggle(e):
        state["sound_enabled"] = sound_toggle.value
        _apply_sound_state()

    def on_sound_select(e):
        state["sound_src"] = sound_dropdown.value or "None"
        if state["sound_enabled"]:
            _apply_sound_state()

    # ── Timer display ────────────────────────────────────────────────────────

    def render():
        """Redraw the timer card from the engine; only changed controls are sent."""
        mins, secs = divmod(math.ceil(timer.remaining - 1e-6), 60)
        progress = min(1.0, int(timer.elapsed + 1e-6) / timer.planned)
        running = timer.running

        if timer.mode == FOCUS:
            accent = task_color(timer.task)
            text_color = accent if running else "#FFFFFF"
            if running:
                status = f"Status: Focus sprint {timer.completed_sprints + 1} 🎯"
            elif timer.in_sprint:
                status = "Status: Paused ⏸"
            else:
                status = "Status: Ready to Excel 🎯"
            start_label = "Resume" if timer.in_sprint and not running else "Start Focus"
        else:
            long_break = timer.mode == LONG_BREAK
            accent = text_color = "#D500F9" if long_break else "#FF1744"
            untouched = timer.elapsed == 0
            if running:
                status = f"Status: Auto {timer.mode}! {'☕' if long_break else '⚡'}"
            else:
                status = f"Status: {timer.mode} {'ready' if untouched else 'paused'} ⏸"
            start_label = "Start Break" if running or untouched else "Resume"

        _apply(timer_text, value=f"{mins:02d}:{secs:02d}", color=text_color)
        _apply(progress_bar, value=progress, color=accent)
        _apply(status_badge, value=status)
        _apply(start_btn, content=start_label, disabled=running)
        _apply(stop_btn, disabled=not running)
        _apply(skip_break_btn, visible=timer.mode != FOCUS)
        for field in duration_inputs.values():
            _apply(field, disabled=not timer.idle)
        if timer.task not in [option.key for option in task_dropdown.options]:
            task_dropdown.options.append(ft.dropdown.Option(timer.task))
            _push(task_dropdown)
        _apply(task_dropdown, value=timer.task, disabled=timer.in_sprint)
        _apply(real_clock_text, value=datetime.now().strftime("%H:%M:%S"))

    def show_durations():
        for key, text in timer.durations.as_minutes().items():
            _apply(duration_inputs[key], value=text)

    def apply_config_changes(e):
        entered = {key: field.value for key, field in duration_inputs.items()}
        if timer.configure(Durations.from_minutes(entered)):
            controller.refresh()

    def tidy_config_fields(e):
        """On leaving a field, show the value that is actually in use."""
        if timer.idle:
            show_durations()

    def start_timer(e):
        controller.start()

    def stop_timer(e):
        controller.pause()

    def reset_timer(e):
        controller.reset()

    def skip_break_clicked(e):
        controller.skip_break()

    def calculate_total_daily_focus(data):
        distribution = data.get("hourly_task_distribution", {})
        today = datetime.now().strftime("%Y-%m-%d")
        today_distribution = distribution.get(today, {})
        total = 0
        for hour_data in today_distribution.values():
            if isinstance(hour_data, dict):
                total += sum(hour_data.values())
        return total

    def change_page_atmosphere(e):
        state["active_theme"] = theme_dropdown.value
        colors = GLASS_THEMES[state["active_theme"]]

        glass_border = ft.Border(
            top=ft.BorderSide(1, colors["border"]), bottom=ft.BorderSide(1, colors["border"]),
            left=ft.BorderSide(1, colors["border"]), right=ft.BorderSide(1, colors["border"])
        )
        left_timer_card.bgcolor = colors["card_bg"]
        left_timer_card.border = glass_border
        right_chart_card.bgcolor = colors["card_bg"]
        right_chart_card.border = glass_border
        left_timer_card.update()
        right_chart_card.update()

    def toggle_chart_view(e):
        state["active_view"] = "Bars" if view_toggle.selected_index == 0 else "Clock"
        refresh_analytics_display()

    def generate_custom_bars(data):
        distribution = data.get("hourly_task_distribution", {})
        today = datetime.now().strftime("%Y-%m-%d")
        today_distribution = distribution.get(today, {})
        target_hours = [0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22]
        columns = []
        hour_totals = []

        for hour in target_hours:
            hour_dict = today_distribution.get(str(hour), {})
            total_mins = sum(hour_dict.values()) if isinstance(hour_dict, dict) else 0
            hour_totals.append(total_mins)

            total_bar_height = max(4, int((total_mins / 60) * 180))
            transparent_space_height = 180 - total_bar_height
            stacked_segments = []

            if total_mins > 0:
                for task_name, task_mins in hour_dict.items():
                    if task_mins > 0:
                        segment_ratio = task_mins / total_mins
                        segment_height = max(2, int(segment_ratio * total_bar_height))
                        segment_color = _get_task_color(task_name, data=data)
                        stacked_segments.append(
                            ft.Container(
                                width=18,
                                height=segment_height,
                                bgcolor=segment_color,
                                border_radius=2,
                                tooltip=f"{hour:02d}:00 - {task_name} ({int(task_mins)}m)"
                            )
                        )
            else:
                stacked_segments.append(
                    ft.Container(width=18, height=4, bgcolor="rgba(255,255,255,0.02)", border_radius=2)
                )

            columns.append(
                ft.Column([
                    ft.Text(f"{int(total_mins)}m" if total_mins > 0 else "", size=8, color="#FFFFFF", weight=ft.FontWeight.W_500),
                    ft.Container(width=18, height=transparent_space_height, bgcolor="transparent"),
                    ft.Column(controls=stacked_segments, spacing=1, alignment=ft.MainAxisAlignment.END),
                    ft.Text(f"{hour:02d}", size=9, color="#FFFFFF", weight=ft.FontWeight.BOLD)
                ], spacing=2, horizontal_alignment=ft.CrossAxisAlignment.CENTER)
            )

        avg_mins = (sum(hour_totals) / len(hour_totals)) if hour_totals else 0
        avg_bar_height = max(4, int((avg_mins / 60) * 180))
        avg_transparent_height = 180 - avg_bar_height
        avg_border = ft.Border(
            top=ft.BorderSide(1, "#FFD54F"), bottom=ft.BorderSide(1, "#FFD54F"),
            left=ft.BorderSide(1, "#FFD54F"), right=ft.BorderSide(1, "#FFD54F")
        )
        columns.append(
            ft.Column([
                ft.Text(f"{int(avg_mins)}m" if avg_mins > 0 else "", size=8, color="#FFD54F", weight=ft.FontWeight.W_500),
                ft.Container(width=18, height=avg_transparent_height, bgcolor="transparent"),
                ft.Container(
                    width=18,
                    height=avg_bar_height,
                    bgcolor="rgba(255,213,79,0.18)",
                    border_radius=2,
                    border=avg_border,
                    tooltip=f"Average across sampled hours: {int(avg_mins)}m"
                ),
                ft.Text("AVG", size=9, color="#FFD54F", weight=ft.FontWeight.BOLD)
            ], spacing=2, horizontal_alignment=ft.CrossAxisAlignment.CENTER)
        )

        return ft.Row(controls=columns, alignment=ft.MainAxisAlignment.SPACE_BETWEEN, expand=True)

    def build_dynamic_legend(data):
        distribution = data.get("hourly_task_distribution", {})
        today = datetime.now().strftime("%Y-%m-%d")
        today_distribution = distribution.get(today, {})
        task_totals = {}
        for hour_data in today_distribution.values():
            if isinstance(hour_data, dict):
                for task, mins in hour_data.items():
                    task_totals[task] = task_totals.get(task, 0) + mins

        legend_items = []
        for task_name, total_mins in task_totals.items():
            color = _get_task_color(task_name, data=data)
            legend_items.append(
                ft.Row([
                    ft.Container(width=10, height=10, bgcolor=color, border_radius=2),
                    ft.Text(f"{task_name} ({int(total_mins)}m)", size=11, color="#FFFFFF", weight=ft.FontWeight.W_500)
                ], spacing=6, alignment=ft.MainAxisAlignment.START)
            )
        return ft.Row(controls=legend_items, alignment=ft.MainAxisAlignment.START, wrap=True, spacing=16)

    def refresh_analytics_display():
        try:
            data = dm.load_data()
            total_time_badge.value = f"{int(calculate_total_daily_focus(data))}m"
            _push(total_time_badge)

            distribution = data.get("hourly_task_distribution", {})
            today = datetime.now().strftime("%Y-%m-%d")
            today_dist = distribution.get(today, {})

            clock_color_map = {}
            for hour_data in today_dist.values():
                if isinstance(hour_data, dict):
                    for t in hour_data.keys():
                        clock_color_map[t] = _get_task_color(t, data=data)

            if state["active_view"] == "Bars":
                chart_container_frame.content = generate_custom_bars(data)
                chart_title_label.value = "Chronological Linear Distribution (Hours vs Mins)"
            else:
                chart_container_frame.content = generate_precision_radial_clock(today_dist, clock_color_map)
                chart_title_label.value = "24-Hour Minute-Precision Contextual Task Clock"

            _push(chart_title_label)
            _push(chart_container_frame)
            legend_viewport_frame.content = build_dynamic_legend(data)
            _push(legend_viewport_frame)
        except Exception:  # noqa: BLE001 - a chart problem must not stop the timer
            log.exception("Could not refresh the focus charts")

    def on_task_changed(e):
        title = task_dropdown.value or DEFAULT_TASK
        timer.set_task(title, find_task_id(title))
        controller.refresh()

    # --- UI CONTROLS INITIALIZATION ---
    status_badge = ft.Text("Status: Ready to Excel 🎯", size=14, weight=ft.FontWeight.W_500, color="#FFFFFF")
    timer_text = ft.Text("25:00", size=68, weight=ft.FontWeight.BOLD, color="#FFFFFF", font_family="Courier New")

    # ── Part 7 Change B: Real-time clock widget ──────────────────────────────
    real_clock_text = ft.Text(
        datetime.now().strftime("%H:%M:%S"),
        size=14,
        color="rgba(255,255,255,0.35)",
        font_family="Courier New",
        weight=ft.FontWeight.W_500,
        tooltip="Current local time",
    )
    # ────────────────────────────────────────────────────────────────────────

    progress_bar = ft.ProgressBar(value=0.0, color="#00FFFF", bgcolor="rgba(255,255,255,0.1)", width=320, height=6)

    def duration_field(label, key, tooltip, width=68):
        return shortcuts.track_focus(ft.TextField(
            label=label, value=timer.durations.as_minutes()[key], tooltip=tooltip,
            label_style=ft.TextStyle(color="#00FFFF"), border_color="rgba(255,255,255,0.2)",
            width=width, height=40, text_size=13,
            on_change=apply_config_changes, on_blur=tidy_config_fields,
        ))

    duration_inputs = {
        "focus": duration_field("Total", "focus", "Total focus time for the session (minutes)"),
        "sprint": duration_field("Sprint", "sprint", "Length of one focus sprint (minutes)"),
        "short": duration_field("Short", "short", "Short break (minutes)"),
        "long": duration_field("Long", "long", "Long break (minutes)"),
        "interval": duration_field("Interval", "interval",
                                   "A long break follows every Nth sprint", width=84),
    }

    start_btn = ft.FilledButton("Start Focus", icon=ft.Icons.PLAY_ARROW_ROUNDED, style=ft.ButtonStyle(bgcolor="rgba(255,255,255,0.15)", color="#00FFFF"), on_click=start_timer)
    stop_btn = ft.FilledButton("Pause", icon=ft.Icons.PAUSE_ROUNDED, style=ft.ButtonStyle(bgcolor="rgba(255,255,255,0.15)", color="#FF1744"), disabled=True, on_click=stop_timer)
    reset_btn = ft.IconButton(icon=ft.Icons.REPLAY_ROUNDED, icon_color="#FFFFFF", icon_size=24, tooltip="Reset Session Pool", on_click=reset_timer)
    skip_break_btn = ft.FilledButton("Skip Break (Resume Work)", icon=ft.Icons.SKIP_NEXT_ROUNDED, style=ft.ButtonStyle(bgcolor="#00FFFF", color="#11151D"), visible=False, on_click=skip_break_clicked)

    db_tasks = data_now.get("tasks", [])
    task_options = [ft.dropdown.Option(DEFAULT_TASK)] + [ft.dropdown.Option(t["title"]) for t in db_tasks if not t["completed"]]

    task_dropdown = ft.Dropdown(label="Link Focus Session to Objective", label_style=ft.TextStyle(color="#00FFFF"), value=DEFAULT_TASK, options=task_options, border_color="rgba(255,255,255,0.2)", width=340, on_select=on_task_changed)

    # A task finished or deleted since it was picked is dropped, unless a sprint
    # on it is still in progress.
    valid_task_keys = [opt.key for opt in task_options]
    if not timer.in_sprint and timer.task not in valid_task_keys:
        timer.set_task(DEFAULT_TASK)

    theme_dropdown = ft.Dropdown(label="Customize Glass Tint", label_style=ft.TextStyle(color="#00FFFF"), value=state["active_theme"], options=[ft.dropdown.Option(t) for t in GLASS_THEMES.keys()], border_color="rgba(255,255,255,0.2)", width=340, on_select=change_page_atmosphere)

    # ── Ambient sound controls ───────────────────────────────────────────────
    sound_toggle = ft.Switch(
        value=state["sound_enabled"],
        active_color="#00FFFF",
        inactive_thumb_color="rgba(255,255,255,0.4)",
        inactive_track_color="rgba(255,255,255,0.12)",
        on_change=on_sound_toggle,
        tooltip="Toggle ambient sound",
    )

    sound_dropdown = ft.Dropdown(
        label="Ambient Sound",
        label_style=ft.TextStyle(color="#00FFFF"),
        value=state["sound_src"],
        options=[ft.dropdown.Option(k) for k in AMBIENT_SOUNDS.keys()],
        border_color="rgba(255,255,255,0.2)",
        width=190,
        text_size=13,
        on_select=on_sound_select,
    )

    # ── Part 7 Change A: Custom sound via path dialog ───────────────────────
    def _register_custom_sound(path: str):
        """Validate path and add it to the dropdown."""
        path = path.strip()
        if not path:
            return
        if not os.path.isfile(path):
            return
        name = os.path.basename(path)
        state["custom_sound_path"] = path
        state["custom_sound_name"] = name
        existing_keys = [opt.key for opt in sound_dropdown.options]
        if name not in existing_keys:
            sound_dropdown.options.append(ft.dropdown.Option(key=name, text=f"🎵 {name}"))
        sound_dropdown.value = name
        state["sound_src"] = name
        AMBIENT_SOUNDS[name] = path
        try:
            sound_dropdown.update()
        except Exception:
            pass
        if state["sound_enabled"]:
            _apply_sound_state()

    def _open_custom_sound_dialog(e):
        path_field = shortcuts.track_focus(ft.TextField(
            label="Full path to audio file (.mp3 / .wav / .ogg / .m4a)",
            label_style=ft.TextStyle(color="#00FFFF"),
            border_color="rgba(255,255,255,0.3)",
            focused_border_color="#00FFFF",
            width=420,
            text_size=12,
            color="#FFFFFF",
            hint_text="e.g. C:\\Users\\You\\Music\\focus.mp3",
            hint_style=ft.TextStyle(color="rgba(255,255,255,0.35)"),
        ))
        error_text = ft.Text("", color="#FF1744", size=11)

        def _on_confirm(_):
            p = path_field.value or ""
            if not p.strip():
                error_text.value = "Please enter a file path."
                try: error_text.update()
                except Exception: pass
                return
            if not os.path.isfile(p.strip()):
                error_text.value = "File not found. Check the path and try again."
                try: error_text.update()
                except Exception: pass
                return
            shortcuts.release_focus(path_field)
            close_dialog(page, dialog)
            _register_custom_sound(p)

        def _on_cancel(_):
            shortcuts.release_focus(path_field)
            close_dialog(page, dialog)

        dialog = ft.AlertDialog(
            modal=True,
            bgcolor="#1A2035",
            shape=ft.RoundedRectangleBorder(radius=14),
            title=ft.Row([
                ft.Icon(ft.Icons.AUDIO_FILE_ROUNDED, color="#00FFFF", size=22),
                ft.Text("Add Custom Sound", size=15, weight=ft.FontWeight.BOLD, color="#FFFFFF"),
            ], spacing=8),
            content=ft.Column([
                ft.Text(
                    "Paste the full file path to your audio file:",
                    size=12, color="rgba(255,255,255,0.6)",
                ),
                ft.Container(height=4),
                path_field,
                error_text,
            ], tight=True, spacing=6),
            actions=[
                ft.TextButton("Cancel",
                    style=ft.ButtonStyle(color="rgba(255,255,255,0.45)"),
                    on_click=_on_cancel,
                ),
                ft.FilledButton("Add Sound",
                    icon=ft.Icons.ADD_ROUNDED,
                    style=ft.ButtonStyle(bgcolor="#00FFFF", color="#11151D"),
                    on_click=_on_confirm,
                ),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        show_dialog(page, dialog)
    # ────────────────────────────────────────────────────────────────────────

    sound_row = ft.Container(
        content=ft.Row(
            [
                ft.Icon(ft.Icons.MUSIC_NOTE_ROUNDED, color="#00FFFF", size=18),
                ft.Text("Ambient", size=12, color="#FFFFFF", weight=ft.FontWeight.W_500),
                sound_toggle,
                sound_dropdown,
                # ── Part 7 Change A: Custom sound button (path dialog) ────────
                ft.IconButton(
                    icon=ft.Icons.UPLOAD_FILE_ROUNDED,
                    icon_color="#45A29E",
                    icon_size=18,
                    tooltip="Add custom sound file",
                    on_click=_open_custom_sound_dialog,
                ),
                # ─────────────────────────────────────────────────────────────
            ],
            spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        bgcolor="rgba(255,255,255,0.04)",
        border_radius=8,
        padding=ft.Padding(top=6, bottom=6, left=10, right=10),
        border=ft.Border(
            top=ft.BorderSide(1, "rgba(255,255,255,0.08)"),
            bottom=ft.BorderSide(1, "rgba(255,255,255,0.08)"),
            left=ft.BorderSide(1, "rgba(255,255,255,0.08)"),
            right=ft.BorderSide(1, "rgba(255,255,255,0.08)"),
        ),
        width=380,
    )
    # ────────────────────────────────────────────────────────────────────────

    view_toggle = ft.CupertinoSegmentedButton(
        controls=[
            ft.Text("Bar Timeline View", size=13, weight=ft.FontWeight.W_600, width=130, text_align=ft.TextAlign.CENTER),
            ft.Text("Precision Clock View", size=13, weight=ft.FontWeight.W_600, width=140, text_align=ft.TextAlign.CENTER)
        ],
        selected_index=(0 if state["active_view"] == "Bars" else 1),
        selected_color="#00FFFF", unselected_color="#1E2631", border_color="rgba(255,255,255,0.15)",
        on_change=toggle_chart_view
    )

    total_time_badge = ft.Text(f"{int(calculate_total_daily_focus(data_now))}m", size=26, weight=ft.FontWeight.BOLD, color="#00FFFF")
    chart_title_label = ft.Text(
        "Chronological Linear Distribution (Hours vs Mins)" if state["active_view"] == "Bars" else "24-Hour Minute-Precision Contextual Task Clock",
        size=12, color="#FFFFFF", weight=ft.FontWeight.W_600
    )

    distribution = data_now.get("hourly_task_distribution", {})
    today = datetime.now().strftime("%Y-%m-%d")
    today_distribution_data = distribution.get(today, {})

    clock_color_map = {}
    for hour_data in today_distribution_data.values():
        if isinstance(hour_data, dict):
            for t in hour_data.keys():
                clock_color_map[t] = _get_task_color(t, data=data_now)

    if state["active_view"] == "Bars":
        frame_content_view = generate_custom_bars(data_now)
    else:
        frame_content_view = generate_precision_radial_clock(today_distribution_data, clock_color_map)

    chart_container_frame = ft.Container(content=frame_content_view, expand=True, alignment=ft.alignment.Alignment(0, 0))
    legend_viewport_frame = ft.Container(content=build_dynamic_legend(data_now), padding=ft.Padding(top=5, bottom=0, left=0, right=0))

    left_timer_card = create_glass_card(
        content_control=ft.Column([
            status_badge,
            timer_text,
            real_clock_text,    # ← Part 7 Change B: real-time clock below focus timer
            ft.Container(content=progress_bar, padding=10),
            ft.Row([start_btn, stop_btn, reset_btn], alignment=ft.MainAxisAlignment.CENTER, spacing=8),
            ft.Container(content=skip_break_btn, padding=5)
        ], alignment=ft.MainAxisAlignment.CENTER, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
        theme_name=state["active_theme"], width=380, height=350
    )

    right_chart_card = create_glass_card(
        content_control=ft.Column([
            chart_title_label,
            ft.Container(height=10),
            chart_container_frame,
            ft.Divider(height=15, color="rgba(255,255,255,0.08)"),
            legend_viewport_frame
        ]),
        theme_name=state["active_theme"], expand=True
    )

    # Restore ambient audio if it was active before a tab switch.
    if state["sound_enabled"] and _ambient["audio"] is None:
        _apply_sound_state()

    # ── Part 7 Change A: Restore custom sound dropdown option across tab switches ──
    if state.get("custom_sound_name") and state.get("custom_sound_path"):
        AMBIENT_SOUNDS[state["custom_sound_name"]] = state["custom_sound_path"]
        existing_keys = [opt.key for opt in sound_dropdown.options]
        if state["custom_sound_name"] not in existing_keys:
            sound_dropdown.options.append(
                ft.dropdown.Option(
                    key=state["custom_sound_name"],
                    text=f"🎵 {state['custom_sound_name']}",
                )
            )
    # ────────────────────────────────────────────────────────────────────────

    # Draw the current state, then let the controller's loop keep it current.
    render()
    controller.attach(page, _View(render, show_durations, refresh_analytics_display))

    main_page_layout = ft.Row([
        ft.Column([
            ft.Text("Timer Configuration Engine", size=16, weight=ft.FontWeight.W_600, color="#00FFFF"),
            task_dropdown,
            sound_row,
            ft.Container(
                content=ft.Row(list(duration_inputs.values()), spacing=6, alignment=ft.MainAxisAlignment.CENTER),
                padding=ft.Padding(top=5, right=0, bottom=5, left=0)
            ),
            left_timer_card
        ], spacing=10, width=380),
        ft.VerticalDivider(width=30, color="rgba(255,255,255,0.1)"),
        ft.Column([
            ft.Row([
                ft.Text("Performance Analytics", size=18, weight=ft.FontWeight.W_600, color="#00FFFF"),
                view_toggle
            ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
            ft.Container(
                content=ft.Row([
                    ft.Column([
                        ft.Text("TOTAL TRACKED TODAY", size=10, color="#FFFFFF", weight=ft.FontWeight.BOLD),
                        total_time_badge
                    ]),
                    ft.VerticalDivider(width=20, color="rgba(255,255,255,0.1)"),
                    ft.Text("Real-time distributed metrics linking specific focus sessions to your task color objectives.", size=12, color="#FFFFFF", expand=True)
                ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                bgcolor="rgba(255, 255, 255, 0.05)", padding=12, border_radius=10, blur=10,
                border=ft.Border(
                    top=ft.BorderSide(1, "rgba(255,255,255,0.1)"), bottom=ft.BorderSide(1, "rgba(255,255,255,0.1)"),
                    left=ft.BorderSide(1, "rgba(255,255,255,0.1)"), right=ft.BorderSide(1, "rgba(255,255,255,0.1)")
                )
            ),
            right_chart_card
        ], expand=True, spacing=10)
    ], expand=True)

    return main_page_layout, controller.toggle