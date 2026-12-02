"""
Tests for the upgrade series' logic layer: recurring tasks, undo, money
formatting, budget alerts, session history, zip export and restore, search,
the weekly review, sample data, journal templates and the distraction log.
None of it needs Flet.
"""
import json
import os
import zipfile
from datetime import date, datetime, timedelta

import pytest

import data_manager as dm
from modules import review, sample_data, search
from modules.journal import templates
from modules.journal.data import build_new_entry
from modules.pomodoro.engine import Durations, PomodoroTimer
from modules.task_rules import is_due_today, is_overdue, next_due, normalize_repeat, today_tasks


# ── recurrence and the Today view ────────────────────────────────────────────

TODAY = date(2026, 12, 2)


def test_next_due_steps_after_the_due_date():
    assert next_due("2026-12-02", "daily", TODAY) == "2026-12-03"
    assert next_due("2026-12-05", "weekly", TODAY) == "2026-12-12"
    assert next_due("2026-12-05", "monthly", TODAY) == "2027-01-05"


def test_next_due_never_comes_back_overdue():
    # finished a week late: the next daily copy is tomorrow, the weekly one keeps its weekday
    assert next_due("2026-11-25", "daily", TODAY) == "2026-12-03"
    assert next_due("2026-11-20", "weekly", TODAY) == "2026-12-04"


def test_next_due_monthly_keeps_the_day_and_clamps_short_months():
    assert next_due("2026-01-31", "monthly", date(2026, 1, 31)) == "2026-02-28"
    assert next_due("2026-01-31", "monthly", date(2026, 2, 28)) == "2026-03-31"
    assert next_due("2028-01-31", "monthly", date(2028, 1, 31)) == "2028-02-29"


def test_next_due_without_a_due_date_counts_from_today_and_rejects_unknown_rules():
    assert next_due(None, "weekly", TODAY) == "2026-12-09"
    assert next_due("2026-12-02", "yearly", TODAY) is None
    assert normalize_repeat(" Weekly ") == "weekly" and normalize_repeat("") is None


def test_today_view_lists_overdue_then_due_today_then_in_progress():
    tasks = [
        {"title": "later", "due_date": "2026-12-20", "completed": False, "quadrant": 1},
        {"title": "started", "due_date": None, "completed": False, "quadrant": 2},
        {"title": "today", "due_date": "2026-12-02", "completed": False, "quadrant": 1},
        {"title": "late", "due_date": "2026-11-30", "completed": False, "quadrant": 3},
        {"title": "done", "due_date": "2026-11-30", "completed": True, "quadrant": 1},
    ]
    picked = today_tasks(tasks, {"started": 25}, TODAY)
    assert [t["title"] for t in picked] == ["late", "today", "started"]
    assert is_overdue(tasks[3], TODAY) and not is_overdue(tasks[4], TODAY)
    assert is_due_today(tasks[2], TODAY)


# ── tasks in the data layer ──────────────────────────────────────────────────

def test_add_task_strips_and_rejects_blank_titles():
    assert dm.add_task("  Write  ", 2)["title"] == "Write"
    with pytest.raises(ValueError):
        dm.add_task("   ", 1)
    assert len(dm.load_data()["tasks"]) == 1


def test_finishing_a_repeating_task_creates_the_next_one_once():
    task = dm.add_task("Water plants", 2, due_date="2099-01-01", comment="front room", repeat="weekly")
    assert dm.toggle_task_completion(task["id"])
    tasks = dm.load_data()["tasks"]
    assert len(tasks) == 2
    follower = tasks[1]
    assert (follower["title"], follower["quadrant"], follower["repeat"], follower["comment"]) == \
        ("Water plants", 2, "weekly", "front room")
    assert follower["due_date"] == "2099-01-08" and not follower["completed"]
    assert tasks[0]["next_id"] == follower["id"]

    dm.toggle_task_completion(task["id"])      # reopen
    dm.toggle_task_completion(task["id"])      # finish again: no second copy
    assert len(dm.load_data()["tasks"]) == 2


def test_finishing_a_plain_task_creates_nothing():
    task = dm.add_task("One-off", 1)
    dm.toggle_task_completion(task["id"])
    assert len(dm.load_data()["tasks"]) == 1


def test_update_task_edits_by_id_and_can_clear_fields():
    task = dm.add_task("Draft", 1, due_date="2099-05-05", repeat="daily")
    assert dm.update_task(task["id"], title=" Final ", quadrant=3, due_date="", repeat="")
    saved = dm.load_data()["tasks"][0]
    assert saved["title"] == "Final" and saved["quadrant"] == 3
    assert saved["due_date"] is None and "repeat" not in saved
    assert not dm.update_task("missing", title="x")
    with pytest.raises(ValueError):
        dm.update_task(task["id"], title="  ")


def test_remove_and_restore_task_put_it_back_in_place():
    for title in ("a", "b", "c"):
        dm.add_task(title, 1)
    middle = dm.load_data()["tasks"][1]["id"]
    record, position = dm.remove_task(middle)
    assert [t["title"] for t in dm.load_data()["tasks"]] == ["a", "c"]
    assert dm.restore_task(record, position)
    assert [t["title"] for t in dm.load_data()["tasks"]] == ["a", "b", "c"]
    assert not dm.restore_task(record, position)          # id already in use
    assert dm.remove_task("missing") is None


def test_remove_and_restore_expense():
    dm.add_expense("Tea", 2, "Food", date="2026-12-01")
    dm.add_expense("Bus", 3, "Transport", date="2026-12-01")
    first = dm.load_data()["expenses"][0]
    record, position = dm.remove_expense(first["id"])
    assert [e["title"] for e in dm.load_data()["expenses"]] == ["Bus"]
    assert dm.restore_expense(record, position)
    assert [e["title"] for e in dm.load_data()["expenses"]] == ["Tea", "Bus"]
    assert dm.remove_expense("missing") is None


# ── money and budgets ────────────────────────────────────────────────────────

def test_format_money_shows_cents_only_when_there_are_some():
    assert dm.format_money(1234, "$") == "$1,234"
    assert dm.format_money(12.75, "$") == "$12.75"
    assert dm.format_money(12.5) == "12.50"
    assert dm.format_money(-3, "৳") == "-৳3"
    assert dm.format_money(float("nan"), "$") == "$0" and dm.format_money("x") == "0"


def _expense(amount, category="Food", day=None):
    dm.add_expense("x", amount, category, date=(day or datetime.now()).strftime("%Y-%m-%d"))


def test_budget_levels_and_alerts_report_each_crossing_once():
    dm.save_goals({"monthly_expense_budget": 100, "category_budgets": {"Food": 50}})
    before = dm.budget_levels()
    assert before[dm.BUDGET_TOTAL] == (0, 100.0, 0) and before["Food"][2] == 0

    _expense(41)                                   # Food 82%, total 41%
    middle = dm.budget_levels()
    alerts = dm.budget_alerts(before, middle, "$")
    assert len(alerts) == 1 and alerts[0].startswith("Food budget is at 82%")

    _expense(12)                                   # Food 106%
    after = dm.budget_levels()
    assert dm.budget_alerts(middle, after, "$") == ["Food budget reached: $53 of $50."]
    assert dm.budget_alerts(after, after) == []    # nothing new, nothing to say


def test_budget_levels_only_count_this_month_and_skip_unset_budgets():
    dm.save_goals({"category_budgets": {"Food": 10}})
    _expense(50, day=datetime.now().replace(day=1) - timedelta(days=1))   # last month
    levels = dm.budget_levels()
    assert dm.BUDGET_TOTAL not in levels and levels["Food"] == (0, 10.0, 0)


# ── session history ──────────────────────────────────────────────────────────

def test_session_history_joins_notes_and_counts_distractions():
    now = datetime.now().replace(microsecond=0)
    dm.save_focus_session({
        "id": "s1", "task": "Essay", "status": "completed", "focus_seconds": 1500,
        "start": now.isoformat(), "end": now.isoformat(),
        "segments": [{"start": now.isoformat(), "seconds": 1500}],
        "distractions": [now.isoformat(), now.isoformat()],
    })
    dm.add_pomodoro_note("Essay", "wrote the intro", session_id="s1")
    [item] = dm.get_session_history()
    assert (item["task"], item["minutes"], item["distractions"], item["notes"]) == \
        ("Essay", 25, 2, ["wrote the intro"])
    assert dm.get_session_history(limit=0) == []


# ── zip export and restore ───────────────────────────────────────────────────

def _make_attachment(name="paper.txt", text="hello"):
    folder = os.path.join(dm.get_data_dir(), "journal_attachments", "entry1", "tok")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def test_zip_export_holds_the_data_and_the_journal_files(tmp_path):
    dm.add_task("Keep me", 1)
    _make_attachment()
    out = tmp_path / "export.zip"
    count = dm.export_zip(str(out))
    with zipfile.ZipFile(out) as archive:
        names = archive.namelist()
        assert count == len(names) == 3
        assert dm.ZIP_DATA_NAME in names and "journal_attachments/entry1/tok/paper.txt" in names
        assert json.loads(archive.read(dm.ZIP_DATA_NAME))["tasks"][0]["title"] == "Keep me"
    assert [p.name for p in tmp_path.iterdir()] == ["export.zip"]      # no temp file left


def test_zip_round_trip_restores_data_and_missing_files_and_remaps_paths(tmp_path):
    path = _make_attachment()
    entry = build_new_entry()
    entry["blocks"].append({"id": "b", "type": "attachment", "content": path, "meta": {}})
    entry["attachments"] = [path]
    data = dm.load_data()
    data["journal"].append(entry)
    dm.save_data(data)
    out = tmp_path / "export.zip"
    dm.export_zip(str(out))

    data = dm.load_data()
    data["journal"] = []
    data["tasks"].append({"id": "t", "title": "newer", "quadrant": 1, "completed": False})
    dm.save_data(data)
    os.remove(path)

    assert dm.validate_backup(str(out)) == (True, "")
    assert dm.restore_data(str(out)) == (True, "")
    restored = dm.load_data()
    assert [t["title"] for t in restored["tasks"]] == []
    assert restored["journal"][0]["attachments"] == [path]
    with open(path, encoding="utf-8") as handle:
        assert handle.read() == "hello"


def test_zip_restore_points_attachments_at_this_computers_folder(tmp_path):
    out = tmp_path / "foreign.zip"
    foreign = "C:\\Users\\other\\AppData\\Roaming\\FocusOS\\journal_attachments\\e1\\tok\\a.txt"
    data = dm._default_data()
    data["journal"] = [{"id": "e1", "date": "2026-01-01", "attachments": [foreign], "blocks": [
        {"id": "b", "type": "attachment", "content": foreign, "meta": {}}]}]
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(dm.ZIP_DATA_NAME, json.dumps(data))
        archive.writestr("journal_attachments/e1/tok/a.txt", "x")
    assert dm.restore_data(str(out)) == (True, "")
    expected = os.path.join(dm.get_data_dir(), "journal_attachments", "e1", "tok", "a.txt")
    entry = dm.load_data()["journal"][0]
    assert entry["attachments"] == [expected] and entry["blocks"][0]["content"] == expected
    assert os.path.isfile(expected)


def test_zip_restore_ignores_members_that_escape_the_data_folder(tmp_path):
    out = tmp_path / "evil.zip"
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(dm.ZIP_DATA_NAME, json.dumps(dm._default_data()))
        archive.writestr("journal_attachments/../../escaped.txt", "no")
        archive.writestr("../escaped2.txt", "no")
        archive.writestr("journal_attachments/ok.txt", "yes")
    assert dm.restore_data(str(out)) == (True, "")
    root = dm.get_data_dir()
    assert not os.path.exists(os.path.join(os.path.dirname(root), "escaped.txt"))
    assert not os.path.exists(os.path.join(root, "..", "escaped2.txt"))
    assert os.path.isfile(os.path.join(root, "journal_attachments", "ok.txt"))


def test_zip_restore_rejects_bad_files(tmp_path):
    empty = tmp_path / "empty.zip"
    with zipfile.ZipFile(empty, "w") as archive:
        archive.writestr("other.txt", "x")
    ok, reason = dm.restore_data(str(empty))
    assert not ok and "not a FocusOS export" in reason
    broken = tmp_path / "broken.zip"
    with zipfile.ZipFile(broken, "w") as archive:
        archive.writestr(dm.ZIP_DATA_NAME, "{not json")
    assert dm.validate_backup(str(broken))[0] is False


# ── global search ────────────────────────────────────────────────────────────

def _seed_search():
    dm.add_task("Budget report", 1, comment="for finance")
    dm.add_task("Plan trip", 2, comment="check the budget")
    dm.add_expense("Budget notebook", 4.5, "Study", date="2026-12-01")
    dm.add_pomodoro_note("Report", "finished the budget section", session_id="s9")
    data = dm.load_data()
    data["journal"].append({"id": "j1", "title": "Monday", "date": "2026-11-30", "categories": [],
                            "blocks": [{"id": "b", "type": "text", "content": "Thinking about my budget again"}]})
    dm.save_data(data)


def test_search_finds_every_kind_and_ranks_titles_first():
    _seed_search()
    hits = search.search_all("budget")
    assert [h.kind for h in hits] == ["task", "task", "expense", "journal", "note"]
    assert [h.title for h in hits[:2]] == ["Budget report", "Plan trip"]      # title match before body match
    journal = hits[3]
    assert journal.id == "j1" and "budget" in journal.detail.lower()
    assert "4.50" in hits[2].detail and "Study" in hits[2].detail


def test_search_needs_every_word_and_ignores_blank_queries():
    _seed_search()
    assert [h.title for h in search.search_all("budget finance")] == ["Budget report"]
    assert search.search_all("   ") == [] and search.search_all("zzzz") == []
    assert len(search.search_all("budget", limit=1)) == 4        # one per kind (task, expense, journal, note)


def test_search_survives_odd_records():
    data = dm.load_data()
    data["tasks"].append("not a dict")
    data["journal"].append({"title": None, "blocks": [None, {"type": "text", "content": None}]})
    dm.save_data(data)
    assert search.search_all("anything") == []


# ── notifications ────────────────────────────────────────────────────────────

def test_notify_respects_the_two_switches(monkeypatch):
    from modules import notify
    shown, played = [], []
    monkeypatch.setattr(notify, "_show_toast", lambda *a: shown.append(a) or True)
    monkeypatch.setattr(notify, "_play_chime", lambda: played.append(1) or True)

    notify.notify("Title", "Body", sound=True)
    assert len(shown) == 1 and len(played) == 1

    dm.save_settings({"notify_desktop": False})
    notify.notify("Title", "Body", sound=True)
    assert len(shown) == 1 and len(played) == 2         # chime still follows its own switch

    dm.save_settings({"notify_sound": False})
    notify.notify("Title", "Body", sound=True)
    assert len(shown) == 1 and len(played) == 2


def test_notify_never_raises(monkeypatch):
    from modules import notify

    def boom(*args):
        raise RuntimeError("no display")

    monkeypatch.setattr(notify, "_show_toast", boom)
    monkeypatch.setattr(notify, "_play_chime", boom)
    notify.notify("a", "b", sound=True)


# ── review ───────────────────────────────────────────────────────────────────

def test_period_bounds():
    today = date(2026, 12, 2)                      # a Wednesday
    assert review.period_bounds("this_week", today) == (date(2026, 11, 30), date(2026, 12, 6))
    assert review.period_bounds("last_week", today) == (date(2026, 11, 23), date(2026, 11, 29))
    assert review.period_bounds("this_month", today) == (date(2026, 12, 1), date(2026, 12, 31))
    assert review.period_bounds("last_month", today) == (date(2026, 11, 1), date(2026, 11, 30))
    assert review.period_bounds("last_month", date(2026, 1, 15)) == (date(2025, 12, 1), date(2025, 12, 31))


def test_review_adds_up_the_period_and_renders_markdown():
    sample_data.load_sample_data(now=datetime(2026, 12, 2, 15, 0))
    start, end = date(2026, 11, 26), date(2026, 12, 2)
    result = review.build_review(start, end)
    assert result["focus_minutes"] > 0 and result["sprints"] > 0
    assert result["spent"] == pytest.approx(6.5 + 12 + 4.25 + 38.4 + 3.2 + 29.99)
    assert result["biggest_expense"]["title"] == "Groceries"
    assert result["journal_entries"] == 2 and result["average_mood"] == 3.5
    assert result["tasks_done"] == ["Write the project proposal"]

    text = review.render_markdown(result)
    assert text.startswith("# FocusOS review: 2026-11-26 to 2026-12-02")
    for heading in ("## Focus", "## Tasks", "## Spending", "## Journal"):
        assert heading in text
    assert "Biggest expense: Groceries" in text


def test_review_of_an_empty_period_says_so(tmp_path):
    text = review.export_review("last_month", str(tmp_path / "r.md"), today=date(2026, 12, 2))
    assert "No focus time was logged" in text and "Nothing was spent" in text
    assert (tmp_path / "r.md").read_text(encoding="utf-8") == text


# ── sample data ──────────────────────────────────────────────────────────────

def test_sample_data_loads_once_and_removes_cleanly():
    dm.add_task("Mine", 1)
    dm.add_expense("My lunch", 5, "Food", date="2026-12-01")
    assert not sample_data.has_sample_data()
    assert sample_data.load_sample_data() > 0 and sample_data.has_sample_data()
    assert sample_data.load_sample_data() == 0                       # already there
    data = dm.load_data()
    assert data["focus_logs"] and data["focus_sessions"]

    assert sample_data.remove_sample_data() > 0
    data = dm.load_data()
    assert not sample_data.has_sample_data()
    assert [t["title"] for t in data["tasks"]] == ["Mine"]
    assert [e["title"] for e in data["expenses"]] == ["My lunch"]
    assert data["focus_logs"] == [] and data["focus_sessions"] == [] and data["journal"] == []
    assert not any(data["hourly_task_distribution"].get(day, {}) and
                   any(cell for cell in data["hourly_task_distribution"][day].values())
                   for day in data["hourly_task_distribution"])


# ── journal templates ────────────────────────────────────────────────────────

def test_templates_fill_in_title_and_sections():
    entry = build_new_entry("2026-12-02", template="daily")
    assert entry["title"] == "Daily reflection" and len(entry["blocks"]) == 3
    assert entry["blocks"][0]["content"].startswith("## What went well")
    assert len({b["id"] for b in entry["blocks"]}) == 3
    blank = build_new_entry()
    assert blank["title"] == "" and len(blank["blocks"]) == 1
    assert build_new_entry(template="nope")["title"] == ""
    assert [k for k, _ in templates.template_choices()][0] == "blank"


def test_entries_on_this_day_looks_back_only():
    entries = [{"date": d} for d in ("2025-12-02", "2024-12-02", "2026-12-02", "2025-12-03", "bad", "")]
    found = templates.entries_on_this_day(entries, date(2026, 12, 2))
    assert [e["date"] for e in found] == ["2025-12-02", "2024-12-02"]
    leap = templates.entries_on_this_day([{"date": "2024-02-29"}], date(2026, 2, 28))
    assert len(leap) == 1


# ── distraction log ──────────────────────────────────────────────────────────

class _Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def test_distractions_are_counted_per_sprint_and_saved_with_it():
    clock, saved = _Clock(), []
    timer = PomodoroTimer(Durations.from_minutes({"focus": 50, "sprint": 25}),
                          save=saved.append, clock=clock, wall=clock)
    assert timer.note_distraction() == 0           # nothing running
    timer.start()
    clock.now += 90
    assert timer.note_distraction() == 1
    clock.now += 30
    assert timer.note_distraction() == 2 and timer.distraction_count == 2
    assert len(saved[-1]["distractions"]) == 2     # already stored, not only at the end

    timer.pause()
    assert timer.note_distraction() == 0           # paused: not a focus moment
    timer.start()
    clock.now += 25 * 60
    timer.tick()
    assert saved[-1]["status"] == "completed" and len(saved[-1]["distractions"]) == 2
    assert timer.distraction_count == 0            # the next sprint starts clean


def test_sprints_without_distractions_keep_the_old_record_shape():
    clock, saved = _Clock(), []
    timer = PomodoroTimer(Durations.from_minutes({"focus": 50, "sprint": 1}),
                          save=saved.append, clock=clock, wall=clock)
    timer.start()
    clock.now += 61
    timer.tick()
    assert "distractions" not in saved[-1]


# ── overdue reminder and the Pomodoro notification ───────────────────────────

def test_overdue_check_counts_open_late_tasks_and_notifies_once(monkeypatch):
    from modules import notify, tasks
    sent = []
    monkeypatch.setattr(notify, "notify", lambda title, message, **kw: sent.append((title, message)))
    assert tasks.check_overdue_tasks_and_notify() == 0 and sent == []

    dm.add_task("Late one", 1, due_date="2020-01-01")
    dm.add_task("Not yet", 1, due_date="2099-01-01")
    done = dm.add_task("Late but done", 1, due_date="2020-01-01")
    dm.toggle_task_completion(done["id"])
    assert tasks.check_overdue_tasks_and_notify() == 1
    assert sent == [("Overdue tasks", '"Late one" is overdue.')]

    dm.add_task("Late two", 1, due_date="2020-02-02")
    assert tasks.check_overdue_tasks_and_notify() == 2 and "2 tasks are overdue" in sent[-1][1]


def test_pomodoro_notifications_go_through_the_settings_switches(monkeypatch):
    from modules import notify
    from modules.pomodoro import controller
    shown, played = [], []
    monkeypatch.setattr(notify, "_show_toast", lambda *a: shown.append(a) or True)
    monkeypatch.setattr(notify, "_play_chime", lambda: played.append(1) or True)
    controller._notify("Focus sprint complete!", "Nice work")
    assert len(shown) == 1 and len(played) == 1
    dm.save_settings({"notify_desktop": False, "notify_sound": False})
    controller._notify("Focus sprint complete!", "Nice work")
    assert len(shown) == 1 and len(played) == 1
