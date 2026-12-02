"""Journal categories and saved code output live in the data folder (patch 11)."""
import json
import os

import data_manager as dm
from modules.journal import data as journal_data
from modules.journal.ui_editor import code_output_store as store


# ── categories ───────────────────────────────────────────────────────────────

def test_categories_are_seeded_into_the_data_folder():
    cats = journal_data.load_categories()
    assert cats == journal_data.PRESET_CATEGORIES
    path = os.path.join(dm.get_data_dir(), "journal_categories.json")
    assert json.load(open(path, encoding="utf-8")) == journal_data.PRESET_CATEGORIES


def test_categories_from_the_old_location_are_moved_not_lost(tmp_path, monkeypatch):
    legacy = tmp_path / "old_categories.json"
    legacy.write_text(json.dumps(["Mine", "Also mine"]), encoding="utf-8")
    monkeypatch.setattr(journal_data, "_LEGACY_CATEGORIES_PATH", str(legacy))

    assert journal_data.load_categories() == ["Mine", "Also mine"]
    new_file = os.path.join(dm.get_data_dir(), "journal_categories.json")
    assert json.load(open(new_file, encoding="utf-8")) == ["Mine", "Also mine"]
    assert legacy.exists(), "the old file is left alone"


def test_the_data_folder_copy_wins_over_the_old_one(tmp_path, monkeypatch):
    legacy = tmp_path / "old_categories.json"
    legacy.write_text(json.dumps(["Old"]), encoding="utf-8")
    monkeypatch.setattr(journal_data, "_LEGACY_CATEGORIES_PATH", str(legacy))
    journal_data.save_categories(["New"])
    assert journal_data.load_categories() == ["New"]


def test_adding_a_category_does_not_touch_the_source_folder(tmp_path, monkeypatch):
    legacy = tmp_path / "old_categories.json"
    monkeypatch.setattr(journal_data, "_LEGACY_CATEGORIES_PATH", str(legacy))
    cats = journal_data.add_category("Brand new")
    assert "Brand new" in cats
    assert not legacy.exists()
    assert "Brand new" in journal_data.load_categories()


def test_a_corrupt_category_file_is_replaced_by_the_defaults():
    path = os.path.join(dm.get_data_dir(), "journal_categories.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("{ not json")
    assert journal_data.load_categories() == journal_data.PRESET_CATEGORIES


# ── saved code output ────────────────────────────────────────────────────────

def test_output_is_saved_in_the_data_folder(tmp_path):
    plot = tmp_path / "plot.png"
    plot.write_bytes(b"\x89PNG fake")
    store.save_output("blk1", "hello", str(plot))

    folder = os.path.join(dm.get_data_dir(), "journal_outputs")
    assert sorted(os.listdir(folder)) == ["blk1_output.txt", "blk1_plot.png"]
    loaded = store.load_saved_output("blk1")
    assert loaded["output"] == "hello" and loaded["has_plot"]
    assert loaded["plot_path"] == os.path.join(folder, "blk1_plot.png")
    assert not os.path.exists(os.path.join("assets", "journal")), "nothing is written next to the app"


def test_saving_again_replaces_the_old_output():
    store.save_output("blk2", "first")
    store.save_output("blk2", "second")
    assert store.load_saved_output("blk2")["output"] == "second"
    store.clear_saved_output("blk2")
    assert store.load_saved_output("blk2") is None


def test_output_saved_by_older_versions_is_moved_across(tmp_path):
    old = os.path.join("assets", "journal")            # relative to the launch folder, as before
    os.makedirs(old)
    with open(os.path.join(old, "legacy_output.txt"), "w", encoding="utf-8") as f:
        f.write("from an older version")
    with open(os.path.join(old, "notes.md"), "w", encoding="utf-8") as f:
        f.write("not ours")

    loaded = store.load_saved_output("legacy")
    assert loaded["output"] == "from an older version"
    assert not os.path.exists(os.path.join(old, "legacy_output.txt")), "moved, not copied"
    assert os.path.exists(os.path.join(old, "notes.md")), "only output files are touched"


def test_moving_old_output_never_overwrites_newer_output():
    old = os.path.join("assets", "journal")
    os.makedirs(old)
    with open(os.path.join(old, "same_output.txt"), "w", encoding="utf-8") as f:
        f.write("stale")
    folder = os.path.join(dm.get_data_dir(), "journal_outputs")
    os.makedirs(folder)
    with open(os.path.join(folder, "same_output.txt"), "w", encoding="utf-8") as f:
        f.write("current")

    assert store.load_saved_output("same")["output"] == "current"
