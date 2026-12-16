"""CSV seed and import utilities for lab results."""

from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Any

from app.analysis import canonicalize_test_name, find_standard_test

SAMPLE_CSV_CONTENT = """test_name,value,unit,test_date,ref_low,ref_high,better_direction,notes
HbA1c,7.8,%,2026-06-10,4.0,5.6,lower,Quarterly diabetes panel
HbA1c,7.3,%,2026-09-12,4.0,5.6,lower,Medication and diet review
HbA1c,6.8,%,2026-12-05,4.0,5.6,lower,Follow-up panel
Fasting Glucose,118,mg/dL,2026-06-10,70,99,range,Morning fasting draw
Fasting Glucose,104,mg/dL,2026-09-12,70,99,range,Morning fasting draw
Fasting Glucose,95,mg/dL,2026-12-05,70,99,range,Within target range
LDL Cholesterol,118,mg/dL,2026-06-10,0,99,lower,Lipid panel
LDL Cholesterol,132,mg/dL,2026-09-12,0,99,lower,Lipid panel
LDL Cholesterol,144,mg/dL,2026-12-05,0,99,lower,Increased since September
Systolic Blood Pressure,122,mmHg,2026-06-10,90,120,lower,Clinic check
Systolic Blood Pressure,120,mmHg,2026-09-12,90,120,lower,Clinic check
Systolic Blood Pressure,121,mmHg,2026-12-05,90,120,lower,Clinic check
"""


def _normalize_date(raw: str) -> str:
    text = raw.strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    raise ValueError(f"Invalid date '{raw}'. Use YYYY-MM-DD format.")


def _opt_float(raw: str | None) -> float | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    return float(cleaned)


def parse_lab_csv(raw_text: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse CSV text into normalized lab_result dicts plus any row warnings."""
    cleaned_text = raw_text.lstrip("\ufeff").strip()
    if not cleaned_text:
        raise ValueError("CSV file is empty.")

    reader = csv.DictReader(io.StringIO(cleaned_text))
    if not reader.fieldnames:
        raise ValueError("CSV header row is missing.")

    header_map = {h.strip().lower(): h for h in reader.fieldnames if h}

    def pick(row: dict[str, Any], *keys: str) -> str:
        for k in keys:
            orig = header_map.get(k)
            if orig is not None and row.get(orig) is not None:
                return str(row[orig]).strip()
        return ""

    parsed: list[dict[str, Any]] = []
    errors: list[str] = []

    for idx, row in enumerate(reader, start=2):
        raw_name = pick(row, "test_name", "test", "name", "lab_test")
        raw_val = pick(row, "value", "result", "reading")
        raw_date = pick(row, "test_date", "date", "collected_date")
        if not raw_name and not raw_val and not raw_date:
            continue
        try:
            if not raw_name:
                raise ValueError("Missing test_name.")
            if not raw_val:
                raise ValueError("Missing value.")
            if not raw_date:
                raise ValueError("Missing test_date.")

            test_name = canonicalize_test_name(raw_name)
            spec = find_standard_test(test_name)
            val = float(raw_val)
            test_date = _normalize_date(raw_date)

            unit = pick(row, "unit", "units") or (spec.unit if spec else "")
            if not unit:
                raise ValueError("Missing unit for custom test.")

            ref_low = _opt_float(pick(row, "ref_low", "min", "low", "reference_low"))
            ref_high = _opt_float(pick(row, "ref_high", "max", "high", "reference_high"))
            if ref_low is None and ref_high is None and spec:
                ref_low = spec.ref_low
                ref_high = spec.ref_high

            direction = pick(row, "better_direction", "direction").lower()
            if direction not in ("range", "lower", "higher"):
                direction = spec.better_direction if spec else "range"

            notes = pick(row, "notes", "note", "comment")

            parsed.append(
                {
                    "test_name": test_name,
                    "value": val,
                    "unit": unit,
                    "ref_low": ref_low,
                    "ref_high": ref_high,
                    "better_direction": direction,
                    "test_date": test_date,
                    "source": "csv",
                    "notes": notes,
                }
            )
        except Exception as exc:
            errors.append(f"Row {idx}: {exc}")

    return parsed, errors
