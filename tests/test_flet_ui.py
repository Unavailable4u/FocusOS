"""
Headless UI tests against a real Flet 0.85 Page.

There is no window here: a fake connection stands in for the Flutter client,
so these tests exercise our Python handlers (dialogs open and close, buttons
fire, data is written) but not how anything looks.  Calls that would need the
client to answer (clipboard, audio, file picker) are stubbed.
"""
import asyncio
import concurrent.futures
import dataclasses
from datetime import datetime

import msgpack
import pytest

ft = pytest.importorskip("flet")

from flet.controls.base_control import BaseControl  # noqa: E402
from flet.controls.context import _context_page  # noqa: E402
from flet.messaging.connection import Connection  # noqa: E402
from flet.messaging.protocol import configure_encode_object_for_msgpack  # noqa: E402
from flet.messaging.session import Session  # noqa: E402
from flet.pubsub.pubsub_hub import PubSubHub  # noqa: E402

import data_manager as dm  # noqa: E402


# ── harness ──────────────────────────────────────────────────────────────────

def _encode(payload):
    """
    Serialise as the real transport does.  Flet records what the window already
    has while encoding, and uses that to detect later changes to the tree.
    """
    msgpack.packb(payload, default=configure_encode_object_for_msgpack(BaseControl))


class _FakeConnection(Connection):
    def __init__(self, loop):
        super().__init__()
        self.loop = loop
        self.executor = concurrent.futures.ThreadPoolExecutor(2)
        self.pubsubhub = PubSubHub(loop=loop, executor=self.executor)
        self.page_url = "http://test"

    def send_message(self, message):
        _encode([message.action, message.body])

    def get_upload_url(self, *args, **kwargs):
        return ""

    def oauth_authorize(self, *args, **kwargs):
        pass

    def dispose(self):
        pass


def _walk(node, seen=None):
    seen = seen if seen is not None else set()
    if id(node) in seen:
        return
    seen.add(id(node))
    yield node
    if not dataclasses.is_dataclass(node):
        return
    for field in dataclasses.fields(node):
        value = getattr(node, field.name, None)
        for child in value if isinstance(value, (list, tuple)) else [value]:
            if isinstance(child, BaseControl):
                yield from _walk(child, seen)


def _open_dialogs(page):
    return [d for d in page._dialogs.controls if getattr(d, "open", False)]


def _find(roots, predicate):
    return [n for root in roots for n in _walk(root) if predicate(n)]


def _label(control):
    return getattr(control, "content", None)


async def _click(session, control):
    await session.dispatch_event(control._i, "click", None)
    await asyncio.sleep(0.05)


@pytest.fixture
def run_ui(tmp_path, monkeypatch):
    """Run ``async def scenario(session, page)`` against a fresh page and data dir."""
    monkeypatch.setattr(dm, "DATA_FILE", str(tmp_path / "data.json"))

    async def _noop_invoke(self, *args, **kwargs):
        return None

    monkeypatch.setattr(BaseControl, "_invoke_method", _noop_invoke)

    def _run(scenario):
        async def _main():
            session = Session(_FakeConnection(asyncio.get_running_loop()))
            page = session.page
            _context_page.set(page)
            _encode(session.get_page_patch())
            session.start_updates_scheduler()
            await scenario(session, page)

        asyncio.run(_main())

    return _run


# ── dialogs helpers ──────────────────────────────────────────────────────────

def test_show_and_close_dialog(run_ui):
    from modules.flet_compat import close_dialog, show_dialog

    async def scenario(session, page):
        dlg = ft.AlertDialog(title=ft.Text("hi"))
        show_dialog(page, dlg)
        show_dialog(page, dlg)               # showing twice must not raise
        assert _open_dialogs(page) == [dlg]
        close_dialog(page, dlg)
        close_dialog(page, dlg)              # closing twice must not raise
        assert not _open_dialogs(page)

    run_ui(scenario)


def test_snackbar_helper(run_ui):
    from modules.flet_compat import show_snackbar

    async def scenario(session, page):
        show_snackbar(page, "saved")
        (snack,) = _open_dialogs(page)
        assert isinstance(snack, ft.SnackBar)
        assert snack.content.value == "saved"

    run_ui(scenario)


def test_clipboard_helper_calls_clipboard_service(run_ui, monkeypatch):
    from modules.flet_compat import copy_to_clipboard

    calls = []

    async def _record(self, name, args=None, timeout=None):
        calls.append((type(self).__name__, name, args))

    monkeypatch.setattr(BaseControl, "_invoke_method", _record)

    async def scenario(session, page):
        copy_to_clipboard(page, "hello")
        await asyncio.sleep(0.1)
        assert ("Clipboard", "set", {"data": "hello"}) in calls

    run_ui(scenario)


# ── C5: onboarding wizard ────────────────────────────────────────────────────

def test_onboarding_wizard_opens_and_completes(run_ui):
    from modules.onboarding import _run_wizard

    async def scenario(session, page):
        done = []
        _run_wizard(page, lambda: done.append(True))
        await asyncio.sleep(0.05)
        assert len(_open_dialogs(page)) == 1

        for _ in range(3):
            for field in _find(_open_dialogs(page), lambda n: isinstance(n, ft.TextField)):
                field.value = "25"
            (button,) = _find(
                _open_dialogs(page),
                lambda n: isinstance(n, ft.Button) and _label(n) in ("Next →", "Get Started 🚀"),
            )
            await _click(session, button)

        await asyncio.sleep(0.1)
        assert done == [True]
        assert not _open_dialogs(page)

    run_ui(scenario)


# ── C6: Pomodoro sprint-note dialog must not freeze the timer ────────────────

class _Clock:
    """Fake time, so a sprint can be finished without waiting for it."""

    def __init__(self):
        self.now = 0.0
        self.start = datetime(2026, 11, 30, 10, 0, 0).timestamp()

    def advance(self, seconds):
        self.now += seconds

    def clock(self):
        return self.now

    def wall(self):
        return self.start + self.now


@pytest.fixture
def pomodoro_clock(monkeypatch):
    from modules import shortcuts
    from modules.pomodoro import controller as ctl

    clock = _Clock()
    real_timer = ctl.PomodoroTimer

    def _timer(*args, **kwargs):
        return real_timer(*args, clock=clock.clock, wall=clock.wall, **kwargs)

    ctl.reset_controller()
    shortcuts.release_focus()
    monkeypatch.setattr(ctl, "PomodoroTimer", _timer)
    monkeypatch.setattr(ctl, "TICK_SECONDS", 0.02)
    monkeypatch.setattr(ctl, "_notify", lambda *a, **k: None)   # no real toasts
    yield clock
    ctl.reset_controller()
    shortcuts.release_focus()


def _open_pomodoro(page):
    from modules.pomodoro import pomodoro

    view, toggle = pomodoro.build_pomodoro(page)
    page.add(view)
    return view, toggle


def _button(root, label):
    (button,) = [b for b in _walk(root) if _label(b) == label]
    return button


def _texts(root):
    return [n.value for n in _walk(root) if isinstance(n, ft.Text)]


def _duration_fields(view):
    labels = ("Total", "Sprint", "Short", "Long", "Interval")
    found = {n.label: n for n in _walk(view) if isinstance(n, ft.TextField) and n.label in labels}
    return [found[label] for label in labels]


def _task_dropdown(view):
    (dropdown,) = [n for n in _walk(view) if isinstance(n, ft.Dropdown)
                   and n.label == "Link Focus Session to Objective"]
    return dropdown


def _controller():
    from modules.pomodoro.controller import get_controller

    return get_controller()


def test_pomodoro_note_dialog_then_break_starts(run_ui, pomodoro_clock):
    async def scenario(session, page):
        view, _ = _open_pomodoro(page)
        await asyncio.sleep(0.05)
        timer = _controller().timer

        await _click(session, _button(view, "Start Focus"))
        assert timer.running

        pomodoro_clock.advance(25 * 60)
        await asyncio.sleep(0.15)

        (dialog,) = _open_dialogs(page)
        assert timer.mode == "Short Break"
        assert not timer.running, "the break waits for the note"
        assert dm.load_data()["focus_sessions"][0]["status"] == "completed"

        (note,) = [n for n in _walk(dialog) if isinstance(n, ft.TextField)]
        note.value = "read chapter 3"
        await _click(session, _button(dialog, "Save Note"))

        assert not _open_dialogs(page)
        assert timer.running and timer.mode == "Short Break"
        (saved,) = dm.get_pomodoro_notes()
        assert saved["note"] == "read chapter 3"
        assert saved["session_id"] == dm.load_data()["focus_sessions"][0]["id"]

        await _click(session, _button(view, "Skip Break (Resume Work)"))
        assert timer.running and timer.mode == "Focus"

    run_ui(scenario)


def test_pomodoro_quick_pause_resume_runs_one_loop(run_ui, pomodoro_clock):
    async def scenario(session, page):
        starts = []
        real_run_task = page.run_task

        def counting_run_task(handler, *args):
            if handler.__name__ == "_drive":
                starts.append(handler)
            return real_run_task(handler, *args)

        object.__setattr__(page, "run_task", counting_run_task)

        view, toggle = _open_pomodoro(page)
        for _ in range(5):
            toggle()
        _open_pomodoro(page)             # a second visit to the tab
        await asyncio.sleep(0.1)
        timer = _controller().timer
        assert timer.running
        assert len(starts) == 1

        pomodoro_clock.advance(120)
        await asyncio.sleep(0.15)
        assert timer.elapsed == pytest.approx(120)
        assert sum(r["duration"] for r in dm.load_data()["focus_logs"]) == 2

    run_ui(scenario)


def test_pomodoro_configurable_sprint_and_locked_controls(run_ui, pomodoro_clock):
    async def scenario(session, page):
        view, _ = _open_pomodoro(page)
        await asyncio.sleep(0.05)
        total, sprint, short, long_, interval = _duration_fields(view)
        assert (total.value, sprint.value) == ("150", "25")

        sprint.value = "50"
        await session.dispatch_event(sprint._i, "change", "50")
        await asyncio.sleep(0.05)
        assert "50:00" in _texts(view)

        await _click(session, _button(view, "Start Focus"))
        assert all(f.disabled for f in _duration_fields(view))
        assert _task_dropdown(view).disabled

        pomodoro_clock.advance(25 * 60)
        await asyncio.sleep(0.15)
        assert "25:00" in _texts(view) and not _open_dialogs(page)

        await _click(session, _button(view, "Pause"))
        assert _button(view, "Resume") and _task_dropdown(view).disabled

        (reset,) = [n for n in _walk(view) if isinstance(n, ft.IconButton)
                    and n.tooltip == "Reset Session Pool"]
        await _click(session, reset)
        assert not _task_dropdown(view).disabled
        assert not any(f.disabled for f in _duration_fields(view))
        assert "50:00" in _texts(view)
        assert dm.load_data()["focus_sessions"][0]["focus_seconds"] == 25 * 60

    run_ui(scenario)


def test_pomodoro_state_survives_leaving_the_tab(run_ui, pomodoro_clock):
    from modules.pomodoro import controller as ctl

    async def scenario(session, page):
        view, _ = _open_pomodoro(page)
        await _click(session, _button(view, "Start Focus"))
        ctl.detach_view()                      # the user opens another tab

        pomodoro_clock.advance(26 * 60)        # the sprint ends while away
        await asyncio.sleep(0.15)
        assert len(_open_dialogs(page)) == 1
        text, visible = ctl.get_mini_timer_text()
        assert visible and "05:00" in text and "[Short Break]" in text

        view2, _ = _open_pomodoro(page)
        await asyncio.sleep(0.05)
        assert "05:00" in _texts(view2)
        assert _button(view2, "Skip Break (Resume Work)").visible

    run_ui(scenario)


def test_focus_on_task_during_a_sprint_is_queued(run_ui, pomodoro_clock):
    from modules.pomodoro import controller as ctl

    async def scenario(session, page):
        dm.add_task("Essay", 1)
        view, _ = _open_pomodoro(page)
        timer = _controller().timer
        await _click(session, _button(view, "Start Focus"))

        assert ctl.request_task("Essay") is False
        assert timer.task == "General Study"

        pomodoro_clock.advance(25 * 60)
        await asyncio.sleep(0.15)
        assert timer.task == "Essay"
        assert dm.load_data()["focus_sessions"][0]["task"] == "General Study"

    run_ui(scenario)


def test_clearing_logs_mid_sprint_stays_cleared(run_ui, pomodoro_clock):
    from modules import settings

    async def scenario(session, page):
        view, _ = _open_pomodoro(page)
        await _click(session, _button(view, "Start Focus"))
        pomodoro_clock.advance(180)
        await asyncio.sleep(0.1)

        settings_view = settings.build_settings(page)
        page.add(settings_view)
        await _click(session, _button(settings_view, "Clear all focus logs"))
        (confirm,) = _find(_open_dialogs(page), lambda n: _label(n) == "Clear logs")
        await _click(session, confirm)

        pomodoro_clock.advance(60)
        await asyncio.sleep(0.1)
        assert sum(r["duration"] for r in dm.load_data()["focus_logs"]) == 1

    run_ui(scenario)


# ── Space shortcut ───────────────────────────────────────────────────────────

def test_space_is_ignored_while_typing_or_in_a_dialog(run_ui, pomodoro_clock):
    import main as app

    async def scenario(session, page):
        dm.save_settings({"onboarding_complete": True})
        dm.save_goals({"daily_focus_minutes": 60})
        app.main(page)
        for _ in range(100):                    # wait for the dashboard to load
            await asyncio.sleep(0.05)
            if any("Dashboard Engine" in str(t) for t in _texts(page.views[0])):
                break
        for dialog in _open_dialogs(page):      # anything shown at startup
            dialog.open = False

        async def press(key, ctrl=False):
            page.on_keyboard_event(ft.KeyboardEvent(
                name="keyboard_event", control=page, key=key,
                shift=False, ctrl=ctrl, alt=False, meta=False))
            await asyncio.sleep(0.05)

        await press("2", ctrl=True)             # Pomodoro tab
        view = _controller().view
        assert view is not None
        timer = _controller().timer

        fields = _find([page.views[0]],
                       lambda n: isinstance(n, ft.TextField) and n.label == "Sprint")
        sprint = fields[0]
        await session.dispatch_event(sprint._i, "focus", None)
        await asyncio.sleep(0.05)
        await press(" ")
        assert not timer.running, "typing in a field"

        await session.dispatch_event(sprint._i, "blur", None)
        await asyncio.sleep(0.05)
        dialog = ft.AlertDialog(modal=True, title=ft.Text("x"))
        page.show_dialog(dialog)
        await press(" ")
        assert not timer.running, "a dialog is open"
        dialog.open = False

        await press(" ")
        assert timer.running
        await press(" ")
        assert not timer.running

        await press("3", ctrl=True)             # Tasks tab
        assert _controller().view is None
        await press(" ")
        assert not timer.running, "Space only works on the Pomodoro tab"

    run_ui(scenario)


# ── C9: settings ─────────────────────────────────────────────────────────────

def test_clear_focus_logs_asks_before_deleting(run_ui):
    from modules import settings

    async def scenario(session, page):
        data = dm.load_data()
        data["focus_logs"] = [{"date": "2026-01-01", "minutes": 25}]
        dm.save_data(data)

        view = settings.build_settings(page)
        page.add(view)
        await asyncio.sleep(0.05)

        (clear,) = [b for b in _walk(view) if _label(b) == "Clear all focus logs"]
        await _click(session, clear)
        assert len(_open_dialogs(page)) == 1
        assert dm.load_data()["focus_logs"], "must not delete before confirming"

        (cancel,) = _find(_open_dialogs(page), lambda n: _label(n) == "Cancel")
        await _click(session, cancel)
        assert dm.load_data()["focus_logs"], "Cancel must keep the data"

        await _click(session, clear)
        (confirm,) = _find(_open_dialogs(page), lambda n: _label(n) == "Clear logs")
        await _click(session, confirm)
        assert dm.load_data()["focus_logs"] == []

    run_ui(scenario)


def test_theme_dropdown_listens_to_on_select(run_ui):
    from modules import settings

    async def scenario(session, page):
        view = settings.build_settings(page)
        dropdowns = [n for n in _walk(view) if isinstance(n, ft.Dropdown)]
        assert dropdowns and all(d.on_select for d in dropdowns)

    run_ui(scenario)


# ── Fix 07: theme and colour ─────────────────────────────────────────────────

def _glass_cards(root):
    return [n for n in _walk(root) if isinstance(n, ft.Container) and n.blur == 15]


def test_pomodoro_cards_follow_the_global_glass_theme(run_ui, pomodoro_clock):
    from modules import glass_theme

    async def scenario(session, page):
        glass_theme.set_active_glass_theme("Glass Ember", 0.3)
        view, _ = _open_pomodoro(page)

        # The page's own "Glass Tint" dropdown is gone: one theme control only.
        assert not [n for n in _walk(view) if isinstance(n, ft.Dropdown)
                    and n.label == "Customize Glass Tint"]

        cards = _glass_cards(view)
        assert len(cards) == 2
        assert {c.bgcolor for c in cards} == {"rgba(40, 15, 10, 0.30)"}

        # ...and they repaint when Settings changes the theme.
        glass_theme.set_active_glass_theme("Glass Forest", 0.5)
        assert {c.bgcolor for c in cards} == {"rgba(10, 28, 18, 0.50)"}

    run_ui(scenario)


def test_changing_the_glass_theme_in_settings_saves_it_and_repaints(run_ui):
    import types
    from modules import glass_theme, settings

    async def scenario(session, page):
        card = glass_theme.create_glass_card(ft.Text("on screen"), theme_name=None)
        sidebar = ft.Container()
        glass_theme.register_themed(sidebar, glass_theme.SIDEBAR)
        page.add(card, sidebar)

        view = settings.build_settings(page)
        (dropdown,) = [n for n in _walk(view) if isinstance(n, ft.Dropdown)
                       and n.label == "Glass theme"]
        (slider,) = [n for n in _walk(view) if isinstance(n, ft.Slider)]

        dropdown.value = "Glass Amethyst"
        dropdown.on_select(types.SimpleNamespace(control=dropdown))

        assert dm.get_settings()["glass_theme"] == "Glass Amethyst"
        assert card.bgcolor == "rgba(30, 20, 45, 0.45)"
        assert sidebar.bgcolor == "rgba(30, 20, 45, 0.90)"

        # Dragging the slider repaints live but writes the file only on release.
        slider.value = 0.6
        slider.on_change(types.SimpleNamespace(control=slider))
        assert card.bgcolor == "rgba(30, 20, 45, 0.60)"
        assert "glass_opacity" not in dm.get_settings()

        slider.on_change_end(types.SimpleNamespace(control=slider))
        assert dm.get_settings()["glass_opacity"] == 0.6

    run_ui(scenario)


def test_settings_shows_the_saved_glass_theme_and_survives_a_bad_one(run_ui):
    from modules import settings

    async def scenario(session, page):
        dm.save_settings({"glass_theme": "Glass Slate", "glass_opacity": 0.55})
        view = settings.build_settings(page)
        (dropdown,) = [n for n in _walk(view) if isinstance(n, ft.Dropdown)
                       and n.label == "Glass theme"]
        (slider,) = [n for n in _walk(view) if isinstance(n, ft.Slider)]
        assert (dropdown.value, slider.value) == ("Glass Slate", 0.55)

        dm.save_settings({"glass_theme": "bogus", "glass_opacity": "x"})
        view = settings.build_settings(page)
        (dropdown,) = [n for n in _walk(view) if isinstance(n, ft.Dropdown)
                       and n.label == "Glass theme"]
        (slider,) = [n for n in _walk(view) if isinstance(n, ft.Slider)]
        assert (dropdown.value, slider.value) == ("Glass Cyan", 0.45)

    run_ui(scenario)


def test_app_starts_in_the_saved_glass_theme(run_ui, monkeypatch):
    import main as app
    from modules import color_palette, glass_theme

    flushes = []
    monkeypatch.setattr(color_palette, "flush_color_assignments", lambda: flushes.append(1))

    async def scenario(session, page):
        dm.save_settings({
            "glass_theme": "Glass Midnight", "glass_opacity": 0.5,
            "onboarding_complete": True,
        })

        app.main(page)
        await asyncio.sleep(0.4)            # startup builds the dashboard

        (rail,) = _find(page.controls, lambda n: isinstance(n, ft.NavigationRail))
        assert rail.bgcolor == "rgba(8, 8, 24, 0.90)"
        assert flushes, "colours chosen while building the page are saved"

        # ...and the sidebar follows a later change without a restart.
        glass_theme.set_active_glass_theme("Glass Forest", 0.5)
        assert rail.bgcolor == "rgba(10, 28, 18, 0.90)"

    run_ui(scenario)
