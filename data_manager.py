r"""
data_manager.py
---------------
Single persistence layer for FocusOS.

Storage guarantees (fix 01 - safe storage):
  * Data lives in a fixed per-user folder, never the current directory:
      Windows  %APPDATA%\FocusOS\data.json
      macOS    ~/Library/Application Support/FocusOS/data.json
      Linux    $XDG_DATA_HOME/focusos/data.json  (~/.local/share/focusos)
    Override with the FOCUSOS_DATA_DIR environment variable.
  * Every save is atomic: write a temp file, fsync, then os.replace().
    A crash mid-save leaves the previous file intact.
  * The previous good file is kept as data.json.bak, and one snapshot per
    day is kept in backups/ (newest SNAPSHOT_KEEP days).
  * A corrupt or empty data.json is never overwritten with defaults. It is
    copied aside as data.corrupt-<timestamp>.json and the newest readable
    backup is restored. pop_recovery_notice() tells the UI what happened.
  * A legacy data.json sitting next to the app (or in the launch folder)
    is migrated into the data folder on first run.
"""

import csv
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime

log = logging.getLogger("focusos.data")

APP_NAME = "FocusOS"
_PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
_LEGACY_FILENAME = "data.json"

SNAPSHOT_KEEP = 14          # daily snapshots kept in backups/
_IO_RETRIES = 5             # Windows: AV / OneDrive can briefly lock files


def _default_data_dir() -> str:
    override = os.environ.get("FOCUSOS_DATA_DIR", "").strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser(r"~\AppData\Roaming")
        return os.path.join(base, APP_NAME)
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/" + APP_NAME)
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "focusos")


DATA_FILE = os.path.join(_default_data_dir(), "data.json")

_lock = threading.RLock()
_legacy_checked = False
_recovery_notice: str | None = None


# ── Paths ─────────────────────────────────────────────────────────────────────

def get_data_dir() -> str:
    """Folder that holds data.json, its .bak and the daily backups/."""
    return os.path.dirname(DATA_FILE)


def set_data_dir(path: str) -> None:
    """Point the data layer at another folder (tests, portable installs)."""
    global DATA_FILE, _legacy_checked
    with _lock:
        DATA_FILE = os.path.join(os.path.abspath(path), "data.json")
        _legacy_checked = False


def _backup_path() -> str:
    return DATA_FILE + ".bak"


def _snapshot_dir() -> str:
    return os.path.join(get_data_dir(), "backups")


def open_data_folder() -> bool:
    """Opens the data folder in the OS file manager. Returns False on failure."""
    folder = get_data_dir()
    try:
        os.makedirs(folder, exist_ok=True)
        if os.name == "nt":
            os.startfile(folder)  # noqa: S606 - opening our own folder
        elif sys.platform == "darwin":
            subprocess.Popen(["open", folder])
        else:
            subprocess.Popen(["xdg-open", folder])
        return True
    except (OSError, AttributeError):
        log.exception("Could not open data folder %s", folder)
        return False


# ── Recovery notice (read by the UI) ──────────────────────────────────────────

def pop_recovery_notice() -> str | None:
    """Returns the pending recovery/migration message once, then clears it."""
    global _recovery_notice
    with _lock:
        notice, _recovery_notice = _recovery_notice, None
        return notice


def _set_notice(message: str) -> None:
    global _recovery_notice
    log.warning(message)
    _recovery_notice = (_recovery_notice + "\n\n" + message) if _recovery_notice else message


# ── Default shape ─────────────────────────────────────────────────────────────

def _default_data() -> dict:
    return {
        "tasks": [],
        "expenses": [],
        "categories": ["Study", "Food", "Transport", "Other"],
        "focus_logs": [],
        "hourly_focus": {},
        "hourly_task_distribution": {},
        "budgets": {},          # legacy/deprecated — see set_category_budget()
        "settings": {},         # profile name, currency, theme, etc.
        "goals": {
            "daily_focus_minutes": 120,
            "monthly_expense_budget": 0,
            "category_budgets": {},
        },
        "journal": [],
        "pomodoro_notes": [],
    }


def _ensure_shape(data: dict) -> dict:
    """Backfills any missing top-level key with its default."""
    for key, default in _default_data().items():
        if key not in data:
            data[key] = default
    return data


# ── Low-level I/O ─────────────────────────────────────────────────────────────

def _retry(fn, *args):
    """Runs fn(*args), retrying briefly on PermissionError (Windows file locks)."""
    delay = 0.05
    for attempt in range(_IO_RETRIES):
        try:
            return fn(*args)
        except PermissionError:
            if attempt == _IO_RETRIES - 1:
                raise
            time.sleep(delay)
            delay *= 2


def _read_json(path: str) -> dict:
    """Reads a FocusOS JSON file. Raises ValueError if empty, invalid or not an object."""
    def _read():
        with open(path, "r", encoding="utf-8-sig") as f:
            return f.read()
    content = _retry(_read)
    if not content.strip():
        raise ValueError("file is empty")
    data = json.loads(content)
    if not isinstance(data, dict):
        raise ValueError("JSON root is not an object")
    return data


def _fsync_dir(folder: str) -> None:
    if os.name == "nt":
        return  # directory fsync is not supported on Windows
    try:
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _write_json_atomic(path: str, data: dict) -> None:
    """Serialises *data* and atomically replaces *path* with it."""
    payload = json.dumps(data, indent=4, ensure_ascii=False)  # fail before touching disk
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".focusos-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        _retry(os.replace, tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _fsync_dir(folder)


def _link_or_copy(src: str, dst: str) -> None:
    """Atomically makes *dst* a copy of *src* (hard link when possible)."""
    if os.path.exists(dst) and os.path.samefile(src, dst):
        return   # already the same file; rename() over a hard link is a no-op
    tmp = dst + ".tmp"
    try:
        os.unlink(tmp)
    except OSError:
        pass
    try:
        os.link(src, tmp)            # O(1) on NTFS / ext4 / APFS
    except OSError:
        shutil.copy2(src, tmp)       # FAT, network shares, etc.
    _retry(os.replace, tmp, dst)


# ── Backups ───────────────────────────────────────────────────────────────────

def _snapshot_name(day: str) -> str:
    return os.path.join(_snapshot_dir(), f"data-{day}.json")


def _list_snapshots() -> list[str]:
    """Daily snapshot paths, newest first."""
    folder = _snapshot_dir()
    if not os.path.isdir(folder):
        return []
    names = sorted(
        (n for n in os.listdir(folder) if n.startswith("data-") and n.endswith(".json")),
        reverse=True,
    )
    return [os.path.join(folder, n) for n in names]


def _take_daily_snapshot() -> None:
    """Keeps one copy of data.json per day; prunes to SNAPSHOT_KEEP days."""
    target = _snapshot_name(datetime.now().strftime("%Y-%m-%d"))
    try:
        os.makedirs(_snapshot_dir(), exist_ok=True)
        _link_or_copy(DATA_FILE, target)
        for old in _list_snapshots()[SNAPSHOT_KEEP:]:
            os.unlink(old)
    except OSError:
        log.exception("Daily snapshot failed")   # never block a save on this


def create_snapshot(label: str) -> str | None:
    """Copies the current data.json to backups/<label>-<timestamp>.json."""
    with _lock:
        if not os.path.exists(DATA_FILE):
            return None
        os.makedirs(_snapshot_dir(), exist_ok=True)
        dest = os.path.join(_snapshot_dir(),
                            f"{label}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
        shutil.copy2(DATA_FILE, dest)
        return dest


def _backup_candidates() -> list[str]:
    """Where recovery looks, best first: .bak, then daily snapshots newest first."""
    return [p for p in [_backup_path(), *_list_snapshots()] if os.path.isfile(p)]


def _quarantine(path: str) -> str:
    """Copies an unreadable data file aside so it is never lost. Raises OSError."""
    dest = os.path.join(get_data_dir(),
                        f"data.corrupt-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
    shutil.copy2(path, dest)
    return dest


def _recover(reason: str) -> dict:
    """Restores the newest readable backup into DATA_FILE and returns it."""
    kept = None
    if os.path.exists(DATA_FILE):
        # If this copy fails we raise: better to stop than to overwrite data.
        kept = _quarantine(DATA_FILE)

    for candidate in _backup_candidates():
        try:
            data = _ensure_shape(_read_json(candidate))
        except (OSError, ValueError):
            continue
        _write_json_atomic(DATA_FILE, data)
        stamp = datetime.fromtimestamp(os.path.getmtime(candidate)).strftime("%Y-%m-%d %H:%M")
        msg = (f"Your data file was {reason}. FocusOS restored the backup "
               f"from {stamp}. Changes made after that time may be missing.")
        if kept:
            msg += f" The damaged file was kept at:\n{kept}"
        _set_notice(msg)
        return data

    if kept:
        _set_notice(f"Your data file was {reason} and no backup could be read. "
                    f"FocusOS started with empty data. The damaged file was kept at:\n{kept}")
    return _default_data()


def _migrate_legacy_file() -> None:
    """Moves a data.json from the old current-directory location into the data folder."""
    global _legacy_checked
    if _legacy_checked:
        return
    _legacy_checked = True
    if os.path.exists(DATA_FILE):
        return

    seen, found = set(), []
    for folder in (_PROJECT_DIR, os.getcwd()):
        path = os.path.abspath(os.path.join(folder, _LEGACY_FILENAME))
        if path in seen or path == os.path.abspath(DATA_FILE) or not os.path.isfile(path):
            continue
        seen.add(path)
        try:
            found.append((os.path.getmtime(path), path, _read_json(path)))
        except (OSError, ValueError):
            log.warning("Ignoring unreadable legacy data file %s", path)
    if not found:
        return

    _, legacy_path, data = max(found, key=lambda item: item[0])
    _write_json_atomic(DATA_FILE, _ensure_shape(data))
    try:
        os.replace(legacy_path, legacy_path + ".migrated")
    except OSError:
        pass   # copy already succeeded; leaving the old file is harmless
    _set_notice(f"Your data was moved to {get_data_dir()} so it is found no matter "
                f"how FocusOS is launched. The old file was renamed to "
                f"{os.path.basename(legacy_path)}.migrated.")


# ── Public load / save ────────────────────────────────────────────────────────

def load_data() -> dict:
    with _lock:
        _migrate_legacy_file()
        if not os.path.exists(DATA_FILE):
            if _backup_candidates():
                return _recover("missing")
            return _default_data()
        try:
            return _ensure_shape(_read_json(DATA_FILE))
        except ValueError as exc:   # JSONDecodeError and UnicodeDecodeError included
            log.error("data.json unreadable: %s", exc)
            return _recover("damaged")


def save_data(data: dict) -> None:
    if not isinstance(data, dict):
        raise TypeError("save_data expects a dict")
    with _lock:
        if os.path.exists(DATA_FILE):
            try:
                _link_or_copy(DATA_FILE, _backup_path())   # keep the last good file
            except OSError:
                log.exception("Could not refresh %s", _backup_path())
        _write_json_atomic(DATA_FILE, data)
        if not os.path.exists(_snapshot_name(datetime.now().strftime("%Y-%m-%d"))):
            _take_daily_snapshot()


# ── Data Export helpers ───────────────────────────────────────────────────────

def export_tasks_csv(filepath: str) -> bool:
    """
    Writes all tasks to a CSV file at *filepath*.

    Columns: id, title, quadrant, completed, due_date

    Returns True on success, False on any I/O or serialisation error.
    """
    fieldnames = ["id", "title", "quadrant", "completed", "due_date"]
    try:
        tasks = load_data().get("tasks", [])
        with open(filepath, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(tasks)
        return True
    except (OSError, csv.Error):
        return False


def export_expenses_csv(filepath: str) -> bool:
    """
    Writes all expenses to a CSV file at *filepath*.

    Columns: title, amount, category, date

    Returns True on success, False on any I/O or serialisation error.
    """
    fieldnames = ["title", "amount", "category", "date"]
    try:
        expenses = load_data().get("expenses", [])
        with open(filepath, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(expenses)
        return True
    except (OSError, csv.Error):
        return False


# ── Database initialisation ───────────────────────────────────────────────────

def initialize_db():
    with _lock:
        if not os.path.exists(DATA_FILE):
            # load_data() migrates a legacy file or restores a backup when one
            # exists; otherwise it returns the default shape. Missing keys are
            # backfilled by load_data() on every read.
            save_data(load_data())

    # One-time migration: fold any legacy data["budgets"] entries into
    # goals["category_budgets"], which is now the single source of truth.
    _migrate_legacy_budgets()


def _migrate_legacy_budgets() -> None:
    """
    Moves any entries still sitting in the old data["budgets"] dict into
    goals["category_budgets"]. Existing goals-side entries win on conflict
    (so a value the user already set under the new system is never
    clobbered by a stale legacy one). After merging, data["budgets"] is
    cleared so the legacy path stops being read or written anywhere.

    Safe to call repeatedly — it's a no-op once data["budgets"] is empty.
    """
    data = load_data()
    legacy_budgets = data.get("budgets", {})
    if not legacy_budgets:
        return

    goals = dict(data.get("goals", {}))
    category_budgets = dict(goals.get("category_budgets", {}))

    changed = False
    for cat, amount in legacy_budgets.items():
        if cat not in category_budgets and amount:
            category_budgets[cat] = amount
            changed = True

    if changed:
        goals["category_budgets"] = category_budgets
        data["goals"] = goals

    data["budgets"] = {}
    save_data(data)


# ── Task helpers ──────────────────────────────────────────────────────────────

def add_task(title, quadrant, due_date=None):
    data = load_data()
    task_id = len(data["tasks"]) + 1 if data["tasks"] else 1
    new_task = {
        "id": task_id,
        "title": title,
        "quadrant": int(quadrant),
        "completed": False,
        "due_date": due_date  # Optional "YYYY-MM-DD" string, or None
    }
    data["tasks"].append(new_task)
    save_data(data)
    return new_task


def toggle_task_completion(task_id):
    data = load_data()
    for task in data["tasks"]:
        if task["id"] == task_id:
            task["completed"] = not task["completed"]
            break
    save_data(data)


# ── Expense helpers ───────────────────────────────────────────────────────────

# BUG 2 FIX: add_expense now saves the "date" field
def add_expense(title, amount, category):
    data = load_data()
    if "expenses" not in data:
        data["expenses"] = []

    new_expense = {
        "title": title,
        "amount": float(amount),
        "category": category,
        "date": datetime.now().strftime("%Y-%m-%d")
    }
    data["expenses"].append(new_expense)
    save_data(data)
    return new_expense


# BUG 5 FIX: update_expense now preserves the original date
def update_expense(expense_index, new_title, new_amount, new_category, new_date=None):
    data = load_data()
    if 0 <= expense_index < len(data.get("expenses", [])):
        original_date = data["expenses"][expense_index].get(
            "date", datetime.now().strftime("%Y-%m-%d")
        )
        data["expenses"][expense_index] = {
            "title": new_title,
            "amount": float(new_amount),
            "category": new_category,
            "date": new_date if new_date else original_date
        }
        save_data(data)


def delete_expense(expense_index):
    data = load_data()
    if 0 <= expense_index < len(data.get("expenses", [])):
        data["expenses"].pop(expense_index)
        save_data(data)


# ── Category management ───────────────────────────────────────────────────────

def add_custom_category(category_name):
    data = load_data()
    if "categories" not in data:
        data["categories"] = ["Study", "Food", "Transport", "Other"]

    clean_cat = category_name.strip()
    if clean_cat and clean_cat not in data["categories"]:
        data["categories"].append(clean_cat)
        save_data(data)
        return True
    return False


def delete_custom_category(category_name):
    data = load_data()
    if category_name in data.get("categories", []):
        data["categories"].remove(category_name)

        for exp in data.get("expenses", []):
            if exp.get("category") == category_name:
                exp["category"] = "Other"

        if "Other" not in data["categories"]:
            data["categories"].append("Other")

        # Remove budget for deleted category too (goals/category_budgets —
        # the single source of truth; see set_category_budget()).
        goals = dict(data.get("goals", {}))
        category_budgets = dict(goals.get("category_budgets", {}))
        if category_budgets.pop(category_name, None) is not None:
            goals["category_budgets"] = category_budgets
            data["goals"] = goals

        # Remove any color override for deleted category
        data.get("settings", {}).get("category_color_overrides", {}).pop(category_name, None)

        save_data(data)


# ── Budget management (DEPRECATED — kept only for backward compatibility) ─────
#
# data["budgets"] is no longer the source of truth. All reads/writes for
# per-category budgets now go through set_category_budget()/get_category_budget()
# below, which live in goals["category_budgets"]. These two functions are
# kept only in case any external/legacy caller still references them, and
# they now delegate to the goals-based helpers so behaviour stays unified.

def set_budget(category_name: str, amount: float):
    """Deprecated — use set_category_budget(). Kept as a thin alias."""
    set_category_budget(category_name, amount)


def get_budgets() -> dict:
    """Deprecated — use get_goals()['category_budgets']. Kept as a thin alias."""
    return get_goals().get("category_budgets", {})


# ── Focus logging ─────────────────────────────────────────────────────────────

# BUG 6 FIX: log_focus now also writes to hourly_task_distribution
def log_focus(task_title, duration_minutes):
    data = load_data()
    now   = datetime.now()
    today = now.strftime("%Y-%m-%d")
    hour  = now.hour

    new_log = {
        "date": today,
        "hour": hour,
        "duration": int(duration_minutes),
        "task": task_title
    }
    data["focus_logs"].append(new_log)

    if "hourly_task_distribution" not in data:
        data["hourly_task_distribution"] = {}
    if today not in data["hourly_task_distribution"]:
        data["hourly_task_distribution"][today] = {str(h): {} for h in range(24)}
    hour_str = str(hour)
    if hour_str not in data["hourly_task_distribution"][today]:
        data["hourly_task_distribution"][today][hour_str] = {}
    task_map = data["hourly_task_distribution"][today][hour_str]
    task_map[task_title] = task_map.get(task_title, 0) + int(duration_minutes)

    save_data(data)


# ── Settings helpers ──────────────────────────────────────────────────────────

def get_settings() -> dict:
    """
    Returns the full settings dict from data.json.

    Expected keys (all optional — callers should use .get() with a default):
        profile_name            : str   – display name shown in the UI
        currency_symbol         : str   – e.g. "৳", "$", "€"
        accent_color            : str   – hex string, e.g. "#00FFFF"
        glass_theme             : bool  – whether the glass/blur theme is active
        bg_image_path           : str   – absolute path to a background image, or ""
        color_overrides         : dict  – {token: hex} for per-token colour overrides
        task_color_overrides    : dict  – {task_title: hex} user-chosen task colors
        category_color_overrides: dict  – {category_name: hex} user-chosen cat colors
    """
    return load_data().get("settings", {})


def save_settings(updates: dict) -> None:
    """
    Merges *updates* into data["settings"] and persists.
    Passing an empty dict is a no-op (safe to call unconditionally).
    """
    if not updates:
        return
    data = load_data()
    if "settings" not in data:
        data["settings"] = {}
    data["settings"].update(updates)
    save_data(data)


def get_currency_symbol() -> str:
    """
    Returns the configured currency symbol (settings.currency_symbol),
    defaulting to "৳" (Taka) when unset or blank.
    """
    symbol = get_settings().get("currency_symbol", "৳")
    return symbol if symbol else "৳"


# ── Badge helpers ─────────────────────────────────────────────────────────────

def get_unlocked_badges() -> list:
    """Returns the list of unlocked badge IDs from settings."""
    return list(get_settings().get("unlocked_badges", []))


def unlock_badge(badge_id: str) -> bool:
    """
    Unlocks badge_id if not already unlocked.
    Returns True if this is a new unlock, False if already had it.
    """
    current = get_unlocked_badges()
    if badge_id in current:
        return False
    current.append(badge_id)
    save_settings({"unlocked_badges": current})
    return True


# ── Color override helpers ────────────────────────────────────────────────────

def set_task_color_override(task_title: str, hex_color: str) -> None:
    """
    Saves a user-chosen color for a specific task title.
    Pass hex_color="" or None to remove the override.
    """
    settings = get_settings()
    overrides = dict(settings.get("task_color_overrides", {}))
    if hex_color:
        overrides[task_title] = hex_color
    else:
        overrides.pop(task_title, None)
    save_settings({"task_color_overrides": overrides})


def set_category_color_override(category_name: str, hex_color: str) -> None:
    """
    Saves a user-chosen color for a specific expense category.
    Pass hex_color="" or None to remove the override.
    """
    settings = get_settings()
    overrides = dict(settings.get("category_color_overrides", {}))
    if hex_color:
        overrides[category_name] = hex_color
    else:
        overrides.pop(category_name, None)
    save_settings({"category_color_overrides": overrides})


def get_task_color_overrides() -> dict:
    """Returns {task_title: hex} for all user overrides."""
    return get_settings().get("task_color_overrides", {})


def get_category_color_overrides() -> dict:
    """Returns {category_name: hex} for all user overrides."""
    return get_settings().get("category_color_overrides", {})


# ── Backup / Restore helpers ──────────────────────────────────────────────────

# Top-level keys that a valid FocusOS data file must contain at least one of.
_EXPECTED_KEYS = {"tasks", "expenses", "focus_logs", "categories"}


def backup_data(dest_path: str) -> None:
    """
    Copies the current DATA_FILE to *dest_path*.
    Raises OSError on any I/O failure so the caller can surface it.
    """
    with _lock:
        if not os.path.exists(DATA_FILE):
            save_data(load_data())   # nothing saved yet: write the defaults first
        shutil.copy2(DATA_FILE, dest_path)


# Expected container type for each known top-level key.
_KEY_TYPES = {
    "tasks": list, "expenses": list, "categories": list, "focus_logs": list,
    "journal": list, "pomodoro_notes": list, "hourly_focus": dict,
    "hourly_task_distribution": dict, "budgets": dict, "settings": dict, "goals": dict,
}


def validate_backup(src_path: str) -> tuple[bool, str]:
    """
    Checks that *src_path* is a readable JSON file that looks like FocusOS data.

    Returns
    -------
    (True, "")              – file is valid
    (False, reason_string)  – file is invalid, with a human-readable reason
    """
    try:
        with open(src_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return False, "File not found."
    except (json.JSONDecodeError, ValueError):
        return False, "File is not valid JSON."
    except OSError as exc:
        return False, f"Could not read file: {exc}"

    if not isinstance(data, dict):
        return False, "JSON root must be an object, not a list or primitive."

    missing = _EXPECTED_KEYS - data.keys()
    if missing:
        return False, f"Missing expected keys: {', '.join(sorted(missing))}."

    wrong = [k for k, t in _KEY_TYPES.items() if k in data and not isinstance(data[k], t)]
    if wrong:
        return False, f"Unexpected data type for: {', '.join(sorted(wrong))}."

    return True, ""


def restore_data(src_path: str) -> tuple[bool, str]:
    """
    Validates *src_path* then overwrites DATA_FILE with its contents.

    Returns
    -------
    (True, "")              – restore succeeded
    (False, reason_string)  – validation or write failed
    """
    ok, reason = validate_backup(src_path)
    if not ok:
        return False, reason

    try:
        data = _ensure_shape(_read_json(src_path))
        with _lock:
            # Safety net: the data being replaced is kept in backups/.
            create_snapshot("pre-restore")
            save_data(data)
    except (OSError, ValueError) as exc:
        return False, f"Could not write data file: {exc}"

    # Keep the legacy-budgets migration consistent after a restore too,
    # in case the restored backup pre-dates the goals-based budget system.
    _migrate_legacy_budgets()

    return True, ""


# ── Background image helpers ──────────────────────────────────────────────────

def set_background_image_path(path: str) -> None:
    """
    Persists *path* as the active wallpaper.
    *path* should be the copied asset path under assets/wallpapers/ so it
    remains valid even if the user's original file is moved.
    """
    save_settings({"background_image_path": path})


def clear_background_image_path() -> None:
    """Removes the wallpaper setting so the app falls back to plain bgcolor."""
    save_settings({"background_image_path": ""})


def get_background_image_path() -> str:
    """Returns the stored wallpaper path, or '' if none is set."""
    return get_settings().get("background_image_path", "")


# ── Goals helpers ─────────────────────────────────────────────────────────────

# Concrete default shape for data["goals"]. Every caller goes through
# get_goals()/save_goals() rather than touching the dict directly, so this
# is the single place the shape is defined.
_DEFAULT_GOALS = {
    "daily_focus_minutes": 120,
    "monthly_expense_budget": 0,
    "category_budgets": {}
}


def get_goals() -> dict:
    """
    Returns the full goals dict from data.json, backfilled with defaults
    for any missing keys so callers never need their own fallback logic.

    Keys:
        daily_focus_minutes   : int   – target focus minutes per day (default 120)
        monthly_expense_budget: float – overall monthly spending cap (default 0 = unset)
        category_budgets      : dict  – {category: float} per-category monthly caps (default {})
                                          — THIS IS THE SOLE SOURCE OF TRUTH for
                                          per-category budgets across the whole app.
    """
    goals = dict(load_data().get("goals", {}))
    for key, default in _DEFAULT_GOALS.items():
        if key not in goals:
            goals[key] = {} if isinstance(default, dict) else default
    return goals


def save_goals(updates: dict) -> None:
    """
    Merges *updates* into data["goals"] and persists, backfilling any
    missing default keys first so the stored dict always has the full shape.

    For "category_budgets", *updates* is merged one level deep into the
    existing sub-dict (so callers can set/clear a single category without
    re-sending the whole map). All other keys are simple overwrites.
    """
    if not updates:
        return
    data = load_data()
    goals = dict(data.get("goals", {}))
    for key, default in _DEFAULT_GOALS.items():
        if key not in goals:
            goals[key] = {} if isinstance(default, dict) else default

    for key, value in updates.items():
        if key == "category_budgets" and isinstance(value, dict):
            merged = dict(goals.get("category_budgets", {}))
            for cat, amount in value.items():
                if amount:
                    merged[cat] = amount
                else:
                    merged.pop(cat, None)
            goals["category_budgets"] = merged
        else:
            goals[key] = value

    data["goals"] = goals
    save_data(data)


def set_category_budget(category: str, amount: float) -> None:
    """
    Sets (or clears, if amount is falsy/<=0) the monthly budget for a single
    category inside goals["category_budgets"], via save_goals(). This is the
    single source of truth for per-category budgets — the legacy
    data["budgets"] dict is no longer read or written anywhere in the app.
    """
    save_goals({"category_budgets": {category: amount}})


def get_category_budget(category: str) -> float:
    """
    Returns the monthly budget for *category* from goals["category_budgets"],
    or 0 if no budget has been set for it.
    """
    return get_goals().get("category_budgets", {}).get(category, 0)


# ── Pomodoro-notes helpers ────────────────────────────────────────────────────

def add_pomodoro_note(task_title: str, note: str) -> dict:
    """
    Appends a post-session note to data["pomodoro_notes"] and returns it.

    Stored shape: {"date": "YYYY-MM-DD", "time": "HH:MM", "task": str, "note": str}
    """
    data = load_data()
    if "pomodoro_notes" not in data:
        data["pomodoro_notes"] = []
    now    = datetime.now()
    record = {
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M"),
        "task": task_title,
        "note": note,
    }
    data["pomodoro_notes"].append(record)
    save_data(data)
    return record


def get_pomodoro_notes(date_str: str | None = None) -> list:
    """
    Returns pomodoro notes, optionally filtered to a single date ("YYYY-MM-DD").
    Results are sorted newest-first.
    """
    notes = load_data().get("pomodoro_notes", [])
    if date_str:
        notes = [n for n in notes if n.get("date") == date_str]
    return sorted(notes, key=lambda n: (n.get("date", ""), n.get("time", "")), reverse=True)


# ── Journal helpers ───────────────────────────────────────────────────────────

def add_journal_entry(mood_rating: int, went_well: str, blockers: str) -> dict:
    """
    Upserts today's journal entry in data["journal"].

    If an entry for today already exists it is updated in-place; otherwise
    a new one is appended.  Only one entry per calendar day is ever stored.

    Stored shape:
        {"date": "YYYY-MM-DD", "mood": int, "went_well": str, "blockers": str}

    Returns the final (inserted or updated) entry dict.
    """
    data  = load_data()
    today = datetime.now().strftime("%Y-%m-%d")

    entry = {
        "date":      today,
        "mood":      int(mood_rating),
        "went_well": went_well.strip(),
        "blockers":  blockers.strip(),
    }

    journal = data.get("journal", [])
    for i, existing in enumerate(journal):
        if existing.get("date") == today:
            journal[i] = entry          # update in-place — no duplicate
            data["journal"] = journal
            save_data(data)
            return entry

    journal.append(entry)               # first entry for today
    data["journal"] = journal
    save_data(data)
    return entry


def get_journal_entries(limit: int = 30) -> list:
    """
    Returns the most recent journal entries, newest-first.

    Parameters
    ----------
    limit : int
        Maximum number of entries to return (default 30).
        Pass 0 or a negative number to return all entries.

    Returns
    -------
    list of dicts, each with keys: date, mood, went_well, blockers.
    """
    entries = load_data().get("journal", [])
    entries = sorted(entries, key=lambda e: e.get("date", ""), reverse=True)
    if limit and limit > 0:
        entries = entries[:limit]
    return entries