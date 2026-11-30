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

import pytest

ft = pytest.importorskip("flet")

from flet.controls.base_control import BaseControl  # noqa: E402
from flet.controls.context import _context_page  # noqa: E402
from flet.messaging.connection import Connection  # noqa: E402
from flet.messaging.session import Session  # noqa: E402
from flet.pubsub.pubsub_hub import PubSubHub  # noqa: E402

import data_manager as dm  # noqa: E402


# ── harness ──────────────────────────────────────────────────────────────────

class _FakeConnection(Connection):
    def __init__(self, loop):
        super().__init__()
        self.loop = loop
        self.executor = concurrent.futures.ThreadPoolExecutor(2)
        self.pubsubhub = PubSubHub(loop=loop, executor=self.executor)
        self.page_url = "http://test"

    def send_message(self, message):
        pass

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
            session.get_page_patch()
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

def test_pomodoro_note_dialog_then_break_starts(run_ui):
    from modules.pomodoro import pomodoro

    async def scenario(session, page):
        pomodoro._global_timer_session = None
        view, _ = pomodoro.build_pomodoro(page)
        page.add(view)
        await asyncio.sleep(0.05)
        state = pomodoro._global_timer_session
        try:
            (start,) = [b for b in _walk(view) if _label(b) == "Start Focus"]
            await _click(session, start)
            assert state["timer_running"]

            state["current_segment_elapsed"] = 25 * 60 - 1   # one tick from the end
            state["total_focus_remaining"] = 60 * 60
            await asyncio.sleep(2.3)

            (dialog,) = _open_dialogs(page)
            (skip,) = [b for b in _walk(dialog) if _label(b) == "Skip"]
            await _click(session, skip)
            await asyncio.sleep(0.3)

            assert not _open_dialogs(page)
            assert state["current_mode"] == "Short Break"
            assert state["timer_running"]
        finally:
            state["timer_running"] = False
            await asyncio.sleep(1.2)          # let the tick loop exit
            pomodoro._global_timer_session = None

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
