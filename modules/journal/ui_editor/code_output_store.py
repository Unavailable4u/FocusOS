"""
modules/journal/editor/code_output_store.py
─────────────────────────────────────────────
Persists code-block run output (stdout text + optional plot image) to disk
so it survives a rebuild or a switch between edit/view mode, instead of
living only in transient in-memory state.

Layout
──────
assets/journal/<block_id>_output.txt   — captured stdout/output text
assets/journal/<block_id>_plot.png     — captured matplotlib plot, if any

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

import os
import shutil

_OUTPUT_DIR = os.path.join("assets", "journal")


def output_dir() -> str:
    """Ensure assets/journal/ exists and return its path."""
    os.makedirs(_OUTPUT_DIR, exist_ok=True)
    return _OUTPUT_DIR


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
            pass


def save_output(block_id: str, text: str, plot_path: str | None = None) -> None:
    """
    Persist run output for *block_id*, clearing any previous output first.

    plot_path, if given and pointing at an existing file, is copied into
    the assets/journal/ directory (renamed to <block_id>_plot.png). The
    source file at plot_path is left untouched.
    """
    clear_saved_output(block_id)
    txt_path, png_path = output_paths(block_id)

    try:
        with open(txt_path, "w", encoding="utf-8") as f:
            f.write(text or "")
    except OSError:
        pass

    if plot_path and os.path.isfile(plot_path):
        try:
            shutil.copyfile(plot_path, png_path)
        except OSError:
            pass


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