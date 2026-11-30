"""
Patch 05: dates and overlays.

* picked_date gives the day the user clicked in every time zone.
* Date pickers are opened with page.show_dialog and never parked on
  page.overlay (the old code added a new one on every page visit).
* Translucent colours use Flet's #AARRGGBB order.
"""
import ast
import asyncio
import pathlib
import re
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

ft = pytest.importorskip("flet")

from modules.color_utils import with_alpha  # noqa: E402
from modules.date_picker import FIRST_DATE, LAST_DATE, picked_date  # noqa: E402

from test_flet_ui import _open_dialogs, _walk, run_ui  # noqa: E402,F401,F811  (run_ui is a fixture)

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCES = [ROOT / "main.py", *sorted((ROOT / "modules").rglob("*.py"))]


def _rel(path):
    return path.relative_to(ROOT).as_posix()


# ── time zones ───────────────────────────────────────────────────────────────

ZONES = [
    "Asia/Dhaka",            # UTC+6, the author's zone
    "UTC",
    "Europe/London",
    "America/New_York",      # UTC-5 / -4
    "America/Los_Angeles",
    "Pacific/Pago_Pago",     # UTC-11
    "Pacific/Auckland",      # UTC+13 in summer
    "Pacific/Kiritimati",    # UTC+14
]


@pytest.fixture
def local_zone(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("time.tzset is not available on this platform")

    def _set(name):
        monkeypatch.setenv("TZ", name)
        time.tzset()

    yield _set
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("zone", ZONES)
@pytest.mark.parametrize("chosen", [date(2026, 1, 5), date(2026, 7, 5), date(2026, 12, 31)])
def test_picked_date_is_the_day_that_was_clicked(local_zone, zone, chosen):
    local_zone(zone)
    # What the client sends: local midnight of the clicked day, as UTC.
    midnight_local = datetime(chosen.year, chosen.month, chosen.day, tzinfo=ZoneInfo(zone))
    as_sent = midnight_local.astimezone(timezone.utc)
    assert picked_date(as_sent) == chosen
    # A naive datetime is read as local time.
    assert picked_date(midnight_local.replace(tzinfo=None)) == chosen


def test_picked_date_other_inputs():
    assert picked_date(None) is None
    assert picked_date("") is None
    assert picked_date(date(2026, 3, 9)) == date(2026, 3, 9)


def test_old_plus_one_day_rule_was_wrong_west_of_utc(local_zone):
    """Documents the bug: UTC date + 1 is right in Dhaka and wrong in New York."""
    chosen = date(2026, 3, 5)
    local_zone("America/New_York")
    sent = datetime(2026, 3, 5, tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)
    assert sent.date() + timedelta(days=1) != chosen      # the old rule
    assert picked_date(sent) == chosen                    # the new rule


def test_range_reaches_far_beyond_2030():
    assert FIRST_DATE <= datetime(2020, 1, 1)
    assert LAST_DATE >= datetime(2100, 1, 1)


# ── colours ──────────────────────────────────────────────────────────────────

def test_with_alpha_puts_alpha_first():
    assert with_alpha("#00FFFF", 0x40) == "#4000FFFF"
    assert with_alpha("#ff4b4b", 0x60) == "#60FF4B4B"
    assert with_alpha("#00FFFF", 0) == "#0000FFFF"
    assert with_alpha("#00FFFF", 255) == "#FF00FFFF"
    assert with_alpha("#12FF4B4B", 0x80) == "#80FF4B4B"      # replaces, never stacks


@pytest.mark.parametrize("bad", ["00FFFF", "#00FF", "#GGGGGG", "cyan", "rgba(1,2,3,0.5)"])
def test_with_alpha_rejects_non_hex(bad):
    with pytest.raises(ValueError):
        with_alpha(bad, 0x40)


@pytest.mark.parametrize("alpha", [-1, 256])
def test_with_alpha_rejects_bad_alpha(alpha):
    with pytest.raises(ValueError):
        with_alpha("#00FFFF", alpha)


def test_no_trailing_alpha_hex_colours():
    """f"{ACCENT}22" and colour + "22" are #RRGGBBAA, which Flet reads wrongly."""
    two_hex = re.compile(r"[0-9A-Fa-f]{2}")
    bad = []
    for path in SOURCES:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.JoinedStr):
                for a, b in zip(node.values, node.values[1:]):
                    if (
                        isinstance(a, ast.FormattedValue)
                        and isinstance(b, ast.Constant)
                        and isinstance(b.value, str)
                        and two_hex.fullmatch(b.value)
                    ):
                        bad.append(f"{_rel(path)}:{node.lineno} {ast.unparse(node)}")
            elif (
                isinstance(node, ast.BinOp)
                and isinstance(node.op, ast.Add)
                and isinstance(node.right, ast.Constant)
                and isinstance(node.right.value, str)
                and two_hex.fullmatch(node.right.value)
            ):
                bad.append(f"{_rel(path)}:{node.lineno} {ast.unparse(node)}")
    assert not bad, "Use modules.color_utils.with_alpha (alpha comes first):\n" + "\n".join(bad)


def test_old_rrggbbaa_literals_are_gone():
    old = {"#FF4B4B60", "#FF4B4B40", "#13192300", "#69F0AE30"}
    bad = [
        f"{_rel(path)}:{node.lineno} {node.value}"
        for path in SOURCES
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant) and node.value in old
    ]
    assert not bad, "\n".join(bad)


# ── overlays ─────────────────────────────────────────────────────────────────

def test_date_pickers_are_only_built_by_the_shared_helper():
    bad = []
    for path in SOURCES:
        if path.name == "date_picker.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Attribute)
                and node.attr == "DatePicker"
                and isinstance(node.value, ast.Name)
                and node.value.id == "ft"
            ):
                bad.append(f"{_rel(path)}:{node.lineno}")
    assert not bad, "Use modules.date_picker.pick_date:\n" + "\n".join(bad)


def test_only_main_appends_to_the_overlay():
    bad = [
        f"{_rel(path)}:{node.lineno}"
        for path in SOURCES
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"append", "extend", "insert"}
        and isinstance(node.func.value, ast.Attribute)
        and node.func.value.attr == "overlay"
        and path.name != "main.py"
    ]
    assert not bad, "Pages must not park controls on page.overlay:\n" + "\n".join(bad)


def test_no_hand_rolled_one_day_date_fix():
    bad = []
    for path in SOURCES:
        text = path.read_text(encoding="utf-8")
        for m in re.finditer(r"\.date\(\)\s*\+\s*timedelta\(days=1\)", text):
            bad.append(f"{_rel(path)}:{text.count(chr(10), 0, m.start()) + 1}")
    assert not bad, "Date picker results need no +1 day:\n" + "\n".join(bad)


# ── behaviour on a real page ─────────────────────────────────────────────────

def _calendar_buttons(view):
    return [
        n for n in _walk(view)
        if isinstance(n, ft.IconButton) and n.icon == ft.Icons.CALENDAR_MONTH_ROUNDED
    ]


def test_tasks_due_date_picker_opens_picks_and_leaves_no_overlay(run_ui, local_zone):
    from modules import tasks

    local_zone("America/New_York")      # a zone where the old +1 rule was wrong

    async def scenario(session, page):
        before = len(page.overlay)
        for _ in range(3):              # three visits to the page
            view = tasks.build_tasks(page)
            page.add(view)
            await asyncio.sleep(0.05)
            page.controls.clear()
        assert len(page.overlay) == before, "visiting Tasks must not add overlay items"

        view = tasks.build_tasks(page)
        page.add(view)
        await asyncio.sleep(0.05)
        (button,) = [b for b in _calendar_buttons(view) if b.tooltip == "Pick due date"]
        await session.dispatch_event(button._i, "click", None)
        await asyncio.sleep(0.05)

        (picker,) = [d for d in _open_dialogs(page) if isinstance(d, ft.DatePicker)]
        assert picker.last_date >= datetime(2100, 1, 1)

        # The client answers with local midnight of Mar 5, sent as UTC.
        picker.value = datetime(2026, 3, 5, tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)
        await session.dispatch_event(picker._i, "change", None)
        await asyncio.sleep(0.05)

        (field,) = [n for n in _walk(view) if isinstance(n, ft.TextField) and n.label == "Due Date (optional)"]
        assert field.value == "2026-03-05"
        await session.dispatch_event(picker._i, "dismiss", False)
        await asyncio.sleep(0.05)
        assert not [d for d in page._dialogs.controls if isinstance(d, ft.DatePicker)], \
            "a closed picker must not stay on the page"
        assert len(page.overlay) == before

    run_ui(scenario)


def test_expenses_pickers_pick_the_clicked_day(run_ui, local_zone):
    from modules import expenses

    local_zone("Asia/Dhaka")

    async def scenario(session, page):
        before = len(page.overlay)
        view = expenses.build_expenses(page)
        page.add(view)
        await asyncio.sleep(0.05)
        assert len(page.overlay) == before

        entry_btn = [
            n for n in _walk(view)
            if isinstance(n, ft.IconButton) and n.tooltip == "Select date for this entry"
        ]
        assert len(entry_btn) == 1
        await session.dispatch_event(entry_btn[0]._i, "click", None)
        await asyncio.sleep(0.05)
        (picker,) = [d for d in _open_dialogs(page) if isinstance(d, ft.DatePicker)]
        picker.value = datetime(2031, 8, 9, tzinfo=ZoneInfo("Asia/Dhaka")).astimezone(timezone.utc)
        await session.dispatch_event(picker._i, "change", None)
        await asyncio.sleep(0.05)

        (field,) = [
            n for n in _walk(view)
            if isinstance(n, ft.TextField) and n.value == "2031-08-09"
        ]
        assert field is not None          # 2031: past the old 2030 cap

    run_ui(scenario)


def test_expenses_filter_calendar_and_dashboard_calendar_open_one_picker(run_ui, local_zone):
    from modules import dashboard, expenses

    local_zone("Asia/Dhaka")

    async def scenario(session, page):
        before = len(page.overlay)

        view = expenses.build_expenses(page)
        page.add(view)
        await asyncio.sleep(0.05)
        (button,) = [b for b in _calendar_buttons(view) if b.tooltip is None]
        await session.dispatch_event(button._i, "click", None)
        await asyncio.sleep(0.05)
        (picker,) = [d for d in _open_dialogs(page) if isinstance(d, ft.DatePicker)]
        # The calendar opens on the day being viewed (today), not on 1900.
        assert picker.value.date() == datetime.now().date()
        picker.value = datetime(2026, 2, 3, tzinfo=ZoneInfo("Asia/Dhaka")).astimezone(timezone.utc)
        await session.dispatch_event(picker._i, "change", None)
        # The client then reports the dialog closed; Flet drops it from the page.
        await session.dispatch_event(picker._i, "dismiss", False)
        await asyncio.sleep(0.05)
        assert not [d for d in page._dialogs.controls if isinstance(d, ft.DatePicker)]

        page.controls.clear()
        view = dashboard.build_dashboard(page)
        page.add(view)
        await asyncio.sleep(0.05)
        (button,) = [b for b in _calendar_buttons(view)]
        await session.dispatch_event(button._i, "click", None)
        await asyncio.sleep(0.05)
        pickers = [d for d in _open_dialogs(page) if isinstance(d, ft.DatePicker)]
        assert len(pickers) == 1
        # The dashboard only looks back, so the calendar ends today.
        assert pickers[0].last_date.date() == datetime.now().date()
        assert len(page.overlay) == before

    run_ui(scenario)
