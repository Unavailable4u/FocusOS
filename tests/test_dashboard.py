"""
Fix 08: dashboard correctness.

* One streak rule (the daily goal) for every place a streak is shown.
* "Budget Hero" needs a finished month, not the month in progress.
* Task counts follow the selected period (tasks record when they were done).
* Weekly and Monthly are calendar weeks (Mon-Sun) and calendar months.
* BADGE_DEFINITIONS exists again (fix 01 dropped it).
"""
import asyncio
import calendar
import types
from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

import data_manager as dm
from modules.dashboard import engine

# Wednesday 2 December 2026: mid-week, early in the month.
TODAY = date(2026, 12, 2)


@pytest.fixture
def store(tmp_path, monkeypatch):
    for name in ("launch", "project"):
        (tmp_path / name).mkdir()
    monkeypatch.chdir(tmp_path / "launch")
    monkeypatch.setattr(dm, "_PROJECT_DIR", str(tmp_path / "project"))
    dm.set_data_dir(str(tmp_path / "appdata"))
    dm.pop_recovery_notice()
    yield tmp_path / "appdata"
    dm.pop_recovery_notice()


@pytest.fixture
def today(monkeypatch):
    """Pin the dashboard's idea of today; tests move it with today(date(...))."""
    def _pin(day=TODAY):
        monkeypatch.setattr(engine, "_today", lambda: day)
        return day
    _pin()
    return _pin


def _iso(day):
    return day.strftime("%Y-%m-%d")


def _put(**keys):
    data = dm.load_data()
    data.update(keys)
    dm.save_data(data)


def _focus(*days_and_minutes, task="Essay"):
    """_focus((date, minutes), ...) writes hourly_task_distribution."""
    dist = {}
    for day, minutes in days_and_minutes:
        dist[_iso(day)] = {"9": {task: minutes}}
    _put(hourly_task_distribution=dist)


def _goal(minutes):
    dm.save_goals({"daily_focus_minutes": minutes})


# ── calendar weeks and months ────────────────────────────────────────────────

def test_weekly_is_the_monday_to_sunday_week(today):
    dates = engine.get_target_dates("Weekly", 0)
    assert dates[0] == "2026-11-30" and dates[-1] == "2026-12-06"
    assert len(dates) == 7
    assert datetime.strptime(dates[0], "%Y-%m-%d").weekday() == 0


def test_weekly_steps_back_whole_weeks(today):
    assert engine.get_target_dates("Weekly", -1)[0] == "2026-11-23"
    assert engine.get_target_dates("Weekly", -1)[-1] == "2026-11-29"
    # Old rolling windows ended today; calendar weeks never overlap.
    assert not set(engine.get_target_dates("Weekly", -1)) & set(engine.get_target_dates("Weekly", 0))


def test_monthly_is_the_calendar_month(today):
    dates = engine.get_target_dates("Monthly", 0)
    assert dates[0] == "2026-12-01" and dates[-1] == "2026-12-31" and len(dates) == 31
    nov = engine.get_target_dates("Monthly", -1)
    assert nov[0] == "2026-11-01" and nov[-1] == "2026-11-30" and len(nov) == 30


def test_monthly_handles_year_change_and_leap_february(today):
    today(date(2027, 1, 15))
    dec = engine.get_target_dates("Monthly", -1)
    assert dec[0] == "2026-12-01" and dec[-1] == "2026-12-31"
    today(date(2028, 3, 15))
    feb = engine.get_target_dates("Monthly", -1)
    assert len(feb) == 29 and feb[-1] == "2028-02-29"
    assert len(engine.get_target_dates("Monthly", -13)) == 28      # Feb 2027


def test_monthly_never_drifts_off_the_calendar(today):
    for offset in range(0, -60, -1):
        dates = engine.get_target_dates("Monthly", offset)
        first = datetime.strptime(dates[0], "%Y-%m-%d").date()
        last = datetime.strptime(dates[-1], "%Y-%m-%d").date()
        assert first.day == 1
        assert last.day == calendar.monthrange(last.year, last.month)[1]
        assert (first.year, first.month) == (last.year, last.month)


def test_daily_is_unchanged(today):
    assert engine.get_target_dates("Daily", 0) == ["2026-12-02"]
    assert engine.get_target_dates("Daily", -3) == ["2026-11-29"]


@pytest.mark.parametrize("interval", ["Daily", "Weekly", "Monthly"])
@pytest.mark.parametrize("picked", [
    date(2026, 12, 2), date(2026, 11, 30), date(2026, 11, 29), date(2026, 10, 14),
    date(2026, 1, 1), date(2025, 12, 31), date(2024, 2, 29),
])
def test_offset_for_date_lands_on_the_period_that_contains_the_day(today, interval, picked):
    offset = engine.offset_for_date(interval, picked)
    assert offset <= 0
    assert _iso(picked) in engine.get_target_dates(interval, offset)


def test_anchor_date_is_inside_the_period(today):
    assert engine.anchor_date("Weekly", 0) == TODAY
    assert engine.anchor_date("Monthly", 0) == TODAY
    assert engine.anchor_date("Weekly", -1) == date(2026, 11, 23)
    assert engine.anchor_date("Monthly", -2) == date(2026, 10, 1)
    assert engine.anchor_date("Daily", -1) == date(2026, 12, 1)


def test_range_labels(today):
    week = engine.get_target_dates("Weekly", 0)
    assert engine.get_date_range_display_string("Weekly", week) == "Week: Nov 30 - Dec 06, 2026 (This week)"
    last = engine.get_target_dates("Weekly", -1)
    assert engine.get_date_range_display_string("Weekly", last) == "Week: Nov 23 - Nov 29, 2026"
    month = engine.get_target_dates("Monthly", -1)
    assert engine.get_date_range_display_string("Monthly", month) == "Month: November 2026"


# ── one streak rule ──────────────────────────────────────────────────────────

def test_streak_counts_days_that_reach_the_daily_goal(store, today):
    _goal(120)
    _focus((TODAY, 130), (TODAY - timedelta(days=1), 120), (TODAY - timedelta(days=2), 121))
    assert engine.get_focus_streak() == 3


def test_a_day_below_the_goal_does_not_count(store, today):
    """30 minutes used to count (fixed 25) on the card but not on the badge."""
    _goal(120)
    _focus((TODAY, 130), (TODAY - timedelta(days=1), 30))
    assert engine.get_focus_streak() == 1


def test_both_names_give_the_same_number(store, today):
    _goal(60)
    _focus((TODAY, 70), (TODAY - timedelta(days=1), 70), (TODAY - timedelta(days=2), 40))
    assert engine.get_focus_streak() == engine.calculate_focus_streak() == 2


def test_today_not_finished_does_not_break_the_streak(store, today):
    _goal(60)
    _focus((TODAY, 10), (TODAY - timedelta(days=1), 60), (TODAY - timedelta(days=2), 60))
    assert engine.get_focus_streak() == 2


def test_a_missed_day_ends_the_streak(store, today):
    _goal(60)
    _focus((TODAY, 60), (TODAY - timedelta(days=2), 60), (TODAY - timedelta(days=3), 60))
    assert engine.get_focus_streak() == 1


def test_no_goal_falls_back_to_25_minutes(store, today):
    for goal in (0, -5, "abc", None):
        dm.save_goals({"daily_focus_minutes": goal})
        assert engine.streak_goal_minutes() == engine.STREAK_FALLBACK_MINUTES
    _focus((TODAY, 25), (TODAY - timedelta(days=1), 24))
    assert engine.get_focus_streak() == 1


def test_streak_is_not_capped_at_a_year(store, today):
    _goal(30)
    _focus(*[(TODAY - timedelta(days=i), 30) for i in range(400)])
    assert engine.get_focus_streak() == 400


def test_empty_and_messy_data_give_zero_not_a_crash(store, today):
    assert engine.get_focus_streak() == 0
    _put(hourly_task_distribution={"junk": {}, "2026-12-01": "x", "2026-11-30": {"9": 5}})
    assert engine.get_focus_streak() == 0


# ── Budget Hero ──────────────────────────────────────────────────────────────

def _expense(day, amount):
    return {"title": "x", "amount": amount, "category": "Food", "date": _iso(day)}


def test_budget_hero_does_not_unlock_on_the_first_of_the_month():
    first = date(2026, 12, 1)
    # Nothing spent yet this month, nothing at all last month.
    assert not engine.budget_month_achieved([], 1000, today=first)
    # The old check compared the empty current month with the budget.
    assert not engine.budget_month_achieved([_expense(first, 50)], 1000, today=first)


def test_budget_hero_does_not_unlock_mid_month_either():
    assert not engine.budget_month_achieved([_expense(date(2026, 12, 2), 10)], 1000, today=date(2026, 12, 20))


def test_budget_hero_unlocks_for_a_finished_month_under_budget():
    spend = [_expense(date(2026, 11, 3), 400), _expense(date(2026, 11, 20), 500)]
    assert engine.budget_month_achieved(spend, 1000, today=date(2026, 12, 1))


def test_budget_hero_needs_the_month_to_be_under_not_equal_to_budget():
    spend = [_expense(date(2026, 11, 3), 1000)]
    assert not engine.budget_month_achieved(spend, 1000, today=date(2026, 12, 1))


def test_budget_hero_ignores_a_finished_month_that_went_over():
    spend = [_expense(date(2026, 11, 3), 1500)]
    assert not engine.budget_month_achieved(spend, 1000, today=date(2026, 12, 1))


def test_budget_hero_ignores_months_with_no_expenses():
    """A month where nothing was logged is not "under budget"."""
    spend = [_expense(date(2026, 9, 3), 1500)]          # Oct and Nov are empty
    assert not engine.budget_month_achieved(spend, 1000, today=date(2026, 12, 1))


def test_budget_hero_any_finished_month_counts(store, today):
    spend = [_expense(date(2026, 8, 3), 100), _expense(date(2026, 11, 3), 5000)]
    assert engine.budget_month_achieved(spend, 1000, today=TODAY)


def test_budget_hero_needs_a_budget_and_survives_bad_rows():
    spend = [_expense(date(2026, 11, 3), 10)]
    for budget in (0, None, -1, "x", float("nan")):
        assert not engine.budget_month_achieved(spend, budget, today=TODAY)
    messy = [None, "x", {"amount": "abc", "date": "2026-11-03"}, {"amount": 5, "date": "nope"},
             {"amount": float("inf"), "date": "2026-11-04"}, _expense(date(2026, 11, 9), 10)]
    assert engine.budget_month_achieved(messy, 100, today=TODAY)


def test_evaluate_badges_end_to_end(store, today):
    dm.save_goals({"monthly_expense_budget": 1000})
    _put(expenses=[_expense(date(2026, 11, 5), 300), _expense(date(2026, 12, 1), 999999)])
    assert "budget_month" in engine.evaluate_and_unlock_badges()      # November: finished, under
    assert "budget_month" in dm.get_unlocked_badges()


def test_evaluate_badges_first_of_month_with_an_empty_month(store, today):
    today(date(2026, 12, 1))
    dm.save_goals({"monthly_expense_budget": 1000})
    assert "budget_month" not in engine.evaluate_and_unlock_badges()
    assert "budget_month" not in dm.get_unlocked_badges()


def test_badge_definitions_cover_every_badge_the_engine_can_unlock(store, today):
    """Fix 01 deleted BADGE_DEFINITIONS; the dashboard then crashed on the first badge."""
    dm.save_goals({"daily_focus_minutes": 1, "monthly_expense_budget": 1000})
    _focus(*[(TODAY - timedelta(days=i), 2000) for i in range(40)])
    _put(
        focus_logs=[{"duration": 6100}],
        tasks=[{"id": str(i), "title": str(i), "quadrant": 1, "completed": True} for i in range(60)],
        expenses=[_expense(date(2026, 11, 1), 1)] * 12,
    )
    unlocked = set(engine.evaluate_and_unlock_badges())
    assert unlocked == {
        "first_focus", "streak_3", "streak_7", "streak_30", "tasks_10", "tasks_50",
        "focus_10h", "focus_100h", "expense_logged_10", "budget_month",
    }
    for badge_id in unlocked:
        defn = dm.BADGE_DEFINITIONS[badge_id]
        assert defn["label"] and defn["icon"] and defn["desc"]


# ── tasks per period ─────────────────────────────────────────────────────────

def _task(title, completed_at=None, completed=None):
    done = bool(completed_at) if completed is None else completed
    task = {"id": title, "title": title, "quadrant": 1, "completed": done, "due_date": None}
    if completed_at:
        task["completed_at"] = completed_at
    return task


def test_completing_a_task_records_when_and_reopening_clears_it(store):
    task = dm.add_task("A", 1)
    assert "completed_at" not in dm.load_data()["tasks"][0]
    assert dm.toggle_task_completion(task["id"])
    saved = dm.load_data()["tasks"][0]
    assert saved["completed"] is True
    stamp = datetime.fromisoformat(saved["completed_at"])
    assert abs((datetime.now() - stamp).total_seconds()) < 60
    assert dm.toggle_task_completion(task["id"])
    reopened = dm.load_data()["tasks"][0]
    assert reopened["completed"] is False and "completed_at" not in reopened


def test_task_counts_follow_the_selected_period(store, today):
    _put(tasks=[
        _task("today", "2026-12-02T09:00:00"),
        _task("monday", "2026-11-30T23:59:59"),
        _task("last week", "2026-11-25T10:00:00"),
        _task("last month", "2026-11-03T10:00:00"),
        _task("old", "2026-01-03T10:00:00"),
        _task("open"),
    ])
    count = lambda interval, offset: engine.parse_aggregated_metrics(interval, offset)["completed_tasks"]
    assert count("Daily", 0) == 1
    assert count("Daily", -1) == 0
    assert count("Weekly", 0) == 2           # Mon 30 Nov and Wed 2 Dec
    assert count("Weekly", -1) == 1
    assert count("Monthly", 0) == 1          # December: only the 2nd (Mon 30 Nov is November)
    assert count("Monthly", -1) == 3         # 30 Nov, 25 Nov, 3 Nov
    assert count("Monthly", -11) == 1        # January


def test_pending_is_what_is_open_now_in_every_period(store, today):
    _put(tasks=[_task("a", "2026-12-02T09:00:00"), _task("b"), _task("c")])
    for interval in ("Daily", "Weekly", "Monthly"):
        assert engine.parse_aggregated_metrics(interval, 0)["pending_tasks"] == 2


def test_tasks_completed_before_dates_existed_are_not_put_in_a_period(store, today):
    _put(tasks=[_task("legacy", completed=True), _task("junk date", "tomorrow-ish", completed=True),
                _task("dated", "2026-12-02T09:00:00")])
    m = engine.parse_aggregated_metrics("Monthly", 0)
    assert m["completed_tasks"] == 1
    assert m["completed_undated"] == 2
    # They still count towards the all-time badges.
    assert len([t for t in dm.load_data()["tasks"] if t["completed"]]) == 3


def test_a_reopened_task_with_a_stale_date_is_not_counted(store, today):
    task = _task("x", "2026-12-02T09:00:00")
    task["completed"] = False
    _put(tasks=[task])
    assert engine.parse_aggregated_metrics("Daily", 0)["completed_tasks"] == 0


# ── weekly wrap ──────────────────────────────────────────────────────────────

def test_weekly_wrap_summarises_last_calendar_week(store, today):
    _focus((date(2026, 11, 25), 90), (TODAY, 600))
    _put(
        tasks=[_task("done", "2026-11-26T10:00:00"), _task("this week", "2026-12-01T10:00:00")],
        expenses=[_expense(date(2026, 11, 24), 200), _expense(date(2026, 11, 17), 100)],
    )
    s = engine.get_weekly_summary()
    assert (s["week_start"], s["week_end"]) == ("2026-11-23", "2026-11-29")
    assert s["total_focus_mins"] == 90
    assert s["completed_tasks"] == 1
    assert s["this_week_expense"] == 200 and s["last_week_expense"] == 100
    assert s["expense_change_pct"] == 100.0
    this = engine.get_weekly_summary(week_offset=0)
    assert (this["week_start"], this["week_end"]) == ("2026-11-30", "2026-12-06")
    assert this["total_focus_mins"] == 600


def test_weekly_wrap_ends_the_day_before_the_banner_week_starts(store, today):
    """The banner is dismissed per Monday; it wraps the week that ended the day before."""
    for day in (date(2026, 12, 2), date(2026, 12, 6), date(2026, 12, 7), date(2026, 12, 13)):
        today(day)
        monday = day - timedelta(days=day.weekday())
        assert engine.get_weekly_summary()["week_end"] == _iso(monday - timedelta(days=1))


# ── focus vs spending for a given period ─────────────────────────────────────

def test_focus_vs_spending_can_show_a_past_period(store, today):
    old = date(2026, 6, 10)
    _focus((old, 45))
    _put(expenses=[_expense(old, 12.5)])
    dates = [_iso(old + timedelta(days=i)) for i in range(3)]
    rows = engine.get_focus_vs_spending_by_day(dates=dates)
    assert [r["date"] for r in rows] == dates
    assert rows[0]["focus_mins"] == 45 and rows[0]["spend"] == 12.5
    assert rows[1]["focus_mins"] == 0
    # Without dates it is still "the last N days".
    assert len(engine.get_focus_vs_spending_by_day(30)) == 30


# ── radar ────────────────────────────────────────────────────────────────────

def test_radar_does_not_mark_down_days_that_have_not_happened(store, today):
    _goal(120)
    _focus((date(2026, 11, 30), 120), (date(2026, 12, 1), 120), (TODAY, 120))
    week = engine.get_radar_scores("Weekly", 0)
    assert week["focus"] == 1.0               # 3 of 3 days so far, not 3 of 7


def test_radar_focus_for_a_finished_week_uses_all_seven_days(store, today):
    _goal(120)
    _focus(*[(date(2026, 11, 23) + timedelta(days=i), 120) for i in range(7)])
    assert engine.get_radar_scores("Weekly", -1)["focus"] == 1.0
    _focus((date(2026, 11, 23), 120))
    assert engine.get_radar_scores("Weekly", -1)["focus"] == round(1 / 7, 3)


def test_radar_tasks_score_follows_the_period(store, today):
    _put(tasks=[_task("a", "2026-12-02T09:00:00"), _task("b", "2026-11-03T09:00:00"),
                _task("c"), _task("d")])
    assert engine.get_radar_scores("Daily", 0)["tasks"] == round(1 / 3, 3)
    assert engine.get_radar_scores("Monthly", -1)["tasks"] == round(1 / 3, 3)
    assert engine.get_radar_scores("Daily", -5)["tasks"] == 0.0


def test_radar_budget_uses_the_month_being_viewed(store, today):
    dm.save_goals({"monthly_expense_budget": 1000})
    _put(expenses=[_expense(date(2026, 11, 10), 2000), _expense(date(2026, 12, 1), 100)])
    assert engine.get_radar_scores("Monthly", 0)["budget"] == 1.0     # December: 100 of 1000
    assert engine.get_radar_scores("Monthly", -1)["budget"] == 0.0    # November: double the budget


def test_radar_journal_counts_days_so_far(store, today):
    _put(journal=[{"date": "2026-12-01"}, {"date": "2026-12-02"}, "junk"])
    assert engine.get_radar_scores("Weekly", 0)["journal"] == round(2 / 3, 3)


# ── the page ─────────────────────────────────────────────────────────────────

ft = pytest.importorskip("flet")

from test_flet_ui import _walk, run_ui  # noqa: E402,F401,F811  (run_ui is a fixture)


def _texts(view):
    return [n.value for n in _walk(view) if isinstance(n, ft.Text) and isinstance(n.value, str)]


def test_streak_card_and_header_badge_show_the_same_streak(run_ui, today):
    _goal(60)
    _focus((TODAY, 60), (TODAY - timedelta(days=1), 60), (TODAY - timedelta(days=2), 30))
    from modules import dashboard

    async def scenario(session, page):
        view = dashboard.build_dashboard(page)
        page.add(view)
        view.refresh()
        await asyncio.sleep(0.05)
        texts = _texts(view)
        assert "🔥 2 days" in texts
        assert "2-day streak" in texts
        assert "2 consecutive days of 60+ min focus" in texts

    run_ui(scenario)


def test_streak_card_names_the_goal_when_there_is_no_streak(run_ui, today):
    _goal(90)
    from modules import dashboard

    async def scenario(session, page):
        view = dashboard.build_dashboard(page)
        page.add(view)
        view.refresh()
        await asyncio.sleep(0.05)
        assert "Reach your 90 min daily goal to start your streak!" in _texts(view)
        assert not any("25+" in t for t in _texts(view))

    run_ui(scenario)


def test_dashboard_builds_with_a_badge_unlocked(run_ui, today):
    """With BADGE_DEFINITIONS missing, the badge shelf raised AttributeError."""
    dm.save_goals({"daily_focus_minutes": 30})
    _focus((TODAY, 40))
    _put(focus_logs=[{"duration": 40}])
    from modules import dashboard

    async def scenario(session, page):
        view = dashboard.build_dashboard(page)
        page.add(view)
        view.refresh()
        await asyncio.sleep(0.05)
        assert "First Focus" in _texts(view)

    run_ui(scenario)


def test_jumping_to_a_past_month_and_week_on_the_page(run_ui, today):
    _put(tasks=[_task("done", "2026-10-14T10:00:00")])
    from modules import dashboard
    from test_dates_and_overlays import _calendar_buttons
    from test_flet_ui import _open_dialogs

    zone = ZoneInfo("Asia/Dhaka")
    picked = date(2026, 10, 14)

    async def pick(session, page, view):
        (button,) = _calendar_buttons(view)
        await session.dispatch_event(button._i, "click", None)
        await asyncio.sleep(0.05)
        (picker,) = [d for d in _open_dialogs(page) if isinstance(d, ft.DatePicker)]
        picker.value = datetime.combine(picked, dtime(), tzinfo=zone).astimezone(timezone.utc)
        await session.dispatch_event(picker._i, "change", None)
        await session.dispatch_event(picker._i, "dismiss", False)
        await asyncio.sleep(0.05)

    async def scenario(session, page):
        view = dashboard.build_dashboard(page)
        page.add(view)
        (toggle,) = [n for n in _walk(view) if isinstance(n, ft.CupertinoSegmentedButton)]

        toggle.selected_index = 2                       # Monthly
        toggle.on_change(types.SimpleNamespace(control=toggle))
        await pick(session, page, view)
        texts = _texts(view)
        assert "Month: October 2026" in texts
        assert "1" in texts                              # the task finished on 14 Oct

        toggle.selected_index = 1                       # Weekly
        toggle.on_change(types.SimpleNamespace(control=toggle))
        await pick(session, page, view)
        assert "Week: Oct 12 - Oct 18, 2026" in _texts(view)

    run_ui(scenario)
