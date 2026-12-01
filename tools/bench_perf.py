"""
Performance benchmark for FocusOS (patch 09).

Builds a synthetic year of data in a scratch folder (never your real data),
then times the pages and the data layer and counts how many times data.json
is fully parsed.

    python tools/bench_perf.py                # the audit's one-year profile
    python tools/bench_perf.py --days 90      # a smaller profile
    python tools/bench_perf.py --profile dashboard   # cProfile one page

Defaults match the audit: 365 days, 30 tasks, about 4 h of focus per day
(one focus_logs row per minute, the shape older versions wrote), 3 expenses
per day.
"""
import argparse
import asyncio
import cProfile
import io
import json
import os
import pstats
import random
import sys
import tempfile
import time
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

import data_manager as dm  # noqa: E402

CATEGORIES = ["Study", "Food", "Transport", "Other"]


def make_dataset(days=365, tasks=30, minutes_per_day=240, expenses_per_day=3, seed=7) -> dict:
    rng = random.Random(seed)
    data = dm._default_data()
    titles = [f"Task {i:02d}" for i in range(tasks)]
    data["tasks"] = [
        {"id": dm._new_id(), "title": t, "quadrant": rng.randint(1, 4),
         "completed": rng.random() < 0.4, "due_date": None}
        for t in titles
    ]
    today = date.today()
    for back in range(days):
        day = (today - timedelta(days=back)).isoformat()
        remaining = minutes_per_day + rng.randint(-60, 60)
        hour = rng.randint(7, 10)
        while remaining > 0 and hour < 23:
            task = rng.choice(titles)
            block = min(remaining, rng.choice([25, 25, 50]))
            for _ in range(block):
                data["focus_logs"].append({"date": day, "hour": hour, "duration": 1, "task": task})
            dm._add_to_distribution(data, day, hour, task, block)
            start = datetime.fromisoformat(f"{day}T{hour:02d}:00:00")
            data["focus_sessions"].append({
                "id": dm._new_id(), "task": task, "status": "completed",
                "start": start.isoformat(timespec="seconds"),
                "end": (start + timedelta(minutes=block)).isoformat(timespec="seconds"),
                "segments": [{"start": start.isoformat(timespec="seconds"), "seconds": block * 60}],
            })
            remaining -= block
            hour += 1
        for _ in range(expenses_per_day):
            data["expenses"].append({
                "id": dm._new_id(), "title": rng.choice(["Lunch", "Bus", "Books", "Snack"]),
                "amount": round(rng.uniform(20, 400), 2),
                "category": rng.choice(CATEGORIES), "date": day,
            })
    data["goals"]["monthly_expense_budget"] = 20000
    data["settings"] = {"profile_name": "Bench", "currency_symbol": "৳", "onboarding_complete": True}
    return data


class ParseCounter:
    """Counts full parses of data.json, however the data layer reads it."""

    def __init__(self):
        self.count = 0
        self._orig = dm._read_json

    def __enter__(self):
        def counted(path):
            if os.path.abspath(path) == os.path.abspath(dm.DATA_FILE):
                self.count += 1
            return self._orig(path)
        dm._read_json = counted
        return self

    def __exit__(self, *exc):
        dm._read_json = self._orig


def timed(label, fn, rows):
    with ParseCounter() as parses:
        start = time.perf_counter()
        result = fn()
        seconds = time.perf_counter() - start
    rows.append((label, seconds, parses.count))
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=365)
    parser.add_argument("--tasks", type=int, default=30)
    parser.add_argument("--profile", choices=["dashboard", "tasks", "expenses", "save", "pomodoro"])
    args = parser.parse_args()

    from ui_harness import run_page

    scratch = tempfile.mkdtemp(prefix="focusos-bench-")
    dm.set_data_dir(scratch)
    dm._PROJECT_DIR = scratch
    os.chdir(scratch)

    data = make_dataset(days=args.days, tasks=args.tasks)
    dm.save_data(data)
    size_mb = os.path.getsize(dm.DATA_FILE) / 1e6
    if hasattr(dm, "invalidate_cache"):
        dm.invalidate_cache()     # start cold, as the app does: the first read parses the file
    print(f"synthetic data: {args.days} days, {args.tasks} tasks, "
          f"{len(data['focus_logs']):,} focus rows, {len(data['expenses']):,} expenses, "
          f"data.json {size_mb:.1f} MB\n")

    rows = []

    async def scenario(session, page):
        from modules.dashboard import build_dashboard
        from modules.tasks import build_tasks
        from modules.expenses import build_expenses
        from modules.pomodoro.pomodoro import build_pomodoro
        from modules import color_palette

        def run(label, build, mount=True):
            def go():
                layout = build()
                if isinstance(layout, tuple):
                    layout = layout[0]
                if mount:
                    page.controls.clear()
                    page.add(layout)
                if hasattr(layout, "refresh"):
                    layout.refresh()
                color_palette.flush_color_assignments()
                return layout
            profiler = cProfile.Profile() if args.profile == label.split()[0].lower() else None
            if profiler:
                profiler.enable()
            result = timed(label, go, rows)
            if profiler:
                profiler.disable()
                out = io.StringIO()
                pstats.Stats(profiler, stream=out).sort_stats("cumulative").print_stats(25)
                print(out.getvalue())
            return result

        run("dashboard (first open)", lambda: build_dashboard(page))
        run("dashboard (open again)", lambda: build_dashboard(page))
        run("tasks (first open)", lambda: build_tasks(page))
        run("tasks (open again)", lambda: build_tasks(page))
        run("expenses (first open)", lambda: build_expenses(page))
        run("pomodoro (open)", lambda: build_pomodoro(page))

        timed("100 x get_settings()", lambda: [dm.get_settings() for _ in range(100)], rows)
        timed("100 x get_goals()", lambda: [dm.get_goals() for _ in range(100)], rows)

        def one_focus_save():
            d = dm.load_data()
            d["focus_logs"].append({"date": "2099-01-01", "hour": 1, "duration": 1, "task": "x"})
            dm.save_data(d)
            d["focus_logs"].pop()
            dm.save_data(d)
        profiler = cProfile.Profile() if args.profile == "save" else None
        if profiler:
            profiler.enable()
        timed("2 x load + save (one focused minute)", one_focus_save, rows)
        if profiler:
            profiler.disable()
            out = io.StringIO()
            pstats.Stats(profiler, stream=out).sort_stats("cumulative").print_stats(15)
            print(out.getvalue())

    run_page(scenario)

    async def tab_switches(session, page):
        """Real main(): switch tabs the way the sidebar does and time each switch."""
        import types
        import flet as ft
        from ui_harness import walk
        import main as app

        app.main(page)
        await asyncio.sleep(0.4)                       # startup builds the dashboard
        rail = next(n for n in walk(page) if isinstance(n, ft.NavigationRail))

        def switch(label, index):
            rail.selected_index = index
            with ParseCounter() as parses:
                start = time.perf_counter()
                rail.on_change(types.SimpleNamespace(control=rail))
                seconds = time.perf_counter() - start
            rows.append((label, seconds, parses.count))

        switch("tab: Dashboard -> Pomodoro", 1)
        switch("tab: Pomodoro -> Dashboard (nothing changed)", 0)
        switch("tab: Dashboard -> Tasks", 2)
        switch("tab: Tasks -> Pomodoro", 1)
        switch("tab: Pomodoro -> Tasks (nothing changed)", 2)
        dm.add_task("Bench task", 1)
        switch("tab: Tasks -> Dashboard (a task was added)", 0)

    run_page(tab_switches)

    width = max(len(label) for label, _, _ in rows)
    print(f"{'measure'.ljust(width)}  {'seconds':>8}  {'JSON parses':>11}")
    for label, seconds, parses in rows:
        print(f"{label.ljust(width)}  {seconds:8.3f}  {parses:11d}")
    print(f"\ndata.json after the run: {os.path.getsize(dm.DATA_FILE) / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
