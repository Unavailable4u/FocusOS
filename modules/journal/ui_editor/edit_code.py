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
import logging
import os
from dataclasses import dataclass
from typing import Callable

import flet as ft

from .constants import BORDER, BG_CARD2, TEXT_DIM, CODE_LANGUAGES
from .code_runner import CodeRun, RunResult, is_runnable
from .utils import _get_settings_label, _open_python_path_dialog
from .code_output_store import save_output, load_saved_output

log = logging.getLogger("focusos.journal")

_RUN_COLORS = ("#1B5E20", "#69F0AE")      # idle:    Run  (background, text)
_STOP_COLORS = ("#7F1D1D", "#FFB4AB")     # running: Stop (background, text)


@dataclass
class _Live:
    """A run in flight.  ``on_finish`` always points at the editor on screen."""
    run: CodeRun
    on_finish: Callable[[str], None]


# block id -> its run.  Module level so that rebuilding the editor (collapse,
# move, add a block...) while code is running re-attaches to the same run
# instead of offering a second ▶ Run.
_running: dict[str, _Live] = {}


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
            return ft.Container()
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

    live_now = _running.get(bid)

    spinner = ft.ProgressRing(
        width=14, height=14, stroke_width=2, color=_RUN_COLORS[1],
        visible=live_now is not None,
    )

    def _set_running_ui(running: bool) -> None:
        bg, fg = _STOP_COLORS if running else _RUN_COLORS
        run_btn.content = "■ Stop" if running else "▶ Run"
        run_btn.bgcolor, run_btn.color = bg, fg
        run_btn.disabled = False
        spinner.visible = running
        for control in (run_btn, spinner):
            try:
                control.update()
            except Exception:      # not on screen: the editor was rebuilt
                log.debug("_set_running_ui: control.update() failed", exc_info=True)

    def _show_result(fallback_text: str) -> None:
        """Show what the last run saved.  Called on the UI loop when a run ends."""
        _saved = load_saved_output(bid)
        run_state["output"]    = _saved["output"] if _saved else fallback_text
        run_state["has_plot"]  = _saved["has_plot"] if _saved else False
        run_state["plot_path"] = _saved["plot_path"] if _saved else ""
        run_state["ran"]       = True
        output_col.controls = [_build_output_widget()]
        try:
            output_col.update()
        except Exception:
            log.debug("_show_result: output_col.update() failed", exc_info=True)
        _set_running_ui(False)

    async def _drive(live: _Live) -> None:
        """Run on the page's loop; the process itself runs on a worker thread."""
        try:
            result = await live.run.execute()
        except Exception as ex:  # noqa: BLE001 - always end in a visible state
            log.exception("Code block run failed")
            result = RunResult(f"Error: {ex}", "error")
        try:
            save_output(bid, result.output, result.plot_path if result.has_plot else None)
        finally:
            result.cleanup()
            if _running.get(bid) is live:
                del _running[bid]
        try:
            live.on_finish(result.output)
        except Exception:
            log.debug("Could not show the run result", exc_info=True)

    def _run_clicked(e):
        live = _running.get(bid)
        if live is not None:                       # second click = Stop
            run_btn.disabled = True                # until the process is gone
            try:
                run_btn.update()
            except Exception:
                log.debug("_run_clicked: run_btn.update() failed", exc_info=True)
            live.run.stop()
            return
        live = _Live(
            CodeRun(block.get("content", ""), meta.get("language", "python")),
            _show_result,
        )
        _running[bid] = live
        _set_running_ui(True)
        page.run_task(_drive, live)

    run_btn = ft.ElevatedButton(
        "■ Stop" if live_now else "▶ Run",
        bgcolor=(_STOP_COLORS if live_now else _RUN_COLORS)[0],
        color=(_STOP_COLORS if live_now else _RUN_COLORS)[1],
        style=ft.ButtonStyle(
            shape=ft.RoundedRectangleBorder(radius=6),
            padding=ft.Padding(10, 4, 10, 4),
        ),
        on_click=_run_clicked,
        visible=is_runnable(lang),
    )
    if live_now is not None:
        live_now.on_finish = _show_result          # the finished run reports here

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
            log.debug("_lang_changed: settings_label.update() failed", exc_info=True)

    lang_dd.on_select = _lang_changed

    return ft.Column([
        ft.Row(
            [lang_dd, run_btn, spinner, ft.Container(expand=True), settings_btn],
            spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        code_field,
        output_col,
    ], spacing=6)