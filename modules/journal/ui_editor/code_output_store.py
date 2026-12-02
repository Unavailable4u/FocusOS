"""
modules/journal/ui_editor/code_output_store.py
──────────────────────────────────────────────
Persists code-block run output (stdout text + optional plot image) to disk
so it survives a rebuild or a switch between edit/view mode, instead of
living only in transient in-memory state.

Layout
──────
<data dir>/journal_outputs/<block_id>_output.txt   — captured stdout/output text
<data dir>/journal_outputs/<block_id>_plot.png     — captured matplotlib plot, if any

The files live in the per-user data folder, not in the install folder or the
current directory.  Older versions wrote them to ``assets/journal/``; any found
there are moved across the first time the folder is used.

Public API
──────────
output_dir()                       -> str   (ensures the dir exists)
output_paths(block_id)             -> (txt_path, png_path)
clear_saved_output(block_id)       -> None  (deletes both files if present)
save_output(block_id, text, plot_path=None) -> None
load_saved_output(block_id)        -> dict | None
    {"output": str, "has_plot": bool, "plot_path": str}
"""
from __future__ import annotations

import logging
import os
import shutil

try:
    import data_manager as dm
except ModuleNotFoundError:  # pragma: no cover - only when run from elsewhere
    import sys

    sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
    import data_manager as dm

log = logging.getLogger("focusos.journal")

_OUTPUT_DIRNAME = "journal_outputs"
_APP_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
_SUFFIXES = ("_output.txt", "_plot.png")
_migrated: set[str] = set()      # data folders whose old outputs were already moved


def _legacy_dirs() -> list[str]:
    """Where older versions wrote: relative to the launch folder, or the app folder."""
    dirs = [os.path.abspath(os.path.join("assets", "journal")),
            os.path.join(_APP_ROOT, "assets", "journal")]
    return list(dict.fromkeys(dirs))


def _migrate_legacy(target: str) -> None:
    """Move outputs saved by older versions into *target* (never overwrites)."""
    if target in _migrated:
        return
    _migrated.add(target)
    for old_dir in _legacy_dirs():
        if not os.path.isdir(old_dir) or os.path.abspath(old_dir) == os.path.abspath(target):
            continue
        for name in os.listdir(old_dir):
            if not name.endswith(_SUFFIXES):
                continue
            src, dst = os.path.join(old_dir, name), os.path.join(target, name)
            if os.path.exists(dst):
                continue
            try:
                shutil.move(src, dst)
                log.info("Moved saved code output %s into the data folder", name)
            except OSError:
                log.warning("Could not move saved code output %s", src, exc_info=True)


def output_dir() -> str:
    """Ensure <data dir>/journal_outputs/ exists and return its path."""
    path = os.path.join(dm.get_data_dir(), _OUTPUT_DIRNAME)
    os.makedirs(path, exist_ok=True)
    _migrate_legacy(path)
    return path


def output_paths(block_id: str) -> tuple[str, str]:
    base = output_dir()
    txt_path = os.path.join(base, f"{block_id}_output.txt")
    png_path = os.path.join(base, f"{block_id}_plot.png")
    return txt_path, png_path


def clear_saved_output(block_id: str) -> None:
    """Delete any previously saved output/plot files for this block."""
    txt_path, png_path = output_paths(block_id)
    for path in (txt_path, png_path):
        try:
            if os.path.isfile(path):
                os.remove(path)
        except OSError:
            log.warning("Could not delete saved output %s", path, exc_info=True)


def save_output(block_id: str, text: str, plot_path: str | None = None) -> None:
    """
    Persist run output for *block_id*, clearing any previous output first.

    plot_path, if given and pointing at an existing file, is copied into
    the journal_outputs/ folder (renamed to <block_id>_plot.png). The
    source file at plot_path is left untouched.
    """
    clear_saved_output(block_id)
    txt_path, png_path = output_paths(block_id)

    try:
        with open(txt_path, "w", encoding="utf-8") as f:
            f.write(text or "")
    except OSError:
        log.warning("Could not save code output to %s", txt_path, exc_info=True)

    if plot_path and os.path.isfile(plot_path):
        try:
            shutil.copyfile(plot_path, png_path)
        except OSError:
            log.warning("Could not save the plot to %s", png_path, exc_info=True)


def load_saved_output(block_id: str) -> dict | None:
    """
    Return saved output for *block_id*, or None if nothing was saved.

    {"output": str, "has_plot": bool, "plot_path": str}
    """
    txt_path, png_path = output_paths(block_id)

    if not os.path.isfile(txt_path) and not os.path.isfile(png_path):
        return None

    text = ""
    if os.path.isfile(txt_path):
        try:
            with open(txt_path, "r", encoding="utf-8") as f:
                text = f.read()
        except OSError:
            text = ""

    has_plot = os.path.isfile(png_path)

    return {
        "output":    text,
        "has_plot":  has_plot,
        "plot_path": png_path if has_plot else "",
    }