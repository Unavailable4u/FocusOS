"""Tests for fix 02 - data integrity (ids, focus double-count, categories, amounts)."""
import json
import os

import pytest

import data_manager as dm
import db_store


@pytest.fixture
def store(tmp_path, monkeypatch):
    """Isolated data folder, launch folder and project folder for every test."""
    for name in ("launch", "project"):
        (tmp_path / name).mkdir()
    monkeypatch.chdir(tmp_path / "launch")
    monkeypatch.setattr(dm, "_PROJECT_DIR", str(tmp_path / "project"))
    dm.set_data_dir(str(tmp_path / "appdata"))
    dm.pop_recovery_notice()
    yield tmp_path / "appdata"
    dm.pop_recovery_notice()


def _titles(data):
    return [t["title"] for t in data["tasks"]]


def _legacy_task(task_id, title):
    return {"id": task_id, "title": title, "quadrant": 1, "completed": False, "due_date": None}


# ── C3: task ids ──────────────────────────────────────────────────────────────

def test_new_task_ids_stay_unique_after_a_delete(store):
    a = dm.add_task("A", 1)
    b = dm.add_task("B", 1)
    data = dm.load_data()
    data["tasks"] = [t for t in data["tasks"] if t["id"] != a["id"]]   # delete A
    dm.save_data(data)
    c = dm.add_task("C", 1)
    ids = [t["id"] for t in dm.load_data()["tasks"]]
    assert len(ids) == len(set(ids)) == 2
    assert c["id"] != b["id"]


def test_toggle_only_touches_the_matching_task(store):
    dm.add_task("A", 1)
    b = dm.add_task("B", 1)
    dm.add_task("C", 1)
    assert dm.toggle_task_completion(b["id"]) is True
    done = {t["title"]: t["completed"] for t in dm.load_data()["tasks"]}
    assert done == {"A": False, "B": True, "C": False}
    assert dm.toggle_task_completion("no-such-id") is False


def test_add_task_saves_comment_in_one_write(store):
    task = dm.add_task("A", 2, due_date="2026-12-01", comment="note")
    saved = dm.load_data()["tasks"][0]
    assert saved["comment"] == "note" and saved["id"] == task["id"]
    assert "comment" not in dm.add_task("B", 1)


def test_repair_gives_duplicate_task_ids_unique_ids(store):
    data = dm.load_data()
    data["tasks"] = [_legacy_task(1, "A"), _legacy_task(2, "B"), _legacy_task(2, "C")]
    dm.save_data(data)

    summary = dm.repair_data_integrity()

    tasks = dm.load_data()["tasks"]
    ids = [t["id"] for t in tasks]
    assert _titles({"tasks": tasks}) == ["A", "B", "C"]          # nothing lost or reordered
    assert all(isinstance(i, str) and i for i in ids)
    assert len(set(ids)) == 3
    assert summary["task_duplicates"] == 1
    dm.toggle_task_completion(ids[1])                            # B only, not its old twin C
    assert [t["completed"] for t in dm.load_data()["tasks"]] == [False, True, False]


def test_repair_handles_missing_and_junk_ids(store):
    data = dm.load_data()
    data["tasks"] = [{"title": "no id"}, {"id": None, "title": "none"},
                     {"id": ["x"], "title": "list"}, {"id": "", "title": "empty"}]
    dm.save_data(data)
    dm.repair_data_integrity()
    ids = [t["id"] for t in dm.load_data()["tasks"]]
    assert len(set(ids)) == 4 and all(isinstance(i, str) and i for i in ids)


def test_repair_keeps_existing_unique_string_ids(store):
    data = dm.load_data()
    data["tasks"] = [_legacy_task("keep-me", "A")]
    data["expenses"] = [{"id": "e-1", "title": "x", "amount": 1.0, "category": "Food",
                         "date": "2026-11-01"}]
    dm.save_data(data)
    summary = dm.repair_data_integrity()
    assert summary["changed"] is False
    assert dm.load_data()["tasks"][0]["id"] == "keep-me"


def test_repair_is_idempotent_and_writes_nothing_when_clean(store):
    data = dm.load_data()
    data["tasks"] = [_legacy_task(1, "A"), _legacy_task(1, "B")]
    dm.save_data(data)
    assert dm.repair_data_integrity()["changed"] is True
    path = store / "focusos.db"
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    assert dm.repair_data_integrity()["changed"] is False
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


def test_repair_snapshots_before_changing_and_leaves_a_notice(store):
    data = dm.load_data()
    data["tasks"] = [_legacy_task(1, "A"), _legacy_task(1, "B")]
    dm.save_data(data)
    dm.pop_recovery_notice()

    dm.repair_data_integrity()

    snaps = list((store / "backups").glob("pre-repair-02-*.db"))
    assert len(snaps) == 1
    assert [t["id"] for t in db_store.read_file(str(snaps[0]))["tasks"]] == [1, 1]
    notice = dm.pop_recovery_notice()
    assert notice and "shared an ID" in notice


def test_clean_data_gives_no_notice_and_no_snapshot(store):
    dm.add_task("A", 1)
    dm.pop_recovery_notice()
    dm.repair_data_integrity()
    assert dm.pop_recovery_notice() is None
    assert not list((store / "backups").glob("pre-repair-02-*.db"))


def test_initialize_db_runs_the_repair(store):
    data = dm.load_data()
    data["tasks"] = [_legacy_task(5, "A"), _legacy_task(5, "B")]
    dm.save_data(data)
    dm.initialize_db()
    ids = [t["id"] for t in dm.load_data()["tasks"]]
    assert len(set(ids)) == 2


def test_restoring_an_old_backup_repairs_it(store, tmp_path):
    old = {"tasks": [_legacy_task(1, "A"), _legacy_task(1, "B")],
           "expenses": [{"title": "x", "amount": 2.0, "category": "Food", "date": "2026-11-01"}],
           "categories": ["Food", "Other"], "focus_logs": []}
    src = tmp_path / "old-backup.json"
    src.write_text(json.dumps(old))
    ok, reason = dm.restore_data(str(src))
    assert ok, reason
    data = dm.load_data()
    assert len({t["id"] for t in data["tasks"]}) == 2
    assert data["expenses"][0]["id"]


# ── C4: focus minutes counted once ────────────────────────────────────────────

def _dist_total(data):
    return sum(v for day in data["hourly_task_distribution"].values()
               for hour in day.values() for v in hour.values())


def test_log_focus_counts_each_minute_once(store):
    dm.log_focus("Essay", 1)
    data = dm.load_data()
    assert sum(r["duration"] for r in data["focus_logs"]) == 1
    assert _dist_total(data) == 1
    dm.log_focus("Essay", 1)
    data = dm.load_data()
    assert _dist_total(data) == sum(r["duration"] for r in data["focus_logs"]) == 2


def test_pomodoro_no_longer_has_a_second_focus_writer():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(here, "modules", "pomodoro", "pomodoro.py"), encoding="utf-8") as f:
        source = f.read()
    assert "log_hourly_metric" not in source


def _doubled_data():
    return {
        "focus_logs": [
            {"date": "2026-11-20", "hour": 9, "duration": 1, "task": "Essay"},
            {"date": "2026-11-20", "hour": 9, "duration": 1, "task": "Essay"},
            {"date": "2026-11-20", "hour": 10, "duration": 1, "task": "Essay"},
            {"date": "2026-11-21", "hour": 14, "duration": 1, "task": "Lab"},
        ],
        "hourly_task_distribution": {
            "2026-11-20": {"9": {"Essay": 4}, "10": {"Essay": 2}},    # both doubled
            "2026-11-21": {"14": {"Lab": 1, "Old": 30}},              # Lab fine; Old has no logs
        },
    }


def test_repair_removes_double_counted_focus_minutes(store):
    data = dm.load_data()
    data.update(_doubled_data())
    dm.save_data(data)

    summary = dm.repair_data_integrity()

    dist = dm.load_data()["hourly_task_distribution"]
    assert dist["2026-11-20"]["9"]["Essay"] == 2
    assert dist["2026-11-20"]["10"]["Essay"] == 1
    assert dist["2026-11-21"]["14"] == {"Lab": 1, "Old": 30}     # untouched
    assert summary["focus_minutes_removed"] == 3
    assert "counted twice" in dm.pop_recovery_notice()


def test_focus_repair_is_idempotent_and_never_raises_a_value(store):
    data = dm.load_data()
    data.update(_doubled_data())
    data["hourly_task_distribution"]["2026-11-20"]["11"] = {"Essay": 1}   # no logs: leave
    dm.save_data(data)
    dm.repair_data_integrity()
    first = dm.load_data()["hourly_task_distribution"]
    assert dm.repair_data_integrity()["focus_minutes_removed"] == 0
    assert dm.load_data()["hourly_task_distribution"] == first


def test_focus_repair_survives_malformed_records(store):
    data = dm.load_data()
    data["focus_logs"] = [{"date": "2026-11-20"}, "junk", {"date": "d", "hour": "x",
                          "duration": 1, "task": "t"}]
    data["hourly_task_distribution"] = {"2026-11-20": "not a dict", "d": {"1": ["list"]}}
    dm.save_data(data)
    assert dm.repair_data_integrity()["focus_minutes_removed"] == 0


# ── Expenses: ids, not positions ──────────────────────────────────────────────

def _expense_ids():
    return {e["title"]: e["id"] for e in dm.load_data()["expenses"]}


def test_expenses_get_unique_ids(store):
    for title in "abc":
        dm.add_expense(title, 5, "Food")
    ids = list(_expense_ids().values())
    assert len(set(ids)) == 3


def test_edit_after_an_earlier_delete_hits_the_right_expense(store):
    for title in ("e0", "e1", "e2", "e3", "e4", "e5"):
        dm.add_expense(title, 10, "Food")
    ids = _expense_ids()
    # The old bug: click edit on row 5, delete row 2, save -> edit landed on another row.
    assert dm.delete_expense(ids["e2"]) is True
    assert dm.update_expense(ids["e5"], "edited", 99.5, "Study") is True
    by_title = {e["title"]: e for e in dm.load_data()["expenses"]}
    assert set(by_title) == {"e0", "e1", "e3", "e4", "edited"}
    assert by_title["edited"]["amount"] == 99.5
    assert by_title["e3"]["amount"] == 10 and by_title["e4"]["amount"] == 10


def test_update_keeps_original_date_unless_given_and_keeps_id(store):
    exp = dm.add_expense("x", 5, "Food", date="2026-10-01")
    dm.update_expense(exp["id"], "y", 6, "Food")
    saved = dm.load_data()["expenses"][0]
    assert saved["date"] == "2026-10-01" and saved["id"] == exp["id"]
    dm.update_expense(exp["id"], "y", 6, "Food", new_date="2026-10-02")
    assert dm.load_data()["expenses"][0]["date"] == "2026-10-02"


def test_update_and_delete_unknown_id_do_nothing(store):
    dm.add_expense("x", 5, "Food")
    assert dm.update_expense("nope", "y", 1, "Food") is False
    assert dm.delete_expense("nope") is False
    assert [e["title"] for e in dm.load_data()["expenses"]] == ["x"]


# ── Amount validation ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw, expected", [
    ("12", 12.0), ("12.75", 12.75), (" 7 ", 7.0), ("1,250.50", 1250.5),
    (3, 3.0), (0.1 + 0.2, 0.3), ("0.01", 0.01), ("19.999", 20.0),
])
def test_parse_amount_accepts(raw, expected):
    assert dm.parse_amount(raw) == expected


@pytest.mark.parametrize("raw", [
    "", "   ", None, "abc", "nan", "NaN", "inf", "-inf", "Infinity", "-5", "0", "0.00",
    "0.001", float("nan"), float("inf"), -1, 0, True, "1e30", "12abc",
])
def test_parse_amount_rejects(raw):
    with pytest.raises(ValueError):
        dm.parse_amount(raw)


def test_add_and_update_reject_bad_amounts_without_writing(store):
    with pytest.raises(ValueError):
        dm.add_expense("x", "nan", "Food")
    assert dm.load_data()["expenses"] == []
    exp = dm.add_expense("x", 5, "Food")
    with pytest.raises(ValueError):
        dm.update_expense(exp["id"], "x", float("inf"), "Food")
    assert dm.load_data()["expenses"][0]["amount"] == 5


def test_format_amount_does_not_truncate():
    assert dm.format_amount(12.75) == "12.75"
    assert dm.format_amount(12.5) == "12.5"
    assert dm.format_amount(12.0) == "12"
    assert dm.format_amount(None) == ""


# ── C7: deleting a category keeps its expenses ───────────────────────────────

def test_delete_category_moves_expenses_to_other(store):
    dm.add_custom_category("Gym")
    dm.add_expense("a", 10, "Gym")
    dm.add_expense("b", 20, "Gym")
    dm.add_expense("c", 30, "Food")
    dm.set_category_budget("Gym", 100)

    moved = dm.delete_custom_category("Gym")

    data = dm.load_data()
    assert moved == 2
    assert "Gym" not in data["categories"] and "Other" in data["categories"]
    assert {e["title"]: e["category"] for e in data["expenses"]} == \
        {"a": "Other", "b": "Other", "c": "Food"}
    assert sum(e["amount"] for e in data["expenses"]) == 60
    assert "Gym" not in data["goals"]["category_budgets"]


def test_other_cannot_be_deleted_and_missing_category_is_a_no_op(store):
    dm.add_expense("a", 10, "Other")
    with pytest.raises(ValueError):
        dm.delete_custom_category("Other")
    assert dm.delete_custom_category("Nonexistent") == 0
    data = dm.load_data()
    assert "Other" in data["categories"] and len(data["expenses"]) == 1


def test_count_expenses_in_category(store):
    dm.add_expense("a", 1, "Food")
    dm.add_expense("b", 1, "Food")
    dm.add_expense("c", 1, "Study")
    assert dm.count_expenses_in_category("Food") == 2
    assert dm.count_expenses_in_category("Nothing") == 0
