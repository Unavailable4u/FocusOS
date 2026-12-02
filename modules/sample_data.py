"""
modules/sample_data.py
----------------------
A small made-up profile, so a new user can see what the dashboard, tasks,
expenses and journal look like before entering anything of their own.

Every record added here carries ``"sample": True`` (focus sessions use ids that
start with ``sample-``), so ``remove_sample_data()`` can take exactly those
back out and nothing of the user's own is ever touched. No Flet.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Optional

import data_manager as dm

SESSION_PREFIX = "sample-"


def has_sample_data() -> bool:
    data = dm.load_data()
    return (any(isinstance(r, dict) and r.get("sample") for key in ("tasks", "expenses", "journal")
                for r in data.get(key, []))
            or any(isinstance(s, dict) and str(s.get("id", "")).startswith(SESSION_PREFIX)
                   for s in data.get("focus_sessions", [])))


def _session(day: datetime, minutes: int, task: str, index: int) -> dict:
    start = day.replace(hour=9 + (index % 3) * 3, minute=0, second=0, microsecond=0)
    return {
        "id": f"{SESSION_PREFIX}{uuid.uuid4().hex[:12]}",
        "task": task, "task_id": None, "status": "completed",
        "planned_seconds": minutes * 60, "focus_seconds": minutes * 60,
        "start": start.isoformat(timespec="seconds"),
        "end": (start + timedelta(minutes=minutes)).isoformat(timespec="seconds"),
        "segments": [{"start": start.isoformat(timespec="seconds"), "seconds": minutes * 60}],
        "sample": True,
    }


def load_sample_data(now: Optional[datetime] = None) -> int:
    """Adds the sample records. Does nothing (returns 0) if they are already there."""
    if has_sample_data():
        return 0
    now = now or datetime.now()
    today = now.replace(hour=12, minute=0, second=0, microsecond=0)
    day = lambda back: (today - timedelta(days=back)).strftime("%Y-%m-%d")  # noqa: E731

    data = dm.load_data()
    tasks = [
        ("Write the project proposal", 1, 1, True, 3),
        ("Read two chapters", 2, None, False, 0),
        ("Reply to emails", 3, 0, False, 0),
        ("Plan next week", 2, 3, False, 0),
        ("Tidy the desk", 4, None, False, 0),
    ]
    added = 0
    for title, quadrant, due_in, completed, done_back in tasks:
        task = {"id": uuid.uuid4().hex, "title": title, "quadrant": quadrant, "completed": completed,
                "due_date": day(-due_in) if due_in is not None else None, "sample": True}
        if completed:
            task["completed_at"] = (today - timedelta(days=done_back)).isoformat(timespec="seconds")
        data["tasks"].append(task)
        added += 1

    for back, title, amount, category in [
        (0, "Lunch", 6.5, "Food"), (1, "Bus pass", 12, "Transport"), (2, "Notebook", 4.25, "Study"),
        (3, "Groceries", 38.4, "Food"), (5, "Coffee", 3.2, "Food"), (6, "Textbook", 29.99, "Study"),
    ]:
        data["expenses"].append({"id": uuid.uuid4().hex, "title": title, "amount": amount,
                                 "category": category, "date": day(back), "sample": True})
        added += 1

    for back, title, mood, text in [
        (1, "A steady day", 4, "Got the proposal outline done before lunch. Focus blocks of 25 minutes worked well."),
        (4, "Slow start", 3, "Hard to begin, but a short walk helped. Try planning the night before."),
    ]:
        entry_day = day(back)
        data["journal"].append({
            "id": uuid.uuid4().hex, "title": title, "date": entry_day, "mood": mood,
            "categories": [], "attachments": [], "sample": True,
            "blocks": [{"id": uuid.uuid4().hex, "type": "text", "content": text, "meta": {}}],
            "created_at": f"{entry_day}T20:00:00", "updated_at": f"{entry_day}T20:00:00",
        })
        added += 1
    dm.save_data(data)

    for back in range(0, 7):
        for index, (minutes, task) in enumerate([(25, "Write the project proposal"), (50, "Read two chapters")]):
            if (back + index) % 4 == 3:
                continue
            dm.save_focus_session(_session(today - timedelta(days=back), minutes, task, index))
            added += 1
    return added


def remove_sample_data() -> int:
    """Removes every record load_sample_data() added. Returns how many were removed."""
    removed = 0
    data = dm.load_data()
    for key in ("tasks", "expenses", "journal"):
        kept = [r for r in data.get(key, []) if not (isinstance(r, dict) and r.get("sample"))]
        removed += len(data.get(key, [])) - len(kept)
        data[key] = kept
    dm.save_data(data)
    for session in [s for s in dm.load_data().get("focus_sessions", [])
                    if isinstance(s, dict) and str(s.get("id", "")).startswith(SESSION_PREFIX)]:
        # A session with no segments is deleted together with its derived focus rows.
        dm.save_focus_session({"id": session["id"], "task": session.get("task", ""),
                               "status": "stopped", "segments": []})
        removed += 1
    return removed
