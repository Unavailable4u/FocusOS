import calendar
import math
from datetime import date, datetime, timedelta
import data_manager as dm

DATE_FMT = "%Y-%m-%d"

# A day counts towards the streak when focus reaches the daily goal. If no
# usable goal is set, this many minutes count instead.
STREAK_FALLBACK_MINUTES = 25


def _today() -> date:
    """Today's local date. One place to ask, so tests can pin the clock."""
    return datetime.now().date()


def _parse_day(text) -> date | None:
    """'YYYY-MM-DD' (extra text after the date is ignored) -> date, else None."""
    if not isinstance(text, str) or len(text) < 10:
        return None
    try:
        return datetime.strptime(text[:10], DATE_FMT).date()
    except ValueError:
        return None


def _amount(exp) -> float | None:
    """An expense's amount as a finite number, or None if it is unusable."""
    if not isinstance(exp, dict):
        return None
    try:
        value = float(exp.get("amount", 0.0))
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


# ── Periods (calendar days, weeks and months) ────────────────────────────────

def week_start(day: date) -> date:
    """The Monday of the week containing *day*."""
    return day - timedelta(days=day.weekday())


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def get_target_dates(current_interval, time_offset):
    """
    The dates shown for an interval, as 'YYYY-MM-DD' strings, oldest first.

      Daily    one day, *time_offset* days from today.
      Weekly   a calendar week, Monday to Sunday, *time_offset* weeks from
               this week.
      Monthly  a calendar month, *time_offset* months from this month.

    The current week and month include the days still to come.
    """
    today = _today()

    if current_interval == "Daily":
        target = today + timedelta(days=time_offset)
        return [target.strftime(DATE_FMT)]

    if current_interval == "Weekly":
        start = week_start(today) + timedelta(weeks=time_offset)
        return [(start + timedelta(days=i)).strftime(DATE_FMT) for i in range(7)]

    year, month = _shift_month(today.year, today.month, time_offset)
    days_in_month = calendar.monthrange(year, month)[1]
    return [date(year, month, d).strftime(DATE_FMT) for d in range(1, days_in_month + 1)]


def offset_for_date(current_interval, day: date, today: date | None = None) -> int:
    """The time_offset whose period contains *day* (0 = the current period)."""
    today = today or _today()
    if current_interval == "Daily":
        return (day - today).days
    if current_interval == "Weekly":
        return (week_start(day) - week_start(today)).days // 7
    return (day.year - today.year) * 12 + (day.month - today.month)


def anchor_date(current_interval, time_offset) -> date:
    """
    A date inside the period, for opening the calendar picker on it: today for
    the current period, otherwise the period's first day.
    """
    today = _today()
    if time_offset == 0:
        return today
    return datetime.strptime(get_target_dates(current_interval, time_offset)[0], DATE_FMT).date()


def _elapsed(target_dates: list) -> list:
    """The dates that are not in the future. Goals only count days that have happened."""
    today_str = _today().strftime(DATE_FMT)
    return [d for d in target_dates if d <= today_str]


def _day_total_minutes(distribution: dict, day_str: str) -> int:
    """
    Sums every logged focus minute across all hours for a single day_str
    ("YYYY-MM-DD") inside an hourly_task_distribution-shaped dict.
    Tolerant of missing/malformed entries — returns 0 for empty days.
    """
    day_data = distribution.get(day_str, {})
    total = 0
    if isinstance(day_data, dict):
        for hour_data in day_data.values():
            if isinstance(hour_data, dict):
                total += sum(v for v in hour_data.values() if isinstance(v, (int, float)))
    return total


def streak_goal_minutes() -> float:
    """Minutes of focus that make a day count: the daily goal, else the fallback."""
    goal = dm.get_goals().get("daily_focus_minutes", 0)
    try:
        goal = float(goal)
    except (TypeError, ValueError):
        return STREAK_FALLBACK_MINUTES
    if not math.isfinite(goal) or goal <= 0:
        return STREAK_FALLBACK_MINUTES
    return goal


def get_focus_streak() -> int:
    """
    Consecutive days, ending today, on which focus reached the daily goal.

    This is the one streak rule used by the streak card, the header badge, the
    heat-map, the radar chart and the streak badges. Today never breaks the
    streak: if it is not done yet, the count runs from yesterday.
    """
    distribution = dm.load_data().get("hourly_task_distribution", {})
    days = [d for d in (_parse_day(k) for k in distribution) if d is not None]
    if not days:
        return 0

    goal     = streak_goal_minutes()
    earliest = min(days)
    today    = _today()
    streak   = 0
    day      = today

    while day >= earliest:
        if _day_total_minutes(distribution, day.strftime(DATE_FMT)) >= goal:
            streak += 1
        elif day != today:
            break
        day -= timedelta(days=1)

    return streak


# Older name for the same thing; the two used to be different rules.
calculate_focus_streak = get_focus_streak


def get_daily_completion_map(num_days: int = 90) -> dict:
    data         = dm.load_data()
    distribution = data.get("hourly_task_distribution", {})
    goal_minutes = dm.get_goals().get("daily_focus_minutes", 0)
    today        = _today()

    completion_map: dict[str, float] = {}

    for offset in range(num_days - 1, -1, -1):
        day_str = (today - timedelta(days=offset)).strftime("%Y-%m-%d")

        if not goal_minutes or goal_minutes <= 0:
            completion_map[day_str] = 0
            continue

        day_total = _day_total_minutes(distribution, day_str)
        percentage = min(100, (day_total / goal_minutes) * 100)
        completion_map[day_str] = percentage

    return completion_map


def get_focus_by_weekday() -> dict:
    data         = dm.load_data()
    distribution = data.get("hourly_task_distribution", {})

    weekday_totals = {
        "Monday": 0, "Tuesday": 0, "Wednesday": 0, "Thursday": 0,
        "Friday": 0, "Saturday": 0, "Sunday": 0,
    }

    for date_str in distribution.keys():
        try:
            weekday_name = datetime.strptime(date_str, "%Y-%m-%d").strftime("%A")
        except ValueError:
            continue
        weekday_totals[weekday_name] += _day_total_minutes(distribution, date_str)

    return weekday_totals


def get_focus_vs_spending_by_day(num_days: int = 30, dates: list | None = None) -> list[dict]:
    """
    Returns a list of dicts, one per calendar day, sorted oldest-first. The
    days are the last `num_days` days, or exactly `dates` ('YYYY-MM-DD') when
    given, so a past week or month can be shown:

        [{"date": "2025-06-01", "focus_mins": 95, "spend": 430.0}, ...]

    focus_mins: sum of all task minutes in hourly_task_distribution for that day.
    spend:      sum of all expense amounts whose "date" field matches that day.
    Days with no data for either dimension still appear with 0 values so the
    chart always shows a continuous date axis.
    """
    data         = dm.load_data()
    distribution = data.get("hourly_task_distribution", {})
    expenses     = data.get("expenses", [])
    today        = _today()

    # Build day list oldest-first
    if dates is not None:
        days = list(dates)
    else:
        days = [
            (today - timedelta(days=i)).strftime("%Y-%m-%d")
            for i in range(num_days - 1, -1, -1)
        ]

    # Aggregate spend per day
    spend_by_day: dict[str, float] = {d: 0.0 for d in days}
    for exp in expenses:
        if not isinstance(exp, dict):
            continue
        exp_date = str(exp.get("date", "")).strip()
        if exp_date in spend_by_day:
            try:
                spend_by_day[exp_date] += float(exp.get("amount", 0.0))
            except (ValueError, TypeError):
                continue

    result = []
    for day_str in days:
        result.append({
            "date":       day_str,
            "focus_mins": _day_total_minutes(distribution, day_str),
            "spend":      spend_by_day[day_str],
        })

    return result


def get_weekly_summary(week_offset: int = -1) -> dict:
    """
    Numbers for the weekly wrap: the calendar week (Monday to Sunday)
    *week_offset* weeks from this one, compared with the week before it.

    The default is last week, the most recent complete week. The wrap is shown
    once per Monday-based week, so it summarises the week that just ended.
    The "this_week_*" keys describe the wrapped week and the "last_week_*" keys
    the week before it.
    """
    this_week = parse_aggregated_metrics("Weekly", time_offset=week_offset)

    total_focus_mins = int(this_week["total_focus_mins"])
    total_focus_hours = round(total_focus_mins / 60, 1)

    task_breakdown: dict[str, int] = this_week.get("task_time_breakdown", {})
    if task_breakdown:
        top_task      = max(task_breakdown, key=task_breakdown.get)
        top_task_mins = int(task_breakdown[top_task])
    else:
        top_task      = ""
        top_task_mins = 0

    this_week_expense = float(this_week["total_expense"])
    completed_tasks   = int(this_week["completed_tasks"])
    pending_tasks     = int(this_week["pending_tasks"])

    target_dates = this_week.get("target_dates", [])
    week_start   = target_dates[0]  if target_dates else ""
    week_end     = target_dates[-1] if target_dates else ""

    last_week         = parse_aggregated_metrics("Weekly", time_offset=week_offset - 1)
    last_week_expense = float(last_week["total_expense"])

    if last_week_expense == 0.0:
        expense_change_pct: float | None = None
    else:
        expense_change_pct = round(
            (this_week_expense - last_week_expense) / last_week_expense * 100, 1
        )

    return {
        "total_focus_mins":   total_focus_mins,
        "total_focus_hours":  total_focus_hours,
        "top_task":           top_task,
        "top_task_mins":      top_task_mins,
        "completed_tasks":    completed_tasks,
        "pending_tasks":      pending_tasks,
        "this_week_expense":  this_week_expense,
        "last_week_expense":  last_week_expense,
        "expense_change_pct": expense_change_pct,
        "week_start":         week_start,
        "week_end":           week_end,
    }


def get_date_range_display_string(current_interval, target_dates):
    if not target_dates:
        return ""
    if current_interval == "Daily":
        try:
            d     = datetime.strptime(target_dates[0], "%Y-%m-%d")
            today = _today()
            if d.date() == today:
                return f"Showing Log: {target_dates[0]} (Today)"
            elif d.date() == today - timedelta(days=1):
                return f"Showing Log: {target_dates[0]} (Yesterday)"
            return f"Showing Log: {target_dates[0]}"
        except ValueError:
            return f"Showing Log: {target_dates[0]}"

    sorted_dates = sorted(target_dates)
    try:
        first = datetime.strptime(sorted_dates[0],  "%Y-%m-%d")
        last  = datetime.strptime(sorted_dates[-1], "%Y-%m-%d")
        if current_interval == "Monthly":
            return f"Month: {first.strftime('%B %Y')}"
        suffix = " (This week)" if sorted_dates[0] <= _today().strftime(DATE_FMT) <= sorted_dates[-1] else ""
        return f"Week: {first.strftime('%b %d')} - {last.strftime('%b %d, %Y')}{suffix}"
    except (ValueError, IndexError):
        return f"Range: {sorted_dates[0]} to {sorted_dates[-1]}"


def _completion_day(task: dict) -> str | None:
    """The 'YYYY-MM-DD' a task was completed on, or None (open, or no date recorded)."""
    if not task.get("completed"):
        return None
    day = _parse_day(task.get("completed_at"))
    return day.strftime(DATE_FMT) if day else None


def parse_aggregated_metrics(current_interval, time_offset):
    data         = dm.load_data()
    target_dates = get_target_dates(current_interval, time_offset)

    total_focus_mins    = 0
    chrono_distribution = {}
    task_time_breakdown = {}

    distribution_data = data.get("hourly_task_distribution", {})
    for date_str, hours_dict in distribution_data.items():
        if date_str in target_dates and isinstance(hours_dict, dict):
            for hour_str, tasks_dict in hours_dict.items():
                if isinstance(tasks_dict, dict):
                    for task, mins in tasks_dict.items():
                        if mins > 0:
                            total_focus_mins += mins
                            task_time_breakdown[task] = task_time_breakdown.get(task, 0) + mins

                            if current_interval == "Daily":
                                h_key = str(int(hour_str))
                                if h_key not in chrono_distribution:
                                    chrono_distribution[h_key] = {}
                                chrono_distribution[h_key][task] = chrono_distribution[h_key].get(task, 0) + mins
                            elif current_interval == "Weekly":
                                if date_str not in chrono_distribution:
                                    chrono_distribution[date_str] = {}
                                chrono_distribution[date_str][task] = chrono_distribution[date_str].get(task, 0) + mins
                            else:
                                if date_str not in chrono_distribution:
                                    chrono_distribution[date_str] = {}
                                chrono_distribution[date_str][task] = chrono_distribution[date_str].get(task, 0) + mins

    tasks           = [t for t in data.get("tasks", []) if isinstance(t, dict)]
    day_set         = set(target_dates)
    completed_count = sum(1 for t in tasks if _completion_day(t) in day_set)
    undated_count   = sum(1 for t in tasks if t.get("completed") and _completion_day(t) is None)
    pending_count   = sum(1 for t in tasks if not t.get("completed"))

    total_expense              = 0.0
    category_expense_breakdown = {}
    expenses                   = data.get("expenses", [])

    for exp in expenses:
        exp_date = str(exp.get("date", "")).strip()
        if exp_date in target_dates:
            try:
                amt = float(exp.get("amount", 0.0))
                total_expense += amt
                cat = exp.get("category", "Others").strip()
                category_expense_breakdown[cat] = category_expense_breakdown.get(cat, 0.0) + amt
            except (ValueError, TypeError):
                continue

    return {
        "total_focus_mins":           total_focus_mins,
        "completed_tasks":            completed_count,   # completed inside this period
        "completed_undated":          undated_count,     # done before dates were recorded
        "pending_tasks":              pending_count,     # open right now
        "total_expense":              total_expense,
        "chrono_distribution":        chrono_distribution,
        "task_time_breakdown":        task_time_breakdown,
        "category_expense_breakdown": category_expense_breakdown,
        "target_dates":               target_dates,
    }


def get_goal_completion_by_date(target_dates: list, daily_goal_mins: int) -> list:
    """
    Returns [{date, done_mins, pct}] for each date in target_dates.
    pct is capped at 100 for display, but raw done_mins is included.
    """
    data = dm.load_data()
    distribution = data.get("hourly_task_distribution", {})
    result = []
    for d in target_dates:
        done = _day_total_minutes(distribution, d)
        pct  = min(100, int((done / daily_goal_mins) * 100)) if daily_goal_mins > 0 else 0
        result.append({"date": d, "done_mins": done, "pct": pct})
    return result


# ── Badge evaluation ──────────────────────────────────────────────────────────

def evaluate_and_unlock_badges() -> list:
    data   = dm.load_data()
    newly_unlocked = []

    if len(data.get("focus_logs", [])) >= 1:
        if dm.unlock_badge("first_focus"):
            newly_unlocked.append("first_focus")

    streak = calculate_focus_streak()
    for badge_id, threshold in [("streak_3", 3), ("streak_7", 7), ("streak_30", 30)]:
        if streak >= threshold:
            if dm.unlock_badge(badge_id):
                newly_unlocked.append(badge_id)

    completed_count = len([t for t in data.get("tasks", []) if t.get("completed")])
    for badge_id, threshold in [("tasks_10", 10), ("tasks_50", 50)]:
        if completed_count >= threshold:
            if dm.unlock_badge(badge_id):
                newly_unlocked.append(badge_id)

    total_focus_minutes = sum(
        log.get("duration", 0)
        for log in data.get("focus_logs", [])
        if isinstance(log.get("duration"), (int, float))
    )
    total_focus_hours = total_focus_minutes / 60
    for badge_id, threshold in [("focus_10h", 10), ("focus_100h", 100)]:
        if total_focus_hours >= threshold:
            if dm.unlock_badge(badge_id):
                newly_unlocked.append(badge_id)

    if len(data.get("expenses", [])) >= 10:
        if dm.unlock_badge("expense_logged_10"):
            newly_unlocked.append("expense_logged_10")

    monthly_budget = dm.get_goals().get("monthly_expense_budget", 0)
    if budget_month_achieved(data.get("expenses", []), monthly_budget):
        if dm.unlock_badge("budget_month"):
            newly_unlocked.append("budget_month")

    return newly_unlocked


def spend_by_month(expenses: list) -> dict[str, float]:
    """{'YYYY-MM': total spent}. Only months with at least one usable expense appear."""
    totals: dict[str, float] = {}
    for exp in expenses:
        amount = _amount(exp)
        day    = _parse_day(str(exp.get("date", "")).strip()) if isinstance(exp, dict) else None
        if amount is None or day is None:
            continue
        key = day.strftime("%Y-%m")
        totals[key] = totals.get(key, 0.0) + amount
    return totals


def budget_month_achieved(expenses: list, monthly_budget, today: date | None = None) -> bool:
    """
    True when some *finished* calendar month, one that has expenses, ended
    under the monthly budget. The month in progress never counts, so the badge
    cannot unlock on the 1st (nothing spent yet) or mid-month.
    """
    try:
        budget = float(monthly_budget or 0)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(budget) or budget <= 0:
        return False
    current_month = (today or _today()).strftime("%Y-%m")
    return any(
        month < current_month and spent < budget
        for month, spent in spend_by_month(expenses).items()
    )

def get_radar_scores(
    current_interval: str,
    time_offset: int,
    target_dates: list = None,
) -> dict:
    """
    Returns a dict of 6 normalised scores (0.0–1.0) for the radar chart,
    computed from the selected interval window.

    Goals count only the days of the window that have already happened, so the
    current week or month is not marked down for days still to come.

    Axes:
      focus        – focus minutes logged vs the daily goal x days so far
      tasks        – tasks completed in the window as a share of those plus the
                     tasks still open (the work in play)
      consistency  – current focus streak (normalised against a 30-day cap)
      budget       – spend in the calendar month the window ends in, against the
                     monthly budget: 1.0 = on/under budget, scales down over
      variety      – distinct tasks worked on in the window (normalised against 5)
      journal      – days with a journal entry, out of the days so far
    """
    if target_dates is None:
        target_dates = get_target_dates(current_interval, time_offset)

    data         = dm.load_data()
    distribution = data.get("hourly_task_distribution", {})
    elapsed      = _elapsed(target_dates)
    n_days       = max(len(elapsed), 1)

    # ── Focus score ───────────────────────────────────────────────────────────
    goals      = dm.get_goals()
    daily_goal = goals.get("daily_focus_minutes", 120) or 120
    period_goal = daily_goal * n_days
    total_focus = sum(_day_total_minutes(distribution, d) for d in elapsed)
    focus_score = min(1.0, total_focus / period_goal) if period_goal > 0 else 0.0

    # ── Tasks score ───────────────────────────────────────────────────────────
    all_tasks       = [t for t in data.get("tasks", []) if isinstance(t, dict)]
    day_set         = set(target_dates)
    completed_count = sum(1 for t in all_tasks if _completion_day(t) in day_set)
    open_count      = sum(1 for t in all_tasks if not t.get("completed"))
    in_play         = completed_count + open_count
    tasks_score     = (completed_count / in_play) if in_play > 0 else 0.0

    # ── Consistency score (streak) ────────────────────────────────────────────
    streak            = get_focus_streak()
    consistency_score = min(1.0, streak / 30)

    # ── Budget score ──────────────────────────────────────────────────────────
    monthly_budget = goals.get("monthly_expense_budget", 0) or 0
    if monthly_budget > 0:
        last_day     = (elapsed or target_dates)[-1] if target_dates else _today().strftime(DATE_FMT)
        month_prefix = last_day[:7]
        month_spend  = sum(
            amount
            for exp in data.get("expenses", [])
            if str(exp.get("date", "")).startswith(month_prefix)
            for amount in [_amount(exp)] if amount is not None
        )
        ratio        = month_spend / monthly_budget
        budget_score = max(0.0, 1.0 - max(0.0, ratio - 1.0))
        budget_score = min(1.0, budget_score)
    else:
        budget_score = 0.5

    # ── Variety score ─────────────────────────────────────────────────────────
    used_tasks: set = set()
    for d in elapsed:
        day_hours = distribution.get(d, {})
        if isinstance(day_hours, dict):
            for tasks_dict in day_hours.values():
                if isinstance(tasks_dict, dict):
                    used_tasks.update(tasks_dict.keys())
    variety_score = min(1.0, len(used_tasks) / 5)

    # ── Journal score ─────────────────────────────────────────────────────────
    journal_dates = {e.get("date", "") for e in data.get("journal", []) if isinstance(e, dict)}
    logged_days   = sum(1 for d in elapsed if d in journal_dates)
    journal_score = min(1.0, logged_days / n_days)

    return {
        "focus":       round(focus_score, 3),
        "tasks":       round(tasks_score, 3),
        "consistency": round(consistency_score, 3),
        "budget":      round(budget_score, 3),
        "variety":     round(variety_score, 3),
        "journal":     round(journal_score, 3),
    }
