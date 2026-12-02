import logging
import flet as ft
from datetime import datetime

import data_manager as dm
from .color_palette import (
    SWATCH_PALETTE,
    get_task_color,
    get_expense_color,
)
from .file_dialogs import pick_save_path, pick_open_file, pick_image
from .flet_compat import close_dialog, show_dialog, show_snackbar
from .glass_theme import (
    GLASS_THEMES,
    OPACITY_MAX,
    OPACITY_MIN,
    apply_saved_theme,
    clean_opacity,
    clean_theme_name,
    glass_colors,
    set_active_glass_theme,
)
from .theme import ACCENT, DANGER, SURFACE, border_all
from .pomodoro.controller import forget_logged_focus
from . import notify, review, sample_data

log = logging.getLogger("focusos")


# ── Shared swatch-picker factory ──────────────────────────────────────────────

def _make_swatch_row(
    current_color: str,
    on_pick,
    hex_field_ref,
) -> ft.Row:
    swatches = []
    for color in SWATCH_PALETTE:
        is_active = color.upper() == (current_color or "").upper()
        swatches.append(
            ft.Container(
                width=24,
                height=24,
                border_radius=4,
                bgcolor=color,
                border=ft.Border(
                    ft.BorderSide(2, "white" if is_active else "transparent"),
                    ft.BorderSide(2, "white" if is_active else "transparent"),
                    ft.BorderSide(2, "white" if is_active else "transparent"),
                    ft.BorderSide(2, "white" if is_active else "transparent"),
                ),
                tooltip=color,
                on_click=lambda e, c=color: _swatch_clicked(e, c, on_pick, hex_field_ref),
            )
        )
    return ft.Row(swatches, spacing=4, wrap=True)


def _swatch_clicked(e, color: str, on_pick, hex_field_ref):
    on_pick(color)
    if hex_field_ref.current:
        hex_field_ref.current.value = color
        hex_field_ref.current.update()


# ── Per-item color row ────────────────────────────────────────────────────────

def _make_color_row(
    label: str,
    current_color: str,
    on_save,
    name_key: str,
    page: ft.Page,
) -> ft.Container:
    hex_ref = ft.Ref[ft.TextField]()

    preview = ft.Container(
        width=18,
        height=18,
        border_radius=4,
        bgcolor=current_color,
    )

    def on_pick(hex_color: str):
        preview.bgcolor = hex_color
        preview.update()
        on_save(name_key, hex_color)

    def on_hex_submit(e):
        val = (hex_ref.current.value or "").strip()
        if len(val) in (6, 7):
            hex_color = val if val.startswith("#") else f"#{val}"
            on_pick(hex_color)

    swatch_row = _make_swatch_row(current_color, on_pick, hex_ref)

    hex_field = ft.TextField(
        ref=hex_ref,
        value=current_color,
        width=90,
        hint_text="#RRGGBB",
        max_length=7,
        on_submit=on_hex_submit,
        on_blur=on_hex_submit,
        text_size=12,
        content_padding=ft.Padding(left=8, top=6, right=8, bottom=6),
    )

    return ft.Container(
        content=ft.Column(
            [
                ft.Row(
                    [preview, ft.Text(label, size=13, expand=True)],
                    spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Row(
                    [swatch_row, hex_field],
                    spacing=12,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ],
            spacing=6,
        ),
        padding=ft.Padding(left=0, top=8, right=0, bottom=8),
    )


# ── Color-overrides section builder ──────────────────────────────────────────

def _build_color_overrides_section(page: ft.Page) -> ft.Container:
    data          = dm.load_data()
    task_titles   = [t["title"] for t in data.get("tasks", [])]
    categories    = data.get("categories", ["Study", "Food", "Transport", "Other"])
    task_ov       = dm.get_task_color_overrides()
    cat_ov        = dm.get_category_color_overrides()

    def save_task_color(name: str, hex_color: str):
        dm.set_task_color_override(name, hex_color)

    def save_cat_color(name: str, hex_color: str):
        dm.set_category_color_override(name, hex_color)

    task_rows = [
        _make_color_row(
            label=title,
            current_color=task_ov.get(title, get_task_color(title)),
            on_save=save_task_color,
            name_key=title,
            page=page,
        )
        for title in task_titles
    ] or [ft.Text("No tasks yet.", size=13, color="grey600")]

    cat_rows = [
        _make_color_row(
            label=cat,
            current_color=cat_ov.get(cat, get_expense_color(cat)),
            on_save=save_cat_color,
            name_key=cat,
            page=page,
        )
        for cat in categories
    ]

    return ft.Container(
        content=ft.Column(
            [
                ft.Text("Color overrides", size=16, weight=ft.FontWeight.W_600),
                ft.Text(
                    "Choose custom colors for focus tasks and expense categories. "
                    "Click a swatch or type a hex value.",
                    size=13,
                    color="grey600",
                ),
                ft.Divider(height=1, color="rgba(255,255,255,0.05)"),
                ft.Text("Focus tasks", size=14, weight=ft.FontWeight.W_500),
                *task_rows,
                ft.Divider(height=1, color="rgba(255,255,255,0.05)"),
                ft.Text("Expense categories", size=14, weight=ft.FontWeight.W_500),
                *cat_rows,
            ],
            spacing=6,
        ),
        bgcolor=SURFACE,
        border_radius=12,
        padding=20,
    )


# ── Glass theme section ───────────────────────────────────────────────────────

def _build_glass_theme_section(page: ft.Page) -> ft.Container:
    settings        = dm.get_settings()
    current_theme   = clean_theme_name(settings.get("glass_theme"))
    current_opacity = clean_opacity(settings.get("glass_opacity"))
    _state = {"theme": current_theme, "opacity": current_opacity}

    def _swatch() -> dict:
        return glass_colors(_state["theme"], _state["opacity"])

    preview_box = ft.Container(
        width=120,
        height=40,
        border_radius=8,
        bgcolor=_swatch()["card_bg"],
        blur=8,
        border=border_all(_swatch()["border"]),
        tooltip="Live preview",
    )

    opacity_label = ft.Text(
        f"Opacity: {current_opacity:.0%}",
        size=13,
        color="grey400",
    )

    def _refresh_preview():
        colors = _swatch()
        preview_box.bgcolor = colors["card_bg"]
        preview_box.border  = border_all(colors["border"])
        opacity_label.value = f"Opacity: {_state['opacity']:.0%}"
        try:
            preview_box.update()
            opacity_label.update()
        except RuntimeError:
            pass    # section not on screen yet

    def on_theme_change(e):
        _state["theme"] = clean_theme_name(e.control.value)
        dm.save_settings({"glass_theme": _state["theme"]})
        # Repaints the sidebar and any glass card that is on screen.
        set_active_glass_theme(_state["theme"], _state["opacity"])
        _refresh_preview()

    theme_dropdown = ft.Dropdown(
        label="Glass theme",
        value=current_theme,
        width=220,
        options=[ft.dropdown.Option(k) for k in GLASS_THEMES.keys()],
    )
    theme_dropdown.on_select = on_theme_change

    def on_opacity_change(e):
        # Fires all through a drag: show the result live, but leave the data
        # file alone until the slider is let go.
        _state["opacity"] = round(clean_opacity(e.control.value), 2)
        set_active_glass_theme(_state["theme"], _state["opacity"])
        _refresh_preview()

    def on_opacity_commit(e):
        dm.save_settings({"glass_opacity": _state["opacity"]})

    opacity_slider = ft.Slider(
        min=OPACITY_MIN,
        max=OPACITY_MAX,
        divisions=10,
        value=current_opacity,
        label="{value}",
        expand=True,
    )
    opacity_slider.on_change = on_opacity_change
    opacity_slider.on_change_end = on_opacity_commit

    return ft.Container(
        content=ft.Column(
            [
                ft.Text("Glass theme", size=16, weight=ft.FontWeight.W_600),
                ft.Text(
                    "Applies to all glass cards across the app. "
                    "Changes take effect immediately.",
                    size=13,
                    color="grey600",
                ),
                ft.Row(
                    [theme_dropdown, preview_box],
                    spacing=16,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Row(
                    [
                        ft.Text("Opacity", size=13, width=60),
                        opacity_slider,
                        opacity_label,
                    ],
                    spacing=10,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ],
            spacing=10,
        ),
        bgcolor=SURFACE,
        border_radius=12,
        padding=20,
    )


# ── Background / Wallpaper section ───────────────────────────────────────────

def _build_wallpaper_section(page: ft.Page) -> ft.Container:
    import os
    import shutil
    from .glass_theme import update_background_wallpaper

    WALLPAPER_DIR = os.path.join("assets", "wallpapers")

    PRESETS: list[tuple[str, str, str]] = [
        ("Forest",     "forest.jpg",     "#1B3A2D"),
        ("Mountains",  "mountains.jpg",  "#2C3E50"),
        ("Night City", "night_city.jpg", "#0D0D2B"),
        ("Ocean",      "ocean.jpg",      "#0A3560"),
    ]

    settings     = dm.get_settings()
    current_path = settings.get("background_image_path", "")

    status_text = ft.Text("", size=12, color="green400")

    current_label = ft.Text(
        os.path.basename(current_path) if current_path else "No wallpaper set",
        size=12,
        color="grey400",
        italic=not bool(current_path),
    )

    reset_btn = ft.TextButton(
        "Reset to Default",
        icon=ft.Icons.RESTORE_ROUNDED,
        visible=bool(current_path),
    )

    preset_tile_refs: list[ft.Ref] = [ft.Ref[ft.Container]() for _ in PRESETS]

    def _set_status(msg: str, ok: bool = True) -> None:
        status_text.value = msg
        status_text.color = "green400" if ok else "red400"
        try:
            status_text.update()
        except Exception:
            log.debug("_set_status: status_text.update() failed", exc_info=True)

    def _active_border() -> ft.Border:
        s = ft.BorderSide(2, "white")
        return ft.Border(s, s, s, s)

    def _inactive_border() -> ft.Border:
        s = ft.BorderSide(1, "rgba(255,255,255,0.15)")
        return ft.Border(s, s, s, s)

    def _refresh_ui(new_path: str) -> None:
        current_label.value  = os.path.basename(new_path) if new_path else "No wallpaper set"
        current_label.italic = not bool(new_path)
        try:
            current_label.update()
        except Exception:
            log.debug("_refresh_ui: current_label.update() failed", exc_info=True)

        reset_btn.visible = bool(new_path)
        try:
            reset_btn.update()
        except Exception:
            log.debug("_refresh_ui: reset_btn.update() failed", exc_info=True)

        for ref, (_, filename, _) in zip(preset_tile_refs, PRESETS):
            if ref.current is None:
                continue
            preset_full = os.path.join(WALLPAPER_DIR, filename)
            is_active   = bool(new_path) and (
                os.path.normpath(new_path) == os.path.normpath(preset_full)
            )
            ref.current.border = _active_border() if is_active else _inactive_border()
            try:
                ref.current.update()
            except Exception:
                log.debug("_refresh_ui: ref.current.update() failed", exc_info=True)

    def _apply_path(dest_path: str, label: str) -> None:
        dm.set_background_image_path(dest_path)
        try:
            update_background_wallpaper(dest_path)
        except Exception:
            log.warning("_apply_path: update_background_wallpaper() failed", exc_info=True)
        _refresh_ui(dest_path)
        _set_status(f"Wallpaper set to {label}", ok=True)

    def _make_preset_tile(
        label: str,
        filename: str,
        fallback_color: str,
        tile_ref: ft.Ref,
    ) -> ft.Container:
        preset_path = os.path.join(WALLPAPER_DIR, filename)
        file_exists = os.path.isfile(preset_path)

        is_active = bool(current_path) and (
            os.path.normpath(current_path) == os.path.normpath(preset_path)
        )

        if file_exists:
            inner = ft.Image(
                src=preset_path,
                width=110,
                height=70,
                fit=ft.BoxFit.COVER,
                border_radius=ft.BorderRadius(6, 6, 0, 0),
            )
        else:
            inner = ft.Container(
                width=110,
                height=70,
                bgcolor=fallback_color,
                border_radius=ft.BorderRadius(6, 6, 0, 0),
                content=ft.Icon(
                    ft.Icons.IMAGE_NOT_SUPPORTED_OUTLINED,
                    size=20,
                    color="rgba(255,255,255,0.3)",
                ),
                alignment=ft.Alignment(0, 0),
            )

        def on_preset_click(e, _path=preset_path, _label=label, _exists=file_exists):
            if not _exists:
                _set_status(f"{_label} image not found in assets/wallpapers/", ok=False)
                return
            _apply_path(_path, _label)

        return ft.Container(
            ref=tile_ref,
            width=110,
            border_radius=8,
            border=_active_border() if is_active else _inactive_border(),
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            on_click=on_preset_click,
            tooltip=label,
            content=ft.Column(
                [
                    inner,
                    ft.Container(
                        content=ft.Text(
                            label,
                            size=11,
                            text_align=ft.TextAlign.CENTER,
                            color="white",
                            weight=ft.FontWeight.W_500,
                        ),
                        bgcolor="rgba(0,0,0,0.55)",
                        padding=ft.Padding(left=4, top=3, right=4, bottom=3),
                        alignment=ft.Alignment(0, 0),
                        width=110,
                    ),
                ],
                spacing=0,
                tight=True,
            ),
        )

    preset_tiles = ft.Row(
        [
            _make_preset_tile(label, filename, color, ref)
            for (label, filename, color), ref in zip(PRESETS, preset_tile_refs)
        ],
        spacing=10,
        wrap=True,
    )

    def _on_image_picked(src_path: str | None) -> None:
        if not src_path:
            return
        try:
            os.makedirs(WALLPAPER_DIR, exist_ok=True)
        except OSError as exc:
            _set_status(f"Cannot create wallpaper folder: {exc}", ok=False)
            return

        filename  = os.path.basename(src_path)
        dest_path = os.path.join(WALLPAPER_DIR, filename)
        try:
            shutil.copy2(src_path, dest_path)
        except OSError as exc:
            _set_status(f"Copy failed: {exc}", ok=False)
            return

        _apply_path(dest_path, filename)

    def on_browse_click(e) -> None:
        pick_image(page, on_result=_on_image_picked)

    def on_reset_click(e) -> None:
        dm.clear_background_image_path()
        try:
            update_background_wallpaper("")
        except Exception:
            log.warning("on_reset_click: update_background_wallpaper() failed", exc_info=True)
        _refresh_ui("")
        _set_status("Background reset to default.", ok=True)

    reset_btn.on_click = on_reset_click

    return ft.Container(
        content=ft.Column(
            [
                ft.Text("Background", size=16, weight=ft.FontWeight.W_600),
                ft.Text(
                    "Pick a preset or upload your own image.",
                    size=13,
                    color="grey600",
                ),
                ft.Text("Presets", size=13, weight=ft.FontWeight.W_500, color="grey300"),
                preset_tiles,
                ft.Divider(height=1, color="rgba(255,255,255,0.06)"),
                ft.Text("Custom", size=13, weight=ft.FontWeight.W_500, color="grey300"),
                ft.Row(
                    [ft.Text("Active:", size=13, color="grey400"), current_label],
                    spacing=6,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Row(
                    [
                        ft.ElevatedButton(
                            "Browse…",
                            icon=ft.Icons.FOLDER_OPEN_ROUNDED,
                            on_click=on_browse_click,
                        ),
                        reset_btn,
                    ],
                    spacing=12,
                ),
                status_text,
            ],
            spacing=10,
        ),
        bgcolor=SURFACE,
        border_radius=12,
        padding=20,
    )


# ── Backup / Restore section ──────────────────────────────────────────────────

def _build_backup_restore_section(page: ft.Page) -> ft.Container:
    status_text = ft.Text("", size=13, color="green400")

    def _set_status(msg: str, ok: bool = True) -> None:
        status_text.value = msg
        status_text.color = "green400" if ok else "red400"
        try:
            status_text.update()
        except Exception:
            log.debug("_set_status: status_text.update() failed", exc_info=True)

    def _on_backup_result(dest_path: str | None) -> None:
        if not dest_path:
            return
        try:
            dm.backup_data(dest_path)
            _set_status(f"Backup saved to {dest_path}", ok=True)
        except OSError as exc:
            _set_status(f"Backup failed: {exc}", ok=False)

    def on_backup_click(e) -> None:
        suggested = f"focusos_backup_{datetime.now().strftime('%Y-%m-%d')}.json"
        pick_save_path(
            page,
            on_result=_on_backup_result,
            suggested_name=suggested,
            allowed_extensions=["json"],
        )

    def _on_zip_result(dest_path: str | None) -> None:
        if not dest_path:
            return
        if not dest_path.lower().endswith(".zip"):
            dest_path += ".zip"
        try:
            count = dm.export_zip(dest_path)
            _set_status(f"Exported {count} files (data, journal attachments and saved code output) "
                        f"to {dest_path}", ok=True)
        except OSError as exc:
            _set_status(f"Export failed: {exc}", ok=False)

    def on_zip_click(e) -> None:
        suggested = f"focusos_export_{datetime.now().strftime('%Y-%m-%d')}.zip"
        pick_save_path(
            page,
            on_result=_on_zip_result,
            suggested_name=suggested,
            allowed_extensions=["zip"],
        )

    def _do_restore(src_path: str) -> None:
        ok, reason = dm.restore_data(src_path)
        if ok:
            apply_saved_theme()     # the backup may carry another glass theme
            _set_status("Data restored successfully. Restart the app to see changes.", ok=True)
        else:
            _set_status(f"Restore failed: {reason}", ok=False)

    def _show_confirm_dialog(src_path: str) -> None:
        def on_confirm(e):
            close_dialog(page, dlg)
            _do_restore(src_path)

        def on_cancel(e):
            close_dialog(page, dlg)
            _set_status("Restore cancelled.", ok=True)

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Overwrite current data?"),
            content=ft.Text(
                "Restoring will replace all your current tasks, expenses, and "
                "focus logs with the contents of the selected file. "
                "This cannot be undone.",
                size=13,
            ),
            actions=[
                ft.TextButton("Cancel", on_click=on_cancel),
                ft.FilledButton(
                    "Restore",
                    on_click=on_confirm,
                    style=ft.ButtonStyle(bgcolor=ft.Colors.RED_700),
                ),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        show_dialog(page, dlg)

    def _on_restore_result(src_path: str | None) -> None:
        if not src_path:
            return
        ok, reason = dm.validate_backup(src_path)
        if not ok:
            _set_status(f"Invalid backup file: {reason}", ok=False)
            return
        _show_confirm_dialog(src_path)

    def on_restore_click(e) -> None:
        pick_open_file(
            page,
            on_result=_on_restore_result,
            allowed_extensions=["json", "zip", "db"],
        )

    return ft.Container(
        content=ft.Column(
            [
                ft.Text("Backup & Restore", size=16, weight=ft.FontWeight.W_600),
                ft.Text(
                    "Save a copy of your data as a JSON file, or export everything "
                    "(your data plus journal attachments and saved code output) as one "
                    ".zip. Restore replaces your data with a backup (a .json or .zip "
                    "file, or a database from the backups folder). FocusOS also keeps a daily backup of "
                    f"the last {dm.SNAPSHOT_KEEP} days and restores it automatically "
                    "if the database is ever damaged.",
                    size=13,
                    color="grey600",
                ),
                ft.Row(
                    [
                        ft.Icon(ft.Icons.FOLDER_ROUNDED, size=16, color="grey500"),
                        ft.Text(dm.get_data_dir(), size=12, color="grey400",
                                selectable=True, expand=True),
                        ft.TextButton(
                            "Open folder",
                            icon=ft.Icons.OPEN_IN_NEW_ROUNDED,
                            on_click=lambda e: dm.open_data_folder(),
                        ),
                    ],
                    spacing=6,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Row(
                    [
                        ft.ElevatedButton(
                            "Backup Data",
                            icon=ft.Icons.DOWNLOAD_ROUNDED,
                            on_click=on_backup_click,
                        ),
                        ft.ElevatedButton(
                            "Export everything (.zip)",
                            icon=ft.Icons.FOLDER_ZIP_ROUNDED,
                            on_click=on_zip_click,
                        ),
                        ft.ElevatedButton(
                            "Restore Data",
                            icon=ft.Icons.UPLOAD_ROUNDED,
                            on_click=on_restore_click,
                        ),
                    ],
                    spacing=12,
                    wrap=True,
                ),
                status_text,
            ],
            spacing=10,
        ),
        bgcolor=SURFACE,
        border_radius=12,
        padding=20,
    )


# ── Reports and sample data ───────────────────────────────────────────────────

def _build_reports_section(page: ft.Page) -> ft.Container:
    status_text = ft.Text("", size=13, color="green400")

    def _set_status(msg: str, ok: bool = True) -> None:
        status_text.value = msg
        status_text.color = "green400" if ok else "red400"
        try:
            status_text.update()
        except RuntimeError:        # not on screen (yet)
            log.debug("reports status not mounted", exc_info=True)

    def on_period_select(e) -> None:
        _set_status("")             # the old message belonged to the previous choice

    period_dropdown = ft.Dropdown(
        label="Period",
        value="this_week",
        width=170,
        options=[ft.dropdown.Option(key, label) for key, label in review.PERIODS.items()],
        on_select=on_period_select,
    )

    def _on_review_path(path: str | None) -> None:
        if not path:
            return
        if not path.lower().endswith(".md"):
            path += ".md"
        try:
            review.export_review(period_dropdown.value or "this_week", path)
            _set_status(f"Review saved to {path}", ok=True)
        except OSError as exc:
            _set_status(f"Could not save the review: {exc}", ok=False)

    def on_review_click(e) -> None:
        key = period_dropdown.value or "this_week"
        start, _ = review.period_bounds(key)
        pick_save_path(
            page,
            on_result=_on_review_path,
            suggested_name=f"focusos_review_{start.isoformat()}.md",
            allowed_extensions=["md"],
        )

    def on_load_sample(e) -> None:
        added = sample_data.load_sample_data()
        _set_status(f"Added {added} example records. Remove them any time with the button next to this one."
                    if added else "The example data is already there.", ok=True)

    def on_remove_sample(e) -> None:
        removed = sample_data.remove_sample_data()
        _set_status(f"Removed {removed} example records. Your own data was not touched."
                    if removed else "There is no example data to remove.", ok=True)

    return ft.Container(
        content=ft.Column(
            [
                ft.Text("Reports & example data", size=16, weight=ft.FontWeight.W_600),
                ft.Text(
                    "Save a written review of a week or a month (focus time, finished tasks, "
                    "spending, journal) as a Markdown file. Or fill the app with a small "
                    "example profile to see how it looks; removing it never touches your own records.",
                    size=13, color="grey600",
                ),
                ft.Row(
                    [
                        period_dropdown,
                        ft.ElevatedButton("Export review", icon=ft.Icons.ARTICLE_ROUNDED,
                                          on_click=on_review_click),
                    ],
                    spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Row(
                    [
                        ft.OutlinedButton("Load example data", icon=ft.Icons.AUTO_AWESOME_ROUNDED,
                                          on_click=on_load_sample),
                        ft.OutlinedButton("Remove example data", icon=ft.Icons.CLEANING_SERVICES_ROUNDED,
                                          on_click=on_remove_sample),
                    ],
                    spacing=12, wrap=True,
                ),
                status_text,
            ],
            spacing=10,
        ),
        bgcolor=SURFACE,
        border_radius=12,
        padding=20,
    )


# ── Main entry-point ──────────────────────────────────────────────────────────

def build_settings(page: ft.Page):
    """Settings view — profile, pomodoro defaults, color overrides, and more."""

    settings = dm.get_settings()

    def save_profile_name(e):
        dm.save_settings({"profile_name": name_field.value.strip()})

    def save_currency_symbol(e):
        val = (currency_field.value or "").strip()
        dm.save_settings({"currency_symbol": val if val else "৳"})

    name_field = ft.TextField(
        label="Display name",
        hint_text="e.g. Alex",
        value=settings.get("profile_name", ""),
        width=320,
        on_change=save_profile_name,
        on_blur=save_profile_name,
    )

    currency_field = ft.TextField(
        label="Currency symbol",
        hint_text="৳",
        value=settings.get("currency_symbol", "৳"),
        width=90,
        max_length=3,
        on_change=save_currency_symbol,
        on_blur=save_currency_symbol,
    )

    profile_section = ft.Container(
        content=ft.Column(
            [
                ft.Text("Profile", size=16, weight=ft.FontWeight.W_600),
                ft.Text(
                    "Used for the dashboard greeting and currency labels.",
                    size=13,
                    color="grey600",
                ),
                ft.Row([name_field, currency_field], spacing=12),
            ],
            spacing=8,
        ),
        bgcolor=SURFACE,
        border_radius=12,
        padding=20,
    )

    # ── Goals ─────────────────────────────────────────────────────────────────

    goals = dm.get_goals()

    def _field_error(field: ft.TextField, message: str | None) -> None:
        field.error_text = message
        try:
            field.update()
        except RuntimeError:        # not on screen (yet)
            log.debug("goal field not mounted", exc_info=True)

    def save_daily_goal(e):
        raw = (goal_field.value or "").strip()
        try:
            minutes = int(raw) if raw else 120
        except ValueError:
            _field_error(goal_field, "Whole minutes, for example 120")
            return
        if not 1 <= minutes <= 1440:
            _field_error(goal_field, "Between 1 and 1440 minutes")
            return
        _field_error(goal_field, None)
        dm.save_goals({"daily_focus_minutes": minutes})

    def save_monthly_budget(e):
        raw = (budget_field.value or "").strip()
        try:
            amount = dm.parse_amount(raw) if raw and raw not in ("0", "0.0", "0.00") else 0
        except ValueError as exc:
            _field_error(budget_field, str(exc))
            return
        _field_error(budget_field, None)
        dm.save_goals({"monthly_expense_budget": amount})

    goal_field = ft.TextField(
        label="Daily focus goal (minutes)",
        value=str(goals.get("daily_focus_minutes", 120)),
        width=200,
        keyboard_type=ft.KeyboardType.NUMBER,
        on_change=save_daily_goal,
        on_blur=save_daily_goal,
    )

    current_budget = goals.get("monthly_expense_budget") or 0
    budget_field = ft.TextField(
        label="Monthly budget",
        hint_text="0 = none",
        value=dm.format_amount(current_budget) if current_budget else "",
        width=200,
        keyboard_type=ft.KeyboardType.NUMBER,
        on_submit=save_monthly_budget,
        on_blur=save_monthly_budget,
    )

    goals_section = ft.Container(
        content=ft.Column(
            [
                ft.Text("Goals", size=16, weight=ft.FontWeight.W_600),
                ft.Text(
                    "Drives the dashboard streak calendar, the goal pie chart, "
                    "and the daily streak counter.",
                    size=13,
                    color="grey600",
                ),
                goal_field,
                ft.Text(
                    "Monthly spending budget. FocusOS warns you when an expense takes you "
                    "past 80% and past 100% of it. Leave it empty or 0 for no overall budget "
                    "(per-category budgets are set on the Expenses page).",
                    size=13,
                    color="grey600",
                ),
                budget_field,
            ],
            spacing=8,
        ),
        bgcolor=SURFACE,
        border_radius=12,
        padding=20,
    )

    # ── Notifications ──────────────────────────────────────────────────────────
    notif_settings = dm.get_settings()
    notif_desktop_switch = ft.Switch(
        value=notif_settings.get("notify_desktop", True),
        active_color=ACCENT,
        inactive_thumb_color="rgba(255,255,255,0.4)",
        on_change=lambda e: dm.save_settings({"notify_desktop": e.control.value}),
    )
    notif_sound_switch = ft.Switch(
        value=notif_settings.get("notify_sound", True),
        active_color=ACCENT,
        inactive_thumb_color="rgba(255,255,255,0.4)",
        on_change=lambda e: dm.save_settings({"notify_sound": e.control.value}),
    )
    def send_test_notification(e):
        notify.notify("FocusOS", "Notifications are working.", sound=True)
        show_snackbar(page, "Test sent. Nothing appeared? Check the two switches above "
                            "and your system's notification settings.", duration=5000)

    notifications_section = ft.Container(
        content=ft.Column([
            ft.Text("Notifications", size=16, weight=ft.FontWeight.W_600),
            ft.Text("Control when and how FocusOS alerts you.",
                    size=13, color="grey600"),
            ft.Row([
                ft.Text("Desktop notifications (Pomodoro)", size=13, expand=True),
                notif_desktop_switch,
            ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
            ft.Row([
                ft.Text("Sound alerts (Pomodoro break/end)", size=13, expand=True),
                notif_sound_switch,
            ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
            ft.Row([
                ft.OutlinedButton("Send a test", icon=ft.Icons.NOTIFICATIONS_ACTIVE_ROUNDED,
                                  on_click=send_test_notification),
            ]),
        ], spacing=10),
        bgcolor=SURFACE, border_radius=12, padding=20,
    )

    # ── Appearance ─────────────────────────────────────────────────────────────
    appearance_settings = dm.get_settings()
    compact_switch = ft.Switch(
        value=appearance_settings.get("compact_task_view", False),
        active_color=ACCENT,
        inactive_thumb_color="rgba(255,255,255,0.4)",
        on_change=lambda e: dm.save_settings({"compact_task_view": e.control.value}),
        tooltip="Shows tasks in a denser single-line format",
    )
    show_quotes_switch = ft.Switch(
        value=appearance_settings.get("show_dashboard_quote", True),
        active_color=ACCENT,
        inactive_thumb_color="rgba(255,255,255,0.4)",
        on_change=lambda e: dm.save_settings({"show_dashboard_quote": e.control.value}),
    )
    appearance_section = ft.Container(
        content=ft.Column([
            ft.Text("Appearance", size=16, weight=ft.FontWeight.W_600),
            ft.Text("Visual preferences across the app.",
                    size=13, color="grey600"),
            ft.Row([
                ft.Text("Compact task list view", size=13, expand=True),
                compact_switch,
            ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
            ft.Row([
                ft.Text("Show motivational quote on dashboard", size=13, expand=True),
                show_quotes_switch,
            ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
        ], spacing=10),
        bgcolor=SURFACE, border_radius=12, padding=20,
    )

    # ── Pomodoro defaults ─────────────────────────────────────────────────────

    default_durations = settings.get("default_durations", {})

    def save_default_durations(e):
        try:
            focus_val    = float(focus_default_field.value)    if focus_default_field.value    else 150
            sprint_val   = float(sprint_default_field.value)   if sprint_default_field.value   else 25
            short_val    = float(short_default_field.value)    if short_default_field.value    else 5
            long_val     = float(long_default_field.value)     if long_default_field.value     else 15
            interval_val = int(interval_default_field.value)   if interval_default_field.value else 3
        except ValueError:
            return
        dm.save_settings({
            "default_durations": {
                "focus":    focus_val,
                "sprint":   sprint_val,
                "short":    short_val,
                "long":     long_val,
                "interval": interval_val,
            }
        })

    focus_default_field = ft.TextField(
        label="Total (Min)",
        value=str(default_durations.get("focus", 150)),
        width=110,
        on_change=save_default_durations,
        on_blur=save_default_durations,
    )
    sprint_default_field = ft.TextField(
        label="Sprint (Min)",
        value=str(default_durations.get("sprint", 25)),
        width=110,
        on_change=save_default_durations,
        on_blur=save_default_durations,
    )
    short_default_field = ft.TextField(
        label="Short break (Min)",
        value=str(default_durations.get("short", 5)),
        width=110,
        on_change=save_default_durations,
        on_blur=save_default_durations,
    )
    long_default_field = ft.TextField(
        label="Long break (Min)",
        value=str(default_durations.get("long", 15)),
        width=110,
        on_change=save_default_durations,
        on_blur=save_default_durations,
    )
    interval_default_field = ft.TextField(
        label="Interval",
        value=str(default_durations.get("interval", 3)),
        width=110,
        on_change=save_default_durations,
        on_blur=save_default_durations,
    )

    pomodoro_defaults_section = ft.Container(
        content=ft.Column(
            [
                ft.Text("Pomodoro defaults", size=16, weight=ft.FontWeight.W_600),
                ft.Text(
                    "Starting values for the Pomodoro timer. Total is the focus time for a "
                    "whole session; it is split into sprints.",
                    size=13,
                    color="grey600",
                ),
                ft.Row(
                    [
                        focus_default_field,
                        sprint_default_field,
                        short_default_field,
                        long_default_field,
                        interval_default_field,
                    ],
                    spacing=12,
                ),
            ],
            spacing=8,
        ),
        bgcolor=SURFACE,
        border_radius=12,
        padding=20,
    )

    # ── Data & Privacy ─────────────────────────────────────────────────────────
    def _do_clear_focus_logs() -> None:
        data = dm.load_data()
        data["focus_logs"] = []
        data["focus_sessions"] = []
        data["hourly_task_distribution"] = {}
        dm.save_data(data)
        forget_logged_focus()   # a sprint in progress must not bring them back
        show_snackbar(page, "Focus logs cleared.")

    def clear_focus_logs(e):
        def on_confirm(_):
            close_dialog(page, dlg)
            _do_clear_focus_logs()

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Clear all focus logs?"),
            content=ft.Text(
                "This permanently deletes your recorded focus time, so the "
                "dashboard, streaks and badges start from zero. Tasks, "
                "expenses and journal entries are not affected. "
                "This cannot be undone.",
                size=13,
            ),
            actions=[
                ft.TextButton("Cancel", on_click=lambda _: close_dialog(page, dlg)),
                ft.FilledButton(
                    "Clear logs",
                    on_click=on_confirm,
                    style=ft.ButtonStyle(bgcolor=ft.Colors.RED_700),
                ),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        show_dialog(page, dlg)

    data_section = ft.Container(
        content=ft.Column([
            ft.Text("Data & Privacy", size=16, weight=ft.FontWeight.W_600),
            ft.Text("Manage your stored data. These actions cannot be undone.",
                    size=13, color="grey600"),
            ft.Row([
                ft.OutlinedButton(
                    "Clear all focus logs",
                    icon=ft.Icons.DELETE_SWEEP_ROUNDED,
                    style=ft.ButtonStyle(
                        color=DANGER,
                        side=ft.BorderSide(1, "#40FF4B4B"),
                        shape=ft.RoundedRectangleBorder(radius=8),
                    ),
                    on_click=clear_focus_logs,
                ),
            ]),
        ], spacing=10),
        bgcolor=SURFACE, border_radius=12, padding=20,
    )

    color_overrides_section = _build_color_overrides_section(page)
    backup_restore_section  = _build_backup_restore_section(page)
    glass_theme_section     = _build_glass_theme_section(page)
    wallpaper_section       = _build_wallpaper_section(page)

    header = ft.Column(
        [
            ft.Text("Settings", size=28, weight=ft.FontWeight.BOLD),
            ft.Text("Configure FocusOS to your liking.", size=14, color="grey400"),
        ],
        spacing=4,
    )

    reports_section = _build_reports_section(page)

    return ft.ListView(
        controls=[
            header,
            ft.Divider(height=1, color="rgba(255,255,255,0.05)"),
            profile_section,
            goals_section,
            notifications_section,
            appearance_section,
            pomodoro_defaults_section,
            glass_theme_section,
            wallpaper_section,
            backup_restore_section,
            color_overrides_section,
            reports_section,
            data_section,
        ],
        spacing=20,
        expand=True,
        padding=ft.Padding(left=0, top=0, right=16, bottom=20),
    )