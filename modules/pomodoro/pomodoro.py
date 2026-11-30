import flet as ft
import asyncio
import logging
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
from modules.glass_theme import GLASS_THEMES, create_glass_card
from modules.color_palette import get_task_color
from modules.flet_compat import close_dialog, show_dialog, show_snackbar
from .clock_face import generate_precision_radial_clock

log = logging.getLogger("focusos")

_global_timer_session = None

# ── Native desktop notifications (Windows only) ──────────────────────────────
_toaster = None
if os.name == "nt":
    try:
        from win10toast import ToastNotifier
        _toaster = ToastNotifier()
    except ImportError:
        _toaster = None


def _notify(title: str, message: str, duration: int = 5) -> None:
    """
    Fires a native Windows toast notification. No-op on any other platform,
    and any failure here is swallowed so it can never interrupt the timer flow.
    threaded=True is required to avoid blocking the async tick loop.
    """
    if _toaster is None:
        return
    try:
        _toaster.show_toast(
            title,
            message,
            duration=duration,
            threaded=True,
        )
    except Exception:
        pass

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


def get_mini_timer_text() -> tuple:
    """
    Returns (display_string, should_be_visible).
    display_string: e.g. "23:41  ·  Reading  ▶"
    should_be_visible: True once the timer has been started at least once.
    """
    s = _global_timer_session
    if s is None:
        return "", False
    task = s.get("selected_task", "General Study")
    mode = s.get("current_mode", "Focus")
    running = s.get("timer_running", False)

    if mode == "Focus":
        remaining = s.get("total_focus_remaining", 0)
        seg_elapsed = s.get("current_segment_elapsed", 0)
        sprint_total = min(25 * 60, remaining + seg_elapsed)
        secs = max(0, sprint_total - seg_elapsed)
    else:
        secs = max(0, s.get("break_time_remaining", 0))

    mins, sec = divmod(secs, 60)
    time_str = f"{mins:02d}:{sec:02d}"
    icon = "▶" if running else "⏸"
    mode_label = "" if mode == "Focus" else f" [{mode}]"
    text = f"{time_str}  ·  {task}{mode_label}  {icon}"

    ever_started = (s.get("completed_sprints", 0) > 0
                    or s.get("current_segment_elapsed", 0) > 0
                    or running)
    return text, ever_started


def build_pomodoro(page: ft.Page):
    global _global_timer_session

    if _global_timer_session is None:
        _global_timer_session = {
            "timer_running": False,
            "current_mode": "Focus",
            "total_focus_remaining": 25 * 60,
            "current_segment_elapsed": 0,
            "break_time_remaining": 0,
            "completed_sprints": 0,
            "active_view": "Bars",
            "active_theme": "Glass Cyan",
            "selected_task": "General Study",
            "live_timer_text": None,
            "live_progress_bar": None,
            "sound_enabled": False,
            "sound_src": "None",
            "pending_task_selection": None,
            # ── Part 7: custom sound state ──────────────────────────────────
            "custom_sound_path": None,
            "custom_sound_name": None,
        }

    state = _global_timer_session
    data_now = dm.load_data()

    def get_config_durations():
        try:
            total_focus_mins = float(focus_input.value) if focus_input.value else 25.0
            short_mins = float(short_break_input.value) if short_break_input.value else 5.0
            long_mins = float(long_break_input.value) if long_break_input.value else 15.0
            interval_target = int(interval_input.value) if interval_input.value else 4
        except ValueError:
            total_focus_mins, short_mins, long_mins, interval_target = 25.0, 5.0, 15.0, 4
        return {
            "Total Focus": int(total_focus_mins * 60),
            "Short Break": int(short_mins * 60),
            "Long Break": int(long_mins * 60),
            "Interval Target": interval_target
        }

    def update_timer_display():
        config = get_config_durations()
        target_text = state["live_timer_text"] if state["live_timer_text"] else timer_text
        target_progress = state["live_progress_bar"] if state["live_progress_bar"] else progress_bar
        selected_task = state["selected_task"]
        active_color_token = _get_task_color(selected_task)

        if state["current_mode"] == "Focus":
            current_sprint_total = min(25 * 60, state["total_focus_remaining"] + state["current_segment_elapsed"])
            display_seconds = current_sprint_total - state["current_segment_elapsed"]
            mins, secs = divmod(max(0, display_seconds), 60)
            target_text.value = f"{mins:02d}:{secs:02d}"
            target_progress.value = min(1.0, state["current_segment_elapsed"] / current_sprint_total) if current_sprint_total > 0 else 0.0
            target_progress.color = active_color_token
        else:
            mins, secs = divmod(max(0, state["break_time_remaining"]), 60)
            target_text.value = f"{mins:02d}:{secs:02d}"
            target_break = config["Short Break"] if state["current_mode"] == "Short Break" else config["Long Break"]
            target_progress.value = min(1.0, (target_break - state["break_time_remaining"]) / target_break) if target_break > 0 else 1.0
            target_progress.color = "#FF1744" if state["current_mode"] == "Short Break" else "#D500F9"

        try:
            page.update()
        except Exception:
            pass

    def apply_config_changes(e):
        if not state["timer_running"]:
            config = get_config_durations()
            state["total_focus_remaining"] = config["Total Focus"]
            state["current_segment_elapsed"] = 0
            update_timer_display()

    async def tick():
        while state["timer_running"]:
            await asyncio.sleep(1)
            if not state["timer_running"]:
                break
            if state["current_mode"] == "Focus":
                if state["total_focus_remaining"] > 0:
                    state["total_focus_remaining"] -= 1
                    state["current_segment_elapsed"] += 1
                    if state["current_segment_elapsed"] % 60 == 0:
                        selected_task = state["selected_task"]
                        # log_focus() writes focus_logs AND hourly_task_distribution.
                        dm.log_focus(selected_task, 1)
                        refresh_analytics_display()
                    update_timer_display()
                    if state["current_segment_elapsed"] >= 25 * 60 and state["total_focus_remaining"] > 0:
                        handle_segment_completion(reached_25_min=True)
                        break
                else:
                    handle_segment_completion(reached_25_min=False)
                    break
            else:
                if state["break_time_remaining"] > 0:
                    state["break_time_remaining"] -= 1
                    update_timer_display()
                else:
                    auto_resume_focus()
                    break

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

    # ── Post-session note dialog ─────────────────────────────────────────────

    def _show_pomodoro_note_dialog(task_name: str, on_done_callback):
        note_field = ft.TextField(
            label="What did you accomplish?",
            label_style=ft.TextStyle(color="#00FFFF"),
            border_color="rgba(255,255,255,0.3)",
            focused_border_color="#00FFFF",
            multiline=True,
            min_lines=2,
            max_lines=4,
            width=380,
            text_size=13,
            color="#FFFFFF",
            hint_text="e.g. Finished chapter 3 review, drafted the intro…",
            hint_style=ft.TextStyle(color="rgba(255,255,255,0.35)"),
        )

        def _close_and_continue(save: bool):
            if save:
                note_text = (note_field.value or "").strip()
                if note_text:
                    try:
                        dm.add_pomodoro_note(task_name, note_text)
                    except Exception:
                        pass

            close_dialog(page, dialog)
            on_done_callback()

        dialog = ft.AlertDialog(
            modal=True,
            bgcolor="#1A2035",
            shape=ft.RoundedRectangleBorder(radius=14),
            title=ft.Row(
                [
                    ft.Icon(ft.Icons.EDIT_NOTE_ROUNDED, color="#00FFFF", size=22),
                    ft.Text(
                        "Sprint Complete! 🎯",
                        size=16,
                        weight=ft.FontWeight.BOLD,
                        color="#FFFFFF",
                    ),
                ],
                spacing=8,
            ),
            content=ft.Column(
                [
                    ft.Text(
                        f"Task: {task_name}",
                        size=12,
                        color="rgba(255,255,255,0.55)",
                        italic=True,
                    ),
                    ft.Container(height=6),
                    note_field,
                ],
                tight=True,
                spacing=4,
            ),
            actions=[
                ft.TextButton(
                    "Skip",
                    style=ft.ButtonStyle(color="rgba(255,255,255,0.45)"),
                    on_click=lambda _: _close_and_continue(save=False),
                ),
                ft.FilledButton(
                    "Save Note",
                    icon=ft.Icons.SAVE_ROUNDED,
                    style=ft.ButtonStyle(
                        bgcolor="#00FFFF",
                        color="#11151D",
                    ),
                    on_click=lambda _: _close_and_continue(save=True),
                ),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )

        try:
            show_dialog(page, dialog)
        except Exception:  # noqa: BLE001
            # Never strand the timer: if the note dialog cannot be shown, skip
            # the note and carry on with the break.
            log.exception("Could not show the sprint note dialog")
            on_done_callback()

    # ── Segment completion ───────────────────────────────────────────────────

    def handle_segment_completion(reached_25_min=True):
        config = get_config_durations()
        target_text = state["live_timer_text"] if state["live_timer_text"] else timer_text

        if reached_25_min:
            state["completed_sprints"] += 1
            state["current_segment_elapsed"] = 0

            if state["completed_sprints"] % config["Interval Target"] == 0:
                next_mode = "Long Break"
                state["break_time_remaining"] = config["Long Break"]
                break_color = "#D500F9"
                break_status = "Status: Auto Long Break! ☕"
            else:
                next_mode = "Short Break"
                state["break_time_remaining"] = config["Short Break"]
                break_color = "#FF1744"
                break_status = "Status: Auto Short Break! ⚡"

            _notify("Focus segment complete!",
                    f"Nice work on \"{state['selected_task']}\". Time for a break.")

            def _start_break_after_note():
                state["current_mode"] = next_mode
                target_text.color = break_color
                status_badge.value = break_status
                start_btn.visible = False
                stop_btn.visible = False
                skip_break_btn.visible = True
                update_timer_display()
                page.run_task(tick)

            _show_pomodoro_note_dialog(
                task_name=state["selected_task"],
                on_done_callback=_start_break_after_note,
            )

        else:
            reset_timer(None)

    def auto_resume_focus():
        target_text = state["live_timer_text"] if state["live_timer_text"] else timer_text
        state["current_mode"] = "Focus"
        state["current_segment_elapsed"] = 0

        selected_task = state["selected_task"]
        target_text.color = _get_task_color(selected_task)

        _notify("Break's over!", "Back to focus mode. You've got this.")

        status_badge.value = "Status: Continuing Focus Pool... 🎯"
        start_btn.visible, stop_btn.visible, skip_break_btn.visible = False, True, False
        update_timer_display()
        page.run_task(tick)

    def skip_break_clicked(e):
        state["break_time_remaining"] = 0
        auto_resume_focus()

    def start_timer(e):
        if not state["timer_running"] and state["total_focus_remaining"] > 0:
            state["timer_running"] = True
            target_text = state["live_timer_text"] if state["live_timer_text"] else timer_text

            state["selected_task"] = task_dropdown.value if task_dropdown.value else "General Study"
            target_text.color = _get_task_color(state["selected_task"])

            start_btn.disabled, stop_btn.disabled = True, False
            toggle_inputs(disabled=True)
            page.run_task(tick)
            page.update()

    def stop_timer(e):
        state["timer_running"] = False
        start_btn.disabled, stop_btn.disabled = False, True
        target_text = state["live_timer_text"] if state["live_timer_text"] else timer_text
        target_text.color = "#FFFFFF"
        toggle_inputs(disabled=False)
        page.update()

    def reset_timer(e):
        state["timer_running"] = False
        config = get_config_durations()
        state["current_mode"] = "Focus"
        state["total_focus_remaining"] = config["Total Focus"]
        state["current_segment_elapsed"] = state["break_time_remaining"] = state["completed_sprints"] = 0
        target_text = state["live_timer_text"] if state["live_timer_text"] else timer_text
        target_text.color = "#FFFFFF"
        status_badge.value = "Status: Ready to Excel 🎯"
        start_btn.visible, stop_btn.visible, start_btn.disabled, stop_btn.disabled, skip_break_btn.visible = True, True, False, True, False
        toggle_inputs(disabled=False)
        update_timer_display()
        refresh_analytics_display()

    def toggle_inputs(disabled=False):
        focus_input.disabled = short_break_input.disabled = long_break_input.disabled = interval_input.disabled = disabled
        try:
            focus_input.update(); short_break_input.update(); long_break_input.update(); interval_input.update()
        except Exception:
            pass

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
            total_time_badge.update()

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

            chart_title_label.update()
            chart_container_frame.update()
            legend_viewport_frame.content = build_dynamic_legend(data)
            legend_viewport_frame.update()
        except Exception:
            pass

    def on_task_changed(e):
        state["selected_task"] = task_dropdown.value if task_dropdown.value else "General Study"
        update_timer_display()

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
    state["real_clock_ref"] = real_clock_text
    # ────────────────────────────────────────────────────────────────────────

    progress_bar = ft.ProgressBar(value=0.0, color="#00FFFF", bgcolor="rgba(255,255,255,0.1)", width=320, height=6)

    state["live_timer_text"] = timer_text
    state["live_progress_bar"] = progress_bar

    default_durations = data_now.get("settings", {}).get("default_durations", {})

    focus_input = ft.TextField(label="Work (Min)", value=str(default_durations.get("focus", 150)), label_style=ft.TextStyle(color="#00FFFF"), border_color="rgba(255,255,255,0.2)", width=75, height=40, text_size=13, on_change=apply_config_changes)
    short_break_input = ft.TextField(label="Short (Min)", value=str(default_durations.get("short", 5)), label_style=ft.TextStyle(color="#00FFFF"), border_color="rgba(255,255,255,0.2)", width=75, height=40, text_size=13)
    long_break_input = ft.TextField(label="Long (Min)", value=str(default_durations.get("long", 15)), label_style=ft.TextStyle(color="#00FFFF"), border_color="rgba(255,255,255,0.2)", width=75, height=40, text_size=13)
    interval_input = ft.TextField(label="Interval", value=str(default_durations.get("interval", 3)), label_style=ft.TextStyle(color="#00FFFF"), border_color="rgba(255,255,255,0.2)", width=75, height=40, text_size=13)

    start_btn = ft.FilledButton("Start Focus", icon=ft.Icons.PLAY_ARROW_ROUNDED, style=ft.ButtonStyle(bgcolor="rgba(255,255,255,0.15)", color="#00FFFF"), disabled=state["timer_running"], on_click=start_timer)
    stop_btn = ft.FilledButton("Pause", icon=ft.Icons.PAUSE_ROUNDED, style=ft.ButtonStyle(bgcolor="rgba(255,255,255,0.15)", color="#FF1744"), disabled=not state["timer_running"], on_click=stop_timer)
    reset_btn = ft.IconButton(icon=ft.Icons.REPLAY_ROUNDED, icon_color="#FFFFFF", icon_size=24, tooltip="Reset Session Pool", on_click=reset_timer)
    skip_break_btn = ft.FilledButton("Skip Break (Resume Work)", icon=ft.Icons.SKIP_NEXT_ROUNDED, style=ft.ButtonStyle(bgcolor="#00FFFF", color="#11151D"), visible=False, on_click=skip_break_clicked)

    db_tasks = data_now.get("tasks", [])
    task_options = [ft.dropdown.Option("General Study")] + [ft.dropdown.Option(t["title"]) for t in db_tasks if not t["completed"]]

    task_dropdown = ft.Dropdown(label="Link Focus Session to Objective", label_style=ft.TextStyle(color="#00FFFF"), value="General Study", options=task_options, border_color="rgba(255,255,255,0.2)", width=340, on_select=on_task_changed)

    valid_task_keys = [opt.key for opt in task_options]
    if state["selected_task"] in valid_task_keys:
        task_dropdown.value = state["selected_task"]
    else:
        state["selected_task"] = "General Study"
        task_dropdown.value = "General Study"

    # ── Deep-link pre-fill (P12-T1) ──────────────────────────────────────────
    pending_task = state.get("pending_task_selection")
    if pending_task is not None:
        if pending_task in valid_task_keys:
            task_dropdown.value = pending_task
            state["selected_task"] = pending_task
        state["pending_task_selection"] = None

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
        path_field = ft.TextField(
            label="Full path to audio file (.mp3 / .wav / .ogg / .m4a)",
            label_style=ft.TextStyle(color="#00FFFF"),
            border_color="rgba(255,255,255,0.3)",
            focused_border_color="#00FFFF",
            width=420,
            text_size=12,
            color="#FFFFFF",
            hint_text="e.g. C:\\Users\\You\\Music\\focus.mp3",
            hint_style=ft.TextStyle(color="rgba(255,255,255,0.35)"),
        )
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
            close_dialog(page, dialog)
            _register_custom_sound(p)

        def _on_cancel(_):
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
        theme_name=state["active_theme"], width=380, height=310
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

    if state["timer_running"]:
        start_btn.disabled, stop_btn.disabled = True, False
        selected_task = state["selected_task"]
        active_color = _get_task_color(selected_task, data=data_now)
        if state["current_mode"] == "Focus":
            timer_text.color = active_color
            status_badge.value = "Status: Continuing Focus Pool... 🎯"
        elif state["current_mode"] == "Short Break":
            timer_text.color = "#FF1744"
            status_badge.value = "Status: Auto Short Break! ⚡"
            start_btn.visible, stop_btn.visible, skip_break_btn.visible = False, False, True
        else:
            timer_text.color = "#D500F9"
            status_badge.value = "Status: Auto Long Break! ☕"
            start_btn.visible, stop_btn.visible, skip_break_btn.visible = False, False, True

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

    toggle_inputs(disabled=state["timer_running"])
    update_timer_display()

    # ── Part 7 Change B: Real-time clock async loop ──────────────────────────
    async def real_clock_tick():
        """Updates the real-time clock every second, independent of the timer."""
        while True:
            await asyncio.sleep(1)
            try:
                real_clock_text.value = datetime.now().strftime("%H:%M:%S")
                real_clock_text.update()
            except Exception:
                break   # widget disposed — stop loop

    # Start real-time clock (runs independently of the focus timer)
    try:
        page.run_task(real_clock_tick)
    except Exception:
        pass
    # ────────────────────────────────────────────────────────────────────────

    def toggle_timer():
        if state["timer_running"]:
            stop_timer(None)
        else:
            start_timer(None)

    main_page_layout = ft.Row([
        ft.Column([
            ft.Text("Timer Configuration Engine", size=16, weight=ft.FontWeight.W_600, color="#00FFFF"),
            task_dropdown,
            sound_row,
            ft.Container(
                content=ft.Row([focus_input, short_break_input, long_break_input, interval_input], spacing=8, alignment=ft.MainAxisAlignment.CENTER),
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

    return main_page_layout, toggle_timer