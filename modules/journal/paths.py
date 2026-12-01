"""
modules/journal/paths.py
------------------------
Where the journal keeps its own files.

Everything lives in the per-user data folder that data_manager already uses
(patch 01), never in the install folder or the current directory:

    <data dir>/code_settings.json      interpreter paths for the code runner
    <data dir>/journal_attachments/    files attached to entries (copied in)
"""
from __future__ import annotations

import os

try:
    import data_manager as dm
except ModuleNotFoundError:  # pragma: no cover - only when run from elsewhere
    import sys

    sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    import data_manager as dm


def data_dir() -> str:
    return dm.get_data_dir()


def code_settings_path() -> str:
    return os.path.join(data_dir(), "code_settings.json")


def attachments_root() -> str:
    return os.path.join(data_dir(), "journal_attachments")
