r"""
db_store.py
-----------
SQLite storage backend for FocusOS (fix 10).

data_manager keeps the same contract as before: load_data() hands out one
shared dict, callers edit it and pass it back to save_data(). This module is
what sits underneath. It knows how to

  * open (and if needed create or upgrade) the database file,
  * read the whole dict out of it,
  * write only what changed since the last read or write, in ONE transaction,
  * take a consistent snapshot of the file while the app is running.

Tables
------
  schema_version      one row: the schema version of this file
  meta                key/value: "initialized" is set by the first full write
  tasks, expenses, categories, focus_sessions, journal_entries,
  pomodoro_notes      one row per record, in list order (column "pos")
  focus_logs          one row per focused minute record
  settings, goals     one row per key
  focus_distribution  one row per day (hourly_task_distribution)
  kv                  every other top-level key (hourly_focus, budgets, ...)

Every record table has the record's full JSON in "body" and, next to it, a few
plain columns copied from it (title, amount, date, ...) so the file can be
queried with any SQLite tool. The body is the source of truth: reading never
uses the copied columns, which is why a record can carry any extra field and
come back exactly as it went in.

Writes
------
  * Rows are matched by the record's "id" (settings/goals/distribution by
    key). A record whose id is missing or repeated makes its whole table fall
    back to position keys for that save: always correct, just more rows
    written.
  * focus_logs have no ids and can hold ~90k rows after a year, so they are
    tracked by object identity: rows that are still the same objects in the
    list are not touched, removed objects delete their row, new objects are
    inserted. Contract: a focus_logs row is replaced, never edited in place.
  * Everything is serialised BEFORE the transaction starts, so data that
    cannot be written (a non-JSON value) fails without touching the file.
  * One save = one transaction with synchronous=FULL. A crash leaves the
    previous committed state; SQLite's rollback journal does what the temp
    file + os.replace dance did for data.json.

Errors
------
  StorageError      the OS or SQLite refused (locked, disk full, read-only).
                    It is an OSError, as save failures always were.
  DatabaseCorrupt   the file is not a usable FocusOS database.
  DatabaseTooNew    the file was written by a newer FocusOS; never touched.
"""

from __future__ import annotations

import json
import math
import os
import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1
DB_FILENAME = "focusos.db"
SQLITE_MAGIC = b"SQLite format 3\x00"

_BUSY_TIMEOUT_S = 10


class StorageError(OSError):
    """SQLite or the OS could not complete a read or write."""


class DatabaseCorrupt(StorageError):
    """The file is not a readable FocusOS database."""


class DatabaseTooNew(StorageError):
    """The file has a newer schema than this version of FocusOS understands."""


# ── Table layout ──────────────────────────────────────────────────────────────

def _get(record, key):
    return record.get(key) if isinstance(record, dict) else None


def _txt(value):
    if value is None or isinstance(value, (dict, list)):
        return None
    return value if isinstance(value, str) else str(value)


def _num(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def _int(value):
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) and value == int(value):
        return int(value)
    return None


def _col(name, sqltype, convert, field=None):
    field = field or name
    return (name, sqltype, lambda record: convert(_get(record, field)))


# (data key, table, copied columns). Columns are (name, sql type, extractor).
LIST_SPECS = (
    ("tasks", "tasks", (
        _col("title", "TEXT", _txt), _col("quadrant", "INTEGER", _int),
        _col("completed", "INTEGER", _int), _col("due_date", "TEXT", _txt))),
    ("expenses", "expenses", (
        _col("title", "TEXT", _txt), _col("amount", "REAL", _num),
        _col("category", "TEXT", _txt), _col("date", "TEXT", _txt))),
    ("categories", "categories", (
        ("name", "TEXT", lambda record: _txt(record)),)),
    ("focus_sessions", "focus_sessions", (
        _col("task", "TEXT", _txt), _col("status", "TEXT", _txt),
        _col("start", "TEXT", _txt))),
    ("journal", "journal_entries", (
        _col("date", "TEXT", _txt), _col("title", "TEXT", _txt),
        _col("mood", "INTEGER", _int))),
    ("pomodoro_notes", "pomodoro_notes", (
        _col("date", "TEXT", _txt), _col("task", "TEXT", _txt),
        _col("session_id", "TEXT", _txt))),
)

# dict-shaped data keys, one row per key
DICT_SPECS = (
    ("settings", "settings"),
    ("goals", "goals"),
    ("hourly_task_distribution", "focus_distribution"),
)

LOG_COLUMNS = (
    _col("date", "TEXT", _txt), _col("hour", "INTEGER", _int),
    _col("task", "TEXT", _txt), _col("duration", "INTEGER", _int),
    _col("session_id", "TEXT", _txt),
)

KNOWN_KEYS = ({spec[0] for spec in LIST_SPECS}
              | {spec[0] for spec in DICT_SPECS} | {"focus_logs"})

TABLES = ([spec[1] for spec in LIST_SPECS] + [spec[1] for spec in DICT_SPECS]
          + ["focus_logs", "kv", "meta", "schema_version"])


def _dumps(value) -> str:
    # Compact output uses the C encoder; ensure_ascii=False keeps text readable.
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


# ── Errors ────────────────────────────────────────────────────────────────────

_TRANSIENT_WORDS = ("locked", "busy", "unable to open", "disk i/o", "full",
                    "readonly", "read-only", "permission", "cannot open")


def _wrap(exc: BaseException, action: str) -> StorageError:
    """Turns a sqlite3 error into StorageError, or DatabaseCorrupt if the file is bad."""
    text = str(exc).lower()
    if isinstance(exc, sqlite3.OperationalError) and any(w in text for w in _TRANSIENT_WORDS):
        return StorageError(f"{action}: {exc}")
    if isinstance(exc, sqlite3.Error):
        return DatabaseCorrupt(f"{action}: {exc}")
    return StorageError(f"{action}: {exc}")


# ── Schema ────────────────────────────────────────────────────────────────────

def _create_v1(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
    for _, table, columns in LIST_SPECS:
        extra = "".join(f", {name} {sqltype}" for name, sqltype, _ in columns)
        conn.execute(f"CREATE TABLE IF NOT EXISTS {table}("
                     f"key TEXT PRIMARY KEY, pos INTEGER NOT NULL{extra}, body TEXT NOT NULL)")
    for _, table in DICT_SPECS:
        conn.execute(f"CREATE TABLE IF NOT EXISTS {table}("
                     "key TEXT PRIMARY KEY, pos INTEGER NOT NULL, body TEXT NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS kv("
                 "key TEXT PRIMARY KEY, pos INTEGER NOT NULL, body TEXT NOT NULL)")
    extra = "".join(f", {name} {sqltype}" for name, sqltype, _ in LOG_COLUMNS)
    conn.execute(f"CREATE TABLE IF NOT EXISTS focus_logs("
                 f"id INTEGER PRIMARY KEY{extra}, body TEXT NOT NULL)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_focus_logs_date ON focus_logs(date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_focus_logs_session ON focus_logs(session_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_expenses_date ON expenses(date)")


# version -> function that brings a file from version-1 to version
_MIGRATIONS = {1: _create_v1}


def _schema_version(conn: sqlite3.Connection) -> int:
    exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                          "AND name='schema_version'").fetchone()
    if not exists:
        return 0
    row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    return int(row[0] or 0)


def _check_version(conn: sqlite3.Connection) -> int:
    version = _schema_version(conn)
    if version > SCHEMA_VERSION:
        raise DatabaseTooNew(
            f"This data file uses version {version} of the FocusOS database, "
            f"but this copy of FocusOS only understands version {SCHEMA_VERSION}. "
            "Update FocusOS; the file has not been changed.")
    return version


def _ensure_schema(conn: sqlite3.Connection) -> None:
    version = _check_version(conn)
    if version == SCHEMA_VERSION:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        for step in range(version + 1, SCHEMA_VERSION + 1):
            _MIGRATIONS[step](conn)
        conn.execute("CREATE TABLE IF NOT EXISTS schema_version(version INTEGER NOT NULL)")
        conn.execute("DELETE FROM schema_version")
        conn.execute("INSERT INTO schema_version(version) VALUES (?)", (SCHEMA_VERSION,))
        conn.execute("COMMIT")
    except BaseException:
        _rollback(conn)
        raise


def schema_version(conn: sqlite3.Connection) -> int:
    return _schema_version(conn)


def _rollback(conn: sqlite3.Connection) -> None:
    try:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
    except sqlite3.Error:
        pass


# ── Opening ───────────────────────────────────────────────────────────────────

def is_sqlite_file(path: str) -> bool:
    try:
        with open(path, "rb") as handle:
            return handle.read(len(SQLITE_MAGIC)) == SQLITE_MAGIC
    except OSError:
        return False


def _quick_check(conn: sqlite3.Connection) -> None:
    rows = conn.execute("PRAGMA quick_check").fetchall()
    if rows != [("ok",)]:
        problems = "; ".join(str(r[0]) for r in rows[:3])
        raise DatabaseCorrupt(f"integrity check failed: {problems}")


def connect(path: str, readonly: bool = False) -> sqlite3.Connection:
    """
    Opens *path*, checks it is a healthy database and, unless readonly, creates
    or upgrades the schema. Raises DatabaseCorrupt, DatabaseTooNew or StorageError.
    A read-only connection never creates or changes anything.
    """
    try:
        if readonly:
            uri = Path(path).resolve().as_uri() + "?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=_BUSY_TIMEOUT_S,
                                   isolation_level=None, check_same_thread=False)
        else:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            conn = sqlite3.connect(path, timeout=_BUSY_TIMEOUT_S,
                                   isolation_level=None, check_same_thread=False)
    except sqlite3.Error as exc:
        raise _wrap(exc, f"could not open {path}") from exc
    try:
        if not readonly:
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("PRAGMA temp_store=MEMORY")
        _quick_check(conn)
        if readonly:
            _check_version(conn)
        else:
            _ensure_schema(conn)
    except sqlite3.Error as exc:
        conn.close()
        raise _wrap(exc, f"could not read {path}") from exc
    except BaseException:
        conn.close()
        raise
    return conn


# ── Sync state ────────────────────────────────────────────────────────────────

class SyncState:
    """
    What the database holds, as of the last read or committed write.

    rows       table -> {key: (pos, body)}   for every table except focus_logs
    log_ids    id(row object) -> focus_logs rowid
    log_objs   the row objects themselves, so their ids cannot be reused
    log_tracked  False once focus_logs could not be tracked by identity
    initialized  the "initialized" marker is already in meta
    """
    __slots__ = ("rows", "log_ids", "log_objs", "log_tracked", "initialized")

    def __init__(self):
        self.rows: dict[str, dict[str, tuple[int, str]]] = {}
        self.log_ids: dict[int, int] = {}
        self.log_objs: list = []
        self.log_tracked = True
        self.initialized = False


# ── Reading ───────────────────────────────────────────────────────────────────

def _initialized(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT value FROM meta WHERE key='initialized'").fetchone()
    return bool(row and row[0] == "1")


def is_initialized(conn: sqlite3.Connection) -> bool:
    """True once the first full write has been committed to this database."""
    try:
        return _initialized(conn)
    except sqlite3.Error as exc:
        raise _wrap(exc, "could not read the database") from exc


def read_all(conn: sqlite3.Connection):
    """
    Returns (data, state). data is None when nothing has ever been saved to
    this file (a fresh database), so the caller can use its defaults.
    """
    try:
        _check_version(conn)
        if not _initialized(conn):
            return None, SyncState()
        state = SyncState()
        state.initialized = True
        data: dict = {}

        for key, table, _ in LIST_SPECS:
            items, rows = [], {}
            for row_key, pos, body in conn.execute(
                    f"SELECT key, pos, body FROM {table} ORDER BY pos, rowid"):
                items.append(json.loads(body))
                rows[row_key] = (pos, body)
            data[key] = items
            state.rows[table] = rows

        for key, table in DICT_SPECS:
            mapping, rows = {}, {}
            for row_key, pos, body in conn.execute(
                    f"SELECT key, pos, body FROM {table} ORDER BY pos"):
                mapping[row_key] = json.loads(body)
                rows[row_key] = (pos, body)
            data[key] = mapping
            state.rows[table] = rows

        rows = {}
        for row_key, pos, body in conn.execute("SELECT key, pos, body FROM kv ORDER BY pos"):
            data[row_key] = json.loads(body)
            rows[row_key] = (pos, body)
        state.rows["kv"] = rows

        logs = []
        for rowid, body in conn.execute("SELECT id, body FROM focus_logs ORDER BY id"):
            record = json.loads(body)
            logs.append(record)
            if isinstance(record, dict):
                state.log_ids[id(record)] = rowid
            else:
                state.log_tracked = False
        data["focus_logs"] = logs
        state.log_objs = list(logs)
        if len(state.log_ids) != len(logs):
            state.log_tracked = False
        return data, state
    except sqlite3.Error as exc:
        raise _wrap(exc, "could not read the database") from exc
    except ValueError as exc:       # a body that is not valid JSON
        raise DatabaseCorrupt(f"could not read the database: {exc}") from exc


def read_file(path: str) -> dict:
    """
    Reads a snapshot or backup database without changing it. Raises
    DatabaseCorrupt / DatabaseTooNew / StorageError, and ValueError for a
    healthy file that has never held any FocusOS data.
    """
    conn = connect(path, readonly=True)
    try:
        data, _ = read_all(conn)
    finally:
        conn.close()
    if data is None:
        raise ValueError("the database holds no FocusOS data")
    return data


# ── Writing ───────────────────────────────────────────────────────────────────

def _keys_for(items: list) -> list[str]:
    """Row keys: each record's own id, or positions if any id is missing or repeated."""
    keys, seen = [], set()
    for item in items:
        key = item.get("id") if isinstance(item, dict) else item
        if not isinstance(key, str) or not key or key in seen:
            return [f"pos:{i}" for i in range(len(items))]
        seen.add(key)
        keys.append(key)
    return keys


def _plan_keyed(entries, old: dict):
    """
    entries: [(key, record)] in order. Returns (new_rows, upserts, deletes):
    upserts are (key, pos, body, record) for rows that are new or changed.
    """
    new_rows, upserts = {}, []
    for pos, (key, record) in enumerate(entries):
        body = _dumps(record)
        new_rows[key] = (pos, body)
        if old.get(key) != (pos, body):
            upserts.append((key, pos, body, record))
    deletes = [key for key in old if key not in new_rows]
    return new_rows, upserts, deletes


def _apply_keyed(conn, table, columns, upserts, deletes):
    if deletes:
        conn.executemany(f"DELETE FROM {table} WHERE key=?", [(k,) for k in deletes])
    if not upserts:
        return
    names = "".join(f", {name}" for name, _, _ in columns)
    marks = ", ?" * len(columns)
    conn.executemany(
        f"INSERT OR REPLACE INTO {table}(key, pos{names}, body) VALUES (?, ?{marks}, ?)",
        [(key, pos, *[extract(record) for _, _, extract in columns], body)
         for key, pos, body, record in upserts])


def write_changes(conn: sqlite3.Connection, data: dict, state: SyncState) -> SyncState:
    """
    Makes the database equal to *data*, writing only what differs from *state*
    (what the database held after the last read or write). Returns the new
    state. If it raises, nothing was committed and the caller must drop *state*.
    """
    # 1. Plan everything first. Anything that cannot be serialised raises
    #    here, before the file is touched.
    plans = []
    new_rows: dict[str, dict] = {}

    for key, table, columns in LIST_SPECS:
        items = data.get(key, [])
        if not isinstance(items, list):
            raise TypeError(f"{key} must be a list, not {type(items).__name__}")
        rows, upserts, deletes = _plan_keyed(
            list(zip(_keys_for(items), items)), state.rows.get(table, {}))
        new_rows[table] = rows
        plans.append((table, columns, upserts, deletes))

    for key, table in DICT_SPECS:
        mapping = data.get(key, {})
        if not isinstance(mapping, dict):
            raise TypeError(f"{key} must be a dict, not {type(mapping).__name__}")
        rows, upserts, deletes = _plan_keyed(
            [(str(k), v) for k, v in mapping.items()], state.rows.get(table, {}))
        new_rows[table] = rows
        plans.append((table, (), upserts, deletes))

    extras = [(str(k), v) for k, v in data.items() if k not in KNOWN_KEYS]
    rows, upserts, deletes = _plan_keyed(extras, state.rows.get("kv", {}))
    new_rows["kv"] = rows
    plans.append(("kv", (), upserts, deletes))

    logs = data.get("focus_logs", [])
    if not isinstance(logs, list):
        raise TypeError(f"focus_logs must be a list, not {type(logs).__name__}")
    # Set operations run in C: a year of focus rows (~90k) costs a few ms here.
    present = set(map(id, logs))
    known = state.log_ids.keys()
    wipe = True
    if state.log_tracked and len(present) == len(logs):
        fresh_ids = present - known
        added = [r for r in logs if id(r) in fresh_ids] if fresh_ids else []
        if all(isinstance(r, dict) for r in added):
            removed = [state.log_ids[oid] for oid in known - present]
            wipe = False
    if wipe:                                  # rewrite the table
        removed, added = [], list(logs)
    simple = (not wipe) or (len(present) == len(logs)
                            and all(isinstance(r, dict) for r in logs))
    added_rows = [(*[extract(record) for _, _, extract in LOG_COLUMNS], _dumps(record))
                  for record in added]

    # 2. One transaction.
    names = "".join(f", {name}" for name, _, _ in LOG_COLUMNS)
    marks = ", ?" * len(LOG_COLUMNS)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            for table, columns, upserts, deletes in plans:
                _apply_keyed(conn, table, columns, upserts, deletes)
            if wipe:
                conn.execute("DELETE FROM focus_logs")
            elif removed:
                conn.executemany("DELETE FROM focus_logs WHERE id=?", [(r,) for r in removed])
            new_ids: list[int] = []
            if added_rows:
                last = conn.execute("SELECT COALESCE(MAX(id), 0) FROM focus_logs").fetchone()[0]
                conn.executemany(
                    f"INSERT INTO focus_logs({names[2:]}, body) VALUES ({marks[2:]}, ?)",
                    added_rows)
                new_ids = [r[0] for r in conn.execute(
                    "SELECT id FROM focus_logs WHERE id > ? ORDER BY id", (last,))]
                if len(new_ids) != len(added_rows):
                    raise sqlite3.DatabaseError("focus_logs insert count mismatch")
            if not state.initialized:
                conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('initialized', '1')")
            conn.execute("COMMIT")
        except BaseException:
            _rollback(conn)
            raise
    except sqlite3.Error as exc:
        raise _wrap(exc, "could not save") from exc

    # 3. Committed: the new state.
    fresh = SyncState()
    fresh.rows = new_rows
    fresh.initialized = True
    if simple:
        if wipe:
            kept = {}
        else:
            kept = dict(state.log_ids)
            for oid in known - present:
                del kept[oid]
        for record, rowid in zip(added, new_ids):
            kept[id(record)] = rowid
        fresh.log_ids = kept
        fresh.log_objs = list(logs)
        fresh.log_tracked = True
    else:
        fresh.log_tracked = False
    return fresh


def differences(conn: sqlite3.Connection, data: dict) -> list[str]:
    """
    Top-level keys whose stored value does not match *data* once both are
    serialised: [] means the database holds exactly *data*.
    """
    stored, _ = read_all(conn)
    stored = stored or {}
    return [key for key in sorted(set(stored) | set(data))
            if _dumps(stored.get(key)) != _dumps(data.get(key))]


# ── Snapshots ─────────────────────────────────────────────────────────────────

def snapshot(conn: sqlite3.Connection, dest: str) -> None:
    """
    Writes a consistent copy of the live database to *dest* (SQLite's online
    backup, which is safe while the app keeps writing). The copy appears
    atomically: a half-written snapshot never has its final name.
    """
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    tmp = dest + ".tmp"
    try:
        os.unlink(tmp)
    except OSError:
        pass
    target = None
    try:
        target = sqlite3.connect(tmp)
        conn.backup(target)
        target.close()
        target = None
        os.replace(tmp, dest)
    except sqlite3.Error as exc:
        raise _wrap(exc, "could not write a snapshot") from exc
    finally:
        if target is not None:
            target.close()
        try:
            os.unlink(tmp)
        except OSError:
            pass
