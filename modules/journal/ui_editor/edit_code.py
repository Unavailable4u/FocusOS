"""
modules/journal/editor/edit_code.py
────────────────────────────────────
Edit-mode renderer for code blocks.

Handles the language dropdown, run button, output widget, and the
dynamic settings button that reflects the currently selected language.

Public API
──────────
_render_code_edit(block, page, st, mark_dirty, rebuild) -> ft.Control
"""
from __future__ import annotations
import os
import tempfile

import flet as ft

from .constants import BORDER, BG_CARD2, TEXT_DIM, CODE_LANGUAGES
from .code_runner import _run_code, is_runnable, get_python_path, get_custom_runners
from .utils import _get_settings_label, _open_python_path_dialog
from .code_output_store import save_output, load_saved_output


def _render_code_edit(
    block:      dict,
    page:       ft.Page,
    st:         dict,
    mark_dirty,
    rebuild,
) -> ft.Control:
    """
    Build the content editor for a code block.

    Parameters
    ----------
    block      : dict    — block schema dict (mutated on change)
    page       : ft.Page
    st         : dict    — editor state (unused directly, passed for completeness)
    mark_dirty : fn()    — called whenever content changes
    rebuild    : fn()    — full body rebuild (called after settings save)
    """
    bid  = block["id"]
    meta = block.setdefault("meta", {})
    lang = meta.get("language", "python")

    # Mutable dict so closures always see the current language.
    lang_state = {"lang": lang}

    def _on_text_change(e):
        block["content"] = e.control.value or ""
        mark_dirty()

    lang_dd = ft.Dropdown(
        value=lang,
        options=[ft.dropdown.Option(l) for l in CODE_LANGUAGES],
        border_color=BORDER, bgcolor=BG_CARD2, color="white",
        text_size=11, width=120, height=34,
        content_padding=ft.Padding(8, 0, 0, 0),
    )

    code_field = ft.TextField(
        value=block.get("content", ""),
        multiline=True, min_lines=4, max_lines=999,
        expand=True,
        border_color=BORDER, focused_border_color="#A9DC76",
        bgcolor="#0D1117", color="#A9DC76",
        text_size=13, border_radius=8,
        content_padding=ft.Padding(12, 10, 12, 10),
        on_change=_on_text_change,
    )

    # ── Run button & output ───────────────────────────────────────────────────

    run_state: dict = {
        "output":    "",
        "has_plot":  False,
        "plot_path": "",
        "ran":       False,
    }

    _saved = load_saved_output(bid)
    if _saved is not None:
        run_state["output"]    = _saved["output"]
        run_state["has_plot"]  = _saved["has_plot"]
        run_state["plot_path"] = _saved["plot_path"]
        run_state["ran"]       = True

    def _build_output_widget() -> ft.Container:
        if not run_state["ran"]:
            return ft.Container(key=f"out_{bid}")
        items: list[ft.Control] = [
            ft.Text("Output:", size=10, color=TEXT_DIM),
            ft.Text(
                run_state["output"],
                size=12, color="#A9DC76",
                selectable=True,
            ),
        ]
        if run_state["has_plot"] and os.path.isfile(run_state["plot_path"]):
            items.append(ft.Image(
                src=run_state["plot_path"],
                fit="contain", border_radius=6,
                height=300,
            ))
        return ft.Container(
            key=f"out_{bid}",
            content=ft.Column(items, spacing=6),
            bgcolor="#0a1a0a", border_radius=6, padding=10,
            border=ft.Border(
                top=ft.BorderSide(1, "#3069F0AE"),
                right=ft.BorderSide(1, "#3069F0AE"),
                bottom=ft.BorderSide(1, "#3069F0AE"),
                left=ft.BorderSide(1, "#3069F0AE"),
            ),
        )

    output_col = ft.Column([_build_output_widget()], spacing=0)

    def _run_clicked(e):
        plot_path = tempfile.mktemp(suffix=".png")
        out, has_plot = _run_code(
            block.get("content", ""),
            meta.get("language", "python"),
            plot_path,
        )
        save_output(bid, out, plot_path if has_plot else None)
        _saved = load_saved_output(bid)
        run_state["output"]    = _saved["output"] if _saved else out
        run_state["has_plot"]  = _saved["has_plot"] if _saved else False
        run_state["plot_path"] = _saved["plot_path"] if _saved else ""
        run_state["ran"]       = True
        output_col.controls = [_build_output_widget()]
        try:
            output_col.update()
        except Exception:
            pass

    run_btn = ft.ElevatedButton(
        "▶ Run",
        bgcolor="#1B5E20", color="#69F0AE",
        style=ft.ButtonStyle(
            shape=ft.RoundedRectangleBorder(radius=6),
            padding=ft.Padding(10, 4, 10, 4),
        ),
        on_click=_run_clicked,
        visible=is_runnable(lang),
    )

    # ── Settings button ───────────────────────────────────────────────────────

    settings_label = ft.Text(
        _get_settings_label(lang_state["lang"]),
        size=11, color=TEXT_DIM,
    )

    def _open_settings(e):
        _open_python_path_dialog(page, rebuild, lang_state["lang"])

    settings_btn = ft.TextButton(
        content=ft.Row([
            ft.Icon(ft.Icons.SETTINGS_ROUNDED, size=13, color=TEXT_DIM),
            settings_label,
        ], spacing=4, tight=True),
        tooltip="Configure interpreter path",
        style=ft.ButtonStyle(padding=ft.Padding(4, 2, 4, 2)),
        on_click=_open_settings,
    )

    # ── Language dropdown change ──────────────────────────────────────────────

    def _lang_changed(e):
        new_lang = e.control.value
        block["meta"].update({"language": new_lang})
        mark_dirty()
        lang_state["lang"] = new_lang
        run_btn.visible = is_runnable(new_lang)
        settings_label.value = _get_settings_label(new_lang)
        run_btn.update()
        try:
            settings_label.update()
        except Exception:
            pass

    lang_dd.on_select = _lang_changed

    return ft.Column([
        ft.Row(
            [lang_dd, run_btn, ft.Container(expand=True), settings_btn],
            spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        code_field,
        output_col,
    ], spacing=6)