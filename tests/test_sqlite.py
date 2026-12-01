"""Fix 10: SQLite storage, JSON migration, export and restore."""
import json
import os
import sqlite3
import threading
from datetime import datetime

import pytest

import data_manager as dm
import db_store


@pytest.fixture
def store(tmp_path, monkeypatch):
    data_dir = tmp_path / "appdata"
    for name in ("launch", "project"):
        (tmp_path / name).mkdir()
    monkeypatch.chdir(tmp_path / "launch")
    monkeypatch.setattr(dm, "_PROJECT_DIR", str(tmp_path / "project"))
    dm.set_data_dir(str(data_dir))
    dm.pop_recovery_notice()
    yield data_dir
    dm.pop_recovery_notice()


def _restart():
    dm._close_conn()
    dm._forget_cache()


def _assert_database_matches_memory():
    """The file holds exactly what load_data() shows (read through a second connection)."""
    conn = db_store.connect(dm.db_path(), readonly=True)
    try:
        assert db_store.differences(conn, dm.load_data()) == []
    finally:
        conn.close()


def _changes(action):
    """Rows inserted, updated or deleted by *action* on the app's own connection."""
    dm.load_data()
    conn = dm._ensure_ready()
    before = conn.total_changes
    action()
    return conn.total_changes - before


def _query(sql, *args):
    conn = sqlite3.connect(dm.db_path())
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def _old_json(**extra):
    data = {"tasks": [], "expenses": [], "categories": ["Study", "Other"], "focus_logs": []}
    data.update(extra)
    return data


def _write_old_json(store, data):
    os.makedirs(store, exist_ok=True)
    (store / "data.json").write_text(json.dumps(data, indent=2), encoding="utf-8")


# ── schema ────────────────────────────────────────────────────────────────────

def test_schema_has_the_documented_tables_and_a_version(store):
    dm.add_task("A", 1)
    tables = {r[0] for r in _query("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(db_store.TABLES) <= tables
    assert _query("SELECT version FROM schema_version") == [(db_store.SCHEMA_VERSION,)]


def test_records_can_be_queried_with_plain_sql(store):
    dm.add_task("Essay", 2)
    dm.add_expense("Lunch", 50.5, "Food", "2026-11-02")
    dm.add_expense("Bus", 20, "Transport", "2026-11-03")
    assert _query("SELECT title, quadrant, completed FROM tasks") == [("Essay", 2, 0)]
    assert _query("SELECT SUM(amount) FROM expenses") == [(70.5,)]
    assert _query("SELECT title FROM expenses WHERE category='Food'") == [("Lunch",)]


# ── nothing is lost on the way in or out ──────────────────────────────────────

def test_odd_shapes_come_back_exactly(store):
    data = dm.load_data()
    data["tasks"] = [{"id": "t1", "title": "Ünïcode ✓ 日本語", "quadrant": 1, "completed": False,
                      "due_date": None, "future_field": {"nested": [1, 2.5, None, True]}}]
    data["settings"] = {"flag": True, "ratio": 0.1, "nothing": None, "list": [1, "a"],
                        "overflow_colors": {"Essay": "#112233"}}
    data["goals"]["daily_focus_minutes"] = 45
    data["focus_logs"] = [{"date": "2026-11-01", "hour": 9, "duration": 25, "task": "Essay",
                           "session_id": "s", "extra": [1, 2]}]
    data["future_feature"] = {"anything": ["goes", {"here": 1}]}      # unknown top-level key
    data["journal"] = [{"id": "j1", "title": "Day", "date": "2026-11-01", "mood": 4,
                        "blocks": [{"id": "b", "type": "text", "content": "hi", "meta": {}}]}]
    dm.save_data(data)
    expected = json.dumps(data, sort_keys=True)
    _restart()
    assert json.dumps(dm.load_data(), sort_keys=True) == expected


def test_list_order_is_kept(store):
    data = dm.load_data()
    data["tasks"] = [{"id": c, "title": c.upper()} for c in "zyxwv"]
    dm.save_data(data)
    _restart()
    assert [t["id"] for t in dm.load_data()["tasks"]] == list("zyxwv")
    data = dm.load_data()
    data["tasks"].insert(0, data["tasks"].pop())          # move one to the front
    dm.save_data(data)
    _restart()
    assert [t["id"] for t in dm.load_data()["tasks"]] == list("vzyxw")


def test_records_without_unique_ids_still_save_and_load_in_order(store):
    data = dm.load_data()
    data["tasks"] = [{"id": 1, "title": "A"}, {"id": 1, "title": "B"}, {"title": "C"}]
    data["pomodoro_notes"] = [{"note": "n1"}, {"note": "n2"}]
    dm.save_data(data)
    data["tasks"].pop(0)
    dm.save_data(data)
    _restart()
    assert [t["title"] for t in dm.load_data()["tasks"]] == ["B", "C"]
    assert [n["note"] for n in dm.load_data()["pomodoro_notes"]] == ["n1", "n2"]


def test_a_nan_or_wrong_container_is_refused_before_anything_is_written(store):
    dm.add_task("A", 1)
    data = dm.load_data()
    data["tasks"] = {"not": "a list"}
    with pytest.raises(TypeError):
        dm.save_data(data)
    _restart()
    assert [t["title"] for t in dm.load_data()["tasks"]] == ["A"]


# ── only what changed is written ──────────────────────────────────────────────

def test_saving_unchanged_data_writes_no_rows(store):
    dm.add_task("A", 1)
    assert _changes(lambda: dm.save_data(dm.load_data())) == 0


def test_adding_one_task_writes_one_row(store):
    for i in range(20):
        dm.add_task(f"T{i}", 1)
    assert _changes(lambda: dm.add_task("one more", 1)) == 1


def test_editing_one_task_rewrites_only_that_row(store):
    for i in range(20):
        dm.add_task(f"T{i}", 1)
    task_id = dm.load_data()["tasks"][7]["id"]
    assert _changes(lambda: dm.toggle_task_completion(task_id)) == 1
    assert _query("SELECT COUNT(*) FROM tasks WHERE completed=1") == [(1,)]


def test_deleting_a_record_deletes_one_row(store):
    for i in range(5):
        dm.add_expense(f"E{i}", 10 + i, "Food", "2026-11-01")
    last = dm.load_data()["expenses"][4]["id"]
    assert _changes(lambda: dm.delete_expense(last)) == 1
    middle = dm.load_data()["expenses"][1]["id"]
    # one delete, plus the two rows after it moving up a position
    assert _changes(lambda: dm.delete_expense(middle)) == 3
    assert len(dm.load_data()["expenses"]) == 3
    _assert_database_matches_memory()


def test_a_minute_of_focus_does_not_rewrite_the_history(store):
    data = dm.load_data()
    data["focus_logs"] = [{"date": "2026-01-01", "hour": h % 24, "duration": 1, "task": "T"}
                          for h in range(5000)]
    dm.save_data(data)
    assert _changes(lambda: dm.log_focus("T", 1)) <= 3      # the log row + its day's cell
    assert _query("SELECT COUNT(*) FROM focus_logs") == [(5001,)]
    _assert_database_matches_memory()


def test_replacing_a_sessions_rows_leaves_the_others_alone(store):
    now = datetime.now().strftime("%Y-%m-%dT%H:00:00")

    def session(sid, seconds):
        return {"id": sid, "task": "Essay", "status": "completed",
                "start": now, "segments": [{"start": now, "seconds": seconds}]}

    for n in range(30):
        dm.save_focus_session(session(f"s{n}", 600))
    minutes = _query("SELECT SUM(duration) FROM focus_logs")[0][0]
    changes = _changes(lambda: dm.save_focus_session(session("s7", 300)))
    assert changes <= 6                                    # its old row, new row, session, cell
    assert _query("SELECT SUM(duration) FROM focus_logs")[0][0] == minutes - 5
    _assert_database_matches_memory()


def test_clearing_focus_logs_empties_the_table(store):
    for _ in range(10):
        dm.log_focus("T", 1)
    data = dm.load_data()
    data["focus_logs"] = []
    dm.save_data(data)
    assert _query("SELECT COUNT(*) FROM focus_logs") == [(0,)]
    _restart()
    assert dm.load_data()["focus_logs"] == []


def test_untracked_focus_logs_fall_back_to_a_full_rewrite_that_stays_correct(store):
    row = {"date": "2026-01-01", "hour": 1, "duration": 1, "task": "T"}
    data = dm.load_data()
    data["focus_logs"] = [row, row, {"date": "2026-01-02", "hour": 2, "duration": 2, "task": "T"}]
    dm.save_data(data)                  # the same object twice: cannot be tracked by identity
    assert _query("SELECT COUNT(*) FROM focus_logs") == [(3,)]
    data["focus_logs"].append({"date": "2026-01-03", "hour": 3, "duration": 3, "task": "T"})
    dm.save_data(data)
    assert _query("SELECT COUNT(*) FROM focus_logs") == [(4,)]
    data["focus_logs"] = [dict(r) for r in data["focus_logs"]][:2]   # distinct objects again
    dm.save_data(data)
    assert _query("SELECT COUNT(*) FROM focus_logs") == [(2,)]
    _assert_database_matches_memory()


# ── the whole helper API, saved and read back ─────────────────────────────────

def test_every_data_manager_helper_leaves_the_database_equal_to_memory(store):
    dm.initialize_db()
    dm.add_task("Essay", 1, "2026-12-24", "comment")
    dm.add_task("Lab", 2)
    first = dm.load_data()["tasks"][0]["id"]
    dm.toggle_task_completion(first)
    dm.add_expense("Lunch", 50, "Food", "2026-11-01")
    exp = dm.load_data()["expenses"][0]["id"]
    dm.update_expense(exp, "Lunch+", 55.25, "Food", "2026-11-02")
    dm.add_custom_category("Fun")
    dm.add_expense("Cinema", 9, "Fun", "2026-11-03")
    dm.set_category_budget("Food", 500)
    dm.save_goals({"daily_focus_minutes": 90})
    dm.save_settings({"profile_name": "Sam", "theme": "dark"})
    dm.set_task_color_override("Essay", "#123456")
    dm.log_focus("Essay", 3)
    now = datetime.now().strftime("%Y-%m-%dT%H:00:00")
    dm.save_focus_session({"id": "s1", "task": "Lab", "status": "completed", "start": now,
                           "segments": [{"start": now, "seconds": 600}]})
    dm.add_pomodoro_note("Lab", "went fine", "s1")
    dm.unlock_badges(["first_focus"])
    dm.delete_custom_category("Fun")
    dm.delete_expense(exp)
    _assert_database_matches_memory()
    _restart()
    assert [t["title"] for t in dm.load_data()["tasks"]] == ["Essay", "Lab"]
    assert dm.get_unlocked_badges() == ["first_focus"]
    assert dm.get_goals()["daily_focus_minutes"] == 90
    _assert_database_matches_memory()


def test_saves_from_several_threads_are_all_kept(store):
    dm.initialize_db()
    errors = []

    def work():
        try:
            for _ in range(10):
                dm.log_focus("Essay", 1)
        except Exception as exc:        # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert _query("SELECT COUNT(*) FROM focus_logs") == [(50,)]
    _assert_database_matches_memory()


# ── moving from data.json ─────────────────────────────────────────────────────

def test_data_json_is_migrated_losslessly_and_kept(store):
    original = _old_json(
        tasks=[{"id": "a", "title": "Essay", "quadrant": 1, "completed": True,
                "completed_at": "2026-11-02 10:00", "odd": [1, {"x": None}]}],
        expenses=[{"id": "e", "title": "Lunch", "amount": 12.75, "category": "Food",
                   "date": "2026-11-01"}],
        settings={"profile_name": "আলিফ", "overflow_colors": {"Essay": "#00FFFF"}},
        focus_logs=[{"date": "2026-11-01", "hour": 9, "duration": 25, "task": "Essay"}],
        hourly_task_distribution={"2026-11-01": {str(h): ({"Essay": 25} if h == 9 else {})
                                                 for h in range(24)}},
        some_future_key={"a": 1},
    )
    _write_old_json(store, original)

    dm.initialize_db()

    data = dm.load_data()
    for key, value in original.items():
        assert data[key] == value, key
    assert not (store / "data.json").exists()
    assert json.loads((store / "data.json.pre-sqlite").read_text("utf-8")) == original
    notice = dm.pop_recovery_notice()
    assert "database" in notice and "pre-sqlite" in notice
    _assert_database_matches_memory()


def test_migration_then_repair_fixes_old_ids_and_doubled_focus_once(store):
    _write_old_json(store, _old_json(
        tasks=[{"id": 1, "title": "A"}, {"id": 1, "title": "B"}],
        focus_logs=[{"date": "2026-11-01", "hour": 9, "duration": 5, "task": "A"}],
        hourly_task_distribution={"2026-11-01": {"9": {"A": 10}}},
    ))
    dm.initialize_db()
    data = dm.load_data()
    assert len({t["id"] for t in data["tasks"]}) == 2
    assert data["hourly_task_distribution"]["2026-11-01"]["9"]["A"] == 5
    _restart()
    assert dm.repair_data_integrity()["changed"] is False


def test_a_second_launch_uses_the_database_not_the_old_file(store):
    _write_old_json(store, _old_json(tasks=[{"id": "a", "title": "from json"}]))
    dm.initialize_db()
    dm.add_task("added later", 1)
    (store / "data.json").write_text(json.dumps(_old_json(tasks=[{"id": "z", "title": "stale"}])))
    _restart()
    dm.initialize_db()
    assert [t["title"] for t in dm.load_data()["tasks"]] == ["from json", "added later"]


def test_a_failed_check_leaves_data_json_untouched_and_stops(store, monkeypatch):
    original = _old_json(tasks=[{"id": "a", "title": "precious"}])
    _write_old_json(store, original)
    with monkeypatch.context() as scoped:
        scoped.setattr(db_store, "differences", lambda conn, data: ["tasks"])
        with pytest.raises(OSError, match="read back identically"):
            dm.load_data()

    assert json.loads((store / "data.json").read_text("utf-8")) == original
    assert not (store / "focusos.db").exists()
    assert not [n for n in os.listdir(store) if ".new" in n]
    assert [t["title"] for t in dm.load_data()["tasks"]] == ["precious"]    # retried next time


def test_a_crash_while_building_the_database_leaves_data_json_untouched(store, monkeypatch):
    original = _old_json(tasks=[{"id": "a", "title": "precious"}])
    _write_old_json(store, original)

    def boom(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    with monkeypatch.context() as scoped:
        scoped.setattr(db_store, "_apply_keyed", boom)
        with pytest.raises(OSError):
            dm.load_data()
    assert json.loads((store / "data.json").read_text("utf-8")) == original
    assert not (store / "focusos.db").exists()


def test_a_damaged_data_json_is_replaced_from_its_bak(store):
    os.makedirs(store)
    (store / "data.json").write_text('{"tasks": [{"id": "x", "tit', encoding="utf-8")
    (store / "data.json.bak").write_text(
        json.dumps(_old_json(tasks=[{"id": "a", "title": "from bak"}])), encoding="utf-8")
    assert [t["title"] for t in dm.load_data()["tasks"]] == ["from bak"]
    notice = dm.pop_recovery_notice()
    assert "restored the backup" in notice
    assert [n for n in os.listdir(store) if n.startswith("data.corrupt-")]


# ── a newer database is never touched ─────────────────────────────────────────

def test_a_database_from_a_newer_version_is_refused_untouched(store):
    dm.add_task("A", 1)
    _restart()
    conn = sqlite3.connect(dm.db_path())
    conn.execute("UPDATE schema_version SET version = 99")
    conn.commit()
    conn.close()
    before = open(dm.db_path(), "rb").read()

    with pytest.raises(db_store.DatabaseTooNew, match="99"):
        dm.load_data()

    assert open(dm.db_path(), "rb").read() == before
    assert not [n for n in os.listdir(store) if "corrupt" in n]


# ── backup and restore ────────────────────────────────────────────────────────

def test_json_backup_round_trips_through_restore(store, tmp_path):
    dm.add_task("A", 1)
    dm.add_expense("Lunch", 12.75, "Food", "2026-11-01")
    backup = tmp_path / "backup.json"
    dm.backup_data(str(backup))
    assert json.loads(backup.read_text("utf-8"))["expenses"][0]["amount"] == 12.75

    dm.add_task("B", 1)
    ok, reason = dm.restore_data(str(backup))
    assert ok, reason
    assert [t["title"] for t in dm.load_data()["tasks"]] == ["A"]
    _assert_database_matches_memory()


def test_database_backup_validates_and_restores(store, tmp_path):
    dm.add_task("A", 1)
    backup = tmp_path / "copy.db"
    dm.backup_data(str(backup))
    dm.add_task("B", 1)
    assert dm.validate_backup(str(backup)) == (True, "")
    ok, reason = dm.restore_data(str(backup))
    assert ok, reason
    assert [t["title"] for t in dm.load_data()["tasks"]] == ["A"]
    _assert_database_matches_memory()


def test_a_daily_snapshot_can_be_restored_from_the_settings_page_flow(store):
    dm.add_task("A", 1)
    dm.add_task("B", 1)                        # takes the day's snapshot holding [A]
    snapshot = dm._list_snapshots()[0]
    ok, reason = dm.restore_data(snapshot)
    assert ok, reason
    assert [t["title"] for t in dm.load_data()["tasks"]] == ["A"]


def test_backup_of_a_brand_new_install_is_a_valid_default_file(store, tmp_path):
    backup = tmp_path / "fresh.json"
    dm.backup_data(str(backup))
    assert dm.validate_backup(str(backup)) == (True, "")


def test_bad_database_files_are_rejected_with_a_reason(store, tmp_path):
    fake = tmp_path / "fake.db"
    fake.write_bytes(db_store.SQLITE_MAGIC + b"\x00" * 200)
    ok, reason = dm.validate_backup(str(fake))
    assert not ok and "not a valid FocusOS database" in reason

    other = tmp_path / "other.db"
    sqlite3.connect(other).close()               # a valid, empty SQLite file
    other_conn = sqlite3.connect(other)
    other_conn.execute("CREATE TABLE unrelated(x)")
    other_conn.commit()
    other_conn.close()
    ok, reason = dm.validate_backup(str(other))
    assert not ok and reason

    missing = dm.validate_backup(str(tmp_path / "nope.db"))
    assert missing == (False, "File not found.")


def test_json_export_helpers_still_work(store, tmp_path):
    dm.add_task("A", 1)
    dm.add_expense("Lunch", 5, "Food", "2026-11-01")
    assert dm.export_tasks_csv(str(tmp_path / "t.csv"))
    assert dm.export_expenses_csv(str(tmp_path / "e.csv"))
    assert "Lunch" in (tmp_path / "e.csv").read_text("utf-8")
