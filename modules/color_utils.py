"""
modules/color_utils.py
----------------------
Colour helpers.

Flet reads an 8-digit hex colour as ``#AARRGGBB`` (alpha FIRST).  The app was
written as if it were ``#RRGGBBAA``, so ``f"{ACCENT}22"`` (meant: cyan at 13 %)
became alpha 0x00, R 0xFF, G 0xFF, B 0x22: an opaque yellow-green.
Build translucent colours with ``with_alpha`` so the order is right.
"""

from __future__ import annotations


def with_alpha(color: str, alpha: int) -> str:
    """
    ``with_alpha("#00FFFF", 0x40)`` -> ``"#4000FFFF"``.

    ``color`` is ``#RRGGBB``; ``alpha`` is 0 (invisible) to 255 (solid).  A
    colour that already has an alpha part is replaced, not stacked.
    """
    if not isinstance(color, str) or not color.startswith("#"):
        raise ValueError(f"expected a #RRGGBB colour, got {color!r}")
    digits = color[1:]
    if len(digits) == 8:
        digits = digits[2:]          # drop an existing AA
    if len(digits) != 6:
        raise ValueError(f"expected a #RRGGBB colour, got {color!r}")
    int(digits, 16)                  # ValueError on non-hex
    if not 0 <= alpha <= 255:
        raise ValueError(f"alpha must be 0-255, got {alpha!r}")
    return f"#{alpha:02X}{digits.upper()}"
