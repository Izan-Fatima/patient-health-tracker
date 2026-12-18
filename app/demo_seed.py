"""Demo patient profiles, longitudinal lab results, and sample report seeding."""

from __future__ import annotations

import secrets
from datetime import datetime
from pathlib import Path
from typing import Any

from app import db
from app.analysis import find_standard_test
from app.csv_import import SAMPLE_CSV_CONTENT, parse_lab_csv
from app.report_parser import inspect_uploaded_report

BASE_DIR = Path(__file__).resolve().parent.parent
SAMPLE_DATA_DIR = BASE_DIR / "sample_data"

SAMPLE_REPORT_FILES: dict[str, dict[str, str]] = {
    "jordan_lee_metabolic_report.pdf": {
        "label": "Jordan Lee Metabolic Report (.pdf)",
        "content_type": "application/pdf",
    },
    "sam_taylor_renal_thyroid_report.pdf": {
        "label": "Sam Taylor Renal & Thyroid Report (.pdf)",
        "content_type": "application/pdf",
    },
    "elena_park_cardio_panel.png": {
        "label": "Elena Park Cardio Lab Slip (.png)",
        "content_type": "image/png",
    },
}


def _store_sample_report_file(
    user_id: int,
    patient_id: int,
    filename: str,
    content_type: str,
) -> tuple[int, list[dict[str, Any]]]:
    src = SAMPLE_DATA_DIR / filename
    raw_bytes = src.read_bytes()
    ext = src.suffix.lower()
    stored_filename = f"{secrets.token_hex(12)}{ext}"

    if not db.is_postgres():
        user_upload_dir = db.get_uploads_dir() / str(user_id)
        user_upload_dir.mkdir(parents=True, exist_ok=True)
        (user_upload_dir / stored_filename).write_bytes(raw_bytes)

    report_id = db.create_uploaded_report(
        user_id=user_id,
        patient_id=patient_id,
        original_filename=filename,
        stored_filename=stored_filename,
        content_type=content_type,
        file_size=len(raw_bytes),
        file_data=raw_bytes,
    )
    inspection = inspect_uploaded_report(raw_bytes, filename, content_type)
    return report_id, inspection.get("rows", [])


def _make_row(
    test_name: str,
    value: float,
    test_date: str,
    source: str = "manual",
    report_id: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    spec = find_standard_test(test_name)
    return {
        "test_name": spec.name if spec else test_name,
        "value": value,
        "unit": spec.unit if spec else "",
        "ref_low": spec.ref_low if spec else None,
        "ref_high": spec.ref_high if spec else None,
        "better_direction": spec.better_direction if spec else "range",
        "test_date": test_date,
        "source": source,
        "report_id": report_id,
        "notes": notes,
    }


def seed_demo_patients_and_reports(user_id: int) -> dict[str, int]:
    """Create sample patient profiles with lab histories, uploaded reports, and water logs."""
    existing_names = {p["full_name"].strip().lower() for p in db.list_patients(user_id)}
    today_str = datetime.now().strftime("%Y-%m-%d")

    created_patients = 0
    created_reports = 0
    created_results = 0

    # 1. Jordan Lee (CSV history + PDF report + water intake)
    if "jordan lee" not in existing_names:
        pid = db.create_patient(
            user_id,
            full_name="Jordan Lee",
            date_of_birth="1985-05-14",
            sex="Female",
            notes="Quarterly metabolic & lipid follow-up",
        )
        created_patients += 1
        csv_rows, _ = parse_lab_csv(SAMPLE_CSV_CONTENT)
        created_results += db.add_lab_results_bulk(user_id, pid, csv_rows)

        rep_id, extracted = _store_sample_report_file(
            user_id, pid, "jordan_lee_metabolic_report.pdf", "application/pdf"
        )
        created_reports += 1
        if extracted:
            report_rows = [
                {
                    **row,
                    "source": "report",
                    "report_id": rep_id,
                    "notes": "From report: jordan_lee_metabolic_report.pdf",
                }
                for row in extracted
            ]
            inserted = db.add_lab_results_bulk(user_id, pid, report_rows)
            db.update_report_extracted_count(user_id, rep_id, inserted)
            created_results += inserted

        db.add_water_log(user_id, pid, 250, today_str, "09:15", "Morning glass")
        db.add_water_log(user_id, pid, 250, today_str, "11:30", "Midday glass")

    # 2. Sam Taylor (prior labs + PDF report + water intake)
    if "sam taylor" not in existing_names:
        pid = db.create_patient(
            user_id,
            full_name="Sam Taylor",
            date_of_birth="1978-11-02",
            sex="Male",
            notes="Renal, thyroid & vitamin monitoring",
        )
        created_patients += 1
        prior_rows = [
            _make_row("Creatinine", 1.02, "2026-07-08", "csv", notes="Summer checkup"),
            _make_row("eGFR", 88.0, "2026-07-08", "csv", notes="Summer checkup"),
            _make_row("eGFR", 83.0, "2026-10-10", "csv", notes="Autumn follow-up"),
            _make_row("TSH", 2.2, "2026-07-08", "csv", notes="Baseline thyroid"),
            _make_row("Hemoglobin", 13.6, "2026-07-08", "csv", notes="CBC check"),
            _make_row("Vitamin D (25-OH)", 22.0, "2026-07-08", "csv", notes="Started supplement"),
            _make_row("Vitamin D (25-OH)", 29.0, "2026-10-10", "csv", notes="Mid-course check"),
        ]
        created_results += db.add_lab_results_bulk(user_id, pid, prior_rows)

        rep_id, extracted = _store_sample_report_file(
            user_id, pid, "sam_taylor_renal_thyroid_report.pdf", "application/pdf"
        )
        created_reports += 1
        if extracted:
            report_rows = [
                {
                    **row,
                    "source": "report",
                    "report_id": rep_id,
                    "notes": "From report: sam_taylor_renal_thyroid_report.pdf",
                }
                for row in extracted
            ]
            inserted = db.add_lab_results_bulk(user_id, pid, report_rows)
            db.update_report_extracted_count(user_id, rep_id, inserted)
            created_results += inserted

        db.add_water_log(user_id, pid, 500, today_str, "10:00", "Water bottle")

    # 3. Elena Park (prior labs + PNG lab slip report)
    if "elena park" not in existing_names:
        pid = db.create_patient(
            user_id,
            full_name="Elena Park",
            date_of_birth="1990-08-21",
            sex="Female",
            notes="Cardiovascular & blood pressure tracking",
        )
        created_patients += 1
        prior_rows = [
            _make_row("Total Cholesterol", 214.0, "2026-08-01", "csv", notes="Initial screening"),
            _make_row("Total Cholesterol", 198.0, "2026-10-15", "csv", notes="Follow-up"),
            _make_row("LDL Cholesterol", 118.0, "2026-08-01", "csv", notes="Initial screening"),
            _make_row("LDL Cholesterol", 106.0, "2026-10-15", "csv", notes="Follow-up"),
            _make_row("Systolic Blood Pressure", 128.0, "2026-08-01", "manual", notes="Clinic cuff"),
            _make_row("Systolic Blood Pressure", 121.0, "2026-10-15", "manual", notes="Clinic cuff"),
            _make_row("Diastolic Blood Pressure", 82.0, "2026-08-01", "manual", notes="Clinic cuff"),
            _make_row("Diastolic Blood Pressure", 78.0, "2026-10-15", "manual", notes="Clinic cuff"),
        ]
        created_results += db.add_lab_results_bulk(user_id, pid, prior_rows)

        rep_id, _ = _store_sample_report_file(
            user_id, pid, "elena_park_cardio_panel.png", "image/png"
        )
        created_reports += 1
        slip_rows = [
            _make_row("Total Cholesterol", 188.0, "2026-12-15", "report", rep_id, "From report: elena_park_cardio_panel.png"),
            _make_row("LDL Cholesterol", 94.0, "2026-12-15", "report", rep_id, "From report: elena_park_cardio_panel.png"),
            _make_row("Systolic Blood Pressure", 116.0, "2026-12-15", "report", rep_id, "From report: elena_park_cardio_panel.png"),
            _make_row("Diastolic Blood Pressure", 76.0, "2026-12-15", "report", rep_id, "From report: elena_park_cardio_panel.png"),
        ]
        inserted = db.add_lab_results_bulk(user_id, pid, slip_rows)
        db.update_report_extracted_count(user_id, rep_id, inserted)
        created_results += inserted

    return {
        "patients": created_patients,
        "reports": created_reports,
        "results": created_results,
    }
