"""
modules/pomodoro/controller.py
------------------------------
Owns the app's one timer and the one loop that drives it.

The Pomodoro page is rebuilt on every visit; the controller is not.  A page
attaches itself as the "view" and is redrawn while it is on screen.  The loop
keeps running after the user leaves, so sprints end (and are logged) on any tab.

A view provides:
    render()             redraw the timer from the engine's state
    show_durations()     put the configured durations into the input fields
    refresh_analytics()  redraw the charts after focus data changed
"""

from __future__ import annotations

import asyncio
import logging
import math
from typing import Callable, Optional

import flet as ft

import data_manager as dm
from modules import notify
from modules.flet_compat import show_snackbar

from .engine import (
    BREAK_COMPLETE,
    FOCUS,
    SESSION_COMPLETE,
    SPRINT_COMPLETE,
    Durations,
    PomodoroTimer,
    TimerEvent,
)
from .note_dialog import show_note_dialog

log = logging.getLogger("focusos.pomodoro")

TICK_SECONDS = 0.25     # how often the display catches up; timing does not depend on it

def _notify(title: str, message: str, duration: int = 5) -> None:
    """
    Desktop notification plus the chime, each only if its switch in Settings is
    on (see modules.notify). A failure is logged and never interrupts the timer.
    """
    notify.notify(title, message, duration=duration, sound=True)


def _default_durations() -> Durations:
    return Durations.from_minutes(dm.get_settings().get("default_durations"))


def find_task_id(title: str) -> Optional[str]:
    """The id of the one task with this title, or None if there is not exactly one."""
    matches = [t.get("id") for t in dm.load_data().get("tasks", []) if t.get("title") == title]
    return matches[0] if len(matches) == 1 else None


class PomodoroController:
    def __init__(self):
        self._defaults = _default_durations()
        self.timer = PomodoroTimer(self._defaults, save=self._save_session)
        self.page: Optional[ft.Page] = None
        self.view = None
        self._driver_page: Optional[ft.Page] = None
        self._data_changed = False

    def _save_session(self, record: dict) -> None:
        dm.save_focus_session(record)
        self._data_changed = True

    # ── View ─────────────────────────────────────────────────────────────────

    def attach(self, page: ft.Page, view) -> None:
        self.page = page
        self.view = view
        self._ensure_driver()

    def detach(self) -> None:
        self.view = None

    def refresh(self) -> None:
        data_changed, self._data_changed = self._data_changed, False
        if self.view is not None:
            self.view.render()
            if data_changed:
                self.view.refresh_analytics()
        for listener in list(_listeners):
            try:
                listener()
            except Exception:  # noqa: BLE001 - one listener must not stop the rest
                log.exception("Pomodoro listener failed")

    def sync_defaults(self) -> None:
        """Pick up durations changed in Settings, once the timer is idle."""
        defaults = _default_durations()
        if defaults != self._defaults and self.timer.configure(defaults):
            self._defaults = defaults

    # ── Commands ─────────────────────────────────────────────────────────────

    def start(self) -> None:
        self.timer.start()
        self.refresh()

    def pause(self) -> None:
        self._handle(self.timer.pause())
        self.refresh()

    def toggle(self) -> None:
        if self.timer.running:
            self.pause()
        else:
            self.start()

    def reset(self) -> None:
        self.timer.reset()
        self.sync_defaults()
        if self.view is not None:
            self.view.show_durations()
        self.refresh()

    def log_distraction(self) -> None:
        """Note that the user got distracted during this sprint (the D key / button)."""
        count = self.timer.note_distraction()
        if count:
            show_snackbar(self.page, f"Distraction noted ({count} this sprint). Back to it.", duration=1500)
        else:
            show_snackbar(self.page, "Start a focus sprint first; distractions are logged while it runs.",
                          duration=2000)

    def skip_break(self) -> None:
        self._handle(self.timer.skip_break(), skipped=True)
        self.refresh()

    def step(self) -> None:
        """One pass of the driver loop."""
        self._handle(self.timer.tick())
        self.refresh()

    # ── Events ───────────────────────────────────────────────────────────────

    def _handle(self, event: Optional[TimerEvent], *, skipped: bool = False) -> None:
        if event is None:
            return
        if event.kind == SPRINT_COMPLETE:
            _notify("Focus sprint complete!",
                    f"Nice work on \"{event.task}\". Time for a break.")

            def _start_break():
                # Only if that break is still the current, unstarted phase.
                if self.timer.phase_id == event.phase_id and self.timer.mode != FOCUS:
                    self.timer.start()
                self.refresh()

            show_note_dialog(self.page, event.task, event.session_id, _start_break)
        elif event.kind == BREAK_COMPLETE:
            if not skipped:
                _notify("Break's over!", "Back to focus mode. You've got this.")
        elif event.kind == SESSION_COMPLETE:
            message = "Focus total complete. Press Start for a new session."
            _notify("Session complete!", message)
            self.sync_defaults()
            if self.view is not None:
                self.view.show_durations()
            show_snackbar(self.page, message)

    # ── The one tick loop ────────────────────────────────────────────────────

    def _ensure_driver(self) -> None:
        if self.page is None or self._driver_page is self.page:
            return
        self._driver_page = self.page
        self.page.run_task(self._drive, self.page)

    async def _drive(self, page: ft.Page) -> None:
        try:
            while _controller is self and self._driver_page is page:
                await asyncio.sleep(TICK_SECONDS)
                if _controller is not self:
                    break
                try:
                    self.step()
                except Exception:  # noqa: BLE001 - keep the timer alive
                    log.exception("Pomodoro tick failed")
        finally:
            if self._driver_page is page:
                self._driver_page = None


# ── The app-wide instance ────────────────────────────────────────────────────

_controller: Optional[PomodoroController] = None
_listeners: list[Callable[[], None]] = []


def get_controller() -> PomodoroController:
    global _controller
    if _controller is None:
        _controller = PomodoroController()
    return _controller


def reset_controller() -> None:
    """Discard the timer and its loop (used by tests)."""
    global _controller
    _controller = None
    _listeners.clear()


def add_listener(listener: Callable[[], None]) -> None:
    """Call *listener* after every timer refresh (the floating mini timer)."""
    _listeners.append(listener)


def detach_view() -> None:
    """Tell the timer its page is no longer on screen."""
    if _controller is not None:
        _controller.detach()


def request_task(title: str) -> bool:
    """
    Select the task to focus on next.  Returns False if a sprint is in progress,
    in which case the task takes over when that sprint ends.
    """
    return get_controller().timer.request_task(title, find_task_id(title))


def forget_logged_focus() -> None:
    """Call after clearing focus logs so a sprint in progress does not restore them."""
    if _controller is not None:
        _controller.timer.forget_logged()


def get_mini_timer_text() -> tuple:
    """
    Returns (display_string, should_be_visible).
    display_string: e.g. "23:41  ·  Reading  ▶"
    should_be_visible: True once the timer has been started at least once.
    """
    if _controller is None:
        return "", False
    timer = _controller.timer
    mins, secs = divmod(math.ceil(timer.remaining - 1e-6), 60)
    icon = "▶" if timer.running else "⏸"
    mode_label = "" if timer.mode == FOCUS else f" [{timer.mode}]"
    text = f"{mins:02d}:{secs:02d}  ·  {timer.task}{mode_label}  {icon}"
    return text, timer.started
