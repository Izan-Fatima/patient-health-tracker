"""Daily water intake summary and reminder schedule calculations."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any


def _parse_hhmm(hhmm: str, fallback: str) -> tuple[int, int]:
    raw = (hhmm or fallback).strip()
    try:
        parts = raw.split(":", 1)
        hour = max(0, min(23, int(parts[0])))
        minute = max(0, min(59, int(parts[1])))
        return hour, minute
    except (ValueError, IndexError):
        fb_h, fb_m = fallback.split(":", 1)
        return int(fb_h), int(fb_m)


def format_hhmm(hour: int, minute: int) -> str:
    return f"{hour:02d}:{minute:02d}"


def build_water_summary(
    settings: dict[str, Any],
    logs: list[dict[str, Any]],
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compute today's hydration progress and whether a reminder is currently due."""
    current = now or datetime.now()
    today_str = current.strftime("%Y-%m-%d")

    goal_ml = max(250, int(settings.get("daily_goal_ml") or 2000))
    enabled = bool(settings.get("reminders_enabled", 1))
    interval_min = max(15, int(settings.get("interval_minutes") or 120))

    start_h, start_m = _parse_hhmm(str(settings.get("start_time", "08:00")), "08:00")
    end_h, end_m = _parse_hhmm(str(settings.get("end_time", "20:00")), "20:00")
    start_str = format_hhmm(start_h, start_m)
    end_str = format_hhmm(end_h, end_m)

    start_dt = current.replace(hour=start_h, minute=start_m, second=0, microsecond=0)
    end_dt = current.replace(hour=end_h, minute=end_m, second=0, microsecond=0)
    if end_dt <= start_dt:
        end_dt = start_dt + timedelta(hours=12)

    total_ml = sum(int(item["amount_ml"]) for item in logs)
    remaining_ml = max(0, goal_ml - total_ml)
    percent = min(100, round((total_ml / goal_ml) * 100)) if goal_ml > 0 else 0
    goal_met = total_ml >= goal_ml

    last_log = logs[0] if logs else None
    last_time = str(last_log["logged_time"]) if last_log else None

    in_window = start_dt <= current <= end_dt
    reminder_due = False
    next_reminder_dt: datetime | None = None

    if enabled and not goal_met:
        if last_time:
            lh, lm = _parse_hhmm(last_time, start_str)
            last_dt = current.replace(hour=lh, minute=lm, second=0, microsecond=0)
            candidate = last_dt + timedelta(minutes=interval_min)
            if in_window and current >= candidate:
                reminder_due = True
                next_reminder_dt = current
            elif candidate <= end_dt:
                next_reminder_dt = max(candidate, start_dt)
        else:
            if in_window:
                reminder_due = True
                next_reminder_dt = current
            elif current < start_dt:
                next_reminder_dt = start_dt

    if goal_met:
        status_label = "Goal reached"
        status_kind = "met"
    elif not enabled:
        status_label = "Reminders paused"
        status_kind = "paused"
    elif reminder_due:
        status_label = "Reminder due now"
        status_kind = "due"
    elif not in_window:
        status_label = f"Active {start_str}–{end_str}"
        status_kind = "quiet"
    elif next_reminder_dt:
        status_label = f"Next at {next_reminder_dt.strftime('%H:%M')}"
        status_kind = "scheduled"
    else:
        status_label = "On track"
        status_kind = "scheduled"

    return {
        "today": today_str,
        "daily_goal_ml": goal_ml,
        "total_ml": total_ml,
        "remaining_ml": remaining_ml,
        "percent": percent,
        "goal_met": goal_met,
        "reminders_enabled": enabled,
        "interval_minutes": interval_min,
        "start_time": start_str,
        "end_time": end_str,
        "last_time": last_time,
        "in_window": in_window,
        "reminder_due": reminder_due,
        "next_reminder_time": next_reminder_dt.strftime("%H:%M") if next_reminder_dt else None,
        "next_reminder_iso": next_reminder_dt.strftime("%Y-%m-%dT%H:%M:00") if next_reminder_dt else "",
        "status_label": status_label,
        "status_kind": status_kind,
        "entry_count": len(logs),
    }


def summarize_patient_row_water(
    settings: dict[str, Any],
    total_row: dict[str, Any] | None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Lightweight summary for the patient directory table."""
    pseudo_logs: list[dict[str, Any]] = []
    if total_row and int(total_row.get("total_ml") or 0) > 0:
        pseudo_logs.append(
            {
                "amount_ml": int(total_row["total_ml"]),
                "logged_time": total_row.get("last_time") or "08:00",
            }
        )
    return build_water_summary(settings, pseudo_logs, now=now)
