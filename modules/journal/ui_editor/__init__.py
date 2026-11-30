"""
modules/journal/editor/__init__.py
────────────────────────────────────
Public surface of the editor sub-package.

Usage (unchanged from the old monolithic ui_editor.py):

    from modules.journal.editor import build_editor_page
"""
from .page import build_editor_page

__all__ = ["build_editor_page"]
