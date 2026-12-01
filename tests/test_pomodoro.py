"""
Fix 04: the Pomodoro timer engine and focus-session storage.

The engine gets fake clocks, so sprints of any length run instantly.
"""
from datetime import datetime

import pytest

import data_manager as dm
from modules.pomodoro.engine import (
    BREAK_COMPLETE,
    FOCUS,
    LONG_BREAK,
    SESSION_COMPLETE,
    SHORT_BREAK,
    SPRINT_COMPLETE,
    Durations,
    PomodoroTimer,
)


class Clocks:
    def __init__(self, start=datetime(2026, 11, 30, 10, 0, 0)):
        self.mono = 1000.0
        self.epoch = start.timestamp()

    def run(self, seconds):
        """Normal time passing: both clocks move."""
        self.mono += seconds
        self.epoch += seconds

    def clock(self):
        return self.mono

    def wall(self):
        return self.epoch


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "DATA_FILE", str(tmp_path / "data.json"))
    return tmp_path


def make(clocks, save=None, **minutes):
    saved = {}

    def keep(record):
        saved[record["id"]] = record

    timer = PomodoroTimer(Durations.from_minutes(minutes), save=save or keep,
                          clock=clocks.clock, wall=clocks.wall)
    return timer, saved


def logged_minutes():
    data = dm.load_data()
    rows = sum(r["duration"] for r in data["focus_logs"])
    cells = sum(v for day in data["hourly_task_distribution"].values()
                for hour in day.values() for v in hour.values())
    assert rows == cells, "focus_logs and the distribution must agree"
    return rows


# ── Durations ────────────────────────────────────────────────────────────────

def test_default_durations():
    d = Durations.from_minutes(None)
    assert (d.total, d.sprint, d.short, d.long, d.interval) == (150 * 60, 1500, 300, 900, 3)


def test_old_settings_without_a_sprint_length_still_load():
    d = Durations.from_minutes({"focus": 100.0, "short": 6, "long": 20, "interval": 4})
    assert (d.total, d.sprint, d.interval) == (6000, 1500, 4)


@pytest.mark.parametrize("bad", ["", "abc", "nan", "inf", None])
def test_unreadable_durations_fall_back(bad):
    assert Durations.from_minutes({"sprint": bad}).sprint == 1500


def test_out_of_range_durations_are_clamped():
    d = Durations.from_minutes({"focus": -5, "sprint": 0, "short": 10_000, "interval": 0})
    assert (d.total, d.sprint, d.short, d.interval) == (60, 60, 120 * 60, 1)


def test_durations_round_trip_to_field_text():
    d = Durations.from_minutes({"focus": "90", "sprint": "12.5"})
    assert d.as_minutes()["sprint"] == "12.5"
    assert Durations.from_minutes(d.as_minutes()) == d


# ── Wall-clock timing ────────────────────────────────────────────────────────

def test_time_does_not_depend_on_how_often_tick_runs():
    clocks = Clocks()
    timer, _ = make(clocks)
    timer.start()
    for _ in range(1000):
        timer.tick()                  # many ticks, no time
    assert timer.elapsed == 0
    clocks.run(600)
    assert timer.tick() is None       # one very late tick
    assert timer.remaining == pytest.approx(900)


def test_sleeping_computer_counts_even_if_monotonic_clock_stops():
    clocks = Clocks()
    timer, _ = make(clocks)
    timer.start()
    clocks.run(60)
    clocks.epoch += 600               # suspended: only wall time moves
    assert timer.elapsed == pytest.approx(660)


def test_setting_the_system_clock_back_does_not_stall_the_timer():
    clocks = Clocks()
    timer, _ = make(clocks)
    timer.start()
    clocks.run(120)
    clocks.epoch -= 3600
    assert timer.elapsed == pytest.approx(120)


def test_paused_time_is_not_counted():
    clocks = Clocks()
    timer, saved = make(clocks)
    for _ in range(50):               # rapid pause and resume
        timer.start()
        timer.start()                 # a second start changes nothing
        clocks.run(2)
        timer.pause()
        clocks.run(100)
    assert timer.elapsed == pytest.approx(100)
    (record,) = saved.values()
    assert record["focus_seconds"] == 100


# ── Sprints and breaks ───────────────────────────────────────────────────────

def test_custom_sprint_length():
    clocks = Clocks()
    timer, saved = make(clocks, sprint=50, focus=100)
    timer.start()
    clocks.run(50 * 60 - 1)
    assert timer.tick() is None
    clocks.run(1)
    event = timer.tick()
    assert event.kind == SPRINT_COMPLETE
    assert timer.mode == SHORT_BREAK and not timer.running
    (record,) = saved.values()
    assert (record["status"], record["focus_seconds"]) == ("completed", 3000)


def test_full_session_with_a_short_last_sprint():
    clocks = Clocks()
    timer, saved = make(clocks, focus=60, sprint=25, short=5, long=15, interval=3)
    modes, events = [], []
    for length in (25, 25, 10):
        if not timer.running:
            timer.start()
        assert timer.planned == length * 60
        clocks.run(length * 60)
        events.append(timer.tick().kind)
        modes.append(timer.mode)
        timer.start()                         # the break
        clocks.run(timer.planned)
        events.append(timer.tick().kind)

    assert modes == [SHORT_BREAK, SHORT_BREAK, LONG_BREAK]
    assert events == [SPRINT_COMPLETE, BREAK_COMPLETE,
                      SPRINT_COMPLETE, BREAK_COMPLETE,
                      SPRINT_COMPLETE, SESSION_COMPLETE]
    assert timer.completed_sprints == 3
    assert timer.idle and timer.pool_left == 3600 and timer.planned == 1500
    assert sorted(r["focus_seconds"] for r in saved.values()) == [600, 1500, 1500]


def test_late_completion_is_capped_at_the_sprint_length():
    clocks = Clocks()
    timer, saved = make(clocks)
    timer.start()
    clocks.run(3 * 3600)
    assert timer.tick().kind == SPRINT_COMPLETE
    assert timer.tick() is None
    (record,) = saved.values()
    assert record["focus_seconds"] == 1500
    assert record["end"] == "2026-11-30T10:25:00"


@pytest.mark.parametrize("action", ["pause", "reset"])
def test_acting_after_the_deadline_still_completes_the_sprint(action):
    clocks = Clocks()
    timer, saved = make(clocks)
    timer.start()
    clocks.run(1600)                  # no tick has noticed yet
    getattr(timer, action)()
    (record,) = saved.values()
    assert record["status"] == "completed"


def test_skip_break_starts_the_next_sprint():
    clocks = Clocks()
    timer, _ = make(clocks)
    timer.start()
    clocks.run(1500)
    timer.tick()
    assert timer.skip_break().kind == BREAK_COMPLETE
    assert timer.mode == FOCUS and timer.running and timer.elapsed == 0
    assert timer.skip_break() is None         # nothing to skip during focus


def test_durations_locked_during_a_sprint():
    clocks = Clocks()
    timer, _ = make(clocks)
    timer.start()
    assert not timer.configure(Durations.from_minutes({"sprint": 50}))
    timer.pause()
    assert not timer.configure(Durations.from_minutes({"sprint": 50}))
    timer.reset()
    assert timer.configure(Durations.from_minutes({"sprint": 50}))
    assert timer.planned == 3000


def test_task_cannot_change_mid_sprint_and_requests_are_queued():
    clocks = Clocks()
    timer, saved = make(clocks)
    timer.set_task("A", "id-a")
    timer.start()
    assert not timer.set_task("B")
    assert not timer.request_task("B", "id-b")
    clocks.run(1500)
    event = timer.tick()
    assert event.task == "A"
    assert (timer.task, timer.task_id) == ("B", "id-b")
    (record,) = saved.values()
    assert (record["task"], record["task_id"]) == ("A", "id-a")


# ── Logging ──────────────────────────────────────────────────────────────────

def test_one_session_row_per_sprint(store):
    clocks = Clocks()
    timer, _ = make(clocks, save=dm.save_focus_session)
    timer.set_task("Essay")
    timer.start()
    for _ in range(25 * 4):           # tick every 15 s through the sprint
        clocks.run(15)
        timer.tick()
    data = dm.load_data()
    assert len(data["focus_sessions"]) == 1
    assert len(data["focus_logs"]) == 1
    assert logged_minutes() == 25


def test_progress_is_checkpointed_every_whole_minute(store):
    clocks = Clocks()
    timer, _ = make(clocks, save=dm.save_focus_session)
    timer.start()
    clocks.run(59)
    timer.tick()
    assert logged_minutes() == 0
    clocks.run(1)
    timer.tick()
    assert logged_minutes() == 1
    assert dm.load_data()["focus_sessions"][0]["status"] == "in_progress"
    clocks.run(119)
    timer.tick()
    assert logged_minutes() == 2


@pytest.mark.parametrize("seconds, minutes", [(20, 0), (29, 0), (30, 1), (100, 2), (600, 10)])
def test_reset_keeps_time_already_focused(store, seconds, minutes):
    clocks = Clocks()
    timer, _ = make(clocks, save=dm.save_focus_session)
    timer.start()
    clocks.run(seconds)
    timer.reset()
    assert logged_minutes() == minutes
    assert len(dm.load_data()["focus_sessions"]) == (1 if minutes else 0)


def test_failed_save_is_retried_without_stopping_the_timer(store):
    clocks = Clocks()
    broken = {"on": True}

    def flaky(record):
        if broken["on"]:
            raise OSError("disk full")
        dm.save_focus_session(record)

    timer, _ = make(clocks, save=flaky)
    timer.start()
    clocks.run(1500)
    assert timer.tick().kind == SPRINT_COMPLETE
    assert logged_minutes() == 0
    broken["on"] = False
    assert timer.flush()
    assert logged_minutes() == 25


def test_forgetting_history_keeps_the_countdown(store):
    clocks = Clocks()
    timer, _ = make(clocks, save=dm.save_focus_session)
    timer.start()
    clocks.run(300)
    timer.tick()
    data = dm.load_data()
    data["focus_logs"], data["focus_sessions"], data["hourly_task_distribution"] = [], [], {}
    dm.save_data(data)
    timer.forget_logged()
    assert timer.elapsed == pytest.approx(300)
    clocks.run(1200)
    timer.tick()
    assert logged_minutes() == 20


# ── Storage ──────────────────────────────────────────────────────────────────

def _session(segments, status="completed", sid="s1", task="Essay"):
    return {"id": sid, "task": task, "status": status,
            "start": segments[0][0], "end": segments[-1][0],
            "segments": [{"start": a, "seconds": s} for a, s in segments]}


def test_minutes_are_split_across_hours_and_midnight():
    session = _session([("2026-11-30T23:50:00", 1500)])
    assert dm.session_minutes(session) == [("2026-11-30", 23, 10), ("2026-12-01", 0, 15)]


@pytest.mark.parametrize("offset", range(0, 60, 7))
def test_split_minutes_always_add_up(offset):
    session = _session([(f"2026-11-30T10:59:{offset:02d}", 754.4),
                        ("2026-11-30T12:10:13", 745.6)])
    parts = dm.session_minutes(session)
    assert sum(m for _, _, m in parts) == 25
    assert all(m > 0 for _, _, m in parts)


def test_saving_a_session_again_replaces_it(store):
    first = _session([("2026-11-30T10:00:00", 600)], status="in_progress")
    assert dm.save_focus_session(first) == 10
    assert dm.save_focus_session(first) == 10
    longer = _session([("2026-11-30T10:00:00", 1500)])
    assert dm.save_focus_session(longer) == 25
    assert logged_minutes() == 25
    assert len(dm.get_focus_sessions()) == 1
    assert len(dm.get_focus_sessions("2026-11-30")) == 1
    assert dm.get_focus_sessions("2026-11-29") == []


def test_sessions_add_to_older_logs_and_survive_the_repair(store):
    dm.log_focus("Essay", 5)                      # a row from an earlier version
    now = datetime.now().strftime("%Y-%m-%dT%H:00:00")
    dm.save_focus_session(_session([(now, 600)]))
    dm.save_focus_session(_session([(now, 300)], sid="s2"))
    assert logged_minutes() == 20
    assert dm.repair_data_integrity()["focus_minutes_removed"] == 0
    assert logged_minutes() == 20


def test_data_files_from_before_fix_04_gain_the_new_list(store):
    old_file = '{"tasks": [], "expenses": [], "categories": ["Other"], "focus_logs": []}'
    (store / "data.json").write_text(old_file, encoding="utf-8")
    assert dm.load_data()["focus_sessions"] == []      # migrated on first load
    (store / "old-backup.json").write_text(old_file, encoding="utf-8")
    ok, reason = dm.validate_backup(str(store / "old-backup.json"))
    assert ok, reason
