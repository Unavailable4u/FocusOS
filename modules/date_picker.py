"""
modules/date_picker.py
----------------------
One shared way to ask the user for a date.

Every page used to build its own ``ft.DatePicker``, append it to
``page.overlay`` on every visit (the ``not in page.overlay`` guard never
matched a freshly built picker, so they piled up), cap it at 2030 and add one
day to whatever came back.

``pick_date`` instead creates the picker when the button is clicked and opens
it with ``page.show_dialog``.  Flet removes a dialog from the page again as
soon as it is dismissed, so nothing is left behind.
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Callable, Optional

import flet as ft

from modules.flet_compat import show_dialog

# One range for the whole app.  The old per-page caps (2030, 2035, 2100) made
# "today" unpickable once the calendar year went past them.
FIRST_DATE = datetime(2020, 1, 1)
LAST_DATE = datetime(2100, 12, 31)


def picked_date(raw) -> Optional[date]:
    """
    Turn the value of a Flet DatePicker into the calendar date the user chose.

    The picker returns midnight of the chosen day in the user's time zone.
    Flet sends it to Python converted to UTC, so for anyone east of UTC the
    UTC date is the day *before* the one they clicked, and for anyone west of
    UTC it can be the same day or the next.  Converting back to local time
    gives the right day in every zone, with no "+1 day" correction.
    """
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        raw = datetime.fromisoformat(raw)
    if isinstance(raw, datetime):
        # A naive datetime is taken to be local time already.
        return raw.astimezone().date()
    return raw  # already a date


def pick_date(
    page: ft.Page,
    on_pick: Callable[[date], None],
    *,
    current: Optional[date] = None,
    first_date: datetime = FIRST_DATE,
    last_date: datetime = LAST_DATE,
    help_text: Optional[str] = None,
) -> ft.DatePicker:
    """
    Open a date picker.  ``on_pick(date)`` is called once, with the chosen
    day, if the user confirms.  ``current`` is the day the calendar opens on.
    """

    def _changed(e) -> None:
        chosen = picked_date(e.control.value)
        if chosen is not None:
            on_pick(chosen)

    picker = ft.DatePicker(
        first_date=first_date,
        last_date=last_date,
        help_text=help_text,
        on_change=_changed,
    )
    if current is not None:
        # Clamp, so a stored date outside the range cannot crash the dialog.
        start = datetime.combine(current, time())
        picker.value = min(max(start, first_date), last_date)
    show_dialog(page, picker)
    return picker
