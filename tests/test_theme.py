"""
Fix 07: theme and colour.

* the glass theme saved in Settings is the one used after a restart
* changing the theme repaints what is already on screen
* a task or category keeps one colour: on every page, after a restart, and
  when other tasks come and go (Python's randomised hash() did not)
* the fixed colours have names (modules/theme.py)
"""
import gc
import os
import subprocess
import sys
import zlib

import pytest

ft = pytest.importorskip("flet")

import data_manager as dm  # noqa: E402
from modules import color_palette as cp  # noqa: E402
from modules import glass_theme as gt  # noqa: E402
from modules import theme  # noqa: E402
from modules.color_utils import with_alpha  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CYAN = {"card_bg": "rgba(20, 30, 45, 0.45)", "border": "rgba(102, 252, 241, 0.25)"}


# ── saved theme is applied ───────────────────────────────────────────────────

def test_default_theme_when_nothing_is_saved():
    assert gt.get_active_glass_theme() == CYAN


def test_saved_theme_and_opacity_are_used_on_first_read():
    dm.save_settings({"glass_theme": "Glass Amethyst", "glass_opacity": 0.6})

    assert gt.get_active_glass_theme() == {
        "card_bg": "rgba(30, 20, 45, 0.60)",
        "border": "rgba(187, 134, 252, 0.25)",
    }


def test_a_card_built_after_restart_uses_the_saved_theme():
    dm.save_settings({"glass_theme": "Glass Forest"})

    card = gt.create_glass_card(ft.Text("x"), theme_name=None)

    assert card.bgcolor == "rgba(10, 28, 18, 0.45)"
    assert card.border.top.color == "rgba(72, 199, 116, 0.28)"


def test_apply_saved_theme_replaces_what_is_running():
    gt.set_active_glass_theme("Glass Ember", 0.3)
    dm.save_settings({"glass_theme": "Glass Forest", "glass_opacity": 0.5})

    gt.apply_saved_theme()

    assert gt.get_active_glass_theme()["card_bg"] == "rgba(10, 28, 18, 0.50)"


def test_the_theme_is_read_from_disk_once_not_on_every_card(monkeypatch):
    gt.get_active_glass_theme()
    reads = []
    monkeypatch.setattr(dm, "get_settings", lambda: reads.append(1) or {})

    for _ in range(20):
        gt.create_glass_card(ft.Text("x"), theme_name=None)

    assert reads == []


def test_unknown_saved_theme_falls_back_to_the_default():
    dm.save_settings({"glass_theme": "Glass Nonsense"})

    assert gt.get_active_glass_theme() == CYAN


@pytest.mark.parametrize("raw, expected", [
    (0.6, 0.6), (5, 0.7), (-1, 0.2), ("0.5", 0.5),
    ("abc", 0.45), (None, 0.45), (float("nan"), 0.45), (float("inf"), 0.45),
])
def test_opacity_is_clamped_or_defaulted(raw, expected):
    assert gt.clean_opacity(raw) == expected


def test_unusable_saved_opacity_falls_back_to_the_default():
    dm.save_settings({"glass_opacity": "very"})

    assert gt.get_active_glass_theme()["card_bg"] == CYAN["card_bg"]


def test_set_active_without_opacity_keeps_the_current_one():
    gt.set_active_glass_theme("Glass Slate", 0.6)

    gt.set_active_glass_theme("Glass Midnight")

    assert gt.get_active_glass_theme()["card_bg"] == "rgba(8, 8, 24, 0.60)"


# ── live repaint ─────────────────────────────────────────────────────────────

def test_cards_that_follow_the_theme_repaint_when_it_changes():
    card = gt.create_glass_card(ft.Text("x"), theme_name=None)
    assert card.bgcolor == CYAN["card_bg"]

    gt.set_active_glass_theme("Glass Ember", 0.3)

    assert card.bgcolor == "rgba(40, 15, 10, 0.30)"
    assert card.border.top.color == "rgba(255, 120, 60, 0.28)"
    assert card.border.left.color == card.border.right.color == card.border.bottom.color


def test_a_card_pinned_to_a_named_theme_is_left_alone():
    pinned = gt.create_glass_card(ft.Text("x"), theme_name="Glass Slate")

    gt.set_active_glass_theme("Glass Ember", 0.3)

    assert pinned.bgcolor == "rgba(25, 25, 25, 0.50)"


def test_sidebar_follows_the_theme_nearly_opaque_and_keeps_its_border():
    sidebar = ft.Container()
    gt.register_themed(sidebar, gt.SIDEBAR)

    gt.set_active_glass_theme("Glass Midnight", 0.5)

    assert sidebar.bgcolor == "rgba(8, 8, 24, 0.90)"
    assert sidebar.border is None
    assert gt.sidebar_background() == "rgba(8, 8, 24, 0.90)"


def test_repaint_reaches_controls_that_are_on_a_page():
    """The real path: controls mounted in a page, not just plain objects."""
    card = gt.create_glass_card(ft.Text("x"), theme_name=None)
    updated = []
    card.update = lambda: updated.append(card.bgcolor)

    gt.set_active_glass_theme("Glass Forest", 0.5)

    assert updated == ["rgba(10, 28, 18, 0.50)"]


def test_a_control_that_cannot_update_does_not_stop_the_others():
    class Unmounted:
        bgcolor = border = None

        def update(self):
            raise RuntimeError("Control must be added to the page first")

    class Broken(Unmounted):
        def update(self):
            raise ValueError("boom")

    a, b = Unmounted(), Broken()
    card = gt.create_glass_card(ft.Text("x"), theme_name=None)
    gt.register_themed(a)
    gt.register_themed(b)

    gt.set_active_glass_theme("Glass Ember", 0.3)    # must not raise

    assert a.bgcolor == b.bgcolor == card.bgcolor == "rgba(40, 15, 10, 0.30)"


def test_pages_that_are_gone_are_forgotten():
    for _ in range(5):
        gt.create_glass_card(ft.Text("x"), theme_name=None)
    gc.collect()

    gt.repaint_themed()

    assert gt._themed == []


def test_the_registry_does_not_grow_without_limit():
    for _ in range(1000):
        gt.create_glass_card(ft.Text("x"), theme_name=None)   # dropped at once
    gc.collect()

    assert len(gt._themed) < 200


# ── stable colours ───────────────────────────────────────────────────────────

def test_the_colour_index_does_not_depend_on_the_python_run():
    """hash() is randomised per process; this must not be."""
    code = (
        "from modules.color_palette import _stable_index;"
        "print(_stable_index('essay', 8), _stable_index('gym', 8), _stable_index('ünï', 8))"
    )
    outputs = set()
    for seed in ("1", "2", "random"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        out = subprocess.run(
            [sys.executable, "-c", code], cwd=ROOT, env=env,
            capture_output=True, text=True, check=True,
        )
        outputs.add(out.stdout.strip())

    assert len(outputs) == 1
    here = " ".join(str(cp._stable_index(n, 8)) for n in ("essay", "gym", "ünï"))
    assert outputs == {here}
    assert cp._stable_index("essay", 8) == zlib.crc32(b"essay") % 8


def test_a_name_has_the_same_colour_on_every_page():
    colours = {
        cp.get_task_color("Essay"),
        cp.get_task_color("  essay "),
        cp.get_task_color("Essay", all_known_tasks=["Zed", "Essay"]),
        cp.get_task_color("Essay", all_known_tasks=["Essay", "Zed", "Amy"]),
        cp.get_unified_color("Essay"),
        cp.get_expense_color("Essay"),
    }

    assert len(colours) == 1
    assert colours.pop() in cp.OVERFLOW_PALETTE


def test_as_many_names_as_palette_colours_never_share_one():
    names = [f"task {i}" for i in range(len(cp.OVERFLOW_PALETTE))]

    colours = [cp.get_task_color(n) for n in names]

    assert len(set(colours)) == len(cp.OVERFLOW_PALETTE)


def test_more_names_than_colours_share_evenly():
    n = len(cp.OVERFLOW_PALETTE)
    colours = [cp.get_task_color(f"task {i}") for i in range(2 * n)]

    counts = {c: colours.count(c) for c in set(colours)}
    assert set(counts.values()) == {2}


def test_a_colour_is_kept_when_other_names_come_and_go():
    first = cp.get_task_color("Essay")
    for i in range(30):
        cp.get_task_color(f"other {i}")
    cp.flush_color_assignments()

    assert cp.get_task_color("Essay") == first
    assert dm.get_settings()["overflow_colors"]["essay"] == first


def test_new_names_are_saved_together_in_one_write(monkeypatch):
    writes = []
    real_save = dm.save_data
    monkeypatch.setattr(dm, "save_data", lambda d: (writes.append(1), real_save(d))[1])

    colours = {f"task {i}": cp.get_task_color(f"task {i}") for i in range(30)}
    assert writes == []                       # nothing written while pages are built

    cp.flush_color_assignments()
    assert writes == [1]                      # one write for all thirty

    cp.flush_color_assignments()
    for name in colours:
        cp.get_task_color(name)
    cp.flush_color_assignments()
    assert writes == [1]                      # nothing new, nothing written
    assert dm.get_settings()["overflow_colors"] == {n.lower(): c for n, c in colours.items()}


def test_saving_colours_keeps_the_rest_of_the_settings():
    dm.save_settings({"profile_name": "Sam", "currency_symbol": "$"})

    cp.get_task_color("Essay")
    cp.flush_color_assignments()

    settings = dm.get_settings()
    assert settings["profile_name"] == "Sam" and settings["currency_symbol"] == "$"
    assert "essay" in settings["overflow_colors"]


def test_a_colour_already_saved_is_not_replaced_by_a_flush():
    cp.get_task_color("Essay")                                  # pending
    dm.save_settings({"overflow_colors": {"essay": "#ABCDEF"}})  # saved meanwhile

    cp.flush_color_assignments()

    assert dm.get_settings()["overflow_colors"]["essay"] == "#ABCDEF"
    assert cp.get_task_color("Essay") == "#ABCDEF"


def test_a_saved_colour_is_used_after_a_restart_by_tasks_and_categories():
    dm.save_settings({"overflow_colors": {"gym": "#FF9100"}})

    assert cp.get_task_color("Gym") == "#FF9100"
    assert cp.get_expense_color("gym") == "#FF9100"
    assert cp.get_unified_color("GYM") == "#FF9100"


def test_a_damaged_saved_colour_is_replaced():
    dm.save_settings({"overflow_colors": {"gym": 123, "run": "not a colour"}})

    gym = cp.get_task_color("Gym")
    cp.flush_color_assignments()

    assert gym in cp.OVERFLOW_PALETTE
    assert dm.get_settings()["overflow_colors"]["gym"] == gym


def test_overrides_and_built_in_colours_still_win():
    dm.set_task_color_override("Essay", "#123456")
    dm.set_category_color_override("Gym", "#654321")

    assert cp.get_task_color("Essay") == "#123456"
    assert cp.get_unified_color("essay") == "#123456"
    assert cp.get_expense_color("Gym") == "#654321"
    assert cp.get_unified_color("gym") == "#654321"
    assert cp.get_task_color("General Study") == "#00FFFF"
    assert cp.get_expense_color("Food") == "#FF1744"
    assert cp.get_unified_color("food") == "#FF1744"
    assert "essay" not in dm.get_settings().get("overflow_colors", {})


def test_if_the_choice_cannot_be_saved_the_colour_is_still_stable(monkeypatch):
    with monkeypatch.context() as broken:
        def _fail(data):
            raise OSError("disk full")

        broken.setattr(dm, "save_data", _fail)

        first = cp.get_task_color("Zed")
        cp.flush_color_assignments()          # must not raise
        assert first in cp.OVERFLOW_PALETTE
        assert cp.get_task_color("Zed") == first
        assert cp._pending == {"zed": first}  # kept for the next try

    cp.flush_color_assignments()              # disk is back

    assert dm.get_settings()["overflow_colors"]["zed"] == first
    assert cp._pending == {}


def test_pomodoro_colour_lookup_no_longer_reads_the_data_file(monkeypatch):
    from modules.pomodoro import pomodoro

    colour = pomodoro._get_task_color("Essay")
    monkeypatch.setattr(dm, "load_data", lambda: (_ for _ in ()).throw(AssertionError("read")))

    # the saved choice is looked up through get_settings, never through the
    # whole-file load the old per-task lookup did
    monkeypatch.setattr(dm, "get_settings", lambda: {"overflow_colors": {"essay": colour}})

    assert pomodoro._get_task_color("Essay", data={"tasks": []}) == colour


# ── design tokens ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", [
    "BG_APP", "SURFACE", "BORDER", "ACCENT", "DANGER", "DANGER_STRONG", "TEXT_MUTED",
])
def test_tokens_are_plain_hex_colours(name):
    value = getattr(theme, name)

    assert with_alpha(value, 0x40).startswith("#40")      # accepted by the alpha helper
    assert len(value) == 7


def test_border_all_is_the_same_on_four_sides():
    border = theme.border_all("#112233", 2)

    sides = (border.top, border.right, border.bottom, border.left)
    assert all(s.color == "#112233" and s.width == 2 for s in sides)


def test_the_sidebar_fallback_matches_the_default_sidebar():
    assert gt._set_alpha(CYAN["card_bg"], theme.SIDEBAR_ALPHA) == "rgba(20, 30, 45, 0.90)"
    assert theme.SIDEBAR_FALLBACK == "rgba(17,21,29,0.90)"
