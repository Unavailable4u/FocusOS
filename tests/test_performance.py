"""Fix 09: in-memory data cache, memoised totals, batched badges, kept-alive pages."""
import asyncio
import json
import os
import types
from datetime import date, timedelta

import pytest

import data_manager as dm
import db_store
from modules.page_cache import PageCache


@pytest.fixture
def counters(monkeypatch):
    """Counts full reads of the database and committed writes to it."""
    count = {"reads": 0, "writes": 0}
    read, write = db_store.read_all, db_store.write_changes

    def counted_read(conn):
        count["reads"] += 1
        return read(conn)

    def counted_write(conn, data, state):
        count["writes"] += 1
        return write(conn, data, state)

    monkeypatch.setattr(db_store, "read_all", counted_read)
    monkeypatch.setattr(db_store, "write_changes", counted_write)
    return count


@pytest.fixture(autouse=True)
def _clean_cache():
    dm.invalidate_cache()
    yield
    dm.invalidate_cache()


def _on_disk() -> dict:
    return db_store.read_file(dm.db_path())


# ── cache ─────────────────────────────────────────────────────────────────────

def test_database_is_read_once_however_often_it_is_read(counters):
    dm.add_task("A", 1)
    dm.invalidate_cache()
    counters["reads"] = 0
    for _ in range(50):
        dm.load_data()
        dm.get_settings()
        dm.get_goals()
        dm.get_currency_symbol()
    assert counters["reads"] == 1


def test_saving_does_not_cost_a_re_read(counters):
    dm.add_task("A", 1)
    counters["reads"] = 0
    dm.add_task("B", 2)
    dm.add_expense("Lunch", 50, "Food")
    assert len(dm.load_data()["tasks"]) == 2
    assert counters["reads"] == 0
    saved = _on_disk()
    assert [t["title"] for t in saved["tasks"]] == ["A", "B"] and len(saved["expenses"]) == 1


def test_a_database_changed_behind_the_apps_back_is_noticed():
    dm.add_task("A", 1)
    revision = dm.data_revision()
    other = db_store.connect(dm.db_path())          # another program, same file
    try:
        data, state = db_store.read_all(other)
        data["tasks"].append({"id": "x", "title": "Edited elsewhere", "quadrant": 1,
                              "completed": False})
        db_store.write_changes(other, data, state)
    finally:
        other.close()
    assert [t["title"] for t in dm.load_data()["tasks"]] == ["A", "Edited elsewhere"]
    assert dm.data_revision() != revision


def test_a_damaged_file_is_still_recovered_with_a_warm_cache():
    dm.add_task("A", 1)
    dm._take_daily_snapshot()           # a snapshot holding [A] to recover from
    dm.add_task("B", 2)
    with open(dm.db_path(), "wb") as f:
        f.write(b"{ not a database")
    data = dm.load_data()
    assert [t["title"] for t in data["tasks"]] == ["A"]      # restored, not empty
    assert dm.pop_recovery_notice()


def test_a_failed_save_does_not_leave_unsaved_edits_in_memory(monkeypatch):
    dm.add_task("A", 1)
    data = dm.load_data()
    data["tasks"].append({"id": "ghost", "title": "never saved", "quadrant": 1})

    def disk_full(*args, **kwargs):
        raise OSError("disk full")

    with monkeypatch.context() as scoped:
        scoped.setattr(db_store, "write_changes", disk_full)
        with pytest.raises(OSError):
            dm.save_data(data)
    assert [t["title"] for t in dm.load_data()["tasks"]] == ["A"]
    assert [t["title"] for t in _on_disk()["tasks"]] == ["A"]


def test_data_that_cannot_be_written_leaves_disk_and_memory_unchanged():
    dm.add_task("A", 1)
    data = dm.load_data()
    data["settings"]["bad"] = object()          # not JSON
    with pytest.raises(TypeError):
        dm.save_data(data)
    assert "bad" not in dm.load_data()["settings"]
    assert "bad" not in _on_disk()["settings"]


def test_pointing_at_another_folder_shows_that_folders_data(tmp_path, monkeypatch):
    # No legacy data.json for the new folder to adopt (that migration is separate).
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(dm, "_PROJECT_DIR", str(empty))
    monkeypatch.chdir(empty)
    dm.add_task("here", 1)
    original = os.path.dirname(dm.DATA_FILE)
    other = tmp_path / "other"
    dm.set_data_dir(str(other))
    assert dm.load_data()["tasks"] == []
    dm.add_task("there", 1)
    dm.set_data_dir(original)
    assert [t["title"] for t in dm.load_data()["tasks"]] == ["here"]


def test_settings_and_goals_are_copies():
    dm.save_settings({"task_color_overrides": {"A": "#ffffff"}})
    dm.get_settings()["task_color_overrides"]["A"] = "#000000"
    dm.get_task_color_overrides()["B"] = "#111111"
    dm.get_goals()["category_budgets"]["Food"] = 99
    assert dm.get_settings()["task_color_overrides"] == {"A": "#ffffff"}
    assert dm.get_goals()["category_budgets"] == {}


def test_an_old_indented_data_json_is_migrated_and_the_database_takes_over():
    snapshot = dm._default_data()
    snapshot["tasks"] = [{"id": "a", "title": "A", "quadrant": 1, "completed": False}]
    os.makedirs(os.path.dirname(dm.DATA_FILE), exist_ok=True)
    with open(dm.DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(snapshot, f, indent=4)
    assert dm.load_data()["tasks"][0]["title"] == "A"
    dm.add_task("B", 1)
    assert not os.path.exists(dm.DATA_FILE)          # kept as data.json.pre-sqlite
    assert os.path.exists(dm.DATA_FILE + ".pre-sqlite")
    assert [t["title"] for t in _on_disk()["tasks"]] == ["A", "B"]


# ── revision and memo ─────────────────────────────────────────────────────────

def test_revision_changes_on_save_and_derived_values_are_reused(counters):
    calls = []

    def build(data):
        calls.append(1)
        return len(data["tasks"])

    dm.add_task("A", 1)
    assert dm.derived("n", build) == 1 and dm.derived("n", build) == 1
    assert len(calls) == 1
    before = dm.data_revision()
    dm.add_task("B", 1)
    assert dm.data_revision() != before
    assert dm.derived("n", build) == 2 and len(calls) == 2


def test_focus_minutes_by_task_matches_a_direct_sum_and_follows_new_logs():
    for _ in range(3):
        dm.log_focus("Essay", 1)
    dm.log_focus("Lab", 5)
    expected = {}
    for hours in dm.load_data()["hourly_task_distribution"].values():
        for cell in hours.values():
            for title, minutes in cell.items():
                expected[title] = expected.get(title, 0) + minutes
    assert dm.get_focus_minutes_by_task() == expected == {"Essay": 3, "Lab": 5}
    dm.log_focus("Essay", 2)
    assert dm.get_focus_minutes_by_task()["Essay"] == 5


# ── badges: one write ─────────────────────────────────────────────────────────

def test_unlock_badges_writes_once_and_only_new_ones(counters):
    dm.add_task("A", 1)
    counters["writes"] = 0
    assert dm.unlock_badges(["first_focus", "tasks_10", "first_focus"]) == ["first_focus", "tasks_10"]
    assert counters["writes"] == 1
    assert dm.unlock_badges(["first_focus"]) == []
    assert counters["writes"] == 1                  # nothing new, nothing written
    assert dm.get_unlocked_badges() == ["first_focus", "tasks_10"]


def test_evaluating_badges_saves_once_then_not_at_all(counters):
    from modules.dashboard.engine import evaluate_and_unlock_badges
    data = dm.load_data()
    data["tasks"] = [{"id": f"t{i}", "title": f"T{i}", "quadrant": 1, "completed": True}
                     for i in range(12)]
    data["expenses"] = [{"id": f"e{i}", "title": "x", "amount": 1.0, "category": "Food",
                         "date": date.today().isoformat()} for i in range(12)]
    data["focus_logs"] = [{"date": date.today().isoformat(), "hour": 9, "duration": 60, "task": "T0"}
                          for _ in range(11)]
    dm.save_data(data)
    counters["writes"] = 0
    first = evaluate_and_unlock_badges()
    assert {"first_focus", "tasks_10", "expense_logged_10", "focus_10h"} <= set(first)
    assert counters["writes"] == 1
    assert evaluate_and_unlock_badges() == []
    assert counters["writes"] == 1


# ── page cache ────────────────────────────────────────────────────────────────

def test_page_cache_reuses_until_the_stamp_changes():
    stamp = {"v": 1}
    cache = PageCache({0, 2}, stamp=lambda: stamp["v"])
    cache.put(0, "dash")
    cache.put(1, "pomodoro")                  # not a kept page
    assert cache.get(0) == "dash" and cache.get(1) is None
    stamp["v"] = 2
    assert cache.get(0) is None
    assert cache.get(0) is None               # stays gone until stored again
    cache.put(2, "tasks")
    cache.drop(2)
    assert 2 not in cache


def test_page_cache_is_retired_by_a_save_and_by_a_new_day(monkeypatch):
    cache = PageCache({0})
    dm.add_task("A", 1)
    cache.put(0, "dash")
    assert cache.get(0) == "dash"
    dm.add_task("B", 1)
    assert cache.get(0) is None
    cache.put(0, "dash")
    tomorrow = date.today() + timedelta(days=1)
    monkeypatch.setattr("modules.page_cache.date",
                        types.SimpleNamespace(today=lambda: tomorrow))
    assert cache.get(0) is None


# ── real main(): tabs keep their page ─────────────────────────────────────────

def test_tabs_are_kept_alive_and_rebuilt_only_when_data_changes():
    pytest.importorskip("flet")
    import flet as ft
    from ui_harness import run_page, walk
    import main as app

    data = dm.load_data()
    data["settings"]["onboarding_complete"] = True
    dm.save_data(data)

    async def scenario(session, page):
        app.main(page)
        await asyncio.sleep(0.5)
        rail = next(n for n in walk(page) if isinstance(n, ft.NavigationRail))
        area = next(n for n in walk(page)
                    if isinstance(n, ft.Container) and n.expand is True and n.padding == 15)

        async def go(index):
            rail.selected_index = index
            rail.on_change(types.SimpleNamespace(control=rail))
            await asyncio.sleep(0.15)
            return area.content

        dashboard = area.content
        pomodoro = await go(1)
        assert pomodoro is not dashboard
        assert await go(0) is dashboard                      # kept alive...
        assert dashboard in list(walk(page))                 # ...and back in the tree
        tasks = await go(2)
        assert await go(3) is not tasks
        assert await go(2) is tasks
        assert (await go(1)) is not pomodoro                 # Pomodoro is always rebuilt

        dm.add_task("New", 1)
        assert await go(0) is not dashboard                  # data changed: rebuilt
        assert await go(2) is not tasks

    run_page(scenario)
