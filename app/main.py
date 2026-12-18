"""FastAPI web application for Patient Health Tracker."""

from __future__ import annotations

import os
import secrets
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app import db
from app.analysis import (
    STANDARD_TESTS,
    analyze_patient_results,
    canonicalize_test_name,
    find_standard_test,
)
from app.auth import (
    SESSION_COOKIE_NAME,
    SESSION_MAX_AGE_SECONDS,
    create_session_token,
    get_current_user,
    hash_password,
    verify_password,
)
from app.charts import render_test_chart_svg
from app.csv_import import SAMPLE_CSV_CONTENT, parse_lab_csv
from app.demo_seed import SAMPLE_DATA_DIR, SAMPLE_REPORT_FILES, seed_demo_patients_and_reports
from app.hydration import build_water_summary, summarize_patient_row_water
from app.report_parser import build_sample_lab_pdf_bytes, inspect_uploaded_report

BASE_DIR = Path(__file__).resolve().parent.parent
TEMPLATES = Jinja2Templates(directory=str(BASE_DIR / "templates"))
TEMPLATES.env.globals["sample_report_files"] = SAMPLE_REPORT_FILES
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB

ALLOWED_REPORT_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

DISCLAIMER_TEXT = (
    "Patient Health Tracker provides informational trend tracking and "
    "decision support only. It is not medical advice and does not provide a medical diagnosis. "
    "Always consult a qualified healthcare professional when interpreting lab results."
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    yield


app = FastAPI(title="Patient Health Tracker", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


_pg_initialized = False


@app.middleware("http")
async def _ensure_db_middleware(request: Request, call_next):
    global _pg_initialized
    if db.is_postgres():
        if not _pg_initialized:
            db.init_db()
            _pg_initialized = True
    elif not db.get_db_path().exists():
        db.init_db()
    return await call_next(request)


def _require_user(request: Request) -> dict[str, Any] | RedirectResponse:
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    return user


def _require_patient(user_id: int, patient_id: int) -> dict[str, Any]:
    patient = db.get_patient(user_id, patient_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Patient profile not found.")
    return patient


def _parse_opt_float(raw: str | None) -> float | None:
    if raw is None or not raw.strip():
        return None
    return float(raw.strip())


def _standard_tests_json_data() -> list[dict[str, Any]]:
    return [
        {
            "name": spec.name,
            "unit": spec.unit,
            "ref_low": spec.ref_low,
            "ref_high": spec.ref_high,
            "better_direction": spec.better_direction,
        }
        for spec in STANDARD_TESTS
    ]


@app.get("/", response_class=HTMLResponse)
def root(request: Request):
    user = get_current_user(request)
    if user:
        return RedirectResponse(url="/patients", status_code=303)
    return RedirectResponse(url="/login", status_code=303)


# ---------------------------------------------------------------------------
# Page 1: Login & Registration
# ---------------------------------------------------------------------------


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if get_current_user(request):
        return RedirectResponse(url="/patients", status_code=303)
    return TEMPLATES.TemplateResponse(
        request,
        "login.html",
        {
            "user": None,
            "disclaimer": DISCLAIMER_TEXT,
            "login_error": None,
            "register_error": None,
            "active_tab": "login",
        },
    )


@app.post("/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
):
    account = db.get_user_by_username(username)
    if not account or not verify_password(password, account["password_hash"]):
        return TEMPLATES.TemplateResponse(
            request,
            "login.html",
            {
                "user": None,
                "disclaimer": DISCLAIMER_TEXT,
                "login_error": "Invalid username or password.",
                "register_error": None,
                "active_tab": "login",
            },
            status_code=401,
        )

    token = create_session_token(int(account["id"]))
    resp = RedirectResponse(url="/patients", status_code=303)
    resp.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=bool(os.environ.get("VERCEL")),
    )
    return resp


@app.post("/register", response_class=HTMLResponse)
def register_submit(
    request: Request,
    full_name: str = Form(...),
    username: str = Form(...),
    password: str = Form(...),
    confirm_password: str = Form(...),
):
    clean_user = username.strip()
    clean_name = full_name.strip()
    error: str | None = None

    if len(clean_name) < 2:
        error = "Please enter your name (at least 2 characters)."
    elif len(clean_user) < 3 or " " in clean_user:
        error = "Username must be at least 3 characters with no spaces."
    elif len(password) < 6:
        error = "Password must be at least 6 characters."
    elif password != confirm_password:
        error = "Passwords do not match."
    elif db.get_user_by_username(clean_user):
        error = "That username is already registered."

    if error:
        return TEMPLATES.TemplateResponse(
            request,
            "login.html",
            {
                "user": None,
                "disclaimer": DISCLAIMER_TEXT,
                "login_error": None,
                "register_error": error,
                "active_tab": "register",
            },
            status_code=400,
        )

    user_id = db.create_user(clean_user, clean_name, hash_password(password))
    token = create_session_token(user_id)
    resp = RedirectResponse(url="/patients", status_code=303)
    resp.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=bool(os.environ.get("VERCEL")),
    )
    return resp


@app.post("/logout")
def logout():
    resp = RedirectResponse(url="/login", status_code=303)
    resp.delete_cookie(SESSION_COOKIE_NAME)
    return resp


# ---------------------------------------------------------------------------
# Page 2: Patient List
# ---------------------------------------------------------------------------


@app.get("/patients", response_class=HTMLResponse)
def patients_page(request: Request, msg: str | None = None):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user

    user_id = int(user["id"])
    patients = db.list_patients(user_id)
    now = datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    settings_map = db.list_all_water_settings(user_id)
    totals_map = db.get_water_totals_for_date(user_id, today_str)

    for p in patients:
        pid = int(p["id"])
        p_settings = settings_map.get(pid, db.DEFAULT_WATER_SETTINGS)
        p["water"] = summarize_patient_row_water(p_settings, totals_map.get(pid), now=now)

    due_patients = [p for p in patients if p["water"]["reminder_due"]]

    return TEMPLATES.TemplateResponse(
        request,
        "patients.html",
        {
            "user": user,
            "patients": patients,
            "due_patients": due_patients,
            "disclaimer": DISCLAIMER_TEXT,
            "msg": msg,
            "error": None,
        },
    )


@app.post("/patients", response_class=HTMLResponse)
def create_patient_submit(
    request: Request,
    full_name: str = Form(...),
    date_of_birth: str = Form(""),
    sex: str = Form(""),
    notes: str = Form(""),
):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user

    if len(full_name.strip()) < 2:
        user_id = int(user["id"])
        patients = db.list_patients(user_id)
        now = datetime.now()
        settings_map = db.list_all_water_settings(user_id)
        totals_map = db.get_water_totals_for_date(user_id, now.strftime("%Y-%m-%d"))
        for p in patients:
            pid = int(p["id"])
            p["water"] = summarize_patient_row_water(
                settings_map.get(pid, db.DEFAULT_WATER_SETTINGS),
                totals_map.get(pid),
                now=now,
            )
        return TEMPLATES.TemplateResponse(
            request,
            "patients.html",
            {
                "user": user,
                "patients": patients,
                "due_patients": [],
                "disclaimer": DISCLAIMER_TEXT,
                "msg": None,
                "error": "Patient name must be at least 2 characters.",
            },
            status_code=400,
        )

    patient_id = db.create_patient(
        int(user["id"]),
        full_name=full_name,
        date_of_birth=date_of_birth,
        sex=sex,
        notes=notes,
    )
    return RedirectResponse(url=f"/patients/{patient_id}", status_code=303)


@app.post("/patients/seed-demo")
def seed_demo_patients_submit(request: Request):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user
    counts = seed_demo_patients_and_reports(int(user["id"]))
    if counts["patients"] == 0:
        msg = "Demo patients (Jordan Lee, Sam Taylor, Elena Park) are already loaded."
    else:
        msg = (
            f"Loaded {counts['patients']} sample patient(s), "
            f"{counts['reports']} uploaded report(s), and {counts['results']} lab result(s)."
        )
    return RedirectResponse(url=f"/patients?{urlencode({'msg': msg})}", status_code=303)


@app.post("/patients/{patient_id}/delete")
def delete_patient_submit(request: Request, patient_id: int):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user
    user_id = int(user["id"])
    reports = db.list_uploaded_reports(user_id, patient_id)
    if db.delete_patient(user_id, patient_id):
        user_dir = db.get_uploads_dir() / str(user_id)
        for rep in reports:
            fpath = user_dir / rep["stored_filename"]
            if fpath.exists():
                fpath.unlink()
    return RedirectResponse(url="/patients?msg=Patient+profile+deleted.", status_code=303)


# ---------------------------------------------------------------------------
# Page 3: Patient Dashboard
# ---------------------------------------------------------------------------


@app.get("/patients/{patient_id}", response_class=HTMLResponse)
def dashboard_page(request: Request, patient_id: int, msg: str | None = None):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user
    user_id = int(user["id"])
    patient = _require_patient(user_id, patient_id)
    rows = db.list_lab_results(user_id, patient_id)
    analysis = analyze_patient_results(rows)

    for test in analysis["tests"]:
        test["svg_chart"] = render_test_chart_svg(test)

    now = datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    water_settings = db.get_water_settings(user_id, patient_id)
    water_logs = db.list_water_logs_for_date(user_id, patient_id, today_str)
    water_summary = build_water_summary(water_settings, water_logs, now=now)

    return TEMPLATES.TemplateResponse(
        request,
        "dashboard.html",
        {
            "user": user,
            "patient": patient,
            "analysis": analysis,
            "all_results": list(reversed(rows)),
            "water": water_summary,
            "water_logs": water_logs,
            "current_time_hhmm": now.strftime("%H:%M"),
            "disclaimer": DISCLAIMER_TEXT,
            "msg": msg,
        },
    )


@app.post("/patients/{patient_id}/water/log")
def log_water_submit(
    request: Request,
    patient_id: int,
    amount_ml: str = Form(...),
    logged_time: str = Form(""),
    note: str = Form(""),
    next_url: str = Form(""),
):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user
    user_id = int(user["id"])
    _require_patient(user_id, patient_id)

    try:
        parsed_ml = int(float(amount_ml.strip()))
    except ValueError:
        parsed_ml = 0

    target_base = "/patients" if next_url == "/patients" else f"/patients/{patient_id}"
    if parsed_ml < 25 or parsed_ml > 5000:
        return RedirectResponse(
            url=f"{target_base}?{urlencode({'msg': 'Water amount must be between 25 and 5000 mL.'})}",
            status_code=303,
        )

    now = datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    clean_time = logged_time.strip() or now.strftime("%H:%M")
    db.add_water_log(
        user_id=user_id,
        patient_id=patient_id,
        amount_ml=parsed_ml,
        logged_date=today_str,
        logged_time=clean_time,
        note=note,
    )
    return RedirectResponse(
        url=f"{target_base}?{urlencode({'msg': f'Logged {parsed_ml} mL water intake.'})}",
        status_code=303,
    )


@app.post("/patients/{patient_id}/water/{log_id}/delete")
def delete_water_log_submit(request: Request, patient_id: int, log_id: int):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user
    user_id = int(user["id"])
    _require_patient(user_id, patient_id)
    db.delete_water_log(user_id, patient_id, log_id)
    return RedirectResponse(
        url=f"/patients/{patient_id}?{urlencode({'msg': 'Water intake entry removed.'})}",
        status_code=303,
    )


@app.post("/patients/{patient_id}/water/settings")
def update_water_settings_submit(
    request: Request,
    patient_id: int,
    daily_goal_ml: str = Form("2000"),
    reminders_enabled: str | None = Form(None),
    interval_minutes: str = Form("120"),
    start_time: str = Form("08:00"),
    end_time: str = Form("20:00"),
):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user
    user_id = int(user["id"])
    _require_patient(user_id, patient_id)

    try:
        goal = max(500, min(6000, int(daily_goal_ml.strip())))
    except ValueError:
        goal = 2000
    try:
        interval = max(15, min(360, int(interval_minutes.strip())))
    except ValueError:
        interval = 120

    db.upsert_water_settings(
        user_id=user_id,
        patient_id=patient_id,
        daily_goal_ml=goal,
        reminders_enabled=(reminders_enabled == "on"),
        interval_minutes=interval,
        start_time=start_time or "08:00",
        end_time=end_time or "20:00",
    )
    return RedirectResponse(
        url=f"/patients/{patient_id}?{urlencode({'msg': 'Water reminder settings saved.'})}",
        status_code=303,
    )


@app.post("/patients/{patient_id}/seed-csv")
def seed_sample_csv(request: Request, patient_id: int):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user
    user_id = int(user["id"])
    _require_patient(user_id, patient_id)

    parsed_rows, _ = parse_lab_csv(SAMPLE_CSV_CONTENT)
    inserted = db.add_lab_results_bulk(user_id, patient_id, parsed_rows)
    return RedirectResponse(
        url=f"/patients/{patient_id}?msg=Seeded+{inserted}+sample+CSV+lab+results.",
        status_code=303,
    )


@app.post("/patients/{patient_id}/results/{result_id}/delete")
def delete_result_submit(request: Request, patient_id: int, result_id: int):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user
    user_id = int(user["id"])
    _require_patient(user_id, patient_id)
    db.delete_lab_result(user_id, patient_id, result_id)
    return RedirectResponse(
        url=f"/patients/{patient_id}?msg=Lab+result+deleted.",
        status_code=303,
    )


# ---------------------------------------------------------------------------
# Page 4: Add Result (Manual Form + CSV Import)
# ---------------------------------------------------------------------------


@app.get("/patients/{patient_id}/add", response_class=HTMLResponse)
def add_result_page(request: Request, patient_id: int):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user
    user_id = int(user["id"])
    patient = _require_patient(user_id, patient_id)
    patients = db.list_patients(user_id)

    return TEMPLATES.TemplateResponse(
        request,
        "add_result.html",
        {
            "user": user,
            "patient": patient,
            "patients": patients,
            "standard_tests": _standard_tests_json_data(),
            "today": date.today().strftime("%Y-%m-%d"),
            "disclaimer": DISCLAIMER_TEXT,
            "error": None,
            "csv_error": None,
        },
    )


@app.post("/patients/{patient_id}/add", response_class=HTMLResponse)
def add_result_submit(
    request: Request,
    patient_id: int,
    target_patient_id: int | None = Form(None),
    test_preset: str = Form(""),
    custom_test_name: str = Form(""),
    value: str = Form(...),
    unit: str = Form(""),
    ref_low: str = Form(""),
    ref_high: str = Form(""),
    better_direction: str = Form("range"),
    test_date: str = Form(...),
    notes: str = Form(""),
):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user
    user_id = int(user["id"])
    active_pid = target_patient_id or patient_id
    patient = _require_patient(user_id, active_pid)
    patients = db.list_patients(user_id)

    chosen_name = custom_test_name.strip() if test_preset == "__custom__" else test_preset.strip()
    if not chosen_name:
        chosen_name = custom_test_name.strip()

    error: str | None = None
    parsed_val: float | None = None
    parsed_low: float | None = None
    parsed_high: float | None = None

    if not chosen_name:
        error = "Please select a lab test or enter a custom test name."
    else:
        try:
            parsed_val = float(value.strip())
        except ValueError:
            error = "Result value must be a valid number."

    if not error:
        spec = find_standard_test(chosen_name)
        canonical_name = canonicalize_test_name(chosen_name)
        clean_unit = unit.strip() or (spec.unit if spec else "")
        if not clean_unit:
            error = "Please provide a measurement unit (e.g., mg/dL, %)."

    if not error:
        try:
            parsed_low = _parse_opt_float(ref_low)
            parsed_high = _parse_opt_float(ref_high)
        except ValueError:
            error = "Reference low and high values must be numbers if entered."

    if not error and parsed_low is not None and parsed_high is not None and parsed_low > parsed_high:
        error = "Reference low cannot be greater than reference high."

    if error:
        return TEMPLATES.TemplateResponse(
            request,
            "add_result.html",
            {
                "user": user,
                "patient": patient,
                "patients": patients,
                "standard_tests": _standard_tests_json_data(),
                "today": date.today().strftime("%Y-%m-%d"),
                "disclaimer": DISCLAIMER_TEXT,
                "error": error,
                "csv_error": None,
            },
            status_code=400,
        )

    direction = better_direction if better_direction in ("range", "lower", "higher") else "range"
    db.add_lab_result(
        user_id=user_id,
        patient_id=active_pid,
        test_name=canonical_name,
        value=parsed_val,  # type: ignore[arg-type]
        unit=clean_unit,
        ref_low=parsed_low,
        ref_high=parsed_high,
        better_direction=direction,
        test_date=test_date,
        source="manual",
        notes=notes,
    )
    return RedirectResponse(
        url=f"/patients/{active_pid}?{urlencode({'msg': f'Added {canonical_name} result.'})}",
        status_code=303,
    )


@app.post("/patients/{patient_id}/import-csv", response_class=HTMLResponse)
async def import_csv_submit(
    request: Request,
    patient_id: int,
    csv_file: UploadFile = File(...),
):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user
    user_id = int(user["id"])
    patient = _require_patient(user_id, patient_id)
    patients = db.list_patients(user_id)

    raw_bytes = await csv_file.read()
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        return TEMPLATES.TemplateResponse(
            request,
            "add_result.html",
            {
                "user": user,
                "patient": patient,
                "patients": patients,
                "standard_tests": _standard_tests_json_data(),
                "today": date.today().strftime("%Y-%m-%d"),
                "disclaimer": DISCLAIMER_TEXT,
                "error": None,
                "csv_error": "CSV file exceeds 10 MB limit.",
            },
            status_code=400,
        )

    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw_bytes.decode("latin-1")

    try:
        parsed_rows, row_errors = parse_lab_csv(text)
    except ValueError as exc:
        return TEMPLATES.TemplateResponse(
            request,
            "add_result.html",
            {
                "user": user,
                "patient": patient,
                "patients": patients,
                "standard_tests": _standard_tests_json_data(),
                "today": date.today().strftime("%Y-%m-%d"),
                "disclaimer": DISCLAIMER_TEXT,
                "error": None,
                "csv_error": str(exc),
            },
            status_code=400,
        )

    if not parsed_rows:
        err_msg = "No valid rows found in CSV."
        if row_errors:
            err_msg += " " + "; ".join(row_errors[:3])
        return TEMPLATES.TemplateResponse(
            request,
            "add_result.html",
            {
                "user": user,
                "patient": patient,
                "patients": patients,
                "standard_tests": _standard_tests_json_data(),
                "today": date.today().strftime("%Y-%m-%d"),
                "disclaimer": DISCLAIMER_TEXT,
                "error": None,
                "csv_error": err_msg,
            },
            status_code=400,
        )

    inserted = db.add_lab_results_bulk(user_id, patient_id, parsed_rows)
    msg = f"Imported {inserted} CSV result(s)."
    if row_errors:
        msg += f" Skipped {len(row_errors)} invalid row(s)."
    return RedirectResponse(url=f"/patients/{patient_id}?{urlencode({'msg': msg})}", status_code=303)


@app.get("/sample.csv")
def download_sample_csv(request: Request):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user
    return Response(
        content=SAMPLE_CSV_CONTENT,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="sample_lab_results.csv"'},
    )


# ---------------------------------------------------------------------------
# Page 5: Upload Report (PDF / Image)
# ---------------------------------------------------------------------------


@app.get("/patients/{patient_id}/upload", response_class=HTMLResponse)
def upload_report_page(request: Request, patient_id: int):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user
    user_id = int(user["id"])
    patient = _require_patient(user_id, patient_id)
    reports = db.list_uploaded_reports(user_id, patient_id)

    return TEMPLATES.TemplateResponse(
        request,
        "upload_report.html",
        {
            "user": user,
            "patient": patient,
            "reports": reports,
            "standard_tests": _standard_tests_json_data(),
            "today": date.today().strftime("%Y-%m-%d"),
            "disclaimer": DISCLAIMER_TEXT,
            "review_report": None,
            "inspection": None,
            "error": None,
        },
    )


@app.post("/patients/{patient_id}/upload", response_class=HTMLResponse)
async def upload_report_submit(
    request: Request,
    patient_id: int,
    report_file: UploadFile = File(...),
):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user
    user_id = int(user["id"])
    patient = _require_patient(user_id, patient_id)
    reports = db.list_uploaded_reports(user_id, patient_id)

    orig_name = Path(report_file.filename or "report").name
    ext = Path(orig_name).suffix.lower()
    if ext not in ALLOWED_REPORT_TYPES:
        return TEMPLATES.TemplateResponse(
            request,
            "upload_report.html",
            {
                "user": user,
                "patient": patient,
                "reports": reports,
                "standard_tests": _standard_tests_json_data(),
                "today": date.today().strftime("%Y-%m-%d"),
                "disclaimer": DISCLAIMER_TEXT,
                "review_report": None,
                "inspection": None,
                "error": "Unsupported file type. Upload a PDF, PNG, JPG, or WEBP file.",
            },
            status_code=400,
        )

    file_bytes = await report_file.read()
    if not file_bytes:
        return TEMPLATES.TemplateResponse(
            request,
            "upload_report.html",
            {
                "user": user,
                "patient": patient,
                "reports": reports,
                "standard_tests": _standard_tests_json_data(),
                "today": date.today().strftime("%Y-%m-%d"),
                "disclaimer": DISCLAIMER_TEXT,
                "review_report": None,
                "inspection": None,
                "error": "Uploaded file is empty.",
            },
            status_code=400,
        )

    if len(file_bytes) > MAX_UPLOAD_BYTES:
        return TEMPLATES.TemplateResponse(
            request,
            "upload_report.html",
            {
                "user": user,
                "patient": patient,
                "reports": reports,
                "standard_tests": _standard_tests_json_data(),
                "today": date.today().strftime("%Y-%m-%d"),
                "disclaimer": DISCLAIMER_TEXT,
                "review_report": None,
                "inspection": None,
                "error": "File exceeds the 10 MB limit.",
            },
            status_code=400,
        )

    canonical_mime = ALLOWED_REPORT_TYPES[ext]
    try:
        inspection = inspect_uploaded_report(file_bytes, orig_name, canonical_mime)
    except ValueError as exc:
        return TEMPLATES.TemplateResponse(
            request,
            "upload_report.html",
            {
                "user": user,
                "patient": patient,
                "reports": reports,
                "standard_tests": _standard_tests_json_data(),
                "today": date.today().strftime("%Y-%m-%d"),
                "disclaimer": DISCLAIMER_TEXT,
                "review_report": None,
                "inspection": None,
                "error": str(exc),
            },
            status_code=400,
        )

    stored_filename = f"{secrets.token_hex(12)}{ext}"
    if not db.is_postgres():
        user_upload_dir = db.get_uploads_dir() / str(user_id)
        user_upload_dir.mkdir(parents=True, exist_ok=True)
        (user_upload_dir / stored_filename).write_bytes(file_bytes)

    report_id = db.create_uploaded_report(
        user_id=user_id,
        patient_id=patient_id,
        original_filename=orig_name,
        stored_filename=stored_filename,
        content_type=canonical_mime,
        file_size=len(file_bytes),
        file_data=file_bytes,
    )
    review_report = db.get_uploaded_report(user_id, patient_id, report_id)
    reports = db.list_uploaded_reports(user_id, patient_id)

    return TEMPLATES.TemplateResponse(
        request,
        "upload_report.html",
        {
            "user": user,
            "patient": patient,
            "reports": reports,
            "standard_tests": _standard_tests_json_data(),
            "today": date.today().strftime("%Y-%m-%d"),
            "disclaimer": DISCLAIMER_TEXT,
            "review_report": review_report,
            "inspection": inspection,
            "error": None,
        },
    )


@app.post("/patients/{patient_id}/upload/{report_id}/confirm", response_class=HTMLResponse)
async def confirm_report_results(
    request: Request,
    patient_id: int,
    report_id: int,
):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user
    user_id = int(user["id"])
    patient = _require_patient(user_id, patient_id)
    report = db.get_uploaded_report(user_id, patient_id, report_id)
    if not report:
        raise HTTPException(status_code=404, detail="Uploaded report not found.")

    form = await request.form()
    names = form.getlist("test_name")
    values = form.getlist("value")
    units = form.getlist("unit")
    dates = form.getlist("test_date")
    ref_lows = form.getlist("ref_low")
    ref_highs = form.getlist("ref_high")
    directions = form.getlist("better_direction")

    rows_to_save: list[dict[str, Any]] = []
    for i in range(len(names)):
        raw_name = str(names[i]).strip()
        raw_val = str(values[i]).strip() if i < len(values) else ""
        if not raw_name and not raw_val:
            continue
        if not raw_name or not raw_val:
            continue
        try:
            val_num = float(raw_val)
        except ValueError:
            continue

        spec = find_standard_test(raw_name)
        canonical_name = canonicalize_test_name(raw_name)
        unit = (str(units[i]).strip() if i < len(units) else "") or (spec.unit if spec else "")
        if not unit:
            continue
        t_date = (str(dates[i]).strip() if i < len(dates) else "") or date.today().strftime("%Y-%m-%d")

        low_val: float | None = None
        high_val: float | None = None
        if i < len(ref_lows) and str(ref_lows[i]).strip():
            try:
                low_val = float(str(ref_lows[i]).strip())
            except ValueError:
                low_val = None
        elif spec:
            low_val = spec.ref_low

        if i < len(ref_highs) and str(ref_highs[i]).strip():
            try:
                high_val = float(str(ref_highs[i]).strip())
            except ValueError:
                high_val = None
        elif spec:
            high_val = spec.ref_high

        direction = (
            str(directions[i]).strip()
            if i < len(directions) and str(directions[i]).strip() in ("range", "lower", "higher")
            else (spec.better_direction if spec else "range")
        )

        rows_to_save.append(
            {
                "test_name": canonical_name,
                "value": val_num,
                "unit": unit,
                "ref_low": low_val,
                "ref_high": high_val,
                "better_direction": direction,
                "test_date": t_date,
                "source": "report",
                "report_id": report_id,
                "notes": f"From report: {report['original_filename']}",
            }
        )

    if not rows_to_save:
        reports = db.list_uploaded_reports(user_id, patient_id)
        return TEMPLATES.TemplateResponse(
            request,
            "upload_report.html",
            {
                "user": user,
                "patient": patient,
                "reports": reports,
                "standard_tests": _standard_tests_json_data(),
                "today": date.today().strftime("%Y-%m-%d"),
                "disclaimer": DISCLAIMER_TEXT,
                "review_report": report,
                "inspection": {
                    "kind": "pdf" if report["content_type"] == "application/pdf" else "image",
                    "extracted_text": "",
                    "rows": [],
                    "message": "Please enter at least one valid test name, numeric value, and unit to save.",
                },
                "error": "No valid lab rows were provided to save.",
            },
            status_code=400,
        )

    inserted = db.add_lab_results_bulk(user_id, patient_id, rows_to_save)
    db.update_report_extracted_count(user_id, report_id, inserted)
    return RedirectResponse(
        url=f"/patients/{patient_id}?msg=Saved+{inserted}+result(s)+from+uploaded+report.",
        status_code=303,
    )


@app.get("/patients/{patient_id}/reports/{report_id}/file")
def view_uploaded_report_file(request: Request, patient_id: int, report_id: int):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        raise HTTPException(status_code=401, detail="Authentication required.")
    user_id = int(user["id"])
    _require_patient(user_id, patient_id)
    report = db.get_uploaded_report_with_data(user_id, patient_id, report_id)
    if not report:
        raise HTTPException(status_code=404, detail="Report not found.")

    raw_bytes = report.get("file_data")
    if raw_bytes is not None:
        content = bytes(raw_bytes)
    else:
        fpath = db.get_uploads_dir() / str(user_id) / report["stored_filename"]
        if not fpath.exists():
            raise HTTPException(status_code=404, detail="Report file missing from storage.")
        content = fpath.read_bytes()

    return Response(
        content=content,
        media_type=report["content_type"],
        headers={
            "Content-Disposition": f'inline; filename="{report["original_filename"]}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@app.get("/sample-report.pdf")
def download_sample_report_pdf(request: Request):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user
    return Response(
        content=build_sample_lab_pdf_bytes(),
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="sample_lab_report.pdf"'},
    )


@app.get("/sample-reports/{filename}")
def download_sample_report_asset(request: Request, filename: str):
    user = _require_user(request)
    if isinstance(user, RedirectResponse):
        return user
    meta = SAMPLE_REPORT_FILES.get(filename)
    if not meta:
        raise HTTPException(status_code=404, detail="Sample report not found.")
    fpath = SAMPLE_DATA_DIR / filename
    if not fpath.exists():
        raise HTTPException(status_code=404, detail="Sample report file missing.")
    return Response(
        content=fpath.read_bytes(),
        media_type=meta["content_type"],
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
