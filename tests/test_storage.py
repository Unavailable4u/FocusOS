"""Tests for safe storage (fix 01, carried over to SQLite by fix 10)."""
import json
import os
import sqlite3

import pytest

import data_manager as dm
import db_store


@pytest.fixture
def store(tmp_path, monkeypatch):
    """Isolated data folder, launch folder and project folder for every test."""
    data_dir = tmp_path / "appdata"
    launch_dir = tmp_path / "launch"
    project_dir = tmp_path / "project"
    for d in (launch_dir, project_dir):
        d.mkdir()
    monkeypatch.chdir(launch_dir)
    monkeypatch.setattr(dm, "_PROJECT_DIR", str(project_dir))
    dm.set_data_dir(str(data_dir))
    dm.pop_recovery_notice()
    yield {"data": data_dir, "launch": launch_dir, "project": project_dir}
    dm.pop_recovery_notice()


def _with_task(title):
    data = dm.load_data()
    data["tasks"].append({"id": len(data["tasks"]) + 1, "title": title,
                          "quadrant": 1, "completed": False, "due_date": None})
    return data


def _titles():
    return [t["title"] for t in dm.load_data()["tasks"]]


def _restart():
    """What closing and reopening the app does to this module."""
    dm._close_conn()
    dm._forget_cache()


def _damage(kind):
    path = dm.db_path()
    size = os.path.getsize(path)
    if kind == "truncate":
        with open(path, "r+b") as f:
            f.truncate(size // 2)
    elif kind == "empty":
        open(path, "wb").close()
    elif kind == "garbage":
        with open(path, "wb") as f:
            f.write(b"\x00" * 4096)
    elif kind == "scrambled":
        with open(path, "r+b") as f:        # keep the header, wreck the pages after it
            f.seek(4096)
            f.write(os.urandom(max(size - 4096, 4096)))
    else:
        raise AssertionError(kind)


def test_data_does_not_depend_on_current_directory(store, tmp_path, monkeypatch):
    dm.save_data(_with_task("A"))
    other = tmp_path / "elsewhere"
    other.mkdir()
    monkeypatch.chdir(other)
    assert _titles() == ["A"]
    assert os.listdir(other) == []


def test_default_dir_honours_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("FOCUSOS_DATA_DIR", str(tmp_path / "custom"))
    assert dm._default_data_dir() == str(tmp_path / "custom")


def test_the_database_lives_next_to_the_data_folder(store):
    dm.save_data(_with_task("A"))
    assert dm.db_path() == str(store["data"] / "focusos.db")
    assert os.path.exists(dm.db_path())
    assert not (store["data"] / "data.json").exists()


def test_failed_save_rolls_back_every_change_of_that_save(store, monkeypatch):
    dm.save_data(_with_task("A"))
    real = db_store._apply_keyed

    def crash_after_tasks(conn, table, *args):
        real(conn, table, *args)              # tasks are written...
        if table == "expenses":               # ...then the disk "fills up"
            raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(db_store, "_apply_keyed", crash_after_tasks)
    with pytest.raises(OSError):
        data = _with_task("B")
        dm.save_data(data)
    monkeypatch.setattr(db_store, "_apply_keyed", real)

    assert _titles() == ["A"]                  # memory shows what is really saved
    _restart()
    assert _titles() == ["A"]                  # and so does the file
    assert not [n for n in os.listdir(store["data"]) if n.endswith((".tmp", ".new"))]
    dm.save_data(_with_task("C"))              # the connection is still usable
    assert _titles() == ["A", "C"]


def test_unserialisable_data_never_touches_the_database(store):
    dm.save_data(_with_task("A"))
    with pytest.raises(TypeError):
        dm.save_data({"tasks": [object()]})
    _restart()
    assert _titles() == ["A"]


@pytest.mark.parametrize("damage", ["truncate", "empty", "garbage", "scrambled"])
def test_damaged_database_is_restored_from_a_snapshot_not_wiped(store, damage):
    dm.save_data(_with_task("A"))
    dm._take_daily_snapshot()                  # snapshot holds [A]
    dm.save_data(_with_task("B"))
    _restart()
    _damage(damage)

    data = dm.load_data()

    assert [t["title"] for t in data["tasks"]] == ["A"]
    notice = dm.pop_recovery_notice()
    assert notice and "restored the backup" in notice
    kept = [n for n in os.listdir(store["data"]) if n.startswith("focusos.corrupt-")]
    assert len(kept) == 1
    # The restored database is healthy and now holds the data.
    _restart()
    assert _titles() == ["A"]


def test_damage_while_the_app_is_running_is_recovered_too(store):
    dm.save_data(_with_task("A"))
    dm._take_daily_snapshot()
    dm.save_data(_with_task("B"))
    _damage("garbage")                         # no restart: the connection is warm
    assert _titles() == ["A"]
    assert dm.pop_recovery_notice()


def test_damaged_database_without_a_backup_is_kept_aside(store):
    os.makedirs(store["data"])
    with open(dm.db_path(), "wb") as f:
        f.write(b"this was my precious data, honest")

    data = dm.load_data()
    assert data["tasks"] == []
    dm.save_data(_with_task("new"))            # must not destroy the damaged original

    kept = [n for n in os.listdir(store["data"]) if n.startswith("focusos.corrupt-")]
    assert len(kept) == 1
    assert b"precious" in open(os.path.join(store["data"], kept[0]), "rb").read()
    assert "no backup could be read" in dm.pop_recovery_notice()
    assert _titles() == ["new"]


def test_missing_database_is_restored_from_a_snapshot(store):
    dm.save_data(_with_task("A"))
    dm._take_daily_snapshot()
    dm.save_data(_with_task("B"))
    _restart()
    os.remove(dm.db_path())
    assert _titles() == ["A"]
    assert dm.pop_recovery_notice()


def test_database_deleted_while_running_is_noticed(store):
    dm.save_data(_with_task("A"))
    dm._take_daily_snapshot()
    os.remove(dm.db_path())                    # the open connection now points at nothing
    assert _titles() == ["A"]
    assert os.path.exists(dm.db_path())


def test_daily_snapshots_are_pruned(store):
    dm.save_data(_with_task("A"))
    snap_dir = os.path.join(store["data"], "backups")
    os.makedirs(snap_dir, exist_ok=True)
    for day in range(1, 21):
        open(os.path.join(snap_dir, f"focusos-2020-01-{day:02d}.db"), "w").write("x")
    dm._take_daily_snapshot()
    snaps = sorted(n for n in os.listdir(snap_dir) if n.startswith("focusos-"))
    assert len(snaps) == dm.SNAPSHOT_KEEP
    assert snaps[-1].startswith("focusos-2") and "2020-01-01" not in snaps[0]


def test_the_days_snapshot_is_the_state_before_that_days_first_change(store):
    dm.save_data(_with_task("A"))              # first ever save: nothing to snapshot yet
    assert not os.path.isdir(os.path.join(store["data"], "backups"))
    dm.save_data(_with_task("B"))              # first change of the day: snapshot [A]
    dm.save_data(_with_task("C"))              # the day already has its snapshot
    snaps = dm._list_snapshots()
    assert len(snaps) == 1
    assert [t["title"] for t in db_store.read_file(snaps[0])["tasks"]] == ["A"]


def test_snapshots_are_readable_while_the_app_keeps_running(store):
    dm.save_data(_with_task("A"))
    path = dm.create_snapshot("manual")
    dm.save_data(_with_task("B"))
    assert path.endswith(".db") and os.path.basename(path).startswith("manual-")
    assert [t["title"] for t in db_store.read_file(path)["tasks"]] == ["A"]


def test_legacy_file_in_launch_folder_is_moved_and_migrated(store):
    legacy = store["launch"] / "data.json"
    legacy.write_text(json.dumps({"tasks": [{"id": "x", "title": "old"}], "expenses": []}),
                      encoding="utf-8")
    assert _titles() == ["old"]
    assert os.path.exists(dm.db_path())
    assert not legacy.exists() and (store["launch"] / "data.json.migrated").exists()
    assert (store["data"] / "data.json.pre-sqlite").exists()
    notice = dm.pop_recovery_notice()
    assert "moved" in notice and "database" in notice


def test_newest_legacy_file_wins(store):
    old = store["project"] / "data.json"
    new = store["launch"] / "data.json"
    old.write_text(json.dumps({"tasks": [{"title": "project"}]}), encoding="utf-8")
    new.write_text(json.dumps({"tasks": [{"title": "launch"}]}), encoding="utf-8")
    os.utime(old, (1_000_000, 1_000_000))
    assert _titles() == ["launch"]


def test_restore_keeps_pre_restore_snapshot_and_rejects_bad_types(store, tmp_path):
    dm.save_data(_with_task("current"))
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"tasks": {}, "expenses": [], "focus_logs": [],
                               "categories": []}), encoding="utf-8")
    ok, reason = dm.restore_data(str(bad))
    assert not ok and "tasks" in reason

    good = tmp_path / "good.json"
    good.write_text(json.dumps({"tasks": [{"id": 9, "title": "restored"}], "expenses": [],
                                "focus_logs": [], "categories": ["Other"]}), encoding="utf-8")
    ok, _ = dm.restore_data(str(good))
    assert ok
    assert _titles() == ["restored"]
    pre = [n for n in os.listdir(os.path.join(store["data"], "backups"))
           if n.startswith("pre-restore-")]
    assert len(pre) == 1


def test_unicode_round_trip(store):
    dm.save_settings({"currency_symbol": "৳", "profile_name": "আলিফ"})
    conn = sqlite3.connect(dm.db_path())
    try:
        (body,) = conn.execute("SELECT body FROM settings WHERE key='profile_name'").fetchone()
    finally:
        conn.close()
    assert "আলিফ" in body                  # stored readable, not \u escaped
    _restart()
    assert dm.get_currency_symbol() == "৳"


def test_initialize_db_creates_full_shape(store):
    dm.initialize_db()
    _restart()
    on_disk = db_store.read_file(dm.db_path())
    assert set(dm._default_data()) <= set(on_disk)
    assert on_disk["goals"]["daily_focus_minutes"] == 120
    assert on_disk["categories"] == ["Study", "Food", "Transport", "Other"]
