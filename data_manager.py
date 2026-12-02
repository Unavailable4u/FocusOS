r"""
data_manager.py
---------------
Single persistence layer for FocusOS.

SQLite storage (fix 10; replaces the data.json file of fix 01):
  * The data is one SQLite file, focusos.db (tables: see db_store.py).
    load_data() and save_data() work exactly as before, so no other module
    changed: load_data() returns one dict, callers edit it and save it. Only
    the records that changed are written, in one transaction.
  * A one-time migration reads an existing data.json, builds focusos.db under
    another name, reads it back and compares it with the JSON, and only then
    puts it in place. data.json is renamed data.json.pre-sqlite, never deleted.
    If any step fails the app stops with the error and data.json is untouched.
  * Backup button: writes the data as one JSON file (backup_data); restore
    reads a JSON file or a FocusOS .db (restore_data).
  * The first save of each day first copies the database to
    backups/focusos-YYYY-MM-DD.db (newest SNAPSHOT_KEEP days), using SQLite's
    online backup, so a snapshot is consistent while the app runs.
  * A database that is corrupt, empty or missing is never overwritten. It is
    moved aside as focusos.corrupt-<timestamp>.db and the newest readable
    backup (a daily snapshot, or the data.json.bak / data-*.json left by older
    versions) is restored. pop_recovery_notice() tells the UI what happened.
  * A database written by a newer FocusOS is refused and left untouched.

Safe storage (fix 01):
  * Data lives in a fixed per-user folder, never the current directory:
      Windows  %APPDATA%\\FocusOS
      macOS    ~/Library/Application Support/FocusOS
      Linux    $XDG_DATA_HOME/focusos  (~/.local/share/focusos)
    Override with the FOCUSOS_DATA_DIR environment variable.
  * A data.json sitting next to the app (or in the launch folder) is moved
    into the data folder on first run, then migrated to the database.

Data integrity guarantees (fix 02):
  * Tasks and expenses carry a stable UUID "id". Nothing is ever looked up by
    list position or by len(list) + 1.
  * Focus minutes are written once, by log_focus(), to both focus_logs and
    hourly_task_distribution.
  * repair_data_integrity() runs at startup and after a restore. It gives
    every task/expense a unique id (fixing the duplicate ids caused by the old
    len()+1 scheme) and removes focus minutes that were counted twice.
  * Expense amounts go through parse_amount(): finite, positive, 2 decimals.
  * Deleting a category moves its expenses to "Other"; it never deletes them.

Focus sessions (fix 04):
  * The Pomodoro timer stores one record per sprint in focus_sessions, through
    save_focus_session().
  * focus_logs and hourly_task_distribution are derived from that record and
    updated in the same write, so saving a session again never counts it twice.

Dashboard (fix 08):
  * Completing a task stamps it with "completed_at" (local date and time);
    un-completing it clears the stamp. The dashboard counts a task in the
    period it was completed in. Tasks completed before this fix have no date.
  * BADGE_DEFINITIONS is back (fix 01 dropped it while the dashboard still
    reads it).

Performance (fix 09):
  * The data is read once and kept in memory. load_data() returns that one
    shared dict; it re-reads the database only when the file changed (checked
    with os.stat and PRAGMA data_version on every call). A page build used to
    parse the whole file 200-300 times.
  * Contract: mutate the dict from load_data() and call save_data() with it,
    as before. save_data() makes the saved dict the live copy. If a save
    fails, the cache is dropped, so edits that never reached disk are not
    kept. Never keep a reference across calls and mutate it without saving.
  * data_revision() counts changes. derived() memoises read-only results
    (totals, indexes) until the next change.
  * get_settings() and get_goals() return copies, so callers that edit them
    cannot change the live data by accident.
  * Saves write compact JSON (the C encoder is several times faster than
    indented output, and a year of data is a 13 MB file). Reading is
    unaffected, and old indented files load as before.
"""

import copy
import csv
import json
import logging
import math
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from datetime import datetime, timedelta

import db_store
from modules import task_rules

log = logging.getLogger("focusos.data")

APP_NAME = "FocusOS"
_PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
_LEGACY_FILENAME = "data.json"

SNAPSHOT_KEEP = 14          # daily snapshots kept in backups/
_IO_RETRIES = 5             # Windows: AV / OneDrive can briefly lock files

# ── Badge definitions ─────────────────────────────────────────────────────────

BADGE_DEFINITIONS = {
    "first_focus":        {"label": "First Focus",        "icon": "🎯", "desc": "Complete your first focus session"},
    "streak_3":           {"label": "3-Day Streak",        "icon": "🔥", "desc": "3 consecutive days of reaching your daily focus goal"},
    "streak_7":           {"label": "Week Warrior",        "icon": "⚡", "desc": "7-day focus streak"},
    "streak_30":          {"label": "Iron Discipline",     "icon": "💎", "desc": "30-day focus streak"},
    "tasks_10":           {"label": "Task Crusher",        "icon": "✅", "desc": "Complete 10 tasks"},
    "tasks_50":           {"label": "Productivity Master", "icon": "🏆", "desc": "Complete 50 tasks"},
    "budget_month":       {"label": "Budget Hero",         "icon": "💰", "desc": "Finish a full calendar month under budget"},
    "focus_10h":          {"label": "Deep Worker",         "icon": "🧠", "desc": "Log 10 total hours of focus"},
    "focus_100h":         {"label": "Century Club",        "icon": "🌟", "desc": "Log 100 total hours of focus"},
    "expense_logged_10":  {"label": "Accountant",          "icon": "📊", "desc": "Log 10 expenses"},
}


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


# Since fix 10 the data lives in focusos.db, next to this path. DATA_FILE is
# still the anchor for the data folder (get_data_dir() is its folder) and the
# place an older version's data.json is found and migrated from.
DATA_FILE = os.path.join(_default_data_dir(), "data.json")

_lock = threading.RLock()
_legacy_checked = False
_recovery_notice: str | None = None

# The open database (fix 10). All guarded by _lock.
_conn: sqlite3.Connection | None = None
_conn_path: str | None = None
_conn_ino: int | None = None
_synced = None                       # db_store.SyncState: what the database holds

# In-memory cache (fix 09). All guarded by _lock.
_cache: dict | None = None
_cache_path: str | None = None
_cache_sig: tuple | None = None      # fingerprint of the database when cached
_revision = 0                        # bumped whenever the data may have changed
_memo: dict = {}                     # derived() results for the current revision


# ── Paths ─────────────────────────────────────────────────────────────────────

def get_data_dir() -> str:
    """Folder that holds focusos.db and its backups/ (and any old data.json)."""
    return os.path.dirname(DATA_FILE)


def db_path() -> str:
    """The database file."""
    return os.path.join(get_data_dir(), db_store.DB_FILENAME)


def set_data_dir(path: str) -> None:
    """Point the data layer at another folder (tests, portable installs)."""
    global DATA_FILE, _legacy_checked
    with _lock:
        _close_conn()
        DATA_FILE = os.path.join(os.path.abspath(path), "data.json")
        _legacy_checked = False
        _forget_cache()


def _legacy_backup_path() -> str:
    """data.json.bak, kept by versions before fix 10; still used as a recovery source."""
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
        "focus_sessions": [],   # one record per Pomodoro sprint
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


# ── In-memory cache (fix 09) ──────────────────────────────────────────────────

def _db_sig() -> tuple | None:
    """
    Cheap fingerprint of the database file as this connection sees it, or None
    if there is no open connection or the file cannot be examined. It changes
    when the file is replaced, or another connection or program commits to it.
    """
    if _conn is None or _conn_path != db_path():
        return None
    try:
        st = os.stat(_conn_path)
        version = _conn.execute("PRAGMA data_version").fetchone()[0]
    except (OSError, sqlite3.Error):
        return None
    return (st.st_ino, st.st_mtime_ns, st.st_size, version)


def _bump_revision() -> None:
    global _revision
    _revision += 1
    _memo.clear()


def _forget_cache() -> None:
    """Drops the cached data. The next load_data() reads the database again."""
    global _cache, _cache_path, _cache_sig, _synced
    with _lock:
        if _cache is not None:
            _bump_revision()
        _cache = _cache_path = _cache_sig = _synced = None


def _remember(data: dict) -> None:
    """Makes *data* (just read from, or just written to, the database) the live copy."""
    global _cache, _cache_path, _cache_sig
    _cache = data
    _cache_path = db_path()
    _cache_sig = _db_sig()
    _bump_revision()


def _cache_is_current() -> bool:
    return (_cache is not None and _cache_path == db_path()
            and _cache_sig is not None and _cache_sig == _db_sig())


def invalidate_cache() -> None:
    """Forget the in-memory copy (e.g. after something else edited the database)."""
    _forget_cache()


def data_revision() -> int:
    """
    A number that changes whenever the data may have changed: any save, or
    the database being changed behind the app's back. Equal numbers mean the
    data is the same, so anything built from it is still valid.
    """
    with _lock:
        if _cache is not None and not _cache_is_current():
            _forget_cache()          # the file changed on disk: bumps the revision
        return _revision


def derived(key: str, build):
    """
    Returns build(data), computed once per revision of the data and then
    reused until the next save. The result is shared: treat it as read-only.
    """
    with _lock:
        revision = data_revision()
        if key in _memo:
            return _memo[key]
        value = build(load_data())
        if revision == _revision:        # load_data() may itself have changed things
            _memo[key] = value
        return value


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
    # Compact output: with indent=None json uses its C encoder, which is much
    # faster on a year of data. Fail here, before touching the disk.
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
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


# ── Backups ───────────────────────────────────────────────────────────────────

def _snapshot_name(day: str) -> str:
    return os.path.join(_snapshot_dir(), f"focusos-{day}.db")


def _list_snapshots() -> list[str]:
    """Daily database snapshots, newest first."""
    folder = _snapshot_dir()
    if not os.path.isdir(folder):
        return []
    names = sorted(
        (n for n in os.listdir(folder) if n.startswith("focusos-") and n.endswith(".db")),
        reverse=True,
    )
    return [os.path.join(folder, n) for n in names]


def _list_legacy_snapshots() -> list[str]:
    """Daily data-YYYY-MM-DD.json snapshots from versions before fix 10, newest first."""
    folder = _snapshot_dir()
    if not os.path.isdir(folder):
        return []
    names = sorted(
        (n for n in os.listdir(folder) if n.startswith("data-") and n.endswith(".json")),
        reverse=True,
    )
    return [os.path.join(folder, n) for n in names]


def _take_daily_snapshot(conn=None) -> None:
    """Keeps one copy of the database per day; prunes to SNAPSHOT_KEEP days."""
    conn = conn or _conn
    target = _snapshot_name(datetime.now().strftime("%Y-%m-%d"))
    try:
        db_store.snapshot(conn, target)
        for old in _list_snapshots()[SNAPSHOT_KEEP:]:
            os.unlink(old)
    except OSError:
        log.exception("Daily snapshot failed")   # never block a save on this


def _snapshot_before_first_write_of_day(conn) -> None:
    """
    The first save of each day first copies the database as it stood, so the
    day's snapshot is the state at the start of that day. Nothing is copied
    for a database that has never held data.
    """
    if os.path.exists(_snapshot_name(datetime.now().strftime("%Y-%m-%d"))):
        return
    if db_store.is_initialized(conn):
        _take_daily_snapshot(conn)


def create_snapshot(label: str) -> str | None:
    """Copies the current database to backups/<label>-<timestamp>.db."""
    with _lock:
        if not os.path.exists(db_path()):
            return None
        conn = _ensure_ready()
        dest = os.path.join(_snapshot_dir(),
                            f"{label}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db")
        db_store.snapshot(conn, dest)
        return dest


def _backup_candidates() -> list[str]:
    """
    Where recovery looks, best first: daily database snapshots (newest first),
    then data.json.bak and the daily data-*.json snapshots that versions before
    fix 10 left behind.
    """
    paths = [*_list_snapshots(), _legacy_backup_path(), *_list_legacy_snapshots()]
    return [p for p in paths if os.path.isfile(p)]


def _read_candidate(path: str) -> dict:
    """Reads a snapshot, database or JSON. Raises OSError or ValueError if unreadable."""
    if db_store.is_sqlite_file(path):
        return _ensure_shape(db_store.read_file(path))
    return _ensure_shape(_read_json(path))


def _move_aside(path: str, prefix: str, suffix: str) -> str:
    """
    Renames an unreadable data file to <prefix>-<timestamp><suffix> in the data
    folder (with a journal file alongside, if any) so it is never lost.
    Raises OSError if it cannot: better to stop than to overwrite data.
    """
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = os.path.join(get_data_dir(), f"{prefix}-{stamp}{suffix}")
    n = 1
    while os.path.exists(dest):
        n += 1
        dest = os.path.join(get_data_dir(), f"{prefix}-{stamp}-{n}{suffix}")
    _retry(os.replace, path, dest)
    for side in ("-journal", "-wal", "-shm"):
        if os.path.exists(path + side):
            try:
                os.replace(path + side, dest + side)
            except OSError:
                pass
    return dest


# ── Opening, migration and recovery ───────────────────────────────────────────

def _install_database(data: dict) -> None:
    """
    Builds a brand-new database holding *data* and puts it in place. It is
    built under another name, read back and compared with *data* first, so a
    failure leaves nothing half-written at db_path().
    """
    final = db_path()
    building = final + ".new"
    for stale in (building, building + "-journal"):
        try:
            os.unlink(stale)
        except OSError:
            pass
    conn = db_store.connect(building)
    try:
        db_store.write_changes(conn, data, db_store.SyncState())
        mismatched = db_store.differences(conn, data)
        if mismatched:
            raise db_store.StorageError(
                "the new database did not read back identically: " + ", ".join(mismatched))
    except BaseException:
        conn.close()
        for leftover in (building, building + "-journal"):
            try:
                os.unlink(leftover)
            except OSError:
                pass
        raise
    conn.close()
    _retry(os.replace, building, final)


def _recover(reason: str, damaged: str | None = None) -> None:
    """
    Leaves a usable database at db_path(): the newest readable backup, or, if
    none can be read, nothing (an empty one is created on open). The damaged
    file is moved aside first and its new name is reported.
    """
    kept = None
    if damaged and os.path.exists(damaged):
        if db_store.is_sqlite_file(damaged) or damaged == db_path():
            kept = _move_aside(damaged, "focusos.corrupt", ".db")
        else:
            kept = _move_aside(damaged, "data.corrupt", ".json")

    for candidate in _backup_candidates():
        try:
            data = _read_candidate(candidate)
        except (OSError, ValueError):
            continue
        _repair_in_memory(data)
        _install_database(data)
        stamp = datetime.fromtimestamp(os.path.getmtime(candidate)).strftime("%Y-%m-%d %H:%M")
        msg = (f"Your data file was {reason}. FocusOS restored the backup "
               f"from {stamp}. Changes made after that time may be missing.")
        if kept:
            msg += f" The damaged file was kept at:\n{kept}"
        _set_notice(msg)
        return

    if kept:
        _set_notice(f"Your data file was {reason} and no backup could be read. "
                    f"FocusOS started with empty data. The damaged file was kept at:\n{kept}")


def _migrate_legacy_file() -> None:
    """Moves a data.json from the old current-directory location into the data folder."""
    global _legacy_checked
    if _legacy_checked:
        return
    _legacy_checked = True
    if os.path.exists(DATA_FILE) or os.path.exists(db_path()):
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
    data = _ensure_shape(data)
    _repair_in_memory(data)
    _write_json_atomic(DATA_FILE, data)
    try:
        os.replace(legacy_path, legacy_path + ".migrated")
    except OSError:
        pass   # copy already succeeded; leaving the old file is harmless
    _set_notice(f"Your data was moved to {get_data_dir()} so it is found no matter "
                f"how FocusOS is launched. The old file was renamed to "
                f"{os.path.basename(legacy_path)}.migrated.")


def _migrate_json_to_sqlite() -> None:
    """
    One-time move from data.json (every version before fix 10) to focusos.db.

    The database is built beside the final name and checked against the JSON
    before it is put in place, and data.json is only renamed afterwards (to
    data.json.pre-sqlite), never deleted. If anything fails, data.json is left
    exactly as it was and the error is raised: the app stops rather than start
    on an empty database.
    """
    try:
        data = _ensure_shape(_read_json(DATA_FILE))
    except ValueError as exc:               # damaged data.json: use its backups
        log.error("data.json unreadable: %s", exc)
        _recover("damaged", DATA_FILE)
        return

    _install_database(data)

    kept = DATA_FILE + ".pre-sqlite"
    n = 1
    while os.path.exists(kept):
        n += 1
        kept = f"{DATA_FILE}.pre-sqlite-{n}"
    try:
        _retry(os.replace, DATA_FILE, kept)
    except OSError:
        log.warning("Could not rename %s after migrating it", DATA_FILE)
        kept = DATA_FILE
    _set_notice(f"FocusOS now keeps your data in a database ({db_store.DB_FILENAME}) "
                f"instead of data.json. Everything was copied and checked. "
                f"Your old file was kept as:\n{kept}")


def _create_missing_database() -> None:
    """There is no database file: migrate data.json, or restore a backup, if there is one."""
    _migrate_legacy_file()
    if os.path.isfile(DATA_FILE):
        _migrate_json_to_sqlite()
    elif _backup_candidates():
        _recover("missing")


def _close_conn() -> None:
    global _conn, _conn_path, _conn_ino, _synced
    if _conn is not None:
        try:
            _conn.close()
        except sqlite3.Error:
            pass
    _conn = _conn_path = _conn_ino = _synced = None


def _open_database() -> None:
    """Opens focusos.db, first creating it from data.json or a backup if it is missing."""
    global _conn, _conn_path, _conn_ino, _synced
    path = db_path()
    if not os.path.exists(path):
        _create_missing_database()

    conn = None
    for attempt in (1, 2):
        try:
            conn = db_store.connect(path)
        except db_store.DatabaseCorrupt as exc:
            if attempt == 2:
                raise
            log.error("%s unreadable: %s", path, exc)
            _recover("damaged", path)
            continue
        if attempt == 1 and not db_store.is_initialized(conn) and _backup_candidates():
            conn.close()                     # an empty file where backups exist
            _recover("empty", path)
            continue
        break

    _conn, _conn_path, _conn_ino, _synced = conn, path, os.stat(path).st_ino, None


def _ensure_ready() -> sqlite3.Connection:
    """The open connection to the current data folder's database, opening it if needed."""
    if _conn is not None:
        path = db_path()
        try:
            inode = os.stat(path).st_ino
        except OSError:
            inode = None
        if _conn_path != path or inode is None or inode != _conn_ino:
            _close_conn()                    # moved, deleted or replaced under us
            _forget_cache()
    if _conn is None:
        _open_database()
    return _conn


# ── Public load / save ────────────────────────────────────────────────────────

def load_data() -> dict:
    """
    The whole data dict. It is read once and then shared (see the fix 09
    note at the top): edit it and pass it to save_data(), or leave it alone.
    """
    global _synced
    with _lock:
        for attempt in (1, 2):
            conn = _ensure_ready()
            if _cache_is_current():
                return _cache
            try:
                stored, state = db_store.read_all(conn)
            except db_store.DatabaseCorrupt as exc:
                if attempt == 2:
                    raise
                log.error("database unreadable: %s", exc)
                _close_conn()
                _forget_cache()
                _recover("damaged", db_path())
                continue
            if stored is None:               # nothing has ever been saved
                _forget_cache()
                return _default_data()
            data = _ensure_shape(stored)
            _remember(data)
            _synced = state
            return data


def save_data(data: dict) -> None:
    """
    Writes *data* to the database: only the records that changed, in one
    transaction. A failed save leaves the database as it was and drops the
    in-memory copy, so edits that never reached disk are not kept.
    """
    global _synced
    if not isinstance(data, dict):
        raise TypeError("save_data expects a dict")
    with _lock:
        conn = _ensure_ready()
        try:
            if _synced is None:
                _, _synced = db_store.read_all(conn)
            data = _ensure_shape(data)
            _snapshot_before_first_write_of_day(conn)
            _synced = db_store.write_changes(conn, data, _synced)
        except BaseException:
            # Edits made to the shared dict never reached the disk: forget
            # them, so the next read shows what is really saved.
            _forget_cache()
            raise
        _remember(data)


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
        # Opening the database migrates data.json (fix 10), moves a legacy
        # file into the data folder, or restores a backup when one is needed.
        # A database that has never held data gets the default shape.
        if not db_store.is_initialized(_ensure_ready()):
            save_data(load_data())

    # One-time migration: fold any legacy data["budgets"] entries into
    # goals["category_budgets"], which is now the single source of truth.
    _migrate_legacy_budgets()

    # Fix 02: unique ids for tasks/expenses, and undo the double-counted focus
    # minutes written by earlier versions. Idempotent; writes only on change.
    repair_data_integrity()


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


# ── Data integrity (fix 02) ───────────────────────────────────────────────────

MAX_AMOUNT = 1_000_000_000_000   # sanity cap: rejects typos like 1e30


def _new_id() -> str:
    return uuid.uuid4().hex


def _repair_ids(items) -> tuple[int, int]:
    """
    Makes every dict in *items* carry a unique, non-empty string "id".

    Old versions used len(tasks) + 1, which hands out an id that is already in
    use after any delete. Integer ids, missing ids and repeats are all replaced
    with a fresh UUID; string ids that are already unique are kept.

    Returns (records_changed, records_that_shared_an_id_with_another).
    """
    if not isinstance(items, list):
        return 0, 0
    kept, raw_seen = set(), set()
    changed = duplicates = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        current = item.get("id")
        try:
            repeated = current in raw_seen
            if current is not None:
                raw_seen.add(current)
        except TypeError:            # unhashable junk (list/dict) as an id
            repeated = False
        if repeated:
            duplicates += 1
        if isinstance(current, str) and current and current not in kept:
            kept.add(current)
            continue
        new_id = _new_id()
        while new_id in kept:
            new_id = _new_id()
        item["id"] = new_id
        kept.add(new_id)
        changed += 1
    return changed, duplicates


def _repair_double_counted_focus(data: dict) -> int:
    """
    Earlier versions wrote every focused minute twice into
    hourly_task_distribution (log_focus() plus a second helper in the Pomodoro
    page), while focus_logs got it once. focus_logs is the reliable side, so
    each (date, hour, task) cell in the distribution is capped at what
    focus_logs says was logged for that cell. Cells with no matching log are
    left alone. Running it again changes nothing.

    Returns the number of minutes removed.
    """
    logs = data.get("focus_logs")
    dist = data.get("hourly_task_distribution")
    if not isinstance(logs, list) or not isinstance(dist, dict):
        return 0

    logged: dict[tuple[str, str, str], int] = {}
    for rec in logs:
        if not isinstance(rec, dict):
            continue
        try:
            key = (str(rec["date"]), str(int(rec["hour"])), str(rec["task"]))
            minutes = int(rec["duration"])
        except (KeyError, TypeError, ValueError):
            continue
        logged[key] = logged.get(key, 0) + minutes

    removed = 0
    for (day, hour, task), total in logged.items():
        if total <= 0:
            continue
        day_map = dist.get(day)
        cell = day_map.get(hour) if isinstance(day_map, dict) else None
        if not isinstance(cell, dict):
            continue
        current = cell.get(task)
        if isinstance(current, (int, float)) and not isinstance(current, bool) and current > total:
            removed += int(round(current - total))
            cell[task] = total
    return removed


def _repair_in_memory(data: dict) -> dict:
    """Applies every fix-02 repair to *data*. Returns a summary of what changed."""
    task_changed, task_dupes = _repair_ids(data.get("tasks"))
    exp_changed, _ = _repair_ids(data.get("expenses"))
    focus_removed = _repair_double_counted_focus(data)
    return {
        "task_ids_changed": task_changed,
        "task_duplicates": task_dupes,
        "expense_ids_changed": exp_changed,
        "focus_minutes_removed": focus_removed,
        "changed": bool(task_changed or exp_changed or focus_removed),
    }


def repair_data_integrity() -> dict:
    """
    Repairs data.json in place if it needs it: unique task/expense ids and
    double-counted focus minutes. Safe to call any time; does nothing (and
    writes nothing) when the data is already clean.

    Before the first change it copies the current file to
    backups/pre-repair-02-<timestamp>.db. Returns the summary dict from
    _repair_in_memory().
    """
    with _lock:
        data = load_data()
        summary = _repair_in_memory(data)
        if not summary["changed"]:
            return summary
        try:
            create_snapshot("pre-repair-02")
        except OSError:
            log.exception("Could not snapshot before repair")
        save_data(data)

        parts = []
        if summary["task_duplicates"]:
            parts.append(f"{summary['task_duplicates']} task(s) shared an ID with another task "
                         "(so editing or deleting one could change the other). "
                         "Every task now has its own ID.")
        if summary["focus_minutes_removed"]:
            parts.append(f"{summary['focus_minutes_removed']} minute(s) of focus time had been "
                         "counted twice in your dashboard and per-task totals. "
                         "They have been corrected.")
        if parts:
            _set_notice("FocusOS repaired your data.\n\n" + "\n\n".join(parts) +
                        "\n\nA copy of your data from before the repair is in the backups folder.")
    return summary


# ── Amount helpers ────────────────────────────────────────────────────────────

def parse_amount(value) -> float:
    """
    Turns user input into a valid expense amount.

    Accepts numbers or numeric strings (surrounding spaces and thousands
    commas are fine). Rejects blank, non-numeric, nan, inf, zero, negative and
    absurdly large values with a ValueError whose message is fit to show the
    user. Returns the amount rounded to 2 decimal places.
    """
    if isinstance(value, bool) or value is None:
        raise ValueError("Enter an amount.")
    if isinstance(value, str):
        value = value.strip().replace(",", "")
        if not value:
            raise ValueError("Enter an amount.")
    try:
        amount = float(value)
    except (TypeError, ValueError):
        raise ValueError("Enter a valid number.") from None
    if not math.isfinite(amount):
        raise ValueError("Enter a valid number.")
    if amount <= 0:
        raise ValueError("Amount must be greater than zero.")
    if amount > MAX_AMOUNT:
        raise ValueError("That amount is too large.")
    amount = round(amount, 2)
    if amount <= 0:
        raise ValueError("Amount must be at least 0.01.")
    return amount


def format_amount(amount) -> str:
    """Amount as text for an input box: 12.0 -> '12', 12.75 -> '12.75'."""
    try:
        return f"{float(amount):.2f}".rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return ""


def format_money(amount, symbol: str = "") -> str:
    """
    Amount for display: thousands separators, and cents only when there are
    some. 1234 -> '1,234', 12.5 -> '12.50', so 12.75 is never shown as 12.
    """
    try:
        value = round(float(amount), 2)
    except (TypeError, ValueError):
        value = 0.0
    if not math.isfinite(value):
        value = 0.0
    text = f"{abs(value):,.0f}" if value == int(value) else f"{abs(value):,.2f}"
    return f"{'-' if value < 0 else ''}{symbol}{text}"


# ── Task helpers ──────────────────────────────────────────────────────────────

def add_task(title, quadrant, due_date=None, comment=None, repeat=None):
    """
    Adds a task and returns it. *title* is stripped; a blank title raises
    ValueError (message fit for the user). *repeat* is "daily", "weekly" or
    "monthly" (anything else means the task does not repeat): finishing the
    task creates the next copy, see toggle_task_completion().
    """
    title = str(title or "").strip()
    if not title:
        raise ValueError("Give the task a title.")
    data = load_data()
    new_task = {
        "id": _new_id(),
        "title": title,
        "quadrant": int(quadrant),
        "completed": False,
        "due_date": due_date  # Optional "YYYY-MM-DD" string, or None
    }
    if comment:
        new_task["comment"] = comment
    rule = task_rules.normalize_repeat(repeat)
    if rule:
        new_task["repeat"] = rule
    data["tasks"].append(new_task)
    save_data(data)
    return new_task


def toggle_task_completion(task_id):
    """
    Flips a task between open and done.

    Done tasks get "completed_at" (local time, ISO 8601, seconds); reopening a
    task removes it. The dashboard uses it to count tasks per day, week and
    month.

    A repeating task ("repeat" is daily, weekly or monthly) creates its next
    copy the first time it is finished: same title, quadrant, comment and
    rule, open, due on the next date (see task_rules.next_due). The finished
    task is marked "next_id", so finishing it again after reopening it does
    not create a second copy.
    """
    data = load_data()
    for task in data["tasks"]:
        if task.get("id") == task_id:
            task["completed"] = not task.get("completed", False)
            if task["completed"]:
                task["completed_at"] = datetime.now().isoformat(timespec="seconds")
                _spawn_next_repeat(data, task)
            else:
                task.pop("completed_at", None)
            save_data(data)
            return True
    return False


def _spawn_next_repeat(data: dict, task: dict) -> None:
    rule = task_rules.normalize_repeat(task.get("repeat"))
    if rule is None or task.get("next_id"):
        return
    follower = {
        "id": _new_id(),
        "title": task.get("title", ""),
        "quadrant": task.get("quadrant", 1),
        "completed": False,
        "due_date": task_rules.next_due(task.get("due_date"), rule),
        "repeat": rule,
    }
    if task.get("comment"):
        follower["comment"] = task["comment"]
    data["tasks"].append(follower)
    task["next_id"] = follower["id"]


def update_task(task_id, title=None, quadrant=None, comment=None, due_date=None, repeat=None) -> bool:
    """
    Edits a task by id. Only the arguments that are not None change; pass ""
    for *comment*, *due_date* or *repeat* to clear it. Returns False if there
    is no such task. A blank *title* raises ValueError.
    """
    if title is not None:
        title = str(title).strip()
        if not title:
            raise ValueError("Give the task a title.")
    data = load_data()
    for task in data["tasks"]:
        if task.get("id") != task_id:
            continue
        if title is not None:
            task["title"] = title
        if quadrant is not None:
            task["quadrant"] = int(quadrant)
        if comment is not None:
            task["comment"] = comment
        if due_date is not None:
            task["due_date"] = due_date or None
        if repeat is not None:
            rule = task_rules.normalize_repeat(repeat)
            if rule:
                task["repeat"] = rule
            else:
                task.pop("repeat", None)
        save_data(data)
        return True
    return False


def remove_task(task_id):
    """
    Deletes a task and returns (record, position) so restore_task() can put it
    back exactly where it was (the Undo button). None if there is no such task.
    """
    data = load_data()
    for index, task in enumerate(data["tasks"]):
        if task.get("id") == task_id:
            del data["tasks"][index]
            save_data(data)
            return task, index
    return None


def restore_task(record: dict, position: int | None = None) -> bool:
    """Puts back a task removed by remove_task(). False if its id is already in use."""
    data = load_data()
    if any(t.get("id") == record.get("id") for t in data["tasks"]):
        return False
    index = len(data["tasks"]) if position is None else max(0, min(int(position), len(data["tasks"])))
    data["tasks"].insert(index, record)
    save_data(data)
    return True


# ── Expense helpers ───────────────────────────────────────────────────────────

def add_expense(title, amount, category, date=None):
    """
    Adds an expense with a fresh unique id and returns it.
    Raises ValueError (message fit for the user) if *amount* is not valid.
    *date* is "YYYY-MM-DD"; it defaults to today.
    """
    amount = parse_amount(amount)
    data = load_data()
    new_expense = {
        "id": _new_id(),
        "title": title,
        "amount": amount,
        "category": category,
        "date": date or datetime.now().strftime("%Y-%m-%d"),
    }
    data["expenses"].append(new_expense)
    save_data(data)
    return new_expense


def update_expense(expense_id, new_title, new_amount, new_category, new_date=None) -> bool:
    """
    Updates the expense with this id, keeping its original date unless
    *new_date* is given. Returns False if no expense has that id.
    Raises ValueError if *new_amount* is not valid.
    """
    new_amount = parse_amount(new_amount)
    data = load_data()
    for expense in data.get("expenses", []):
        if expense.get("id") == expense_id:
            expense["title"] = new_title
            expense["amount"] = new_amount
            expense["category"] = new_category
            if new_date:
                expense["date"] = new_date
            elif not expense.get("date"):
                expense["date"] = datetime.now().strftime("%Y-%m-%d")
            save_data(data)
            return True
    return False


def delete_expense(expense_id) -> bool:
    """Deletes the expense with this id. Returns False if there is none."""
    data = load_data()
    expenses = data.get("expenses", [])
    remaining = [e for e in expenses if e.get("id") != expense_id]
    if len(remaining) == len(expenses):
        return False
    data["expenses"] = remaining
    save_data(data)
    return True


def remove_expense(expense_id):
    """
    Like delete_expense(), but returns (record, position) so restore_expense()
    can undo it. None if there is no such expense.
    """
    data = load_data()
    for index, expense in enumerate(data.get("expenses", [])):
        if expense.get("id") == expense_id:
            del data["expenses"][index]
            save_data(data)
            return expense, index
    return None


def restore_expense(record: dict, position: int | None = None) -> bool:
    """Puts back an expense removed by remove_expense(). False if its id is in use."""
    data = load_data()
    expenses = data.setdefault("expenses", [])
    if any(e.get("id") == record.get("id") for e in expenses):
        return False
    index = len(expenses) if position is None else max(0, min(int(position), len(expenses)))
    expenses.insert(index, record)
    save_data(data)
    return True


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


PROTECTED_CATEGORY = "Other"   # fallback bucket; always exists


def count_expenses_in_category(category_name) -> int:
    return sum(1 for e in load_data().get("expenses", [])
               if e.get("category") == category_name)


def delete_custom_category(category_name) -> int:
    """
    Deletes a category. Its expenses are kept and moved to "Other".

    Returns how many expenses were moved (0 if the category did not exist).
    Raises ValueError for "Other", which is the fallback and cannot be deleted.
    """
    if category_name == PROTECTED_CATEGORY:
        raise ValueError(f"'{PROTECTED_CATEGORY}' is the fallback category and cannot be deleted.")

    data = load_data()
    if category_name not in data.get("categories", []):
        return 0

    data["categories"].remove(category_name)

    moved = 0
    for exp in data.get("expenses", []):
        if exp.get("category") == category_name:
            exp["category"] = PROTECTED_CATEGORY
            moved += 1

    if PROTECTED_CATEGORY not in data["categories"]:
        data["categories"].append(PROTECTED_CATEGORY)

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
    return moved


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

def _add_to_distribution(data: dict, day: str, hour: int, task: str, minutes: int) -> None:
    """Adds *minutes* (negative to remove) to one hourly_task_distribution cell."""
    distribution = data.setdefault("hourly_task_distribution", {})
    if day not in distribution:
        if minutes <= 0:
            return
        distribution[day] = {str(h): {} for h in range(24)}
    task_map = distribution[day].setdefault(str(hour), {})
    total = task_map.get(task, 0) + int(minutes)
    if total > 0:
        task_map[task] = total
    else:
        task_map.pop(task, None)


# BUG 6 FIX: log_focus now also writes to hourly_task_distribution
def log_focus(task_title, duration_minutes):
    with _lock:
        data = load_data()
        now   = datetime.now()
        today = now.strftime("%Y-%m-%d")
        hour  = now.hour

        data["focus_logs"].append({
            "date": today,
            "hour": hour,
            "duration": int(duration_minutes),
            "task": task_title
        })
        _add_to_distribution(data, today, hour, task_title, int(duration_minutes))
        save_data(data)


# ── Focus sessions (fix 04) ───────────────────────────────────────────────────

def session_minutes(session: dict) -> list[tuple[str, int, int]]:
    """
    Splits a session into whole minutes per clock hour: [(date, hour, minutes)].

    A finished session is rounded to the nearest minute; one still
    "in_progress" counts only completed minutes. The parts always add up to
    that total, however the sprint was split by pauses and hour boundaries.
    """
    buckets: dict[tuple[str, int], float] = {}
    for segment in session.get("segments", []):
        moment = datetime.fromisoformat(segment["start"])
        left = float(segment["seconds"])
        while left > 1e-6:
            next_hour = moment.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
            part = min(left, (next_hour - moment).total_seconds())
            key = (moment.strftime("%Y-%m-%d"), moment.hour)
            buckets[key] = buckets.get(key, 0.0) + part
            moment += timedelta(seconds=part)
            left -= part

    if not buckets:
        return []
    seconds = round(sum(buckets.values()), 2)
    if session.get("status") == "in_progress":
        total = int(seconds // 60)
    else:
        total = int((seconds + 30) // 60)

    result, running, given = [], 0.0, 0
    keys = list(buckets)
    for index, key in enumerate(keys):
        running += buckets[key]
        upto = total if index == len(keys) - 1 else min(total, int(round(running, 2) // 60))
        if upto > given:
            result.append((key[0], key[1], upto - given))
            given = upto
    return result


def save_focus_session(session: dict) -> int:
    """
    Inserts or replaces one Pomodoro sprint (matched by session["id"]) and
    brings focus_logs and hourly_task_distribution in line with it, all in one
    write. Saving the same session again never counts its minutes twice.

    A session worth less than one minute is not stored. Returns the minutes
    credited.
    """
    session_id = session["id"]
    task = session["task"]
    parts = session_minutes(session)
    rows = [{"date": day, "hour": hour, "duration": minutes, "task": task,
             "session_id": session_id} for day, hour, minutes in parts]

    with _lock:
        data = load_data()
        logs = data["focus_logs"]
        old_rows = [r for r in logs
                    if isinstance(r, dict) and r.get("session_id") == session_id]
        sessions = data["focus_sessions"]
        index = next((i for i, item in enumerate(sessions)
                      if isinstance(item, dict) and item.get("id") == session_id), None)

        if not rows and not old_rows and index is None:
            return 0

        for row in old_rows:
            _add_to_distribution(data, row["date"], row["hour"], row["task"], -row["duration"])
        data["focus_logs"] = [r for r in logs
                              if not (isinstance(r, dict) and r.get("session_id") == session_id)]
        for row in rows:
            data["focus_logs"].append(row)
            _add_to_distribution(data, row["date"], row["hour"], task, row["duration"])

        if not rows:
            if index is not None:
                del sessions[index]
        elif index is None:
            sessions.append(dict(session))
        else:
            sessions[index] = dict(session)
        save_data(data)

    return sum(row["duration"] for row in rows)


def get_focus_sessions(date_str: str | None = None) -> list:
    """Stored sprints, newest first, optionally only those starting on *date_str*."""
    sessions = load_data().get("focus_sessions", [])
    if date_str:
        sessions = [s for s in sessions if str(s.get("start", "")).startswith(date_str)]
    return sorted(sessions, key=lambda s: s.get("start", ""), reverse=True)


def get_session_history(limit: int = 50) -> list:
    """
    The latest focus sprints, newest first, each with the notes written after
    it and the distractions logged during it:
    {id, task, start, date, minutes, status, distractions, notes: [str]}.
    """
    data = load_data()
    notes: dict = {}
    for note in data.get("pomodoro_notes", []):
        if isinstance(note, dict) and note.get("session_id") and note.get("note"):
            notes.setdefault(note["session_id"], []).append(str(note["note"]))
    history = []
    for session in get_focus_sessions()[:max(0, int(limit))]:
        start = str(session.get("start", ""))
        seconds = session.get("focus_seconds", 0)
        history.append({
            "id": session.get("id"),
            "task": session.get("task", ""),
            "start": start,
            "date": start[:10],
            "minutes": round(seconds / 60) if isinstance(seconds, (int, float)) else 0,
            "status": session.get("status", ""),
            "distractions": len(session.get("distractions", []) or []),
            "notes": notes.get(session.get("id"), []),
        })
    return history


def get_focus_minutes_by_task() -> dict:
    """
    {task title: total focused minutes, all time}, from hourly_task_distribution.

    Built once per revision of the data (see derived()), so the Tasks page can
    ask for every task without scanning every day of history each time. The
    dict is shared: do not edit it.
    """
    def build(data: dict) -> dict:
        totals: dict = {}
        for hours in data.get("hourly_task_distribution", {}).values():
            if not isinstance(hours, dict):
                continue
            for cell in hours.values():
                if not isinstance(cell, dict):
                    continue
                for title, minutes in cell.items():
                    if isinstance(minutes, (int, float)) and not isinstance(minutes, bool):
                        totals[title] = totals.get(title, 0) + minutes
        return totals
    return derived("focus_minutes_by_task", build)


# ── Settings helpers ──────────────────────────────────────────────────────────

def get_settings() -> dict:
    """
    Returns the full settings dict from data.json.

    Expected keys (all optional — callers should use .get() with a default):
        profile_name            : str   – display name shown in the UI
        currency_symbol         : str   – e.g. "৳", "$", "€"
        accent_color            : str   – hex string, e.g. "#00FFFF"
        glass_theme             : str   – name of the glass theme (modules.glass_theme)
        glass_opacity           : float – glass card opacity, 0.2 to 0.7
        background_image_path   : str   – absolute path to a background image, or ""
        color_overrides         : dict  – {token: hex} for per-token colour overrides
        task_color_overrides    : dict  – {task_title: hex} user-chosen task colors
        category_color_overrides: dict  – {category_name: hex} user-chosen cat colors
        overflow_colors         : dict  – {lowercase name: hex} colour given to a task
                                          or category the first time it is shown
                                          (modules.color_palette); do not edit by hand
    """
    # A copy: callers edit what they get back, and the live data must only
    # change through save_settings().
    return copy.deepcopy(load_data().get("settings", {}))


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


def unlock_badges(badge_ids) -> list:
    """
    Unlocks every badge in *badge_ids* that is not unlocked yet, with a single
    save. Returns the newly unlocked ids, in the order given.
    """
    current = get_unlocked_badges()
    fresh = []
    for badge_id in badge_ids:
        if badge_id not in current and badge_id not in fresh:
            fresh.append(badge_id)
    if fresh:
        save_settings({"unlocked_badges": current + fresh})
    return fresh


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
    Writes a backup of the current data to *dest_path*.

    A path ending in .db gets an exact copy of the database (SQLite's online
    backup). Anything else gets the data as one JSON file, the format the
    Backup button has always produced and that restore_data() reads back.
    Raises OSError on any I/O failure so the caller can surface it.
    """
    with _lock:
        if dest_path.lower().endswith(".db"):
            conn = _ensure_ready()
            if not db_store.is_initialized(conn):
                save_data(load_data())       # nothing saved yet: write the defaults first
            db_store.snapshot(conn, dest_path)
        else:
            _write_json_atomic(dest_path, load_data())


# Expected container type for each known top-level key.
_KEY_TYPES = {
    "tasks": list, "expenses": list, "categories": list, "focus_logs": list,
    "journal": list, "pomodoro_notes": list, "focus_sessions": list, "hourly_focus": dict,
    "hourly_task_distribution": dict, "budgets": dict, "settings": dict, "goals": dict,
}


def validate_backup(src_path: str) -> tuple[bool, str]:
    """
    Checks that *src_path* is a readable FocusOS backup: a JSON file, a
    FocusOS database (focusos.db or one of its snapshots), or an export_zip() file.

    Returns
    -------
    (True, "")              – file is valid
    (False, reason_string)  – file is invalid, with a human-readable reason
    """
    try:
        if zipfile.is_zipfile(src_path):
            with zipfile.ZipFile(src_path) as archive:
                if ZIP_DATA_NAME not in archive.namelist():
                    return False, f"This zip has no {ZIP_DATA_NAME}; it is not a FocusOS export."
                data = json.loads(archive.read(ZIP_DATA_NAME).decode("utf-8"))
        elif db_store.is_sqlite_file(src_path):
            try:
                data = db_store.read_file(src_path)
            except db_store.DatabaseTooNew as exc:
                return False, str(exc)
            except db_store.DatabaseCorrupt:
                return False, "File is not a valid FocusOS database."
            except ValueError:
                return False, "The database holds no FocusOS data."
        else:
            with open(src_path, "r", encoding="utf-8") as f:
                data = json.load(f)
    except FileNotFoundError:
        return False, "File not found."
    except zipfile.BadZipFile:
        return False, "File is not a valid zip."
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
    Validates *src_path* (a JSON backup or a FocusOS database) then replaces
    the stored data with its contents.

    Returns
    -------
    (True, "")              – restore succeeded
    (False, reason_string)  – validation or write failed
    """
    if zipfile.is_zipfile(src_path):
        return restore_zip(src_path)

    ok, reason = validate_backup(src_path)
    if not ok:
        return False, reason

    try:
        data = _read_candidate(src_path)
        _repair_in_memory(data)     # old backups: unique ids, no double-counted focus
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


# ── Zip export (everything, including journal files) ──────────────────────────

ZIP_DATA_NAME = "focusos-data.json"
_ZIP_FOLDERS = ("journal_attachments", "journal_outputs")
_ZIP_README = (
    "FocusOS export\n"
    "==============\n"
    "focusos-data.json   all your data (the same format as the Backup button)\n"
    "journal_attachments files attached to journal entries\n"
    "journal_outputs     saved output of journal code blocks\n\n"
    "To restore: Settings > Backup & Restore > Restore, and pick this .zip file.\n"
)


def export_zip(dest_path: str) -> int:
    """
    Writes one .zip with all the data (focusos-data.json) and the journal's
    attachments and saved code output, so a backup no longer loses the files.
    Returns the number of files in it. The zip is built under a temporary name
    and moved into place, so a failure never leaves a half-written file.
    Raises OSError on any I/O failure.
    """
    folder = os.path.dirname(os.path.abspath(dest_path)) or "."
    fd, temp_path = tempfile.mkstemp(prefix=".focusos-export-", suffix=".tmp", dir=folder)
    os.close(fd)
    count = 0
    try:
        with _lock, zipfile.ZipFile(temp_path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(ZIP_DATA_NAME, json.dumps(load_data(), ensure_ascii=False, indent=1))
            archive.writestr("README.txt", _ZIP_README)
            count = 2
            root = get_data_dir()
            for name in _ZIP_FOLDERS:
                base = os.path.join(root, name)
                for current, _dirs, files in os.walk(base):
                    for file_name in sorted(files):
                        full = os.path.join(current, file_name)
                        archive.write(full, os.path.relpath(full, root).replace(os.sep, "/"))
                        count += 1
        _retry(os.replace, temp_path, dest_path)
    except BaseException:
        try:
            os.remove(temp_path)
        except OSError:
            pass
        raise
    return count


def _remap_attachment_paths(data: dict, new_root: str) -> None:
    """Point attachment paths that lie in a journal_attachments folder at *new_root*."""
    def remap(path):
        if not isinstance(path, str):
            return path
        parts = path.replace("\\", "/").split("/")
        if "journal_attachments" not in parts:
            return path
        tail = parts[parts.index("journal_attachments") + 1:]
        return os.path.join(new_root, *tail) if tail else path

    for entry in data.get("journal", []):
        if not isinstance(entry, dict):
            continue
        if isinstance(entry.get("attachments"), list):
            entry["attachments"] = [remap(p) for p in entry["attachments"]]
        for block in entry.get("blocks", []) or []:
            if isinstance(block, dict) and block.get("type") == "attachment":
                block["content"] = remap(block.get("content"))


def _safe_zip_member(name: str) -> str | None:
    """The member's path inside the data folder, or None if it must not be extracted."""
    parts = name.replace("\\", "/").split("/")
    if (len(parts) < 2 or parts[0] not in _ZIP_FOLDERS or name.endswith("/")
            or any(part in ("", ".", "..") or ":" in part for part in parts)):
        return None
    return os.path.join(*parts)


def restore_zip(src_path: str) -> tuple[bool, str]:
    """
    Restores an export_zip() file: the data, then the journal files that are
    not already in the data folder (an existing file is never overwritten).
    Attachment paths are pointed at this computer's data folder, so a zip made
    on another machine works. Returns (True, "") or (False, reason).
    """
    try:
        with zipfile.ZipFile(src_path) as archive:
            if ZIP_DATA_NAME not in archive.namelist():
                return False, f"This zip has no {ZIP_DATA_NAME}; it is not a FocusOS export."
            fd, temp_json = tempfile.mkstemp(prefix=".focusos-restore-", suffix=".json")
            with os.fdopen(fd, "wb") as handle:
                handle.write(archive.read(ZIP_DATA_NAME))
            try:
                ok, reason = validate_backup(temp_json)
                if not ok:
                    return False, reason
                with open(temp_json, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                _remap_attachment_paths(data, os.path.join(get_data_dir(), "journal_attachments"))
                with open(temp_json, "w", encoding="utf-8") as handle:
                    json.dump(data, handle, ensure_ascii=False)
                ok, reason = restore_data(temp_json)
            finally:
                try:
                    os.remove(temp_json)
                except OSError:
                    pass
            if not ok:
                return False, reason
            root = get_data_dir()
            for member in archive.namelist():
                target = _safe_zip_member(member)
                if target is None:
                    continue
                destination = os.path.join(root, target)
                if os.path.exists(destination):
                    continue
                os.makedirs(os.path.dirname(destination), exist_ok=True)
                with archive.open(member) as source, open(destination, "wb") as out:
                    shutil.copyfileobj(source, out)
    except zipfile.BadZipFile:
        return False, "File is not a valid zip."
    except (OSError, ValueError, KeyError) as exc:
        return False, f"Could not restore: {exc}"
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
    goals = copy.deepcopy(load_data().get("goals", {}))   # a copy; see get_settings()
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


# ── Budget alerts ─────────────────────────────────────────────────────────────

BUDGET_TOTAL = "__total__"      # key of the overall monthly budget in budget_levels()
BUDGET_WARN_RATIO = 0.8


def _budget_level(spent: float, budget: float) -> int:
    """0 = under 80% of the budget, 1 = 80% or more, 2 = at or over 100%."""
    if budget <= 0:
        return 0
    ratio = spent / budget
    return 2 if ratio >= 1 else 1 if ratio >= BUDGET_WARN_RATIO else 0


def budget_levels(today=None) -> dict:
    """
    {name: (spent, budget, level)} for this calendar month, for the overall
    monthly budget (key BUDGET_TOTAL) and every category that has a budget.
    Budgets that are not set are left out. See _budget_level for the levels.
    """
    month = (today or datetime.now()).strftime("%Y-%m")
    goals = get_goals()
    by_category: dict = {}
    total = 0.0
    for expense in load_data().get("expenses", []):
        amount = expense.get("amount")
        if (not str(expense.get("date", "")).startswith(month)
                or isinstance(amount, bool) or not isinstance(amount, (int, float))
                or not math.isfinite(amount)):
            continue
        total += amount
        category = expense.get("category", PROTECTED_CATEGORY)
        by_category[category] = by_category.get(category, 0.0) + amount

    levels = {}
    overall = goals.get("monthly_expense_budget") or 0
    if isinstance(overall, (int, float)) and overall > 0:
        levels[BUDGET_TOTAL] = (total, float(overall), _budget_level(total, overall))
    for category, budget in goals.get("category_budgets", {}).items():
        if isinstance(budget, (int, float)) and budget > 0:
            spent = by_category.get(category, 0.0)
            levels[category] = (spent, float(budget), _budget_level(spent, budget))
    return levels


def budget_alerts(before: dict, after: dict, symbol: str = "") -> list[str]:
    """
    Messages for every budget that crossed 80% or 100% between two
    budget_levels() snapshots (take one before saving an expense, one after).
    A budget that was already over is not reported again.
    """
    messages = []
    for name, (spent, budget, level) in after.items():
        was = before.get(name, (0, budget, 0))[2]
        if level <= was:
            continue
        label = "Monthly budget" if name == BUDGET_TOTAL else f"{name} budget"
        figures = f"{format_money(spent, symbol)} of {format_money(budget, symbol)}"
        if level == 2:
            messages.append(f"{label} reached: {figures}.")
        else:
            messages.append(f"{label} is at {round(spent / budget * 100)}%: {figures}.")
    return messages


# ── Pomodoro-notes helpers ────────────────────────────────────────────────────

def add_pomodoro_note(task_title: str, note: str, session_id: str | None = None) -> dict:
    """
    Appends a post-session note to data["pomodoro_notes"] and returns it.

    Stored shape: {"date": "YYYY-MM-DD", "time": "HH:MM", "task": str, "note": str},
    plus "session_id" when the note belongs to a stored focus session.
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
    if session_id:
        record["session_id"] = session_id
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