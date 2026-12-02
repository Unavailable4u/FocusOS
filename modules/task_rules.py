"""
modules/task_rules.py
---------------------
Task rules that need no Flet and no database: recurrence and the Today view.

Dates are "YYYY-MM-DD" strings, the format tasks store them in.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from typing import Iterable, Mapping, Optional

REPEAT_RULES = ("daily", "weekly", "monthly")
REPEAT_LABELS = {"daily": "Every day", "weekly": "Every week", "monthly": "Every month"}


def normalize_repeat(rule) -> Optional[str]:
    """A valid repeat rule, or None for anything else (including blank)."""
    text = str(rule or "").strip().lower()
    return text if text in REPEAT_RULES else None


def parse_day(text) -> Optional[date]:
    try:
        return datetime.strptime(str(text), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _add_months(day: date, months: int) -> date:
    index = day.year * 12 + (day.month - 1) + months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _step(day: date, rule: str, count: int = 1) -> date:
    if rule == "daily":
        return day + timedelta(days=count)
    if rule == "weekly":
        return day + timedelta(weeks=count)
    return _add_months(day, count)


def next_due(due, rule, today: Optional[date] = None) -> Optional[str]:
    """
    The due date of the next copy of a repeating task.

    The next date is one step after *due* (or after today when the task had no
    due date). If that is not after *today* (the task was finished late), the
    steps continue until it is, so a repeat never comes back already overdue and
    a weekly task keeps its weekday. Returns None for an unknown rule.
    """
    rule = normalize_repeat(rule)
    if rule is None:
        return None
    today = today or date.today()
    base = parse_day(due) or today
    # Monthly steps are taken from the original day so Jan 31 -> Feb 28 -> Mar 31.
    count = 1
    candidate = _step(base, rule, count)
    while candidate <= today:
        count += 1
        candidate = _step(base, rule, count)
    return candidate.isoformat()


def is_overdue(task: Mapping, today: Optional[date] = None) -> bool:
    today = today or date.today()
    due = parse_day(task.get("due_date"))
    return bool(due) and not task.get("completed") and due < today


def is_due_today(task: Mapping, today: Optional[date] = None) -> bool:
    today = today or date.today()
    return parse_day(task.get("due_date")) == today and not task.get("completed")


def today_tasks(tasks: Iterable[Mapping], minutes_by_title: Mapping[str, float],
                today: Optional[date] = None) -> list:
    """
    The Today view: open tasks that are overdue, due today, or already in
    progress (some focus time logged), most urgent first.
    """
    today = today or date.today()
    picked = []
    for task in tasks:
        if task.get("completed"):
            continue
        in_progress = (minutes_by_title.get(task.get("title"), 0) or 0) > 0
        if is_overdue(task, today) or is_due_today(task, today) or in_progress:
            picked.append(task)

    def order(task):
        due = parse_day(task.get("due_date"))
        return (0 if is_overdue(task, today) else 1 if due == today else 2,
                due or date.max, task.get("quadrant", 4))

    return sorted(picked, key=order)
