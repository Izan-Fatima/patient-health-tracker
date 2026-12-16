"""Standard lab test catalog, trend classification, and dashboard summary."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class StandardTestSpec:
    name: str
    unit: str
    ref_low: float | None
    ref_high: float | None
    better_direction: str  # "range" | "lower" | "higher"
    aliases: tuple[str, ...]


STANDARD_TESTS: tuple[StandardTestSpec, ...] = (
    StandardTestSpec(
        name="Fasting Glucose",
        unit="mg/dL",
        ref_low=70.0,
        ref_high=99.0,
        better_direction="range",
        aliases=("glucose", "fasting glucose", "blood glucose", "glucose fasting", "fpg"),
    ),
    StandardTestSpec(
        name="HbA1c",
        unit="%",
        ref_low=4.0,
        ref_high=5.6,
        better_direction="lower",
        aliases=("hba1c", "a1c", "hemoglobin a1c", "glycated hemoglobin"),
    ),
    StandardTestSpec(
        name="LDL Cholesterol",
        unit="mg/dL",
        ref_low=0.0,
        ref_high=99.0,
        better_direction="lower",
        aliases=("ldl", "ldl cholesterol", "ldl-c"),
    ),
    StandardTestSpec(
        name="HDL Cholesterol",
        unit="mg/dL",
        ref_low=40.0,
        ref_high=100.0,
        better_direction="higher",
        aliases=("hdl", "hdl cholesterol", "hdl-c"),
    ),
    StandardTestSpec(
        name="Triglycerides",
        unit="mg/dL",
        ref_low=0.0,
        ref_high=149.0,
        better_direction="lower",
        aliases=("triglycerides", "tg", "trigs"),
    ),
    StandardTestSpec(
        name="Total Cholesterol",
        unit="mg/dL",
        ref_low=120.0,
        ref_high=199.0,
        better_direction="lower",
        aliases=("total cholesterol", "cholesterol total", "cholesterol"),
    ),
    StandardTestSpec(
        name="Systolic Blood Pressure",
        unit="mmHg",
        ref_low=90.0,
        ref_high=120.0,
        better_direction="lower",
        aliases=("systolic bp", "systolic blood pressure", "sbp"),
    ),
    StandardTestSpec(
        name="Diastolic Blood Pressure",
        unit="mmHg",
        ref_low=60.0,
        ref_high=80.0,
        better_direction="lower",
        aliases=("diastolic bp", "diastolic blood pressure", "dbp"),
    ),
    StandardTestSpec(
        name="Hemoglobin",
        unit="g/dL",
        ref_low=12.0,
        ref_high=17.5,
        better_direction="range",
        aliases=("hemoglobin", "hgb", "hb"),
    ),
    StandardTestSpec(
        name="Creatinine",
        unit="mg/dL",
        ref_low=0.6,
        ref_high=1.3,
        better_direction="range",
        aliases=("creatinine", "serum creatinine"),
    ),
    StandardTestSpec(
        name="eGFR",
        unit="mL/min/1.73m2",
        ref_low=90.0,
        ref_high=120.0,
        better_direction="higher",
        aliases=("egfr", "gfr", "estimated gfr"),
    ),
    StandardTestSpec(
        name="TSH",
        unit="mIU/L",
        ref_low=0.4,
        ref_high=4.0,
        better_direction="range",
        aliases=("tsh", "thyroid stimulating hormone"),
    ),
    StandardTestSpec(
        name="Vitamin D (25-OH)",
        unit="ng/mL",
        ref_low=30.0,
        ref_high=100.0,
        better_direction="higher",
        aliases=("vitamin d", "25-oh vitamin d", "vitamin d (25-oh)", "vit d"),
    ),
)

_ALIAS_MAP: dict[str, StandardTestSpec] = {}
for _spec in STANDARD_TESTS:
    _ALIAS_MAP[_spec.name.lower()] = _spec
    for _alias in _spec.aliases:
        _ALIAS_MAP[_alias.lower()] = _spec


def find_standard_test(name: str) -> StandardTestSpec | None:
    cleaned = " ".join(name.strip().lower().split())
    return _ALIAS_MAP.get(cleaned)


def canonicalize_test_name(name: str) -> str:
    spec = find_standard_test(name)
    return spec.name if spec else " ".join(name.strip().split())


def _target_distance(
    value: float,
    ref_low: float | None,
    ref_high: float | None,
    direction: str,
) -> float:
    """Normalized distance from the healthy target zone (0.0 means inside target)."""
    if direction == "lower":
        if ref_high is not None:
            span = max((ref_high - (ref_low or 0.0)), abs(ref_high) * 0.15, 1.0)
            if ref_low is not None and value < ref_low and ref_low > 0:
                return (ref_low - value) / span
            return max(0.0, (value - ref_high) / span)
        return 0.0

    if direction == "higher":
        if ref_low is not None:
            span = max(((ref_high or ref_low * 1.5) - ref_low), abs(ref_low) * 0.15, 1.0)
            if ref_high is not None and value > ref_high:
                return (value - ref_high) / span
            return max(0.0, (ref_low - value) / span)
        return 0.0

    # direction == "range"
    if ref_low is not None and ref_high is not None:
        span = max(ref_high - ref_low, abs(ref_high) * 0.1, 1.0)
        if value < ref_low:
            return (ref_low - value) / span
        if value > ref_high:
            return (value - ref_high) / span
        return 0.0
    if ref_high is not None:
        span = max(abs(ref_high) * 0.15, 1.0)
        return max(0.0, (value - ref_high) / span)
    if ref_low is not None:
        span = max(abs(ref_low) * 0.15, 1.0)
        return max(0.0, (ref_low - value) / span)
    return 0.0


def format_range_label(
    ref_low: float | None,
    ref_high: float | None,
    unit: str,
    direction: str,
) -> str:
    if ref_low is not None and ref_high is not None:
        if direction == "lower" and ref_low == 0:
            return f"<= {ref_high:g} {unit}".strip()
        return f"{ref_low:g} - {ref_high:g} {unit}".strip()
    if ref_high is not None:
        return f"<= {ref_high:g} {unit}".strip()
    if ref_low is not None:
        return f">= {ref_low:g} {unit}".strip()
    return "No reference range set"


def is_in_range(
    value: float,
    ref_low: float | None,
    ref_high: float | None,
) -> bool | None:
    if ref_low is None and ref_high is None:
        return None
    if ref_low is not None and value < ref_low:
        return False
    if ref_high is not None and value > ref_high:
        return False
    return True


def _format_num(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def evaluate_test_series(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Analyze chronological readings for a single test and return status + metadata."""
    ordered = sorted(rows, key=lambda r: (r["test_date"], r["id"]))
    latest = ordered[-1]
    test_name = latest["test_name"]
    unit = latest["unit"]
    ref_low = latest["ref_low"]
    ref_high = latest["ref_high"]
    direction = latest.get("better_direction") or "range"

    # Backfill reference metadata from earlier rows or standard catalog if omitted on latest
    if ref_low is None and ref_high is None:
        for item in reversed(ordered):
            if item["ref_low"] is not None or item["ref_high"] is not None:
                ref_low = item["ref_low"]
                ref_high = item["ref_high"]
                direction = item.get("better_direction") or direction
                break
    if ref_low is None and ref_high is None:
        spec = find_standard_test(test_name)
        if spec:
            ref_low = spec.ref_low
            ref_high = spec.ref_high
            direction = spec.better_direction

    latest_val = float(latest["value"])
    in_range = is_in_range(latest_val, ref_low, ref_high)
    range_text = format_range_label(ref_low, ref_high, unit, direction)

    if len(ordered) == 1:
        status = "stable"
        if in_range is False:
            detail = (
                f"Single reading ({_format_num(latest_val)} {unit}) is outside "
                f"target ({range_text}). Add a follow-up test to track trend."
            )
        else:
            detail = (
                f"Baseline reading recorded ({_format_num(latest_val)} {unit}). "
                f"Add a follow-up test to track trend."
            )
        delta_text = "Baseline (1 reading)"
    else:
        prev = ordered[-2]
        prev_val = float(prev["value"])
        diff = latest_val - prev_val
        sign = "+" if diff > 0 else ""
        delta_text = f"{sign}{_format_num(diff)} {unit} since {prev['test_date']}"

        d_curr = _target_distance(latest_val, ref_low, ref_high, direction)
        d_prev = _target_distance(prev_val, ref_low, ref_high, direction)
        d_change = d_curr - d_prev

        rel_change = abs(diff) / max(abs(prev_val), 1.0)
        tol = 0.03

        if ref_low is None and ref_high is None:
            # Custom test without bounds: rely on explicit direction + 3% change threshold
            if direction == "higher" and rel_change >= 0.03:
                status = "improving" if diff > 0 else "declining"
            elif direction == "lower" and rel_change >= 0.03:
                status = "improving" if diff < 0 else "declining"
            else:
                status = "stable"
            detail = (
                f"Changed from {_format_num(prev_val)} to {_format_num(latest_val)} {unit} "
                f"({prev['test_date']} to {latest['test_date']})."
            )
        else:
            if d_prev > 0 and d_curr == 0:
                status = "improving"
                detail = (
                    f"Returned to target range ({_format_num(prev_val)} -> "
                    f"{_format_num(latest_val)} {unit})."
                )
            elif d_prev == 0 and d_curr > 0.02:
                status = "declining"
                detail = (
                    f"Moved outside target range ({_format_num(prev_val)} -> "
                    f"{_format_num(latest_val)} {unit})."
                )
            elif d_change <= -tol:
                status = "improving"
                detail = (
                    f"Moving toward target range ({_format_num(prev_val)} -> "
                    f"{_format_num(latest_val)} {unit})."
                )
            elif d_change >= tol:
                status = "declining"
                detail = (
                    f"Moving away from target range ({_format_num(prev_val)} -> "
                    f"{_format_num(latest_val)} {unit})."
                )
            elif d_curr == 0:
                status = "stable"
                detail = (
                    f"Steady within target range ({_format_num(prev_val)} -> "
                    f"{_format_num(latest_val)} {unit})."
                )
            else:
                # Both out of range with minimal change; check if still outside
                if d_curr > 0 and rel_change < 0.03:
                    status = "stable"
                    detail = (
                        f"Outside target range with minimal recent change "
                        f"({_format_num(prev_val)} -> {_format_num(latest_val)} {unit})."
                    )
                else:
                    status = "stable"
                    detail = (
                        f"Minimal change since prior result ({_format_num(prev_val)} -> "
                        f"{_format_num(latest_val)} {unit})."
                    )

    badge_meta = {
        "improving": {"label": "Improving", "symbol": "↑", "css_class": "status-improving"},
        "stable": {"label": "Stable", "symbol": "→", "css_class": "status-stable"},
        "declining": {"label": "Declining", "symbol": "↓", "css_class": "status-declining"},
    }[status]

    return {
        "test_name": test_name,
        "unit": unit,
        "ref_low": ref_low,
        "ref_high": ref_high,
        "better_direction": direction,
        "range_text": range_text,
        "latest_value": _format_num(latest_val),
        "latest_date": latest["test_date"],
        "in_range": in_range,
        "count": len(ordered),
        "status": status,
        "status_label": badge_meta["label"],
        "status_symbol": badge_meta["symbol"],
        "status_class": badge_meta["css_class"],
        "delta_text": delta_text,
        "detail": detail,
        "points": ordered,
    }


def analyze_patient_results(rows: list[dict[str, Any]]) -> dict[str, Any]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        key = row["test_name"].strip()
        grouped.setdefault(key, []).append(row)

    tests = [evaluate_test_series(series) for series in grouped.values()]
    # Show declining first, then improving, then stable, alphabetically within each
    priority = {"declining": 0, "improving": 1, "stable": 2}
    tests.sort(key=lambda t: (priority.get(t["status"], 3), t["test_name"].lower()))

    counts = {
        "total_tests": len(tests),
        "total_readings": len(rows),
        "improving": sum(1 for t in tests if t["status"] == "improving"),
        "stable": sum(1 for t in tests if t["status"] == "stable"),
        "declining": sum(1 for t in tests if t["status"] == "declining"),
        "latest_date": max((r["test_date"] for r in rows), default=None),
    }

    if not tests:
        summary_text = (
            "No lab results recorded yet for this patient. Add a result manually, "
            "import a CSV file, or upload a lab report to begin tracking trends."
        )
    else:
        parts = []
        if counts["declining"] > 0:
            declining_names = ", ".join(t["test_name"] for t in tests if t["status"] == "declining")
            parts.append(
                f"{counts['declining']} test(s) declining ({declining_names})"
            )
        if counts["improving"] > 0:
            improving_names = ", ".join(t["test_name"] for t in tests if t["status"] == "improving")
            parts.append(
                f"{counts['improving']} test(s) improving ({improving_names})"
            )
        if counts["stable"] > 0:
            parts.append(f"{counts['stable']} test(s) stable")
        summary_text = (
            f"Tracking {counts['total_tests']} lab test(s) across "
            f"{counts['total_readings']} recorded reading(s) (latest: {counts['latest_date']}): "
            + "; ".join(parts)
            + "."
        )

    return {
        "tests": tests,
        "counts": counts,
        "summary_text": summary_text,
    }
