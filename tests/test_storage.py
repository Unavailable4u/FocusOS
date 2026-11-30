"""Tests for fix 01 - safe storage (atomic saves, recovery, backups, migration)."""
import json
import os

import pytest

import data_manager as dm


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


def test_data_file_does_not_depend_on_current_directory(store, tmp_path, monkeypatch):
    dm.save_data(_with_task("A"))
    other = tmp_path / "elsewhere"
    other.mkdir()
    monkeypatch.chdir(other)
    assert [t["title"] for t in dm.load_data()["tasks"]] == ["A"]
    assert not (other / "data.json").exists()


def test_default_dir_honours_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("FOCUSOS_DATA_DIR", str(tmp_path / "custom"))
    assert dm._default_data_dir() == str(tmp_path / "custom")


def test_failed_save_leaves_previous_file_intact(store, monkeypatch):
    dm.save_data(_with_task("A"))
    real_replace = os.replace

    def crash(src, dst):
        if dst == dm.DATA_FILE:
            raise OSError("simulated power cut")
        return real_replace(src, dst)

    monkeypatch.setattr(dm.os, "replace", crash)
    with pytest.raises(OSError):
        dm.save_data(_with_task("B"))
    monkeypatch.setattr(dm.os, "replace", real_replace)

    assert [t["title"] for t in dm.load_data()["tasks"]] == ["A"]
    leftovers = [n for n in os.listdir(store["data"]) if n.endswith(".tmp")]
    assert leftovers == []


def test_unserialisable_data_never_touches_disk(store):
    dm.save_data(_with_task("A"))
    with pytest.raises(TypeError):
        dm.save_data({"tasks": [object()]})
    assert [t["title"] for t in dm.load_data()["tasks"]] == ["A"]


@pytest.mark.parametrize("damage", ["truncate", "empty", "garbage", "list_root"])
def test_damaged_file_is_restored_from_backup_not_wiped(store, damage):
    dm.save_data(_with_task("A"))
    dm.save_data(_with_task("B"))          # .bak now holds [A]
    text = open(dm.DATA_FILE, encoding="utf-8").read()
    broken = {"truncate": text[: len(text) // 2], "empty": "",
              "garbage": "\x00\x00\x00", "list_root": "[]"}[damage]
    with open(dm.DATA_FILE, "w", encoding="utf-8") as f:
        f.write(broken)

    data = dm.load_data()

    assert [t["title"] for t in data["tasks"]] == ["A"]
    notice = dm.pop_recovery_notice()
    assert notice and "restored the backup" in notice
    kept = [n for n in os.listdir(store["data"]) if n.startswith("data.corrupt-")]
    assert len(kept) == 1
    # The repaired file is now valid on disk.
    assert json.load(open(dm.DATA_FILE, encoding="utf-8"))["tasks"][0]["title"] == "A"


def test_damaged_file_without_backup_is_kept_aside(store):
    os.makedirs(store["data"])
    with open(dm.DATA_FILE, "w", encoding="utf-8") as f:
        f.write('{"tasks": [{"id": 1, "title": "precious"')   # truncated

    data = dm.load_data()
    assert data["tasks"] == []
    dm.save_data(_with_task("new"))   # must not destroy the damaged original

    kept = [n for n in os.listdir(store["data"]) if n.startswith("data.corrupt-")]
    assert len(kept) == 1
    assert "precious" in open(os.path.join(store["data"], kept[0]), encoding="utf-8").read()
    assert "no backup could be read" in dm.pop_recovery_notice()


def test_missing_file_is_restored_from_backup(store):
    dm.save_data(_with_task("A"))
    dm.save_data(_with_task("B"))
    os.remove(dm.DATA_FILE)
    assert [t["title"] for t in dm.load_data()["tasks"]] == ["A"]
    assert dm.pop_recovery_notice()


def test_daily_snapshots_are_pruned(store):
    dm.save_data(_with_task("A"))
    snap_dir = os.path.join(store["data"], "backups")
    for day in range(1, 21):
        open(os.path.join(snap_dir, f"data-2020-01-{day:02d}.json"), "w").write("{}")
    dm._take_daily_snapshot()
    snaps = sorted(n for n in os.listdir(snap_dir) if n.startswith("data-"))
    assert len(snaps) == dm.SNAPSHOT_KEEP
    assert snaps[-1].startswith("data-2") and "2020-01-01" not in snaps[0]


def test_legacy_file_in_launch_folder_is_migrated(store):
    legacy = store["launch"] / "data.json"
    legacy.write_text(json.dumps({"tasks": [{"id": 1, "title": "old"}], "expenses": []}),
                      encoding="utf-8")
    data = dm.load_data()
    assert data["tasks"][0]["title"] == "old"
    assert os.path.exists(dm.DATA_FILE)
    assert not legacy.exists() and (store["launch"] / "data.json.migrated").exists()
    assert "moved" in dm.pop_recovery_notice()


def test_newest_legacy_file_wins(store):
    old = store["project"] / "data.json"
    new = store["launch"] / "data.json"
    old.write_text(json.dumps({"tasks": [{"title": "project"}]}), encoding="utf-8")
    new.write_text(json.dumps({"tasks": [{"title": "launch"}]}), encoding="utf-8")
    os.utime(old, (1_000_000, 1_000_000))
    assert dm.load_data()["tasks"][0]["title"] == "launch"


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
    assert dm.load_data()["tasks"][0]["title"] == "restored"
    pre = [n for n in os.listdir(os.path.join(store["data"], "backups"))
           if n.startswith("pre-restore-")]
    assert len(pre) == 1


def test_unicode_round_trip(store):
    dm.save_settings({"currency_symbol": "৳", "profile_name": "আলিফ"})
    raw = open(dm.DATA_FILE, encoding="utf-8").read()
    assert "৳" in raw                       # stored readable, not \u escaped
    assert dm.get_currency_symbol() == "৳"


def test_initialize_db_creates_full_shape(store):
    dm.initialize_db()
    on_disk = json.load(open(dm.DATA_FILE, encoding="utf-8"))
    assert set(dm._default_data()) <= set(on_disk)
    assert on_disk["goals"]["daily_focus_minutes"] == 120
