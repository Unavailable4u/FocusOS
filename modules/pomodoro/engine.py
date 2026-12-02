"""
modules/pomodoro/engine.py
--------------------------
The Pomodoro timer itself: pure Python, no Flet and no disk access.

Time is never counted in ticks.  While a phase runs, the engine remembers when
it started on two clocks and derives the elapsed time from them:

* ``clock`` (``time.monotonic``) never jumps, so changing the system time
  backwards cannot stall the timer;
* ``wall`` (``time.time``) keeps counting while the computer sleeps, which the
  monotonic clock does not do on every platform.

The larger of the two differences wins.  ``tick()`` may therefore be called
late, rarely or twice in a row without changing the result.

One focus sprint produces one *session record*.  The record is handed to the
``save`` callback every time a new whole minute has been focused (so closing the
app loses less than a minute), and again on pause, completion and reset.  It
always carries the same id, so saving it again replaces the earlier copy.
"""

from __future__ import annotations

import logging
import math
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Mapping, Optional

log = logging.getLogger("focusos.pomodoro")

FOCUS = "Focus"
SHORT_BREAK = "Short Break"
LONG_BREAK = "Long Break"

DEFAULT_TASK = "General Study"

# Event kinds returned by the timer.
SPRINT_COMPLETE = "sprint_complete"    # a focus sprint ended; a break is ready
BREAK_COMPLETE = "break_complete"      # a break ended; the next sprint started
SESSION_COMPLETE = "session_complete"  # the last break ended; the total is used up

# Keys match data["settings"]["default_durations"]; "focus" is the session total.
DEFAULT_MINUTES = {"focus": 150, "sprint": 25, "short": 5, "long": 15, "interval": 3}

_MINUTE_LIMITS = {"focus": (1, 1440), "sprint": (1, 240), "short": (1, 120), "long": (1, 180)}
_INTERVAL_LIMITS = (1, 12)


def _number(value, default: float) -> float:
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


@dataclass(frozen=True)
class Durations:
    """Timer configuration.  Everything is in seconds except ``interval``."""

    total: int      # focus time for the whole session
    sprint: int     # length of one focus sprint
    short: int
    long: int
    interval: int   # a long break follows every Nth sprint

    @classmethod
    def from_minutes(cls, values: Optional[Mapping] = None) -> "Durations":
        """
        Build from user input in minutes (strings or numbers).

        Blank or unreadable values fall back to the default; values outside the
        allowed range are clamped to it.
        """
        values = values if isinstance(values, Mapping) else {}
        seconds = {}
        for key, (low, high) in _MINUTE_LIMITS.items():
            minutes = _number(values.get(key), DEFAULT_MINUTES[key])
            seconds[key] = int(round(min(high, max(low, minutes)) * 60))
        low, high = _INTERVAL_LIMITS
        interval = int(_number(values.get("interval"), DEFAULT_MINUTES["interval"]))
        return cls(
            total=seconds["focus"],
            sprint=seconds["sprint"],
            short=seconds["short"],
            long=seconds["long"],
            interval=min(high, max(low, interval)),
        )

    def as_minutes(self) -> dict:
        """The same configuration as text for the input fields."""
        def text(secs: int) -> str:
            return f"{secs / 60:.2f}".rstrip("0").rstrip(".")

        return {
            "focus": text(self.total),
            "sprint": text(self.sprint),
            "short": text(self.short),
            "long": text(self.long),
            "interval": str(self.interval),
        }


@dataclass(frozen=True)
class TimerEvent:
    kind: str
    task: str = ""
    session_id: str = ""
    phase_id: int = 0      # the phase that is current after the event


class _Session:
    """Bookkeeping for the focus sprint in progress."""

    def __init__(self, task: str, task_id: Optional[str], planned: float):
        self.id = uuid.uuid4().hex
        self.task = task
        self.task_id = task_id
        self.planned = planned
        self.segments: list[tuple[float, float]] = []   # (wall start, seconds)
        self.saved_minutes = 0
        self.distractions: list[str] = []               # wall-clock time of each interruption


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).isoformat(timespec="seconds")


class PomodoroTimer:
    def __init__(
        self,
        durations: Optional[Durations] = None,
        *,
        save: Optional[Callable[[dict], object]] = None,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
    ):
        self.durations = durations or Durations.from_minutes()
        self._save_callback = save
        self._clock = clock
        self._wall = wall

        self.task = DEFAULT_TASK
        self.task_id: Optional[str] = None
        self.queued_task: Optional[tuple[str, Optional[str]]] = None

        self.mode = FOCUS
        self.completed_sprints = 0
        self.phase_id = 0                       # changes whenever a new phase begins
        self.pool_left = float(self.durations.total)
        self.planned = float(min(self.durations.sprint, self.durations.total))

        self._banked = 0.0                      # seconds of this phase before the anchor
        self._anchor: Optional[tuple[float, float]] = None   # (clock, wall) while running
        self._session: Optional[_Session] = None
        self._unsaved: dict[str, dict] = {}     # records whose save failed

    # ── State ────────────────────────────────────────────────────────────────

    @property
    def running(self) -> bool:
        return self._anchor is not None

    @property
    def in_sprint(self) -> bool:
        """A focus sprint has begun and is not finished (running or paused)."""
        return self._session is not None

    @property
    def idle(self) -> bool:
        """Nothing is under way, so the durations may be edited."""
        return self.mode == FOCUS and self._session is None and not self.running

    @property
    def started(self) -> bool:
        return not self.idle or self.completed_sprints > 0

    def _since_anchor(self) -> float:
        if self._anchor is None:
            return 0.0
        clock_start, wall_start = self._anchor
        return max(self._clock() - clock_start, self._wall() - wall_start, 0.0)

    @property
    def elapsed(self) -> float:
        return min(self.planned, self._banked + self._since_anchor())

    @property
    def remaining(self) -> float:
        return max(0.0, self.planned - self.elapsed)

    # ── Configuration ────────────────────────────────────────────────────────

    def configure(self, durations: Durations) -> bool:
        """Apply new durations.  Only possible while the timer is idle."""
        if not self.idle:
            return False
        total_changed = durations.total != self.durations.total
        self.durations = durations
        if total_changed or self.pool_left <= 0:
            self.pool_left = float(durations.total)
        self.planned = float(min(durations.sprint, self.pool_left))
        return True

    def set_task(self, title: str, task_id: Optional[str] = None) -> bool:
        """Choose the task for the next sprint.  Refused in the middle of one."""
        if self.in_sprint:
            return False
        self.task = title or DEFAULT_TASK
        self.task_id = task_id
        self.queued_task = None
        return True

    def request_task(self, title: str, task_id: Optional[str] = None) -> bool:
        """
        Like set_task, but in the middle of a sprint the task is queued and
        takes over when that sprint ends.  Returns True if applied right away.
        """
        if self.in_sprint:
            self.queued_task = None if title == self.task else (title, task_id)
            return title == self.task
        return self.set_task(title, task_id)

    def _apply_queued_task(self) -> None:
        if self.queued_task and not self.in_sprint:
            self.set_task(*self.queued_task)

    # ── Controls ─────────────────────────────────────────────────────────────

    def start(self) -> bool:
        """Start, or resume, the current phase."""
        if self.running:
            return False
        if self.mode == FOCUS and self._session is None:
            if self.pool_left <= 0:
                self.pool_left = float(self.durations.total)
            self.planned = float(min(self.durations.sprint, self.pool_left))
            self._banked = 0.0
            self.phase_id += 1
            self._session = _Session(self.task, self.task_id, self.planned)
        self._anchor = (self._clock(), self._wall())
        return True

    def pause(self) -> Optional[TimerEvent]:
        """
        Pause the current phase.  If its time had already run out, it is
        completed instead and the matching event is returned.
        """
        if not self.running:
            return None
        if self.elapsed >= self.planned:
            return self._complete_phase()
        self._stop_clock()
        if self._session is not None:
            self._save("in_progress")
        return None

    def reset(self) -> None:
        """Abandon the session.  Time already focused stays logged."""
        if self._session is not None:
            finished = self.elapsed >= self.planned
            self._stop_clock()
            self._save("completed" if finished else "stopped")
            self._session = None
        self._anchor = None
        self._banked = 0.0
        self.mode = FOCUS
        self.completed_sprints = 0
        self.phase_id += 1
        self.pool_left = float(self.durations.total)
        self.planned = float(min(self.durations.sprint, self.pool_left))
        self._apply_queued_task()

    def skip_break(self) -> Optional[TimerEvent]:
        if self.mode == FOCUS:
            return None
        return self._end_break()

    def tick(self) -> Optional[TimerEvent]:
        """Bring the timer up to date.  Call a few times per second."""
        if not self.running:
            return None
        if self.elapsed >= self.planned:
            return self._complete_phase()
        session = self._session
        if session is not None:
            whole_minutes = int(self._session_seconds() // 60)
            if whole_minutes > session.saved_minutes:
                self._save("in_progress")
        return None

    def note_distraction(self) -> int:
        """
        Log that the user got distracted during the focus sprint in progress.
        Returns how many distractions this sprint has now, or 0 if no sprint
        is running (a paused or break phase does not count).
        """
        session = self._session
        if session is None or not self.running:
            return 0
        session.distractions.append(_iso(self._wall()))
        if session.segments or self._open_segment():
            self._save("in_progress")
        return len(session.distractions)

    @property
    def distraction_count(self) -> int:
        return len(self._session.distractions) if self._session is not None else 0

    def forget_logged(self) -> None:
        """
        Drop the history of the sprint in progress (the user cleared the focus
        logs).  The countdown is unaffected; only time from now on is recorded.
        """
        self._unsaved.clear()
        if self._session is None:
            return
        if self.running:
            self._banked = self.elapsed
            self._anchor = (self._clock(), self._wall())
        self._session = _Session(self._session.task, self._session.task_id, self.planned)

    # ── Internals ────────────────────────────────────────────────────────────

    def _open_segment(self) -> Optional[tuple[float, float]]:
        if self._anchor is None:
            return None
        seconds = min(self._since_anchor(), self.planned - self._banked)
        return (self._anchor[1], seconds) if seconds > 0 else None

    def _stop_clock(self) -> None:
        segment = self._open_segment()
        if segment is not None:
            self._banked += segment[1]
            if self._session is not None:
                self._session.segments.append(segment)
        self._anchor = None

    def _segments(self) -> list[tuple[float, float]]:
        if self._session is None:
            return []
        current = self._open_segment()
        return self._session.segments + ([current] if current else [])

    def _session_seconds(self) -> float:
        return sum(seconds for _, seconds in self._segments())

    def _record(self, status: str) -> Optional[dict]:
        session = self._session
        segments = self._segments()
        if session is None or not segments:
            return None
        last_start, last_seconds = segments[-1]
        record = {
            "id": session.id,
            "task": session.task,
            "task_id": session.task_id,
            "status": status,
            "planned_seconds": int(round(session.planned)),
            "focus_seconds": int(round(sum(s for _, s in segments))),
            "start": _iso(segments[0][0]),
            "end": _iso(last_start + last_seconds),
            "segments": [{"start": _iso(a), "seconds": round(s, 3)} for a, s in segments],
        }
        if session.distractions:
            record["distractions"] = list(session.distractions)
        return record

    def _save(self, status: str) -> None:
        record = self._record(status)
        if record is None:
            return
        self._session.saved_minutes = int(self._session_seconds() // 60)
        self._unsaved[record["id"]] = record
        self.flush()

    def flush(self) -> bool:
        """Write pending records.  A failed save is kept and retried next time."""
        for key, record in list(self._unsaved.items()):
            if self._save_callback is not None:
                try:
                    self._save_callback(record)
                except Exception:  # noqa: BLE001 - never stop the timer over a save
                    log.exception("Could not save the focus session; will retry")
                    return False
            del self._unsaved[key]
        return True

    def _complete_phase(self) -> TimerEvent:
        if self.mode != FOCUS:
            return self._end_break()

        self._stop_clock()
        task = self._session.task
        session_id = self._session.id
        self._save("completed")
        self._session = None

        self.completed_sprints += 1
        self.pool_left = max(0.0, self.pool_left - self.planned)
        long_due = self.completed_sprints % self.durations.interval == 0
        self.mode = LONG_BREAK if long_due else SHORT_BREAK
        self.planned = float(self.durations.long if long_due else self.durations.short)
        self._banked = 0.0
        self.phase_id += 1
        self._apply_queued_task()
        # The break waits, paused, until the caller starts it.
        return TimerEvent(SPRINT_COMPLETE, task, session_id, self.phase_id)

    def _end_break(self) -> TimerEvent:
        self._anchor = None
        self._banked = 0.0
        self.mode = FOCUS
        self.phase_id += 1
        if self.pool_left < 1:
            self.pool_left = float(self.durations.total)
            self.planned = float(min(self.durations.sprint, self.pool_left))
            return TimerEvent(SESSION_COMPLETE, self.task, phase_id=self.phase_id)
        self.start()
        return TimerEvent(BREAK_COMPLETE, self.task, phase_id=self.phase_id)
