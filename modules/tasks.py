import logging
import flet as ft
import sys
import os
from datetime import datetime

try:
    import data_manager as dm
except ModuleNotFoundError:
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import data_manager as dm

from modules import notify, task_rules
from modules.glass_theme import create_glass_card
from modules.file_dialogs import pick_save_path   # ← P4-T2
from modules.flet_compat import show_snackbar, show_undo_snackbar
from modules.date_picker import pick_date

log = logging.getLogger("focusos")


def check_overdue_tasks_and_notify() -> int:
    """
    Tells the user (desktop notification, if enabled in Settings) how many open
    tasks are past their due date. Returns that number; 0 means nothing was shown.
    """
    try:
        tasks = dm.load_data().get("tasks", [])
    except Exception:  # noqa: BLE001
        log.warning("Could not read the tasks for the overdue check", exc_info=True)
        return 0

    overdue = [t for t in tasks if isinstance(t, dict) and task_rules.is_overdue(t)]
    if not overdue:
        return 0

    count = len(overdue)
    if count == 1:
        message = f'"{overdue[0].get("title", "Untitled Task")}" is overdue.'
    else:
        message = f"{count} tasks are overdue. Check your priority matrix."
    notify.notify("Overdue tasks", message)
    return count


def build_tasks(page: ft.Page, initial_query: str = None, on_focus_task=None):
    editing_task_id = -1
    expanded_comments = {}
    search_query = (initial_query or "").strip().lower()
    view_mode = "all"                                   # "all" or "today"
    compact_list = bool(dm.get_settings().get("compact_task_view", False))

    QUADRANT_CONFIGS = {
        1: {"label": "Urgent & Important", "color": "#FF4B4B"},
        2: {"label": "Important, Not Urgent", "color": "#66FCF1"},
        3: {"label": "Urgent, Not Important", "color": "#FF9800"},
        4: {"label": "Backlog / Eliminate", "color": "#95A5A6"}
    }

    def get_task_invested_time(task_title):
        # One pass over the history per change to the data, not one per task.
        return int(dm.get_focus_minutes_by_task().get(task_title, 0))

    def format_total_time(total_minutes):
        if total_minutes == 0:
            return "0m"
        hours = total_minutes // 60
        mins = total_minutes % 60
        if hours > 0:
            return f"{hours}h {mins}m" if mins > 0 else f"{hours}h"
        return f"{mins}m"

    def export_tasks_csv(e):
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        suggested = f"focusos_tasks_{timestamp}.csv"

        def on_save_result(path: str | None) -> None:
            if not path:
                return
            if not path.lower().endswith(".csv"):
                path += ".csv"
            ok = dm.export_tasks_csv(path)
            if ok:
                msg = f"Exported {len(dm.load_data().get('tasks', []))} task(s) → {path}"
                color = "#81C784"
            else:
                msg = f"Export failed — could not write to {path}"
                color = "#FF4B4B"
            show_snackbar(page, msg, bgcolor=color, duration=4000)

        pick_save_path(
            page,
            on_result=on_save_result,
            suggested_name=suggested,
            allowed_extensions=["csv"],
        )

    def add_task_clicked(e):
        nonlocal editing_task_id
        title = (task_input.value or "").strip()
        if not title:
            task_input.error_text = "Give the task a title"
            page.update()
            return
        task_input.error_text = None

        quadrant = int(quadrant_dropdown.value if quadrant_dropdown.value else 1)
        comment_text = comment_input.value.strip() if comment_input.value else ""
        due_date_text = due_date_display.value.strip() if due_date_display.value else ""
        due_date_value = due_date_text if due_date_text else None
        repeat_value = repeat_dropdown.value if repeat_dropdown.value in task_rules.REPEAT_RULES else ""

        if editing_task_id == -1:
            dm.add_task(title, quadrant, due_date=due_date_value,
                        comment=comment_text or None, repeat=repeat_value)
        else:
            dm.update_task(editing_task_id, title=title, quadrant=quadrant, comment=comment_text,
                           due_date=due_date_value or "", repeat=repeat_value)
            editing_task_id = -1
            submit_btn.content = "Add to Matrix"
            submit_btn.icon = ft.Icons.ADD_ROUNDED

        task_input.value = ""
        comment_input.value = ""
        due_date_display.value = ""
        repeat_dropdown.value = "none"
        refresh_matrix_boards(is_initial_load=False)

    def make_task_tile(task, config, compact_view=False):
        task_id = task["id"]
        task_title = task.get("title", "Untitled Task")
        has_comment = "comment" in task and task["comment"]
        invested_mins = get_task_invested_time(task_title)
        due_date_str = task.get("due_date")
        today_str = datetime.now().strftime("%Y-%m-%d")
        is_overdue = bool(due_date_str) and not task["completed"] and due_date_str < today_str

        if compact_view:
            status_label = f"{invested_mins}m" if invested_mins > 0 else ""
        else:
            if task["completed"]:
                status_label = f"Completed ({invested_mins}m)"
            elif invested_mins > 0:
                status_label = f"Ongoing ({invested_mins}m)"
            else:
                status_label = "Not Started"
            if due_date_str:
                status_label = f"{status_label} • Due {due_date_str}" if status_label else f"Due {due_date_str}"
            if task.get("repeat") in task_rules.REPEAT_RULES:
                status_label = f"{status_label} • ↻ {task_rules.REPEAT_LABELS[task['repeat']].lower()}"

        def make_edit_handler(t_id=task_id, title=task_title, quad=task.get("quadrant", 1), comm=task.get("comment", ""), due=task.get("due_date", ""), rep=task.get("repeat")):
            def handle(e):
                nonlocal editing_task_id
                editing_task_id = t_id
                task_input.value = title
                task_input.error_text = None
                quadrant_dropdown.value = str(quad)
                comment_input.value = comm
                due_date_display.value = due if due else ""
                repeat_dropdown.value = rep if rep in task_rules.REPEAT_RULES else "none"
                submit_btn.content = "Save Modifications"
                submit_btn.icon = ft.Icons.EDIT_ROUNDED
                page.update()
            return handle

        def make_delete_handler(t_id=task_id, label=task_title):
            def handle(e):
                nonlocal editing_task_id
                removed = dm.remove_task(t_id)
                if removed is None:
                    return
                record, position = removed
                if editing_task_id == t_id:
                    editing_task_id = -1
                    submit_btn.content = "Add to Matrix"
                    submit_btn.icon = ft.Icons.ADD_ROUNDED
                refresh_matrix_boards(is_initial_load=False)

                def undo():
                    if dm.restore_task(record, position):
                        refresh_matrix_boards(is_initial_load=False)

                show_undo_snackbar(page, f'Deleted "{label}"', undo)
            return handle

        def make_toggle_handler(t_id=task_id):
            def handle(e):
                dm.toggle_task_completion(t_id)
                refresh_matrix_boards(is_initial_load=False)
            return handle

        def make_comment_handler(t_id=task_id):
            def handle(e):
                expanded_comments[t_id] = not expanded_comments.get(t_id, False)
                refresh_matrix_boards(is_initial_load=False)
            return handle

        bulletin_icon = ft.IconButton(
            icon=ft.Icons.CHECK_CIRCLE_ROUNDED if task["completed"] else ft.Icons.RADIO_BUTTON_UNCHECKED_ROUNDED,
            icon_color="#81C784" if task["completed"] else config["color"],
            icon_size=16,
            on_click=make_toggle_handler()
        )

        def handle_focus_click(e, title=task_title):
            if on_focus_task is not None:
                on_focus_task(title)

        focus_btn = ft.IconButton(
            ft.Icons.TIMER_ROUNDED,
            icon_color="#00FFFF",
            icon_size=16,
            tooltip="Focus on this task",
            visible=(on_focus_task is not None) and (not task["completed"]),
            on_click=handle_focus_click,
        )

        trailing_controls = ft.Row([
            ft.IconButton(ft.Icons.COMMENT_ROUNDED, icon_size=16, icon_color="#45A29E" if not task["completed"] else "rgba(255,255,255,0.1)", on_click=make_comment_handler()) if has_comment and not compact_view else ft.Container(),
            focus_btn,
            ft.IconButton(ft.Icons.EDIT_OUTLINED, icon_size=16, icon_color="#45A29E", on_click=make_edit_handler()),
            ft.IconButton(ft.Icons.DELETE_OUTLINE_ROUNDED, icon_size=16, icon_color="#FF4B4B", on_click=make_delete_handler()),
        ], spacing=0, alignment=ft.MainAxisAlignment.END, width=(136 if (has_comment and not compact_view) else (106 if not compact_view else 86)) if (on_focus_task is not None) else (110 if (has_comment and not compact_view) else (80 if not compact_view else 60)))

        text_decor = ft.TextDecoration.LINE_THROUGH if (task["completed"] and not compact_view) else None

        title_row_controls = [
            ft.Text(
                task_title, 
                size=13 if compact_view else 14, 
                color="grey500" if task["completed"] else ("#FF4B4B" if is_overdue else "#FFFFFF"),
                style=ft.TextStyle(decoration=text_decor),
                expand=True
            )
        ]
        if is_overdue:
            title_row_controls.append(
                ft.Container(
                    content=ft.Text("⚠ Overdue", size=9, weight=ft.FontWeight.BOLD, color="#FF4B4B"),
                    padding=ft.Padding(left=6, right=6, top=1, bottom=1),
                    bgcolor="rgba(255,75,75,0.12)",
                    border_radius=4
                )
            )

        task_details = ft.Row([
            ft.Column([
                ft.Row(title_row_controls, spacing=6, expand=True),
                ft.Text(status_label, size=10 if compact_view else 11, color="grey600" if task["completed"] else "#8E9AA6") if status_label else ft.Container()
            ], spacing=1, expand=True),
            trailing_controls
        ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN, expand=True)

        core_item_row = ft.Row([bulletin_icon, task_details], alignment=ft.MainAxisAlignment.START, expand=True)

        if has_comment and expanded_comments.get(task_id, False) and not compact_view:
            return ft.Column([
                core_item_row,
                ft.Container(
                    content=ft.Text(task["comment"], size=12, color="#8E9AA6", italic=True),
                    padding=ft.Padding(top=0, right=10, bottom=6, left=44)
                ),
                ft.Divider(height=1, color="rgba(255,255,255,0.03)")
            ], spacing=2)
        
        return ft.Column([core_item_row, ft.Divider(height=1, color="rgba(255,255,255,0.03)")], spacing=0)

    def visible_tasks():
        """The tasks the page shows: all of them, narrowed by the search box and the Today view."""
        tasks = [t for t in dm.load_data().get("tasks", []) if isinstance(t, dict)]
        if view_mode == "today":
            wanted = {id(t) for t in task_rules.today_tasks(tasks, dm.get_focus_minutes_by_task())}
            tasks = [t for t in tasks if id(t) in wanted]
        if search_query:
            tasks = [t for t in tasks if search_query in t.get("title", "").lower()]
        return tasks

    def build_priority_block(quad_num, config):
        quad_tasks = [t for t in visible_tasks() if t.get("quadrant") == quad_num]

        if not quad_tasks:
            return ft.Container()

        total_minutes = 0
        item_rows = []
        for task in quad_tasks:
            total_minutes += get_task_invested_time(task.get("title", ""))
            item_rows.append(make_task_tile(task, config, compact_view=compact_list))

        readable_time = format_total_time(total_minutes)

        content = ft.Column([
                ft.Container(height=3, bgcolor=config["color"], border_radius=ft.BorderRadius(top_left=8, top_right=8, bottom_left=0, bottom_right=0)),
                ft.Row([
                    ft.Row([
                        ft.Icon(ft.Icons.LABEL_IMPORTANT_ROUNDED, color=config["color"], size=18),
                        ft.Text(config["label"], size=14, weight=ft.FontWeight.BOLD, color=config["color"]),
                    ]),
                    ft.Text(f"Total: {len(quad_tasks)} ({readable_time})", size=11, color="grey500")
                ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                ft.Divider(height=8, color="#1F2833"),
                ft.Column(controls=item_rows, spacing=4)
            ])
        return create_glass_card(content, theme_name=None)

    def build_compact_status_block(title_text, filter_type, accent_color):
        tasks = visible_tasks()

        filtered_items = []
        total_minutes = 0
        
        for task in tasks:
            invested = get_task_invested_time(task.get("title", ""))
            quad_num = task.get("quadrant", 1)
            config = QUADRANT_CONFIGS.get(quad_num, QUADRANT_CONFIGS[1])
            
            is_match = False
            if filter_type == "completed" and task["completed"]:
                is_match = True
            elif filter_type == "ongoing" and not task["completed"] and invested > 0:
                is_match = True
            elif filter_type == "not_started" and not task["completed"] and invested == 0:
                is_match = True

            if is_match:
                total_minutes += invested
                filtered_items.append(make_task_tile(task, config, compact_view=True))

        if not filtered_items:
            return ft.Container()

        readable_time = format_total_time(total_minutes)

        content = ft.Column([
                ft.Container(height=3, bgcolor=accent_color, border_radius=ft.BorderRadius(top_left=8, top_right=8, bottom_left=0, bottom_right=0)),
                ft.Row([
                    ft.Icon(ft.Icons.GRID_VIEW_ROUNDED, color=accent_color, size=16),
                    ft.Text(f"{title_text} ({len(filtered_items)}) : {readable_time}", size=14, weight=ft.FontWeight.BOLD, color=accent_color),
                ], spacing=8),
                ft.Divider(height=8, color="#1F2833"),
                ft.Column(controls=filtered_items, spacing=2)
            ])
        return create_glass_card(content, theme_name=None)

    def refresh_matrix_boards(is_initial_load=True):
        left_blocks = []
        for q_num in [1, 2, 3, 4]:
            block = build_priority_block(q_num, QUADRANT_CONFIGS[q_num])
            if not isinstance(block, ft.Container) or block.content:
                left_blocks.append(block)
        
        if not left_blocks:
            empty_text = ("Nothing is due or in progress today." if view_mode == "today"
                          else "No active records inside priority matrix.")
            left_pane.content = ft.Container(content=ft.Text(empty_text, color="grey500", italic=True), alignment=ft.alignment.Alignment(0,0))
        else:
            left_pane.content = ft.Column(controls=left_blocks, spacing=12, scroll=ft.ScrollMode.ADAPTIVE)

        right_blocks = [
            build_compact_status_block("Not Started Status Logs", "not_started", "#95A5A6"),
            build_compact_status_block("Ongoing Work Processes", "ongoing", "#66FCF1"),
            build_compact_status_block("Completed Tasks Ledger", "completed", "#81C784")
        ]
        right_blocks = [b for b in right_blocks if b.content]
        
        if not right_blocks:
            right_pane.content = ft.Container(content=ft.Text("No records log distributions.", color="grey500", italic=True), alignment=ft.alignment.Alignment(0,0))
        else:
            right_pane.content = ft.Column(controls=right_blocks, spacing=12, scroll=ft.ScrollMode.ADAPTIVE)

        if not is_initial_load:
            page.update()

    def handle_search_change(e):
        nonlocal search_query
        search_query = (search_field.value or "").strip().lower()
        refresh_matrix_boards(is_initial_load=False)

    search_field = ft.TextField(
        label="Search tasks...", label_style=ft.TextStyle(color="#45A29E"),
        border_color="#243142", prefix_icon=ft.Icons.SEARCH_ROUNDED, width=240,
        value=initial_query or "",
        on_change=handle_search_change
    )

    task_input = ft.TextField(label="Create New Task Objective...", label_style=ft.TextStyle(color="#45A29E"), border_color="#243142", expand=True)
    comment_input = ft.TextField(label="Add Optional Comment / Note...", label_style=ft.TextStyle(color="#45A29E"), border_color="#243142", width=260)
    quadrant_dropdown = ft.Dropdown(
        label="Assign Priority Quadrant", label_style=ft.TextStyle(color="#45A29E"), border_color="#243142", value="1",
        options=[
            ft.dropdown.Option("1", "Q1: Urgent & Important"), ft.dropdown.Option("2", "Q2: Important, Not Urgent"),
            ft.dropdown.Option("3", "Q3: Urgent, Not Important"), ft.dropdown.Option("4", "Q4: Backlog / Eliminate"),
        ], width=240
    )

    def view_changed(e):
        nonlocal view_mode
        selected = list(e.control.selected or ["all"])
        view_mode = selected[0] if selected else "all"
        refresh_matrix_boards(is_initial_load=False)

    view_toggle = ft.SegmentedButton(
        segments=[ft.Segment(value="all", label="All tasks"), ft.Segment(value="today", label="Today")],
        selected=["all"],
        allow_empty_selection=False,
        on_change=view_changed,
    )

    repeat_dropdown = ft.Dropdown(
        label="Repeat", label_style=ft.TextStyle(color="#45A29E"), border_color="#243142", value="none",
        options=[ft.dropdown.Option("none", "Does not repeat")]
                + [ft.dropdown.Option(k, v) for k, v in task_rules.REPEAT_LABELS.items()],
        width=170,
        on_select=lambda e: None,
        tooltip="A repeating task creates its next copy when you finish it",
    )

    def _set_due_date(day):
        due_date_display.value = day.strftime("%Y-%m-%d")
        page.update()

    def open_due_date_picker(e):
        try:
            current = datetime.strptime(due_date_display.value, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            current = None
        pick_date(page, _set_due_date, current=current, help_text="Due date")

    def clear_due_date(e):
        due_date_display.value = ""
        page.update()

    due_date_display = ft.TextField(
        label="Due Date (optional)", label_style=ft.TextStyle(color="#45A29E"),
        border_color="#243142", width=150, read_only=True, value=""
    )

    due_date_picker_row = ft.Row([
        due_date_display,
        ft.IconButton(ft.Icons.CALENDAR_MONTH_ROUNDED, icon_color="#45A29E", tooltip="Pick due date", on_click=open_due_date_picker),
        ft.IconButton(ft.Icons.CLOSE_ROUNDED, icon_color="#8E9AA6", icon_size=16, tooltip="Clear due date", on_click=clear_due_date),
    ], spacing=0)

    submit_btn = ft.FilledButton("Add to Matrix", icon=ft.Icons.ADD_ROUNDED, style=ft.ButtonStyle(bgcolor="#1F2833", color="#66FCF1"), on_click=add_task_clicked)
    export_btn = ft.IconButton(ft.Icons.DOWNLOAD_ROUNDED, icon_color="#45A29E", tooltip="Export tasks to CSV", on_click=export_tasks_csv)

    left_pane = ft.Container(expand=True, padding=2)
    right_pane = ft.Container(width=420, padding=2)

    refresh_matrix_boards(is_initial_load=True)

    dual_view_matrix = ft.Row([
        left_pane,
        ft.VerticalDivider(width=20, thickness=1, color="rgba(255,255,255,0.05)"),
        right_pane
    ], expand=True)

    return ft.Column([
        ft.Row([
            ft.Text("Itemized Matrix Priority Ledger Summary", size=22, weight=ft.FontWeight.W_600, color="#45A29E"),
            ft.Row([search_field, export_btn], spacing=10),
        ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
        ft.Row([task_input, comment_input, submit_btn], spacing=10),
        ft.Row([quadrant_dropdown, due_date_picker_row, repeat_dropdown, ft.Container(expand=True), view_toggle],
               spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ft.Divider(height=15, color="#243142"),
        dual_view_matrix
    ], expand=True)