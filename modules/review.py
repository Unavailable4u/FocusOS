"""
modules/review.py
-----------------
A written review of a period (a week or a month): what you focused on, what
you finished, what you spent and how the journal went. It is built from data
FocusOS already collects and rendered as Markdown for export. No Flet.

    review = build_review(date(2026, 11, 30), date(2026, 12, 6))
    text = render_markdown(review)
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Optional

import data_manager as dm
from modules.task_rules import parse_day

PERIODS = {
    "this_week": "This week",
    "last_week": "Last week",
    "this_month": "This month",
    "last_month": "Last month",
}


def period_bounds(key: str, today: Optional[date] = None) -> tuple[date, date]:
    """(first day, last day) of a PERIODS key. Weeks run Monday to Sunday."""
    today = today or date.today()
    if key in ("this_week", "last_week"):
        monday = today - timedelta(days=today.weekday())
        if key == "last_week":
            monday -= timedelta(days=7)
        return monday, monday + timedelta(days=6)
    first = today.replace(day=1)
    if key == "last_month":
        first = (first - timedelta(days=1)).replace(day=1)
    return first, first.replace(day=calendar.monthrange(first.year, first.month)[1])


def _in_range(day: str, start: date, end: date) -> bool:
    parsed = parse_day(str(day)[:10])
    return parsed is not None and start <= parsed <= end


def _number(value) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def build_review(start: date, end: date) -> dict:
    data = dm.load_data()
    goal = _number(dm.get_goals().get("daily_focus_minutes"))

    # Focus
    by_day: dict[str, float] = {}
    by_task: dict[str, float] = {}
    by_hour: dict[int, float] = {}
    for row in data.get("focus_logs", []):
        if not isinstance(row, dict) or not _in_range(row.get("date", ""), start, end):
            continue
        minutes = _number(row.get("duration"))
        by_day[row["date"]] = by_day.get(row["date"], 0) + minutes
        by_task[row.get("task", "")] = by_task.get(row.get("task", ""), 0) + minutes
        if isinstance(row.get("hour"), int):
            by_hour[row["hour"]] = by_hour.get(row["hour"], 0) + minutes
    sessions = [s for s in data.get("focus_sessions", [])
                if isinstance(s, dict) and _in_range(s.get("start", ""), start, end)]
    distractions = sum(len(s.get("distractions", []) or []) for s in sessions)
    days = (end - start).days + 1
    best_hour = max(by_hour, key=by_hour.get) if by_hour else None

    # Tasks
    done = [t for t in data.get("tasks", [])
            if isinstance(t, dict) and t.get("completed") and _in_range(t.get("completed_at", ""), start, end)]
    open_tasks = [t for t in data.get("tasks", []) if isinstance(t, dict) and not t.get("completed")]
    overdue = [t for t in open_tasks if parse_day(t.get("due_date")) and parse_day(t["due_date"]) < end
               and parse_day(t["due_date"]) < date.today()]

    # Spending
    spent_by_cat: dict[str, float] = {}
    spending = []
    for e in data.get("expenses", []):
        if isinstance(e, dict) and _in_range(e.get("date", ""), start, end):
            amount = _number(e.get("amount"))
            spent_by_cat[e.get("category", "Other")] = spent_by_cat.get(e.get("category", "Other"), 0) + amount
            spending.append((amount, e))
    biggest = max(spending, key=lambda pair: pair[0])[1] if spending else None

    # Journal
    entries = [j for j in data.get("journal", [])
               if isinstance(j, dict) and _in_range(j.get("date", ""), start, end)]
    moods = [j["mood"] for j in entries if isinstance(j.get("mood"), int) and 1 <= j["mood"] <= 5]

    total_focus = sum(by_day.values())
    return {
        "start": start.isoformat(), "end": end.isoformat(), "days": days,
        "symbol": dm.get_currency_symbol(),
        "focus_minutes": total_focus,
        "focus_daily_average": total_focus / days,
        "focus_goal": goal,
        "goal_days_met": sum(1 for m in by_day.values() if goal and m >= goal),
        "active_days": len(by_day),
        "sprints": len(sessions),
        "distractions": distractions,
        "top_tasks": sorted(by_task.items(), key=lambda kv: kv[1], reverse=True)[:5],
        "best_hour": best_hour,
        "tasks_done": [t.get("title", "") for t in done],
        "tasks_open": len(open_tasks),
        "tasks_overdue": len(overdue),
        "spent": sum(spent_by_cat.values()),
        "spent_by_category": sorted(spent_by_cat.items(), key=lambda kv: kv[1], reverse=True),
        "biggest_expense": ({"title": biggest.get("title", ""), "amount": _number(biggest.get("amount"))}
                            if biggest else None),
        "journal_entries": len(entries),
        "average_mood": (sum(moods) / len(moods)) if moods else None,
    }


def _hours(minutes: float) -> str:
    minutes = int(round(minutes))
    hours, rest = divmod(minutes, 60)
    return f"{hours}h {rest}m" if hours else f"{rest}m"


def _hour_label(hour: int) -> str:
    return f"{hour:02d}:00-{(hour + 1) % 24:02d}:00"


def render_markdown(review: dict) -> str:
    sym = review["symbol"]
    lines = [f"# FocusOS review: {review['start']} to {review['end']}", ""]

    lines += ["## Focus", ""]
    if review["focus_minutes"]:
        lines.append(f"- Total focus: **{_hours(review['focus_minutes'])}** over {review['active_days']} "
                     f"of {review['days']} days ({_hours(review['focus_daily_average'])} a day on average)")
        if review["focus_goal"]:
            lines.append(f"- Daily goal of {_hours(review['focus_goal'])} met on **{review['goal_days_met']}** days")
        lines.append(f"- Sprints: {review['sprints']}"
                     + (f", distractions noted: {review['distractions']}" if review["distractions"] else ""))
        if review["best_hour"] is not None:
            lines.append(f"- Most focused hour of the day: {_hour_label(review['best_hour'])}")
        lines += ["", "Top tasks by focus time:", ""]
        lines += [f"{i}. {title or 'Untitled'}: {_hours(m)}" for i, (title, m) in enumerate(review["top_tasks"], 1)]
    else:
        lines.append("No focus time was logged in this period.")

    lines += ["", "## Tasks", ""]
    lines.append(f"- Completed: **{len(review['tasks_done'])}**")
    lines += [f"  - {title}" for title in review["tasks_done"][:15]]
    lines.append(f"- Still open: {review['tasks_open']} ({review['tasks_overdue']} overdue)")

    lines += ["", "## Spending", ""]
    if review["spent"]:
        lines.append(f"- Total: **{dm.format_money(review['spent'], sym)}**")
        lines += [f"  - {cat}: {dm.format_money(amount, sym)}" for cat, amount in review["spent_by_category"]]
        if review["biggest_expense"]:
            big = review["biggest_expense"]
            lines.append(f"- Biggest expense: {big['title']} ({dm.format_money(big['amount'], sym)})")
    else:
        lines.append("Nothing was spent in this period.")

    lines += ["", "## Journal", ""]
    if review["journal_entries"]:
        mood = f", average mood {review['average_mood']:.1f} of 5" if review["average_mood"] else ""
        lines.append(f"- {review['journal_entries']} entries{mood}")
    else:
        lines.append("No journal entries in this period.")
    return "\n".join(lines) + "\n"


def export_review(key: str, dest_path: str, today: Optional[date] = None) -> str:
    """Write the review for a PERIODS key to *dest_path* (UTF-8 Markdown). Returns the text."""
    start, end = period_bounds(key, today)
    text = render_markdown(build_review(start, end))
    with open(dest_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return text
