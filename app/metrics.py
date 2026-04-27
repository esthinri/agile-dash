from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any


DONE_STATES = {"done", "closed", "resolved", "completed", "removed"}
FINAL_CYCLE_TIME_COLUMNS = {"em produção"}
FINAL_CYCLE_TIME_STATES = {"cancelado"}
DEFAULT_WORK_ITEM_TYPES = ["User Story", "Task", "Product Backlog Item", "Bug"]


@dataclass
class TimelinePoint:
    when: datetime
    state: str



def parse_ado_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = value.replace("Z", "+00:00")
    return datetime.fromisoformat(normalized).astimezone(timezone.utc)



def build_state_to_column_map(columns: list[dict[str, Any]]) -> tuple[dict[str, str], list[str]]:
    state_to_column: dict[str, str] = {}
    ordered_columns: list[str] = []

    for col in columns:
        column_name = col.get("name", "Unknown")
        ordered_columns.append(column_name)
        state_mappings = col.get("stateMappings", {})
        for _, state in state_mappings.items():
            state_to_column[state.lower()] = column_name

    return state_to_column, ordered_columns



def revisions_to_timeline(revisions: list[dict[str, Any]], to_dt: datetime) -> list[TimelinePoint]:
    points: list[TimelinePoint] = []

    for rev in revisions:
        fields = rev.get("fields", {})
        state = fields.get("System.State")
        changed = parse_ado_datetime(fields.get("System.ChangedDate"))
        if not state or not changed or changed > to_dt:
            continue
        points.append(TimelinePoint(when=changed, state=state))

    points.sort(key=lambda p: p.when)
    return points



def compute_state_durations(
    timeline: list[TimelinePoint],
    from_dt: datetime,
    to_dt: datetime,
) -> dict[str, float]:
    durations_seconds: dict[str, float] = defaultdict(float)
    if not timeline:
        return {}

    current_state = timeline[0].state
    cursor = max(from_dt, timeline[0].when)

    for point in timeline[1:]:
        if point.when < from_dt:
            current_state = point.state
            cursor = from_dt
            continue

        end = min(point.when, to_dt)
        if end > cursor:
            durations_seconds[current_state] += (end - cursor).total_seconds()

        current_state = point.state
        cursor = max(point.when, from_dt)
        if cursor >= to_dt:
            break

    if cursor < to_dt:
        durations_seconds[current_state] += (to_dt - cursor).total_seconds()

    return {state: seconds / 86400 for state, seconds in durations_seconds.items()}



def map_state_durations_to_columns(
    state_durations_days: dict[str, float],
    state_to_column: dict[str, str],
) -> dict[str, float]:
    column_durations: dict[str, float] = defaultdict(float)
    for state, days in state_durations_days.items():
        column = state_to_column.get(state.lower(), state)
        column_durations[column] += days
    return dict(column_durations)



def calculate_cycle_time_days(
    timeline: list[TimelinePoint],
    from_dt: datetime,
    to_dt: datetime,
) -> float:
    if not timeline:
        return 0.0

    started_at: datetime | None = None
    finished_at: datetime | None = None

    for point in timeline:
        if point.when < from_dt or point.when > to_dt:
            continue

        state_name = point.state.lower()
        if not started_at and state_name not in {"new", "to do", "backlog", "proposed"}:
            started_at = point.when

        if state_name in DONE_STATES:
            finished_at = point.when
            break

    if not started_at:
        started_at = max(from_dt, timeline[0].when)
    if not finished_at:
        finished_at = to_dt

    if finished_at < started_at:
        return 0.0

    return (finished_at - started_at).total_seconds() / 86400


def _find_completion_date(
    timeline: list[TimelinePoint],
    from_dt: datetime,
    to_dt: datetime,
) -> datetime | None:
    for point in timeline:
        if from_dt <= point.when <= to_dt and point.state.lower() in DONE_STATES:
            return point.when
    return None


def _find_current_column_age_days(
    timeline: list[TimelinePoint],
    state_to_column: dict[str, str],
    from_dt: datetime,
    to_dt: datetime,
) -> tuple[str | None, float]:
    if not timeline:
        return None, 0.0

    active_timeline = [point for point in timeline if point.when <= to_dt]
    if not active_timeline:
        return None, 0.0

    current_point = active_timeline[-1]
    column_name = state_to_column.get(current_point.state.lower(), current_point.state)

    entered_at = current_point.when
    for point in reversed(active_timeline[:-1]):
        point_column = state_to_column.get(point.state.lower(), point.state)
        if point_column != column_name:
            break
        entered_at = point.when

    aging_start = max(from_dt, entered_at)
    aging_days = max((to_dt - aging_start).total_seconds() / 86400, 0.0)
    return column_name, aging_days


def _build_weekly_throughput(
    completed_dates: list[datetime],
    from_dt: datetime,
    to_dt: datetime,
) -> list[dict[str, Any]]:
    counts: dict[str, int] = defaultdict(int)

    cursor = from_dt - timedelta(days=from_dt.weekday())
    cursor = cursor.replace(hour=0, minute=0, second=0, microsecond=0)
    while cursor <= to_dt:
        key = cursor.strftime("%Y-%m-%d")
        counts[key] = 0
        cursor += timedelta(days=7)

    for completed_at in completed_dates:
        week_start = completed_at - timedelta(days=completed_at.weekday())
        key = week_start.replace(hour=0, minute=0, second=0, microsecond=0).strftime("%Y-%m-%d")
        counts[key] += 1

    rows = [{"week": week, "count": count} for week, count in sorted(counts.items())]
    return rows


def _build_monthly_cycle_trend(
    completed_cycle_times: list[tuple[datetime, float]],
    from_dt: datetime,
    to_dt: datetime,
) -> list[dict[str, Any]]:
    month_values: dict[str, list[float]] = defaultdict(list)

    month_cursor = from_dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    last_month = to_dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    while month_cursor <= last_month:
        month_values[month_cursor.strftime("%Y-%m")] = []
        if month_cursor.month == 12:
            month_cursor = month_cursor.replace(year=month_cursor.year + 1, month=1)
        else:
            month_cursor = month_cursor.replace(month=month_cursor.month + 1)

    for completed_at, cycle_days in completed_cycle_times:
        month_key = completed_at.strftime("%Y-%m")
        month_values[month_key].append(cycle_days)

    return [
        {
            "month": month,
            "avg_cycle_days": round(sum(values) / len(values), 2) if values else 0.0,
            "items": len(values),
        }
        for month, values in sorted(month_values.items())
    ]


def _build_column_aging(aging_by_column: dict[str, list[float]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for column, values in sorted(aging_by_column.items()):
        if not values:
            continue
        rows.append(
            {
                "column": column,
                "avg_age_days": round(sum(values) / len(values), 2),
                "max_age_days": round(max(values), 2),
                "items": len(values),
            }
        )
    return rows


def _is_cycle_time_excluded(current_column: str | None, current_state: str) -> bool:
    normalized_column = (current_column or "").strip().lower()
    normalized_state = current_state.strip().lower()
    return normalized_column in FINAL_CYCLE_TIME_COLUMNS or normalized_state in FINAL_CYCLE_TIME_STATES



def build_dashboard_metrics(
    work_items: list[dict[str, Any]],
    revisions_by_id: dict[int, list[dict[str, Any]]],
    state_to_column: dict[str, str],
    from_dt: datetime,
    to_dt: datetime,
) -> dict[str, Any]:
    per_item_rows: list[dict[str, Any]] = []
    cycle_times: list[float] = []
    completed_items = 0
    all_columns: set[str] = set()
    completed_dates: list[datetime] = []
    completed_cycle_times: list[tuple[datetime, float]] = []
    aging_by_column: dict[str, list[float]] = defaultdict(list)

    for item in work_items:
        fields = item.get("fields", {})
        item_id = fields.get("System.Id")
        title = fields.get("System.Title", "Sem titulo")
        item_type = fields.get("System.WorkItemType", "N/A")
        current_state = fields.get("System.State", "N/A")

        revisions = revisions_by_id.get(item_id, [])
        timeline = revisions_to_timeline(revisions, to_dt)
        state_durations = compute_state_durations(timeline, from_dt, to_dt)
        column_durations = map_state_durations_to_columns(state_durations, state_to_column)
        cycle_time = calculate_cycle_time_days(timeline, from_dt, to_dt)
        completion_date = _find_completion_date(timeline, from_dt, to_dt)
        current_column, current_age_days = _find_current_column_age_days(timeline, state_to_column, from_dt, to_dt)
        cycle_time_excluded = _is_cycle_time_excluded(current_column, current_state)

        for col in column_durations:
            all_columns.add(col)

        if current_state.lower() in DONE_STATES or cycle_time_excluded:
            completed_items += 1
        is_completed = current_state.lower() in DONE_STATES or cycle_time_excluded

        if not cycle_time_excluded:
            cycle_times.append(cycle_time)
        if completion_date and not cycle_time_excluded:
            completed_dates.append(completion_date)
            completed_cycle_times.append((completion_date, cycle_time))
        elif current_column and current_state.lower() not in DONE_STATES and not cycle_time_excluded:
            aging_by_column[current_column].append(current_age_days)

        per_item_rows.append(
            {
                "id": item_id,
                "title": title,
                "type": item_type,
                "state": current_state,
                "is_completed": is_completed,
                "cycle_time_days": round(cycle_time, 2),
                "cycle_time_excluded": cycle_time_excluded,
                "column_days": {k: round(v, 2) for k, v in column_durations.items()},
                "current_column": current_column,
                "current_age_days": round(current_age_days, 2),
            }
        )

    average_cycle = round(sum(cycle_times) / len(cycle_times), 2) if cycle_times else 0.0
    median_cycle = round(median(cycle_times), 2) if cycle_times else 0.0
    weekly_throughput = _build_weekly_throughput(completed_dates, from_dt, to_dt)
    monthly_cycle_trend = _build_monthly_cycle_trend(completed_cycle_times, from_dt, to_dt)
    column_aging = _build_column_aging(aging_by_column)

    return {
        "total_items": len(work_items),
        "completed_items": completed_items,
        "average_cycle_days": average_cycle,
        "median_cycle_days": median_cycle,
        "items": per_item_rows,
        "columns": sorted(all_columns),
        "charts": {
            "weekly_throughput": weekly_throughput,
            "column_aging": column_aging,
            "monthly_cycle_trend": monthly_cycle_trend,
        },
    }
