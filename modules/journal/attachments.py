"""
modules/journal/attachments.py
------------------------------
Attachments are copied into the journal instead of being linked.

Before, an attachment block stored the path of the original file, so moving,
renaming or deleting that file (or restoring on another PC) left a dead link.
Now the file is copied to

    <data dir>/journal_attachments/<entry id>/<token>/<original name>

The original file name is kept as the last path part, so everything that shows
``os.path.basename(path)`` keeps working.  Entries that still point at an
outside file keep working too: only files inside the managed folder are ever
deleted by this module.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import uuid

from .paths import attachments_root

log = logging.getLogger("focusos.journal")

_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')   # not allowed in Windows file names


def _safe_name(name: str) -> str:
    name = _UNSAFE.sub("_", os.path.basename(name or "")).strip(" .")
    return name or "attachment"


def entry_dir(entry_id: str) -> str:
    return os.path.join(attachments_root(), _safe_name(str(entry_id)))


def is_managed(path: str) -> bool:
    """True if *path* is a file this module copied into the journal."""
    if not path:
        return False
    try:
        root = os.path.realpath(attachments_root())
        return os.path.commonpath([root, os.path.realpath(path)]) == root
    except ValueError:        # different drives on Windows
        return False


def copy_into_journal(src: str, entry_id: str) -> str:
    """
    Copy *src* into the journal and return the new absolute path.

    Raises OSError if the copy fails; the caller decides what to do (the
    editor falls back to linking the original file).  Picking a file that is
    already inside the journal returns it unchanged.
    """
    if is_managed(src):
        return src
    if not os.path.isfile(src):
        raise FileNotFoundError(src)

    dest_dir = os.path.join(entry_dir(entry_id), uuid.uuid4().hex[:12])
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, _safe_name(src))
    try:
        shutil.copy2(src, dest)
    except OSError:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise
    return dest


def _remove_file(path: str) -> None:
    """Delete one managed file and its (now empty) token folder."""
    if not is_managed(path):
        return                       # never touch a file we did not create
    try:
        os.remove(path)
        parent = os.path.dirname(path)
        if os.path.realpath(parent) != os.path.realpath(attachments_root()):
            os.rmdir(parent)         # only succeeds when empty
    except OSError:
        pass


def prune_unreferenced(entry: dict) -> int:
    """
    Delete copied files of *entry* that no attachment block points at any more
    (the block was deleted, or its file was replaced).  Call it after the entry
    has been saved.  Returns how many files were removed.
    """
    base = entry_dir(entry.get("id", ""))
    if not os.path.isdir(base):
        return 0
    used = {
        os.path.realpath(b.get("content", ""))
        for b in entry.get("blocks", [])
        if b.get("type") == "attachment" and b.get("content")
    }
    removed = 0
    for folder, _dirs, files in os.walk(base):
        for name in files:
            path = os.path.join(folder, name)
            if os.path.realpath(path) not in used:
                _remove_file(path)
                removed += 1
    return removed


def delete_entry_files(entry_id: str) -> None:
    """Remove every copied file of a deleted entry."""
    base = entry_dir(entry_id)
    if is_managed(base) and os.path.isdir(base):
        shutil.rmtree(base, ignore_errors=True)
