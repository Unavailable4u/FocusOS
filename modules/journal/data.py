"""
modules/journal/data.py
───────────────────────
Single source of truth for journal storage.

════════════════════════════════════════════════════════════════════════════════
STORAGE ARCHITECTURE (read this before touching delete_entry)
════════════════════════════════════════════════════════════════════════════════

There are NO per-entry files.  All journal data lives in ONE monolithic JSON
file managed by the data_manager module (dm):

    dm.load_data()   → returns the entire app dict, e.g.
                        { "journal": [...], "settings": {...}, … }
    dm.save_data(d)  → writes that dict back atomically

Entries are stored as a plain Python list under data["journal"].  Each entry
is a dict with these identity/lookup keys:

    "id"   : str   UUID (primary key — always present after migration)
    "date" : str   "YYYY-MM-DD"

There is NO "path", NO "filename", NO index file, and NO folder to scan.
delete_entry() must:
  1. Call dm.load_data() to get the live list.
  2. Filter out the entry whose "id" == entry_id.
  3. Call dm.save_data() only if something was actually removed.
  4. Return True on removal, False if the id was not found.

The original implementation already did this correctly.  The deletion bug was
entirely in ui_folder.py — the old _card_matches_id() heuristic that walked
card.content.controls looking for a del_confirm Row could silently return False
for every card, so the optimistic UI removal never fired even though the DB
write had already succeeded.  The fix lives in ui_folder.py (see that file).
════════════════════════════════════════════════════════════════════════════════

Entry schema (stored in data.json under key "journal"):
{
    "id":           str,           # UUID (generated on creation)
    "title":        str,           # user-written title (may be empty → uses date)
    "date":         str,           # "YYYY-MM-DD"
    "mood":         int,           # 1–5
    "categories":   list[str],     # e.g. ["Memorable", "Grateful"]
    "blocks":       list[Block],   # ordered content blocks (see below)
    "attachments":  list[str],     # absolute file paths (non-inline: PDF, ZIP…)
    "created_at":   str,           # ISO datetime string
    "updated_at":   str,           # ISO datetime string
}

Block schema (each element in "blocks"):
{
    "id":      str,         # UUID
    "type":    str,         # "text" | "image" | "video" | "file" | "code" | "markdown"
    "content": str,         # text/markdown/code content, OR absolute file path for media
    "meta":    dict,        # optional: {"language": "python"} for code, {"caption":…} for media
}

Backward-compatible: old entries (with went_well/blockers) are auto-migrated on first
read into the new block format so existing data is never lost.

Categories are stored in journal_categories.json in the per-user data folder
(older versions kept it next to this file; it is copied over on first use).
Use load_categories() / save_categories() / add_category() / remove_category()
to manage them at runtime. PRESET_CATEGORIES is kept as the hardcoded fallback
used only when the JSON file is absent.
"""

from __future__ import annotations
import json
import logging
import os
import sys
import uuid
from datetime import datetime

try:
    import data_manager as dm
except ModuleNotFoundError:
    sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    import data_manager as dm

from .attachments import delete_entry_files

log = logging.getLogger("focusos.journal")


# ── Category storage ──────────────────────────────────────────────────────────

_CATEGORIES_FILENAME = "journal_categories.json"

# Where older versions kept the file: next to this source file.
_LEGACY_CATEGORIES_PATH: str = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    _CATEGORIES_FILENAME,
)


def _categories_path() -> str:
    """The categories file in the per-user data folder."""
    return os.path.join(dm.get_data_dir(), _CATEGORIES_FILENAME)


def _read_category_list(path: str) -> list[str] | None:
    """The list stored at *path*, or None if the file is missing or not a list."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        log.warning("Could not read the category list %s", path, exc_info=True)
        return None
    return data if isinstance(data, list) else None


# Hardcoded fallback / seed list used when journal_categories.json is missing.
PRESET_CATEGORIES: list[str] = [
    "Memorable", "Life Lesson", "Future Plan",
    "Grateful", "Favourites", "Starred", "Reflection",
    "Dream", "Idea", "Quote",
]


def load_categories() -> list[str]:
    """
    Return the current master category list.

    Reads <data dir>/journal_categories.json.  If that file is missing, the list
    an older version kept next to the source is copied over (so nobody loses
    their categories); failing that, PRESET_CATEGORIES is written as the seed.
    """
    cats = _read_category_list(_categories_path())
    if cats is not None:
        return cats
    legacy = _read_category_list(_LEGACY_CATEGORIES_PATH)
    if legacy is not None:
        log.info("Moved the journal category list into the data folder")
        save_categories(legacy)
        return legacy
    # File missing or corrupt — seed from defaults and persist.
    save_categories(list(PRESET_CATEGORIES))
    return list(PRESET_CATEGORIES)


def save_categories(cats: list[str]) -> None:
    """Persist the master category list to <data dir>/journal_categories.json."""
    path = _categories_path()
    tmp = path + ".tmp"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cats, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        log.warning("Could not save the category list to %s", path, exc_info=True)


def add_category(name: str) -> list[str]:
    """
    Add *name* to the master category list if not already present.
    Returns the updated list.
    """
    name = name.strip()
    if not name:
        return load_categories()
    cats = load_categories()
    if name not in cats:
        cats.append(name)
        save_categories(cats)
    return cats


def remove_category(name: str) -> list[str]:
    """
    Remove *name* from the master category list.
    Does NOT alter any entry's categories list — removed categories are
    treated as orphaned/custom and rendered differently in the UI.
    Returns the updated list.
    """
    cats = load_categories()
    cats = [c for c in cats if c != name]
    save_categories(cats)
    return cats


# ── Mood metadata ─────────────────────────────────────────────────────────────
MOODS: dict[int, tuple[str, str, str]] = {
    1: ("😞", "Rough",  "#FF5252"),
    2: ("😕", "Low",    "#FF9100"),
    3: ("😐", "Okay",   "#FFD740"),
    4: ("🙂", "Good",   "#69F0AE"),
    5: ("😄", "Great",  "#00FFFF"),
}

def mood_emoji(v: int) -> str:   return MOODS.get(v, MOODS[3])[0]
def mood_word(v: int)  -> str:   return MOODS.get(v, MOODS[3])[1]
def mood_color(v: int) -> str:   return MOODS.get(v, MOODS[3])[2]
def mood_label(v: int) -> str:
    e, w, _ = MOODS.get(v, MOODS[3])
    return f"{e}  {w}"


# ── Internal helpers ──────────────────────────────────────────────────────────
def _new_id() -> str:
    return str(uuid.uuid4())

def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")

def _make_text_block(text: str) -> dict:
    return {"id": _new_id(), "type": "text", "content": text, "meta": {}}

def _migrate_legacy(entry: dict) -> dict:
    """
    Convert an old-format entry ({went_well, blockers}) into the new block
    format. Safe to call on new-format entries — it is a no-op if "blocks"
    already exists.
    """
    if "blocks" in entry:
        return entry

    blocks: list[dict] = []
    went_well = (entry.get("went_well") or entry.get("text") or "").strip()
    blockers  = (entry.get("blockers") or "").strip()
    if went_well:
        blocks.append({
            "id": _new_id(), "type": "text",
            "content": f"**What went well**\n\n{went_well}", "meta": {},
        })
    if blockers:
        blocks.append({
            "id": _new_id(), "type": "text",
            "content": f"**Blockers / Reflections**\n\n{blockers}", "meta": {},
        })
    if not blocks:
        blocks.append(_make_text_block(""))

    migrated = {
        "id":          entry.get("id") or _new_id(),
        "title":       entry.get("title") or "",
        "date":        entry.get("date") or datetime.now().strftime("%Y-%m-%d"),
        "mood":        int(entry.get("mood") or 3),
        "categories":  list(entry.get("categories") or []),
        "blocks":      blocks,
        "attachments": list(entry.get("attachments") or []),
        "created_at":  entry.get("created_at") or _now_iso(),
        "updated_at":  _now_iso(),
    }
    return migrated


# ── Public API ────────────────────────────────────────────────────────────────

def load_all_entries() -> list[dict]:
    """
    Load all journal entries, migrate legacy ones in-place, and return them
    sorted newest-first. Mutations are written back to disk so migration is
    permanent after first load.
    """
    data     = dm.load_data()
    raw_list = data.get("journal", [])
    migrated = [_migrate_legacy(e) for e in raw_list]
    # Write back only if something actually changed
    if migrated != raw_list:
        data["journal"] = migrated
        dm.save_data(data)
    return sorted(migrated, key=lambda e: e.get("date", ""), reverse=True)


def get_entry_by_id(entry_id: str) -> dict | None:
    for e in load_all_entries():
        if e.get("id") == entry_id:
            return e
    return None


def save_entry(entry: dict) -> dict:
    """
    Upsert (insert or update) an entry by its "id" field.
    entry must already be in new-format (have "blocks"). Call
    build_new_entry() to create a blank one.
    Returns the saved entry.
    """
    entry["updated_at"] = _now_iso()
    data      = dm.load_data()
    journal   = data.get("journal", [])
    for i, existing in enumerate(journal):
        if existing.get("id") == entry.get("id"):
            journal[i]        = entry
            data["journal"]   = journal
            dm.save_data(data)
            return entry
    journal.append(entry)
    data["journal"] = journal
    dm.save_data(data)
    return entry


def delete_entry(entry_id: str) -> bool:
    """
    Remove the entry with *entry_id* from data["journal"] and persist.

    Storage note
    ────────────
    All entries live in ONE file managed by dm (data_manager).  There are no
    per-entry files, no index, and no folder to scan.  The lookup key is the
    "id" UUID string.  We never look at "path" or "filename" because those
    keys do not exist on journal entries.

    Returns True if the entry was found and removed, False if the id was not
    present.  Exceptions from dm are caught, logged, and converted
    to a False return so callers always receive a plain bool.
    """
    log.debug("delete_entry: looking for id=%r", entry_id)
    try:
        data    = dm.load_data()
        journal = data.get("journal", [])
        before  = len(journal)

        kept = [e for e in journal if e.get("id") != entry_id]
        removed = len(kept) < before

        if removed:
            data["journal"] = kept
            dm.save_data(data)
            delete_entry_files(entry_id)      # copied attachments go with it
            log.info("delete_entry: removed entry %r (%d -> %d entries)", entry_id, before, len(kept))
        else:
            log.warning("delete_entry: id %r not found (journal has %d entries)", entry_id, before)

        return removed

    except Exception:
        log.error("delete_entry(%r) raised an exception", entry_id, exc_info=True)
        return False


def build_new_entry(date_str: str | None = None, template: str | None = None) -> dict:
    """
    Return a new-format entry (not yet saved). *template* is a key of
    templates.TEMPLATES ("daily", "gratitude", "weekly"); the default is a
    blank entry with one empty text block.
    """
    from .templates import template_content
    title, sections = template_content(template)
    return {
        "id":          _new_id(),
        "title":       title,
        "date":        date_str or datetime.now().strftime("%Y-%m-%d"),
        "mood":        3,
        "categories":  [],
        "blocks":      [_make_text_block(text) for text in sections] or [_make_text_block("")],
        "attachments": [],
        "created_at":  _now_iso(),
        "updated_at":  _now_iso(),
    }


def add_block_to_entry(entry: dict, block_type: str, content: str = "",
                        meta: dict | None = None, after_id: str | None = None) -> dict:
    """
    Insert a new block into entry["blocks"].
    If after_id is given, the block is inserted immediately after that block.
    Otherwise it is appended at the end.
    Returns the new block dict.
    """
    block = {"id": _new_id(), "type": block_type, "content": content, "meta": meta or {}}
    blocks = entry.setdefault("blocks", [])
    if after_id:
        idx = next((i for i, b in enumerate(blocks) if b["id"] == after_id), None)
        if idx is not None:
            blocks.insert(idx + 1, block)
            return block
    blocks.append(block)
    return block


def remove_block(entry: dict, block_id: str) -> bool:
    blocks = entry.get("blocks", [])
    before = len(blocks)
    entry["blocks"] = [b for b in blocks if b["id"] != block_id]
    return len(entry["blocks"]) < before


def move_block_up(entry: dict, block_id: str) -> bool:
    blocks = entry.get("blocks", [])
    idx    = next((i for i, b in enumerate(blocks) if b["id"] == block_id), None)
    if idx is None or idx == 0:
        return False
    blocks[idx], blocks[idx - 1] = blocks[idx - 1], blocks[idx]
    return True


def move_block_down(entry: dict, block_id: str) -> bool:
    blocks = entry.get("blocks", [])
    idx    = next((i for i, b in enumerate(blocks) if b["id"] == block_id), None)
    if idx is None or idx >= len(blocks) - 1:
        return False
    blocks[idx], blocks[idx + 1] = blocks[idx + 1], blocks[idx]
    return True


# ── Search / filter helpers ───────────────────────────────────────────────────

def search_entries(query: str = "", category: str = "",
                   date_from: str = "", date_to: str = "") -> list[dict]:
    """
    Filter entries by:
      query    – case-insensitive substring match on title + all text blocks
      category – exact category name match
      date_from / date_to – "YYYY-MM-DD" bounds (inclusive)
    """
    results = load_all_entries()
    q = query.strip().lower()
    if q:
        def _matches(e: dict) -> bool:
            if q in (e.get("title") or "").lower():
                return True
            for b in e.get("blocks", []):
                if q in (b.get("content") or "").lower():
                    return True
            return False
        results = [e for e in results if _matches(e)]
    if category:
        results = [e for e in results if category in (e.get("categories") or [])]
    if date_from:
        results = [e for e in results if e.get("date", "") >= date_from]
    if date_to:
        results = [e for e in results if e.get("date", "") <= date_to]
    return results


def get_display_title(entry: dict) -> str:
    """Return a human-readable title for the folder list card."""
    t = (entry.get("title") or "").strip()
    if t:
        return t
    try:
        return datetime.strptime(entry["date"], "%Y-%m-%d").strftime("%B %d, %Y")
    except (KeyError, ValueError):
        return entry.get("date", "Untitled")


def get_preview_text(entry: dict, max_chars: int = 120) -> str:
    """Return a short plain-text preview of the first text/markdown block."""
    for block in entry.get("blocks", []):
        if block.get("type") in ("text", "markdown"):
            raw = (block.get("content") or "").strip()
            if raw:
                # Strip markdown bold/italic markers for the preview
                clean = raw.replace("**", "").replace("__", "").replace("*", "").replace("_", "")
                return clean[:max_chars] + ("…" if len(clean) > max_chars else "")
    return "(no text content)"