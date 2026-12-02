"""
Screen tests for the upgrade series, on a real headless Flet page: Undo after
deleting, the blank-title error, repeating tasks, the Today view, the command
palette, the Pomodoro page's new buttons, the history dialog, journal templates
and the Settings additions.
"""
import asyncio
import os
import sys

import flet as ft

sys.path.insert(0, os.path.dirname(__file__))
from test_flet_ui import _open_dialogs, _walk, run_ui  # noqa: E402,F401,F811  (run_ui is a fixture)

import data_manager as dm  # noqa: E402


def _find(view, kind, **attrs):
    return [n for n in _walk(view)
            if isinstance(n, kind) and all(getattr(n, k, None) == v for k, v in attrs.items())]


def _snackbars(page):
    return [d for d in _open_dialogs(page) if isinstance(d, ft.SnackBar)]


async def _click(session, control):
    await session.dispatch_event(control._i, "click", None)
    await asyncio.sleep(0.05)


def test_deleting_a_task_offers_undo_that_puts_it_back(run_ui):
    from modules import tasks
    dm.add_task("Keep", 1)
    dm.add_task("Delete me", 1)

    async def scenario(session, page):
        view = tasks.build_tasks(page)
        page.add(view)
        await asyncio.sleep(0.05)
        delete_buttons = _find(view, ft.IconButton, icon=ft.Icons.DELETE_OUTLINE_ROUNDED)
        await _click(session, delete_buttons[1])
        assert [t["title"] for t in dm.load_data()["tasks"]] == ["Keep"]

        (bar,) = _snackbars(page)
        assert bar.action == "Undo"
        await session.dispatch_event(bar._i, "action", None)
        await asyncio.sleep(0.05)
        assert [t["title"] for t in dm.load_data()["tasks"]] == ["Keep", "Delete me"]

    run_ui(scenario)


def test_blank_task_title_shows_an_error_and_adds_nothing(run_ui):
    from modules import tasks

    async def scenario(session, page):
        view = tasks.build_tasks(page)
        page.add(view)
        await asyncio.sleep(0.05)
        (field,) = _find(view, ft.TextField, label="Create New Task Objective...")
        (button,) = _find(view, ft.FilledButton, content="Add to Matrix")
        field.value = "   "
        await _click(session, button)
        assert field.error_text and dm.load_data()["tasks"] == []

        field.value = "  Real task  "
        await _click(session, button)
        assert field.error_text is None
        assert [t["title"] for t in dm.load_data()["tasks"]] == ["Real task"]

    run_ui(scenario)


def test_repeat_dropdown_saves_the_rule_and_finishing_creates_the_next_task(run_ui):
    from modules import tasks

    async def scenario(session, page):
        view = tasks.build_tasks(page)
        page.add(view)
        await asyncio.sleep(0.05)
        (field,) = _find(view, ft.TextField, label="Create New Task Objective...")
        (repeat,) = _find(view, ft.Dropdown, label="Repeat")
        (button,) = _find(view, ft.FilledButton, content="Add to Matrix")
        field.value = "Water plants"
        repeat.value = "weekly"
        await _click(session, button)
        saved = dm.load_data()["tasks"][0]
        assert saved["repeat"] == "weekly" and repeat.value == "none"
        dm.toggle_task_completion(saved["id"])
        assert len(dm.load_data()["tasks"]) == 2

    run_ui(scenario)


def test_today_view_hides_tasks_that_are_not_due(run_ui):
    from modules import tasks
    from datetime import date
    dm.add_task("Due today", 1, due_date=date.today().isoformat())
    dm.add_task("Someday", 2)

    def titles(view):
        return {t.value for t in _find(view, ft.Text) if t.value in ("Due today", "Someday")}

    async def scenario(session, page):
        view = tasks.build_tasks(page)
        page.add(view)
        await asyncio.sleep(0.05)
        assert titles(view) == {"Due today", "Someday"}
        (toggle,) = _find(view, ft.SegmentedButton)
        toggle.selected = ["today"]
        await session.dispatch_event(toggle._i, "change", ["today"])
        await asyncio.sleep(0.05)
        assert titles(view) == {"Due today"}

    run_ui(scenario)


def test_compact_switch_changes_the_task_list(run_ui):
    from modules import tasks
    dm.add_task("A task", 1, comment="a long comment that the compact list leaves out")

    async def scenario(session, page):
        comment_buttons = lambda v: _find(v, ft.IconButton, icon=ft.Icons.COMMENT_ROUNDED)  # noqa: E731
        assert len(comment_buttons(tasks.build_tasks(page))) == 1
        dm.save_settings({"compact_task_view": True})
        assert comment_buttons(tasks.build_tasks(page)) == []      # the compact list drops comments

    run_ui(scenario)


def test_deleting_an_expense_offers_undo(run_ui):
    from modules import expenses
    dm.add_expense("Tea", 2, "Food", date=__import__("datetime").datetime.now().strftime("%Y-%m-%d"))

    async def scenario(session, page):
        view = expenses.build_expenses(page)
        page.add(view)
        await asyncio.sleep(0.05)
        (button,) = _find(view, ft.IconButton, icon=ft.Icons.DELETE_OUTLINE_ROUNDED)
        await _click(session, button)
        assert dm.load_data()["expenses"] == []
        (bar,) = _snackbars(page)
        await session.dispatch_event(bar._i, "action", None)
        await asyncio.sleep(0.05)
        assert [e["title"] for e in dm.load_data()["expenses"]] == ["Tea"]

    run_ui(scenario)


def test_command_palette_filters_actions_and_finds_records(run_ui):
    from modules.command_palette import PaletteAction, match_actions, show_command_palette
    dm.add_task("Plan the budget", 1)
    ran, opened = [], []
    actions = [PaletteAction("Go to Tasks", lambda: ran.append("tasks")),
               PaletteAction("Go to Journal", lambda: ran.append("journal"))]
    assert [a.label for a in match_actions(actions, "jour")] == ["Go to Journal"]
    assert len(match_actions(actions, "")) == 2 and match_actions(actions, "zzz") == []

    async def scenario(session, page):
        show_command_palette(page, actions, opened.append)
        await asyncio.sleep(0.05)
        (dialog,) = [d for d in _open_dialogs(page) if isinstance(d, ft.AlertDialog)]
        (field,) = _find(dialog, ft.TextField)
        field.value = "budget"
        await session.dispatch_event(field._i, "change", "budget")
        await asyncio.sleep(0.05)
        (tile,) = _find(dialog, ft.ListTile)
        await _click(session, tile)
        assert [h.title for h in opened] == ["Plan the budget"]

    run_ui(scenario)


def test_palette_enter_runs_the_first_action(run_ui):
    from modules.command_palette import PaletteAction, show_command_palette
    ran = []

    async def scenario(session, page):
        show_command_palette(page, [PaletteAction("Go to Tasks", lambda: ran.append(1))], lambda h: None)
        await asyncio.sleep(0.05)
        (dialog,) = [d for d in _open_dialogs(page) if isinstance(d, ft.AlertDialog)]
        (field,) = _find(dialog, ft.TextField)
        await session.dispatch_event(field._i, "submit", None)
        await asyncio.sleep(0.05)
        assert ran == [1]

    run_ui(scenario)


def test_pomodoro_page_has_distraction_and_history_buttons(run_ui):
    from modules.pomodoro import controller as ctl
    from modules.pomodoro.pomodoro import build_pomodoro
    now = __import__("datetime").datetime.now().replace(microsecond=0).isoformat()
    dm.save_focus_session({"id": "s1", "task": "Essay", "status": "completed", "focus_seconds": 1500,
                           "start": now, "end": now, "segments": [{"start": now, "seconds": 1500}]})
    dm.add_pomodoro_note("Essay", "wrote the intro", session_id="s1")

    async def scenario(session, page):
        layout, _toggle = build_pomodoro(page)
        page.add(layout)
        await asyncio.sleep(0.05)
        (distract,) = _find(layout, ft.OutlinedButton, content="Distracted (D)")
        (history,) = _find(layout, ft.OutlinedButton, content="History")

        await _click(session, distract)                       # nothing running yet: tells the user so
        assert _snackbars(page) and ctl.get_controller().timer.distraction_count == 0

        await _click(session, history)
        dialogs = [d for d in _open_dialogs(page) if isinstance(d, ft.AlertDialog)]
        texts = {t.value for d in dialogs for t in _find(d, ft.Text)}
        assert "Essay" in texts and any("wrote the intro" in (t or "") for t in texts)

    run_ui(scenario)


def test_journal_template_menu_and_on_this_day(run_ui):
    from modules.journal import build_journal
    from modules.journal.data import build_new_entry, save_entry
    from datetime import date
    past = build_new_entry(f"{date.today().year - 1}-{date.today().month:02d}-{date.today().day:02d}")
    past["title"] = "A year ago"
    save_entry(past)

    async def scenario(session, page):
        view = build_journal(page)
        page.add(view)
        await asyncio.sleep(0.05)
        assert any(getattr(t, "value", "") == "On this day" for t in _find(view, ft.Text))
        (menu,) = _find(view, ft.PopupMenuButton)
        labels = [i.content for i in menu.items]
        assert "Daily reflection" in labels and "Blank entry" not in labels

    run_ui(scenario)


def test_markdown_blocks_render_headings(run_ui):
    from modules.journal.ui_editor.view import _has_block_markdown
    assert _has_block_markdown("## Heading\n\ntext") and _has_block_markdown("intro\n- item")
    assert _has_block_markdown("1. one") and _has_block_markdown("> quote")
    assert not _has_block_markdown("plain **bold** text, 3 - 2 is 1")


def test_settings_has_budget_zip_review_and_sample_controls(run_ui):
    from modules.settings import build_settings

    async def scenario(session, page):
        view = build_settings(page)
        page.add(view)
        await asyncio.sleep(0.05)
        assert _find(view, ft.TextField, label="Monthly budget")
        for label in ("Export everything (.zip)", "Export review", "Send a test"):
            assert _find(view, (ft.ElevatedButton, ft.OutlinedButton), content=label), label
        assert not any("More settings coming" in str(getattr(t, "value", "")) for t in _find(view, ft.Text))

        (budget,) = _find(view, ft.TextField, label="Monthly budget")
        budget.value = "1500.50"
        await session.dispatch_event(budget._i, "submit", None)
        assert dm.get_goals()["monthly_expense_budget"] == 1500.5
        budget.value = "abc"
        await session.dispatch_event(budget._i, "submit", None)
        assert budget.error_text and dm.get_goals()["monthly_expense_budget"] == 1500.5

        (load,) = _find(view, ft.OutlinedButton, content="Load example data")
        (remove,) = _find(view, ft.OutlinedButton, content="Remove example data")
        await _click(session, load)
        assert dm.load_data()["tasks"]
        await _click(session, remove)
        assert dm.load_data()["tasks"] == []

    run_ui(scenario)


def test_daily_goal_rejects_zero_and_text(run_ui):
    from modules.settings import build_settings

    async def scenario(session, page):
        view = build_settings(page)
        page.add(view)
        await asyncio.sleep(0.05)
        (goal,) = [f for f in _find(view, ft.TextField) if f.label and "focus" in f.label.lower()]
        for bad in ("0", "-5", "abc", "5000"):
            goal.value = bad
            await session.dispatch_event(goal._i, "blur", None)
            assert goal.error_text, bad
        goal.value = "90"
        await session.dispatch_event(goal._i, "blur", None)
        assert goal.error_text is None and dm.get_goals()["daily_focus_minutes"] == 90

    run_ui(scenario)
