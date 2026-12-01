"""
modules/theme.py
----------------
Design tokens: the app's fixed colours, named once.

Before this module the same handful of hex values (``#00FFFF``, ``#11151D``,
``#FF4B4B``...) were typed out in every file, so changing one meant a
search-and-replace across the project.  Import the name instead:

    from modules.theme import ACCENT, SURFACE

Only colours that do not depend on the user's glass theme live here.  The
glass card and sidebar colours follow the user's choice and come from
``modules.glass_theme``.  Translucent versions of a token are built with
``modules.color_utils.with_alpha`` (alpha FIRST).

Files that have not been moved over yet still hold their own copies; they
should migrate to these names as they are touched.
"""

from __future__ import annotations

import flet as ft

# ── Surfaces ─────────────────────────────────────────────────────────────────
BG_APP = "#0B0E14"          # window background when no wallpaper is set
SURFACE = "#11151D"         # settings panels, dialogs, the pill behind the timer
BORDER = "#243142"          # quiet 1px outline on inputs and dividers

# ── Brand and status ─────────────────────────────────────────────────────────
ACCENT = "#00FFFF"          # primary accent (cyan)
DANGER = "#FF4B4B"          # error text, destructive actions
DANGER_STRONG = "#FF1744"   # Pause button, "Food" category

# ── Text ─────────────────────────────────────────────────────────────────────
TEXT_MUTED = "#8E9AA6"      # secondary labels

# ── Glass ────────────────────────────────────────────────────────────────────
# The sidebar is the active glass card colour at this opacity, so text and
# icons on it stay readable whatever the card opacity slider is set to.
SIDEBAR_ALPHA = 0.90
SIDEBAR_FALLBACK = "rgba(17,21,29,0.90)"


def border_all(color: str, width: float = 1) -> ft.Border:
    """The same ``width`` border on all four sides."""
    side = ft.BorderSide(width, color)
    return ft.Border(top=side, right=side, bottom=side, left=side)
