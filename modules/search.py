"""
modules/search.py
-----------------
One search over everything FocusOS stores: tasks, expenses, journal entries and
the notes written after Pomodoro sprints. No Flet, so it is easy to test.

    from modules.search import search_all
    for hit in search_all("budget"):
        hit.kind, hit.title, hit.detail

Matching is case-insensitive and every word of the query must appear (in any
order) in the record's text. Within a kind, titles that start with the query
come first, then titles that contain it, then matches in the body.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import data_manager as dm

KINDS = ("task", "expense", "journal", "note")
KIND_LABELS = {"task": "Task", "expense": "Expense", "journal": "Journal", "note": "Pomodoro note"}


@dataclass(frozen=True)
class Hit:
    kind: str          # one of KINDS
    id: str            # id of the record ("" when it has none)
    title: str
    detail: str = ""   # a second line: due date, amount, a text snippet...
    query: str = ""    # what to search for on the target page


def _words(query: str) -> list[str]:
    return [w for w in (query or "").lower().split() if w]


def _rank(title: str, body: str, words: list[str]) -> int | None:
    """0 title starts with the query, 1 title contains every word, 2 body only; None = no match."""
    title_l, body_l = title.lower(), body.lower()
    both = f"{title_l}\n{body_l}"
    if not all(w in both for w in words):
        return None
    if title_l.startswith(" ".join(words)):
        return 0
    return 1 if all(w in title_l for w in words) else 2


def _snippet(text: str, words: list[str], width: int = 70) -> str:
    flat = " ".join(str(text).split())
    at = min((i for i in (flat.lower().find(w) for w in words) if i >= 0), default=0)
    start = max(0, at - width // 3)
    piece = flat[start:start + width]
    return ("…" if start else "") + piece + ("…" if start + width < len(flat) else "")


def _journal_text(entry: dict) -> str:
    parts = [" ".join(str(c) for c in entry.get("categories") or [])]
    for block in entry.get("blocks") or []:
        if isinstance(block, dict) and block.get("type") in ("text", "markdown", "code"):
            parts.append(str(block.get("content") or ""))
    return "\n".join(parts)


def _records(data: dict, kind: str) -> Iterable[tuple[str, str, str, str]]:
    """Yields (id, title, body, detail) for every record of *kind*."""
    symbol = dm.get_currency_symbol()
    if kind == "task":
        for t in data.get("tasks", []):
            if isinstance(t, dict):
                due = f"Due {t['due_date']}" if t.get("due_date") else ""
                state = "Done" if t.get("completed") else f"Q{t.get('quadrant', '?')}"
                yield (str(t.get("id", "")), str(t.get("title", "")), str(t.get("comment") or ""),
                       " · ".join(x for x in (state, due) if x))
    elif kind == "expense":
        for e in data.get("expenses", []):
            if isinstance(e, dict):
                detail = f"{dm.format_money(e.get('amount', 0), symbol)} · {e.get('category', '')} · {e.get('date', '')}"
                yield str(e.get("id", "")), str(e.get("title", "")), str(e.get("category", "")), detail
    elif kind == "journal":
        for j in data.get("journal", []):
            if isinstance(j, dict):
                title = str(j.get("title") or j.get("date") or "Untitled")
                yield str(j.get("id", "")), title, _journal_text(j), str(j.get("date", ""))
    elif kind == "note":
        for n in data.get("pomodoro_notes", []):
            if isinstance(n, dict) and n.get("note"):
                yield (str(n.get("session_id", "")), str(n.get("note", "")), str(n.get("task", "")),
                       f"{n.get('task', '')} · {n.get('date', '')}")


def search_all(query: str, limit: int = 5) -> list[Hit]:
    """
    Up to *limit* hits per kind for *query*, grouped in KINDS order. A blank
    query finds nothing.
    """
    words = _words(query)
    if not words:
        return []
    data = dm.load_data()
    hits: list[Hit] = []
    for kind in KINDS:
        ranked = []
        for record_id, title, body, detail in _records(data, kind):
            rank = _rank(title, body, words)
            if rank is None:
                continue
            if rank == 2 and kind == "journal":
                detail = f"{detail} · {_snippet(body, words)}"
            ranked.append((rank, Hit(kind, record_id, title, detail, query.strip())))
        ranked.sort(key=lambda pair: pair[0])      # stable: keeps storage order inside a rank
        hits.extend(hit for _, hit in ranked[:max(0, limit)])
    return hits
