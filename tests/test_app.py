"""Automated tests for Patient Health Tracker."""

from __future__ import annotations

import io
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from app import db
from app.analysis import evaluate_test_series
from app.hydration import build_water_summary
from app.main import app
from app.report_parser import build_sample_lab_pdf_bytes


class PatientHealthTrackerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        os.environ["PHT_DATA_DIR"] = self._tmpdir.name
        os.environ["PHT_SECRET_KEY"] = "test-secret-key-for-unit-tests"
        db.init_db()

    def tearDown(self) -> None:
        os.environ.pop("PHT_DATA_DIR", None)
        os.environ.pop("PHT_SECRET_KEY", None)
        self._tmpdir.cleanup()

    def _register_and_client(self, username: str = "caregiver1", name: str = "Alex Care") -> TestClient:
        client = TestClient(app)
        resp = client.post(
            "/register",
            data={
                "full_name": name,
                "username": username,
                "password": "password123",
                "confirm_password": "password123",
            },
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 303)
        self.assertEqual(resp.headers["location"], "/patients")
        return client

    def test_auth_required_and_login_flow(self) -> None:
        anon = TestClient(app)
        r = anon.get("/patients", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/login")

        r_login = anon.get("/login")
        self.assertEqual(r_login.status_code, 200)
        self.assertIn("Decision Support Notice", r_login.text)

        client = self._register_and_client("nurse_pat", "Pat Nurse")
        r_patients = client.get("/patients")
        self.assertEqual(r_patients.status_code, 200)
        self.assertIn("Pat Nurse", r_patients.text)

        # Logout and log back in
        client.post("/logout", follow_redirects=False)
        r_after_logout = client.get("/patients", follow_redirects=False)
        self.assertEqual(r_after_logout.status_code, 303)

        bad_login = client.post(
            "/login",
            data={"username": "nurse_pat", "password": "wrong"},
            follow_redirects=False,
        )
        self.assertEqual(bad_login.status_code, 401)

        good_login = client.post(
            "/login",
            data={"username": "nurse_pat", "password": "password123"},
            follow_redirects=False,
        )
        self.assertEqual(good_login.status_code, 303)

    def test_cross_user_privacy_isolation(self) -> None:
        user_a = self._register_and_client("user_a", "User A")
        user_b = self._register_and_client("user_b", "User B")

        r_create = user_a.post(
            "/patients",
            data={"full_name": "Private Patient", "date_of_birth": "1985-04-12", "sex": "Female"},
            follow_redirects=False,
        )
        self.assertEqual(r_create.status_code, 303)
        patient_url = r_create.headers["location"]

        # User B cannot view User A's patient dashboard, add page, or upload page
        self.assertEqual(user_b.get(patient_url).status_code, 404)
        self.assertEqual(user_b.get(f"{patient_url}/add").status_code, 404)
        self.assertEqual(user_b.get(f"{patient_url}/upload").status_code, 404)
        self.assertNotIn("Private Patient", user_b.get("/patients").text)

    def test_trend_classification_rules(self) -> None:
        # Improving (HbA1c moving down toward < 5.6)
        imp = evaluate_test_series([
            {"id": 1, "test_name": "HbA1c", "value": 8.0, "unit": "%", "ref_low": 4.0, "ref_high": 5.6, "better_direction": "lower", "test_date": "2026-01-01"},
            {"id": 2, "test_name": "HbA1c", "value": 7.1, "unit": "%", "ref_low": 4.0, "ref_high": 5.6, "better_direction": "lower", "test_date": "2026-04-01"},
        ])
        self.assertEqual(imp["status"], "improving")

        # Declining (LDL moving up away from <= 99)
        dec = evaluate_test_series([
            {"id": 1, "test_name": "LDL Cholesterol", "value": 95.0, "unit": "mg/dL", "ref_low": 0.0, "ref_high": 99.0, "better_direction": "lower", "test_date": "2026-01-01"},
            {"id": 2, "test_name": "LDL Cholesterol", "value": 135.0, "unit": "mg/dL", "ref_low": 0.0, "ref_high": 99.0, "better_direction": "lower", "test_date": "2026-04-01"},
        ])
        self.assertEqual(dec["status"], "declining")

        # Stable (Fasting Glucose steady inside 70-99)
        stb = evaluate_test_series([
            {"id": 1, "test_name": "Fasting Glucose", "value": 90.0, "unit": "mg/dL", "ref_low": 70.0, "ref_high": 99.0, "better_direction": "range", "test_date": "2026-01-01"},
            {"id": 2, "test_name": "Fasting Glucose", "value": 92.0, "unit": "mg/dL", "ref_low": 70.0, "ref_high": 99.0, "better_direction": "range", "test_date": "2026-04-01"},
        ])
        self.assertEqual(stb["status"], "stable")

        # Higher is better (eGFR dropping)
        egfr_dec = evaluate_test_series([
            {"id": 1, "test_name": "eGFR", "value": 85.0, "unit": "mL/min/1.73m2", "ref_low": 90.0, "ref_high": 120.0, "better_direction": "higher", "test_date": "2026-01-01"},
            {"id": 2, "test_name": "eGFR", "value": 68.0, "unit": "mL/min/1.73m2", "ref_low": 90.0, "ref_high": 120.0, "better_direction": "higher", "test_date": "2026-04-01"},
        ])
        self.assertEqual(egfr_dec["status"], "declining")

    def test_manual_entry_and_csv_seed_and_dashboard(self) -> None:
        client = self._register_and_client()
        r_pat = client.post("/patients", data={"full_name": "Jordan Lee"}, follow_redirects=False)
        pid = r_pat.headers["location"].split("/")[-1]

        # Seed sample CSV
        r_seed = client.post(f"/patients/{pid}/seed-csv", follow_redirects=True)
        self.assertEqual(r_seed.status_code, 200)
        html = r_seed.text
        self.assertIn("Medical Disclaimer:", html)
        self.assertIn("Improving", html)
        self.assertIn("Stable", html)
        self.assertIn("Declining", html)
        self.assertIn("<svg", html)

        # Manual custom test entry
        r_add = client.post(
            f"/patients/{pid}/add",
            data={
                "target_patient_id": pid,
                "test_preset": "__custom__",
                "custom_test_name": "Ferritin",
                "value": "45",
                "unit": "ng/mL",
                "ref_low": "30",
                "ref_high": "300",
                "better_direction": "range",
                "test_date": "2026-12-01",
                "notes": "Baseline iron store",
            },
            follow_redirects=True,
        )
        self.assertEqual(r_add.status_code, 200)
        self.assertIn("Ferritin", r_add.text)

        # CSV file upload
        csv_bytes = b"test_name,value,unit,test_date\nFerritin,75,ng/mL,2026-12-10\n"
        r_csv = client.post(
            f"/patients/{pid}/import-csv",
            files={"csv_file": ("labs.csv", csv_bytes, "text/csv")},
            follow_redirects=True,
        )
        self.assertEqual(r_csv.status_code, 200)
        self.assertIn("Imported 1 CSV result(s).", r_csv.text)

    def test_upload_pdf_and_image_reports(self) -> None:
        client = self._register_and_client()
        other_user = self._register_and_client("other_doc", "Other User")
        r_pat = client.post("/patients", data={"full_name": "Sam Taylor"}, follow_redirects=False)
        pid = r_pat.headers["location"].split("/")[-1]

        # Upload sample text PDF
        pdf_bytes = build_sample_lab_pdf_bytes()
        r_pdf = client.post(
            f"/patients/{pid}/upload",
            files={"report_file": ("lab_summary.pdf", pdf_bytes, "application/pdf")},
        )
        self.assertEqual(r_pdf.status_code, 200)
        self.assertIn("Detected 5 lab result(s)", r_pdf.text)
        self.assertIn("Fasting Glucose", r_pdf.text)

        # Confirm saving extracted rows from report #1
        r_confirm = client.post(
            f"/patients/{pid}/upload/1/confirm",
            data={
                "test_name": ["Fasting Glucose", "HbA1c"],
                "value": ["94", "6.6"],
                "unit": ["mg/dL", "%"],
                "test_date": ["2026-12-10", "2026-12-10"],
                "ref_low": ["70", "4.0"],
                "ref_high": ["99", "5.6"],
                "better_direction": ["range", "lower"],
            },
            follow_redirects=True,
        )
        self.assertEqual(r_confirm.status_code, 200)
        self.assertIn("Saved 2 result(s) from uploaded report.", r_confirm.text)

        # Report file is accessible to owner, blocked for other user & anonymous
        self.assertEqual(client.get(f"/patients/{pid}/reports/1/file").status_code, 200)
        self.assertEqual(other_user.get(f"/patients/{pid}/reports/1/file").status_code, 404)
        self.assertEqual(TestClient(app).get(f"/patients/{pid}/reports/1/file").status_code, 401)

        # Upload valid PNG image report
        img = Image.new("RGB", (120, 80), color=(245, 245, 245))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        r_img = client.post(
            f"/patients/{pid}/upload",
            files={"report_file": ("scan.png", buf.getvalue(), "image/png")},
        )
        self.assertEqual(r_img.status_code, 200)
        self.assertIn("Image saved privately", r_img.text)

        # Reject invalid extension
        r_bad = client.post(
            f"/patients/{pid}/upload",
            files={"report_file": ("notes.txt", b"hello", "text/plain")},
        )
        self.assertEqual(r_bad.status_code, 400)
        self.assertIn("Unsupported file type", r_bad.text)

    def test_water_intake_and_reminders(self) -> None:
        # Unit check for reminder timing logic
        base_now = datetime(2026, 12, 15, 14, 0, 0)
        default_settings = {
            "daily_goal_ml": 2000,
            "reminders_enabled": 1,
            "interval_minutes": 120,
            "start_time": "08:00",
            "end_time": "20:00",
        }
        due_empty = build_water_summary(default_settings, [], now=base_now)
        self.assertTrue(due_empty["reminder_due"])

        recent_log = build_water_summary(
            default_settings,
            [{"amount_ml": 500, "logged_time": "13:30"}],
            now=base_now,
        )
        self.assertFalse(recent_log["reminder_due"])
        self.assertEqual(recent_log["next_reminder_time"], "15:30")

        goal_done = build_water_summary(
            default_settings,
            [{"amount_ml": 2000, "logged_time": "13:00"}],
            now=base_now,
        )
        self.assertTrue(goal_done["goal_met"])
        self.assertFalse(goal_done["reminder_due"])

        # Integration check for routes & privacy isolation
        user_a = self._register_and_client("hydro_a", "Hydro A")
        user_b = self._register_and_client("hydro_b", "Hydro B")
        r_pat = user_a.post("/patients", data={"full_name": "Morgan Reid"}, follow_redirects=False)
        pid = r_pat.headers["location"].split("/")[-1]

        r_log = user_a.post(
            f"/patients/{pid}/water/log",
            data={"amount_ml": "500", "logged_time": "10:00"},
            follow_redirects=True,
        )
        self.assertEqual(r_log.status_code, 200)
        self.assertIn("500 mL", r_log.text)

        r_set = user_a.post(
            f"/patients/{pid}/water/settings",
            data={
                "daily_goal_ml": "2500",
                "reminders_enabled": "on",
                "interval_minutes": "60",
                "start_time": "09:00",
                "end_time": "21:00",
            },
            follow_redirects=True,
        )
        self.assertEqual(r_set.status_code, 200)
        self.assertIn("2500 mL", r_set.text)
        self.assertIn("Every 60 min", r_set.text)

        # User B cannot log water to User A's patient
        r_forbid = user_b.post(
            f"/patients/{pid}/water/log",
            data={"amount_ml": "250"},
            follow_redirects=False,
        )
        self.assertEqual(r_forbid.status_code, 404)

    def test_vercel_entrypoint_imports(self) -> None:
        import json

        vercel_cfg = json.loads(
            (Path(__file__).resolve().parent.parent / "vercel.json").read_text(encoding="utf-8")
        )
        self.assertIn("app/main.py", vercel_cfg.get("functions", {}))
        self.assertNotIn("rewrites", vercel_cfg)

    def test_seed_demo_patients_and_sample_report_downloads(self) -> None:
        client = self._register_and_client("demo_mgr", "Demo Manager")
        r_seed = client.post("/patients/seed-demo", follow_redirects=True)
        self.assertEqual(r_seed.status_code, 200)
        self.assertIn("Loaded 3 sample patient(s)", r_seed.text)
        self.assertIn("Jordan Lee", r_seed.text)
        self.assertIn("Sam Taylor", r_seed.text)
        self.assertIn("Elena Park", r_seed.text)

        # Idempotent second click
        r_seed2 = client.post("/patients/seed-demo", follow_redirects=True)
        self.assertEqual(r_seed2.status_code, 200)
        self.assertIn("already loaded", r_seed2.text)

        # Verify Sam Taylor dashboard + uploaded PDF report preview
        patients_html = client.get("/patients").text
        self.assertIn("Sam Taylor", patients_html)
        r_sam_upload = client.get("/patients/2/upload")
        self.assertEqual(r_sam_upload.status_code, 200)
        self.assertIn("sam_taylor_renal_thyroid_report.pdf", r_sam_upload.text)
        self.assertEqual(client.get("/patients/2/reports/2/file").status_code, 200)

        # Verify sample report download endpoints
        self.assertEqual(
            client.get("/sample-reports/jordan_lee_metabolic_report.pdf").status_code,
            200,
        )
        self.assertEqual(
            client.get("/sample-reports/elena_park_cardio_panel.png").status_code,
            200,
        )
        self.assertEqual(
            TestClient(app).get("/sample-reports/elena_park_cardio_panel.png", follow_redirects=False).status_code,
            303,
        )

    def test_postgres_helpers_and_report_db_blob_fallback(self) -> None:
        self.assertEqual(
            db.adapt_sql("SELECT * FROM users WHERE id = ? AND username = ?", True),
            "SELECT * FROM users WHERE id = %s AND username = %s",
        )
        prev_url = os.environ.pop("DATABASE_URL", None)
        try:
            self.assertFalse(db.is_postgres())
            os.environ["DATABASE_URL"] = "postgresql://user:pass@host/db"
            self.assertTrue(db.is_postgres())
        finally:
            os.environ.pop("DATABASE_URL", None)
            if prev_url is not None:
                os.environ["DATABASE_URL"] = prev_url

        client = self._register_and_client("blob_user", "Blob User")
        r_pat = client.post("/patients", data={"full_name": "Blob Patient"}, follow_redirects=False)
        pid = r_pat.headers["location"].split("/")[-1]
        pdf_bytes = build_sample_lab_pdf_bytes()
        r_up = client.post(
            f"/patients/{pid}/upload",
            files={"report_file": ("blob_check.pdf", pdf_bytes, "application/pdf")},
        )
        self.assertEqual(r_up.status_code, 200)

        # Delete disk copy; file endpoint should still serve bytes from DB file_data
        uploads_dir = db.get_uploads_dir()
        for f in uploads_dir.rglob("*.pdf"):
            f.unlink()
        r_file = client.get(f"/patients/{pid}/reports/1/file")
        self.assertEqual(r_file.status_code, 200)
        self.assertEqual(r_file.content, pdf_bytes)


if __name__ == "__main__":
    unittest.main()
