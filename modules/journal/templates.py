"""
modules/journal/templates.py
----------------------------
Starting points for a new journal entry, and the "On this day" look-back.

A template fills in the title and the text sections of an entry, each with a
prompt to write under. The user edits it like any other entry; nothing about
the entry marks it as coming from a template. No Flet.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Iterable, Optional

# key -> (menu label, entry title, [section text, ...])
TEMPLATES: dict[str, tuple[str, str, list[str]]] = {
    "blank": ("Blank entry", "", [""]),
    "daily": (
        "Daily reflection", "Daily reflection",
        ["## What went well today?\n\n", "## What got in the way?\n\n", "## One thing to do tomorrow\n\n"],
    ),
    "gratitude": (
        "Gratitude", "Gratitude",
        ["## Three things I am grateful for\n\n1. \n2. \n3. \n", "## Who made my day better?\n\n"],
    ),
    "weekly": (
        "Weekly review", "Weekly review",
        ["## Wins this week\n\n", "## What I learned\n\n", "## What to change next week\n\n",
         "## Top three priorities for next week\n\n1. \n2. \n3. \n"],
    ),
}


def template_choices() -> list[tuple[str, str]]:
    """[(key, label)] in menu order."""
    return [(key, spec[0]) for key, spec in TEMPLATES.items()]


def template_content(key: Optional[str]) -> tuple[str, list[str]]:
    """(title, section texts) for a template key; the blank entry for an unknown key."""
    return TEMPLATES.get(key or "blank", TEMPLATES["blank"])[1:]


def entries_on_this_day(entries: Iterable[dict], today: Optional[date] = None) -> list[dict]:
    """
    Entries written on today's month and day in an earlier year, most recent
    year first. 29 February entries show up on 28 February in other years.
    """
    today = today or date.today()
    found = []
    for entry in entries:
        try:
            written = datetime.strptime(str(entry.get("date", "")), "%Y-%m-%d").date()
        except ValueError:
            continue
        if written.year >= today.year:
            continue
        same = (written.month, written.day) == (today.month, today.day)
        leap_fallback = ((written.month, written.day) == (2, 29) and (today.month, today.day) == (2, 28)
                         and not _is_leap(today.year))
        if same or leap_fallback:
            found.append(entry)
    return sorted(found, key=lambda e: e["date"], reverse=True)


def _is_leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
