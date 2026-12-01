# ============================================================
# FocusOS — Unified Color Palette
# Single source of truth. All pages import from here.
# Place this file at:  modules/color_palette.py
# ============================================================

import zlib

# ── Known task / focus colors ────────────────────────────────────────────────
# Only "General Study" is a built-in default focus task.
# All other task names are user-created and get colors from OVERFLOW_PALETTE.
TASK_COLORS = {
    "general study": "#00FFFF",   # Cyan — the default built-in focus task
}

# Overflow palette — for dynamically-created / unknown task names.
# Each color is highly distinct from its neighbours.
OVERFLOW_PALETTE = [
    "#00E676",   # Vivid Green
    "#FFEA00",   # Vivid Yellow
    "#FF9100",   # Vivid Orange
    "#D500F9",   # Vivid Purple
    "#00B0FF",   # Sky Blue
    "#FF4081",   # Hot Pink
    "#76FF03",   # Lime
    "#F50057",   # Deep Pink
]

# ── Expense category colors ──────────────────────────────────────────────────
# Mirror task colors so charts stay consistent across pages.
EXPENSE_COLORS = {
    "study":     "#00FFFF",   # Cyan
    "food":      "#FF1744",   # Vivid Red
    "transport": "#1565C0",   # Deep Blue
    "other":     "#95A5A6",   # Slate Grey
}

# ── Swatch palette exposed to the Settings UI ───────────────────────────────
# 12 high-contrast swatches for the color picker grid.
SWATCH_PALETTE = [
    "#00FFFF",   # Cyan
    "#00E676",   # Vivid Green
    "#FFEA00",   # Vivid Yellow
    "#FF9100",   # Vivid Orange
    "#FF1744",   # Vivid Red
    "#D500F9",   # Vivid Purple
    "#00B0FF",   # Sky Blue
    "#FF4081",   # Hot Pink
    "#76FF03",   # Lime
    "#F50057",   # Deep Pink
    "#1565C0",   # Deep Blue
    "#95A5A6",   # Slate Grey
]


# ── Helper functions ─────────────────────────────────────────────────────────

def _stable_index(key: str, size: int) -> int:
    """
    A number in ``range(size)`` that depends only on *key*.

    Python's built-in ``hash()`` is randomised for every run of the program,
    so it gave a task a different colour on every launch.  CRC-32 of the
    UTF-8 bytes is the same on every machine and every run.
    """
    return zlib.crc32(key.encode("utf-8")) % size


def _color_settings() -> dict:
    """The saved settings (one read of the data file), or {} if unreadable."""
    try:
        import data_manager as dm
        settings = dm.get_settings()
        return settings if isinstance(settings, dict) else {}
    except Exception:
        return {}


def _lowered(mapping) -> dict:
    """{name: hex} with the names stripped and lower-cased."""
    if not isinstance(mapping, dict):
        return {}
    return {str(k).strip().lower(): v for k, v in mapping.items()}


def _is_color(value) -> bool:
    return isinstance(value, str) and value.startswith("#") and len(value) in (7, 9)


# Colours given out since the last flush_color_assignments(): {name: hex}.
# Writing the data file once per new name is slow (it is rewritten whole), so
# new choices are kept here and saved together, once, after a page is built.
_pending: dict = {}


def _overflow_color(key: str, settings: dict) -> str:
    """
    The colour of a name that has no override and no built-in colour.

    The first time a name is seen it is given the least-used palette colour
    (ties go to the first colour at or after the slot its CRC-32 points at, so
    they are broken the same way on every machine).  That is what keeps names
    apart: eight names get eight different colours.  The choice is kept in
    memory at once and saved by flush_color_assignments().  After that the name
    keeps its colour: on every page, after a restart, and when other tasks are
    added, renamed or deleted.  Names are shared by tasks and expense
    categories, so "Gym" is the same colour in the focus chart and the
    spending chart.
    """
    saved = settings.get("overflow_colors")
    known = dict(_pending)
    if isinstance(saved, dict):
        known.update({k: v for k, v in saved.items() if _is_color(v)})

    if key in known:
        return known[key]

    uses: dict = {}
    for color in known.values():
        uses[color] = uses.get(color, 0) + 1

    slots = len(OVERFLOW_PALETTE)
    first = _stable_index(key, slots)
    in_order = [OVERFLOW_PALETTE[(first + step) % slots] for step in range(slots)]
    color = min(in_order, key=lambda c: uses.get(c, 0))   # ties: first in order

    _pending[key] = color
    return color


def flush_color_assignments() -> None:
    """
    Save the colours given out since the last flush, in one write.

    Called after each page is built.  If it fails the choices stay in memory
    (so colours stay stable for this run) and the next flush tries again; if
    the app is closed first, the same choices are simply made again next time.
    """
    if not _pending:
        return
    try:
        import data_manager as dm
        data = dm.load_data()
        settings = data.get("settings")
        if not isinstance(settings, dict):
            settings = data["settings"] = {}
        saved = settings.get("overflow_colors")
        if not isinstance(saved, dict):
            saved = settings["overflow_colors"] = {}
        for name, color in _pending.items():
            if not _is_color(saved.get(name)):
                saved[name] = color
        dm.save_data(data)
    except Exception:
        return
    _pending.clear()


def get_task_color(task_name: str, all_known_tasks: list = None) -> str:
    """
    Returns a consistent, high-contrast color for any task name.

    Priority order:
      1. User override  (settings["task_color_overrides"][name])
      2. Built-in map   (TASK_COLORS)
      3. Assigned on first sight and then kept (see _overflow_color)

    ``all_known_tasks`` is accepted so existing callers keep working, and is
    ignored: a colour that depends on where the task sits in a list changes
    when a task is added or deleted, and differs between pages.
    """
    key = str(task_name).strip().lower()
    settings = _color_settings()

    task_ov = _lowered(settings.get("task_color_overrides"))
    if key in task_ov:
        return task_ov[key]

    if key in TASK_COLORS:
        return TASK_COLORS[key]

    return _overflow_color(key, settings)


def get_expense_color(cat_name: str) -> str:
    """
    Returns a consistent color for an expense category name.

    Priority order:
      1. User override  (settings["category_color_overrides"][name])
      2. Built-in map   (EXPENSE_COLORS)
      3. Assigned on first sight and then kept (see _overflow_color)
    """
    key = str(cat_name).strip().lower()
    settings = _color_settings()

    cat_ov = _lowered(settings.get("category_color_overrides"))
    if key in cat_ov:
        return cat_ov[key]

    if key in EXPENSE_COLORS:
        return EXPENSE_COLORS[key]

    return _overflow_color(key, settings)


def get_unified_color(name: str, all_known_tasks: list = None) -> str:
    """
    Single entry-point used by the dashboard so focus bars and expense bars
    share exactly the same hues.

    Checks category overrides and the built-in expense map first (covers
    names like 'food'), then falls through to the task colour rules.
    """
    key = str(name).strip().lower()
    settings = _color_settings()

    cat_ov = _lowered(settings.get("category_color_overrides"))
    if key in cat_ov:
        return cat_ov[key]

    if key in EXPENSE_COLORS:
        return EXPENSE_COLORS[key]

    task_ov = _lowered(settings.get("task_color_overrides"))
    if key in task_ov:
        return task_ov[key]

    if key in TASK_COLORS:
        return TASK_COLORS[key]

    return _overflow_color(key, settings)
