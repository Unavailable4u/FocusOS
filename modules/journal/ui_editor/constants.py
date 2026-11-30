"""
modules/journal/editor/constants.py
────────────────────────────────────
Shared constants, file-type helpers, the lightweight markdown-to-spans
parser, and the word-count helper used across the editor sub-package.

Import order rule: this module has NO intra-package imports so every other
editor module can safely import from it.
"""
from __future__ import annotations
import os
import re as _re
import flet as ft

# ── Colour palette ────────────────────────────────────────────────────────────
BG_PAGE  = "#0B0E14"
BG_CARD  = "#111722"
BG_CARD2 = "#151B25"
ACCENT   = "#00FFFF"
BORDER   = "rgba(255,255,255,0.08)"
TEXT_DIM = "#8E9AA6"

# ── Block metadata ────────────────────────────────────────────────────────────
BLOCK_TYPES = ["text", "markdown", "code", "attachment"]

BLOCK_ICONS: dict[str, str] = {
    "text":       ft.Icons.TEXT_FIELDS_ROUNDED,
    "markdown":   ft.Icons.CODE_ROUNDED,
    "code":       ft.Icons.TERMINAL_ROUNDED,
    "attachment": ft.Icons.ATTACH_FILE_ROUNDED,
}

BLOCK_LABELS: dict[str, str] = {
    "text":       "Text",
    "markdown":   "Markdown",
    "code":       "Code",
    "attachment": "Attachment",
}

CODE_LANGUAGES = [
    "python", "javascript", "bash", "json", "html", "css", "sql", "other",
]

# ── File-type detection ───────────────────────────────────────────────────────
FILE_TYPE_EXTENSIONS: dict[str, set[str]] = {
    "image":    {"jpg", "jpeg", "png", "gif", "webp", "bmp", "svg"},
    "video":    {"mp4", "mov", "avi", "mkv", "webm"},
    "audio":    {"mp3", "wav", "ogg", "flac", "m4a"},
    "pdf":      {"pdf"},
    "document": {"docx", "xlsx", "pptx", "txt", "csv"},
    "archive":  {"zip", "rar", "7z", "tar", "gz"},
}

FILE_TYPE_DISPLAY_NAMES: dict[str, str] = {
    "image":    "Image",
    "video":    "Video",
    "audio":    "Audio",
    "pdf":      "PDF",
    "document": "Document",
    "archive":  "Archive",
    "other":    "File",
}


def _detect_file_type(path: str) -> str:
    """Return a category string for *path*'s extension, or 'other'."""
    ext = os.path.splitext(path or "")[1].lower().lstrip(".")
    for ftype, exts in FILE_TYPE_EXTENSIONS.items():
        if ext in exts:
            return ftype
    return "other"


def _file_type_label(path: str) -> str:
    """Return a human-readable 'Image (.jpg)' style label for *path*."""
    ext   = os.path.splitext(path or "")[1].lower().lstrip(".")
    ftype = _detect_file_type(path)
    name  = FILE_TYPE_DISPLAY_NAMES.get(ftype, "File")
    return f"{name} (.{ext})" if ext else name


def _word_count_label(text: str) -> str:
    """Return e.g. '42 words · 198 chars' for the given plain text string."""
    words = len(text.split()) if text and text.strip() else 0
    chars = len(text)
    return f"{words} words · {chars} chars"


# ── Lightweight markdown → Flet TextSpan parser ───────────────────────────────
_MD_TOKEN_RE = _re.compile(
    r"(\*\*.+?\*\*"           # **bold**
    r"|\*.+?\*"               # *italic*
    r"|==.+?=="               # ==highlight==
    r"|`.+?`"                 # `code`
    r"|<u>.+?</u>"            # <u>underline</u>
    r"|<size=\d+>.+?</size>"  # <size=N>sized text</size>
    r")",
    flags=_re.DOTALL,
)

_SIZE_TAG_RE = _re.compile(r"^<size=(\d+)>(.*)</size>$", flags=_re.DOTALL)


def _parse_markdown_spans(text: str, base_size: int = 14) -> list[ft.TextSpan]:
    """
    Parse a small subset of markdown inline syntax and return a list of
    ft.TextSpan objects suitable for use in ft.Text(spans=…).

    Supported tokens:
        **bold**, *italic*, ==highlight==, `inline-code`,
        <u>underline</u>, <size=N>sized text</size>
    Everything else is emitted as a plain TextSpan.
    """
    if not text:
        return [ft.TextSpan("")]

    spans: list[ft.TextSpan] = []
    pos = 0
    for m in _MD_TOKEN_RE.finditer(text):
        start, end = m.span()
        if start > pos:
            spans.append(ft.TextSpan(text[pos:start]))
        token = m.group(0)

        if token.startswith("**") and token.endswith("**"):
            inner = token[2:-2]
            spans.append(ft.TextSpan(
                inner,
                style=ft.TextStyle(
                    weight=ft.FontWeight.BOLD, size=base_size, color="white"
                ),
            ))
        elif token.startswith("==") and token.endswith("=="):
            inner = token[2:-2]
            spans.append(ft.TextSpan(
                inner,
                style=ft.TextStyle(size=base_size, color="black", bgcolor="#FFD740"),
            ))
        elif token.startswith("`") and token.endswith("`"):
            inner = token[1:-1]
            spans.append(ft.TextSpan(
                inner,
                style=ft.TextStyle(size=base_size - 1, color="#A9DC76"),
            ))
        elif token.startswith("*") and token.endswith("*"):
            inner = token[1:-1]
            spans.append(ft.TextSpan(
                inner,
                style=ft.TextStyle(italic=True, size=base_size, color="white"),
            ))
        elif token.startswith("<u>") and token.endswith("</u>"):
            inner = token[3:-4]
            spans.append(ft.TextSpan(
                inner,
                style=ft.TextStyle(
                    decoration=ft.TextDecoration.UNDERLINE,
                    decoration_color="white",
                    size=base_size,
                    color="white",
                ),
            ))
        else:
            size_m = _SIZE_TAG_RE.match(token)
            if size_m:
                sz    = int(size_m.group(1))
                inner = size_m.group(2)
                spans.append(ft.TextSpan(
                    inner,
                    style=ft.TextStyle(size=sz, color="white"),
                ))
            else:
                spans.append(ft.TextSpan(token))

        pos = end

    if pos < len(text):
        spans.append(ft.TextSpan(text[pos:]))

    return spans or [ft.TextSpan("")]