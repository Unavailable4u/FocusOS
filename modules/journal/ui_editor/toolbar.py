"""
modules/journal/editor/toolbar.py
──────────────────────────────────
Formatting toolbar and outline panel for the journal entry editor.

Stateless widgets — they receive all required state and callbacks as
parameters so they can be reconstructed on every rebuild.

_build_format_toolbar(st, text_fields, page)
    Font-size picker + inline-markdown snippet buttons.
    Only rendered in edit mode.
"""
from __future__ import annotations
import flet as ft

from .constants import ACCENT, BORDER, BG_CARD2, TEXT_DIM


def _build_format_toolbar(
    st:          dict,
    text_fields: dict[str, ft.TextField],
    page:        ft.Page,
) -> ft.Control:
    """
    Return the markdown-formatting toolbar, or an empty Container when not in
    edit mode.

    Parameters
    ----------
    st          : dict  — editor state dict (edit_mode, font_size, active_bid)
    text_fields : dict  — {block_id: ft.TextField} used to locate the focused field
    page        : ft.Page  — (unused currently, kept for future clipboard ops)
    """
    if not st.get("edit_mode"):
        return ft.Container()

    font_size_dd = ft.Dropdown(
        value=str(st.get("font_size", 14)),
        options=[
            ft.dropdown.Option(str(s))
            for s in [10, 12, 13, 14, 16, 18, 20, 24]
        ],
        border_color=BORDER,
        bgcolor=BG_CARD2,
        color="white",
        text_size=11,
        width=90,
        height=34,
        content_padding=ft.Padding(8, 0, 8, 0),
        tooltip="Font size",
    )

    # ── Shared helper: resolve active tf + block ──────────────────────────────

    def _get_active() -> tuple[ft.TextField | None, dict | None]:
        """Return (tf, block_dict) for the currently active block, or (None, None)."""
        bid = st.get("active_bid")
        if not bid:
            return None, None
        tf = text_fields.get(bid)
        entry = st.get("entry", {})
        for b in entry.get("blocks", []):
            if b["id"] == bid:
                return tf, b
        return tf, None

    def _commit(tf: ft.TextField, b: dict, new_value: str) -> None:
        """Write *new_value* into both the block dict and the live TextField."""
        b["content"] = new_value
        mark_dirty = st.get("_mark_dirty")
        if mark_dirty:
            mark_dirty()
        if tf is not None:
            try:
                tf.value = new_value
                tf.update()
                return
            except RuntimeError:
                pass  # control frozen mid-rebuild, fall through to full rebuild
        rebuild = st.get("_rebuild")
        if rebuild:
            rebuild()

    # ── Selection helpers ─────────────────────────────────────────────────────

    def _selection_range(tf: ft.TextField, text: str) -> tuple[int, int]:
        """
        Return (start, end) indices of the current selection in *tf*.

        ft.TextField.selection is a ft.TextSelection with .start / .end.
        Both are -1 when there is no selection or the field has never been
        focused.  We clamp to valid string indices and normalise so start ≤ end.

        Some Flet versions don't expose `.selection` at all, or expose it in a
        form that raises on attribute access — in that case we treat it as
        "no selection" and fall back to inserting at the end of the text.
        """
        n = len(text)
        try:
            sel = getattr(tf, "selection", None) if tf is not None else None
        except Exception:
            sel = None

        if sel is None:
            return n, n   # no tf / no selection support → append at end

        try:
            s = getattr(sel, "start", -1)
            e = getattr(sel, "end", -1)
        except Exception:
            return n, n

        s = s if isinstance(s, int) else -1
        e = e if isinstance(e, int) else -1

        if s < 0 or e < 0 or s == e:
            # No real selection — use cursor position (start) as insert point,
            # falling back to end-of-string.
            cursor = max(s, e)
            cursor = cursor if 0 <= cursor <= n else n
            return cursor, cursor
        s, e = sorted((s, e))
        return max(0, min(s, n)), max(0, min(e, n))

    # ── Wrap / insert ─────────────────────────────────────────────────────────

    def _apply_wrap(prefix: str, suffix: str, placeholder: str) -> None:
        """
        If text is selected in the active field: wrap it with prefix/suffix.
        If cursor only: insert  prefix + placeholder + suffix  at cursor.
        """
        tf, b = _get_active()
        if b is None:
            return
        text  = b.get("content") or ""
        s, e  = _selection_range(tf, text)

        if s == e:
            # Cursor-only → insert placeholder
            snippet   = prefix + placeholder + suffix
            new_value = text[:s] + snippet + text[s:]
        else:
            # Wrap the selection
            new_value = text[:s] + prefix + text[s:e] + suffix + text[e:]

        _commit(tf, b, new_value)

    def _apply_font_size(new_size: int) -> None:
        """
        If text is selected: wrap it with the Flet-style size span tag.
        If cursor-only: just update st["font_size"] and rebuild as before
        so all text fields pick up the new size.

        Tag format:  <size=16>selected text</size>
        (Your _parse_markdown_spans can be extended to handle this tag;
        for now the raw tag is inserted so the renderer can pick it up.)
        """
        tf, b = _get_active()
        if b is not None and tf is not None:
            text = b.get("content") or ""
            s, e = _selection_range(tf, text)
            if s < e:
                # Wrap only the selection with a size tag
                new_value = (
                    text[:s]
                    + f"<size={new_size}>"
                    + text[s:e]
                    + "</size>"
                    + text[e:]
                )
                _commit(tf, b, new_value)
                return  # don't rebuild — the lightweight update already ran

        # No selection → behave like the original: set global font size + rebuild
        st["font_size"] = new_size
        rebuild = st.get("_rebuild")
        if rebuild:
            rebuild()

    # ── Font-size dropdown ────────────────────────────────────────────────────

    def _font_changed(e):
        try:
            size = int(e.control.value or 14)
        except ValueError:
            size = 14
        _apply_font_size(size)

    font_size_dd.on_change = _font_changed

    # ── Format buttons ────────────────────────────────────────────────────────

    def _btn(
        label:       str,
        tooltip:     str,
        prefix:      str,
        suffix:      str,
        placeholder: str,
        color:       str = "white",
    ) -> ft.TextButton:
        return ft.TextButton(
            label,
            style=ft.ButtonStyle(color=color),
            tooltip=tooltip,
            on_click=lambda e, p=prefix, s=suffix, ph=placeholder: _apply_wrap(p, s, ph),
        )

    return ft.Container(
        content=ft.Row([
            ft.Text("Format:", size=11, color=TEXT_DIM),
            font_size_dd,
            ft.VerticalDivider(width=1, color=BORDER),
            _btn("B",  "Bold — wraps selection or inserts **bold text**",
                 "**", "**", "bold text"),
            _btn("I",  "Italic — wraps selection or inserts *italic text*",
                 "*",  "*",  "italic text"),
            _btn("U̲",  "Underline — wraps selection or inserts <u>…</u>",
                 "<u>", "</u>", "underline"),
            _btn("H",  "Highlight — wraps selection or inserts ==highlight==",
                 "==", "==", "highlight", color="#FFD740"),
            ft.VerticalDivider(width=1, color=BORDER),
            ft.Text(
                "Tip: select text then click B / I / H, or pick a size to wrap it",
                size=10, color="rgba(255,255,255,0.2)",
            ),
        ], spacing=6, scroll=ft.ScrollMode.AUTO),
        bgcolor=BG_CARD2,
        border_radius=8,
        padding=ft.Padding(10, 6, 10, 6),
        border=ft.Border(
            top=ft.BorderSide(1, BORDER),
            right=ft.BorderSide(1, BORDER),
            bottom=ft.BorderSide(1, BORDER),
            left=ft.BorderSide(1, BORDER),
        ),
    )


# ── Outline panel ─────────────────────────────────────────────────────────────

_TYPE_ICONS: dict[str, str] = {
    "text":       "¶",
    "markdown":   "M↓",
    "code":       "</>",
    "attachment": "📎",
}


def _build_outline_panel(
    blocks:       list[dict],
    on_click_fn:  callable,
) -> ft.Control:
    """
    Return a fixed-width panel listing every block as a clickable anchor.

    Parameters
    ----------
    blocks      : list[dict]  — the entry's blocks list
    on_click_fn : callable    — fn(index: int) — scrolls the body to that block
    """
    items: list[ft.Control] = []
    for i, block in enumerate(blocks):
        btype   = block.get("type", "text")
        content = block.get("content", "")
        preview = (content[:28].replace("\n", " ") if content else "(empty)")
        if len(content) > 28:
            preview += "…"
        icon = _TYPE_ICONS.get(btype, "•")

        items.append(ft.Container(
            content=ft.Row([
                ft.Text(icon, size=9, color=ACCENT, width=22),
                ft.Text(
                    preview, size=10, color=TEXT_DIM,
                    overflow=ft.TextOverflow.ELLIPSIS,
                    expand=True,
                ),
            ], spacing=4),
            bgcolor="rgba(255,255,255,0.03)",
            border_radius=5,
            padding=ft.Padding(6, 4, 6, 4),
            margin=ft.Margin(0, 1, 0, 1),
            ink=True,
            tooltip=f"Block {i + 1}: {btype}",
            on_click=lambda e, idx=i: on_click_fn(idx),
        ))

    return ft.Container(
        content=ft.Column([
            ft.Row(
                [
                    ft.Text(
                        "Outline", size=11,
                        weight=ft.FontWeight.W_600, color=TEXT_DIM,
                    ),
                    ft.Text(
                        f"{len(blocks)} blocks",
                        size=10, color="rgba(255,255,255,0.2)",
                    ),
                ],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            ),
            ft.Divider(height=8, color=BORDER),
            ft.Column(
                items, spacing=0,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            ),
        ], spacing=6, expand=True),
        width=170,
        bgcolor=BG_CARD2,
        border_radius=10,
        padding=10,
        border=ft.Border(
            top=ft.BorderSide(1, BORDER),
            right=ft.BorderSide(1, BORDER),
            bottom=ft.BorderSide(1, BORDER),
            left=ft.BorderSide(1, BORDER),
        ),
    )