"""SQLite database layer with strict per-user data isolation."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

BASE_DIR = Path(__file__).resolve().parent.parent


def get_data_dir() -> Path:
    env_dir = os.environ.get("PHT_DATA_DIR")
    if env_dir:
        path = Path(env_dir)
    elif os.environ.get("VERCEL"):
        path = Path("/tmp/pht_data")
    else:
        path = BASE_DIR / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_uploads_dir() -> Path:
    uploads = get_data_dir() / "uploads"
    uploads.mkdir(parents=True, exist_ok=True)
    return uploads


def get_db_path() -> Path:
    return get_data_dir() / "tracker.db"


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(get_db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                full_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS patients (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                full_name TEXT NOT NULL,
                date_of_birth TEXT,
                sex TEXT,
                notes TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS uploaded_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                patient_id INTEGER NOT NULL,
                original_filename TEXT NOT NULL,
                stored_filename TEXT NOT NULL,
                content_type TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                extracted_count INTEGER NOT NULL DEFAULT 0,
                uploaded_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
                FOREIGN KEY (patient_id) REFERENCES patients (id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS lab_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                patient_id INTEGER NOT NULL,
                test_name TEXT NOT NULL,
                value REAL NOT NULL,
                unit TEXT NOT NULL,
                ref_low REAL,
                ref_high REAL,
                better_direction TEXT NOT NULL DEFAULT 'range',
                test_date TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'manual',
                report_id INTEGER,
                notes TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
                FOREIGN KEY (patient_id) REFERENCES patients (id) ON DELETE CASCADE,
                FOREIGN KEY (report_id) REFERENCES uploaded_reports (id) ON DELETE SET NULL
            );

            CREATE INDEX IF NOT EXISTS idx_patients_user
                ON patients (user_id, full_name);
            CREATE INDEX IF NOT EXISTS idx_results_patient_date
                ON lab_results (user_id, patient_id, test_name, test_date, id);

            CREATE TABLE IF NOT EXISTS water_settings (
                patient_id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL,
                daily_goal_ml INTEGER NOT NULL DEFAULT 2000,
                reminders_enabled INTEGER NOT NULL DEFAULT 1,
                interval_minutes INTEGER NOT NULL DEFAULT 120,
                start_time TEXT NOT NULL DEFAULT '08:00',
                end_time TEXT NOT NULL DEFAULT '20:00',
                updated_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
                FOREIGN KEY (patient_id) REFERENCES patients (id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS water_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                patient_id INTEGER NOT NULL,
                amount_ml INTEGER NOT NULL,
                logged_date TEXT NOT NULL,
                logged_time TEXT NOT NULL,
                note TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
                FOREIGN KEY (patient_id) REFERENCES patients (id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_water_logs_patient_date
                ON water_logs (user_id, patient_id, logged_date, id);
            """
        )


def create_user(username: str, full_name: str, password_hash: str) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO users (username, full_name, password_hash, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (username.strip(), full_name.strip(), password_hash, _utc_now()),
        )
        return int(cur.lastrowid)


def get_user_by_username(username: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ? COLLATE NOCASE",
            (username.strip(),),
        ).fetchone()
        return dict(row) if row else None


def get_user_by_id(user_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, username, full_name, created_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        return dict(row) if row else None


def list_patients(user_id: int) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT p.*,
                   COUNT(r.id) AS result_count,
                   MAX(r.test_date) AS last_test_date
            FROM patients p
            LEFT JOIN lab_results r
                ON r.patient_id = p.id AND r.user_id = p.user_id
            WHERE p.user_id = ?
            GROUP BY p.id
            ORDER BY p.full_name COLLATE NOCASE ASC, p.id ASC
            """,
            (user_id,),
        ).fetchall()
        return [dict(row) for row in rows]


def get_patient(user_id: int, patient_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM patients WHERE id = ? AND user_id = ?",
            (patient_id, user_id),
        ).fetchone()
        return dict(row) if row else None


def create_patient(
    user_id: int,
    full_name: str,
    date_of_birth: str = "",
    sex: str = "",
    notes: str = "",
) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO patients (user_id, full_name, date_of_birth, sex, notes, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                full_name.strip(),
                date_of_birth.strip(),
                sex.strip(),
                notes.strip(),
                _utc_now(),
            ),
        )
        return int(cur.lastrowid)


def delete_patient(user_id: int, patient_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM patients WHERE id = ? AND user_id = ?",
            (patient_id, user_id),
        )
        return cur.rowcount > 0


def list_lab_results(user_id: int, patient_id: int) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT *
            FROM lab_results
            WHERE user_id = ? AND patient_id = ?
            ORDER BY test_date ASC, id ASC
            """,
            (user_id, patient_id),
        ).fetchall()
        return [dict(row) for row in rows]


def add_lab_result(
    user_id: int,
    patient_id: int,
    test_name: str,
    value: float,
    unit: str,
    ref_low: float | None,
    ref_high: float | None,
    better_direction: str,
    test_date: str,
    source: str = "manual",
    report_id: int | None = None,
    notes: str = "",
) -> int:
    patient = get_patient(user_id, patient_id)
    if not patient:
        raise ValueError("Patient not found for current user.")
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO lab_results (
                user_id, patient_id, test_name, value, unit,
                ref_low, ref_high, better_direction, test_date,
                source, report_id, notes, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                patient_id,
                test_name.strip(),
                float(value),
                unit.strip(),
                ref_low,
                ref_high,
                better_direction,
                test_date.strip(),
                source,
                report_id,
                notes.strip(),
                _utc_now(),
            ),
        )
        return int(cur.lastrowid)


def add_lab_results_bulk(
    user_id: int,
    patient_id: int,
    rows: list[dict[str, Any]],
) -> int:
    patient = get_patient(user_id, patient_id)
    if not patient:
        raise ValueError("Patient not found for current user.")
    if not rows:
        return 0
    now = _utc_now()
    with get_conn() as conn:
        conn.executemany(
            """
            INSERT INTO lab_results (
                user_id, patient_id, test_name, value, unit,
                ref_low, ref_high, better_direction, test_date,
                source, report_id, notes, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    user_id,
                    patient_id,
                    str(item["test_name"]).strip(),
                    float(item["value"]),
                    str(item["unit"]).strip(),
                    item.get("ref_low"),
                    item.get("ref_high"),
                    item.get("better_direction", "range"),
                    str(item["test_date"]).strip(),
                    item.get("source", "manual"),
                    item.get("report_id"),
                    str(item.get("notes", "")).strip(),
                    now,
                )
                for item in rows
            ],
        )
    return len(rows)


def delete_lab_result(user_id: int, patient_id: int, result_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM lab_results WHERE id = ? AND patient_id = ? AND user_id = ?",
            (result_id, patient_id, user_id),
        )
        return cur.rowcount > 0


def create_uploaded_report(
    user_id: int,
    patient_id: int,
    original_filename: str,
    stored_filename: str,
    content_type: str,
    file_size: int,
) -> int:
    patient = get_patient(user_id, patient_id)
    if not patient:
        raise ValueError("Patient not found for current user.")
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO uploaded_reports (
                user_id, patient_id, original_filename, stored_filename,
                content_type, file_size, uploaded_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                patient_id,
                original_filename,
                stored_filename,
                content_type,
                file_size,
                _utc_now(),
            ),
        )
        return int(cur.lastrowid)


def update_report_extracted_count(
    user_id: int, report_id: int, count: int
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE uploaded_reports
            SET extracted_count = ?
            WHERE id = ? AND user_id = ?
            """,
            (count, report_id, user_id),
        )


def get_uploaded_report(
    user_id: int, patient_id: int, report_id: int
) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT *
            FROM uploaded_reports
            WHERE id = ? AND patient_id = ? AND user_id = ?
            """,
            (report_id, patient_id, user_id),
        ).fetchone()
        return dict(row) if row else None


def list_uploaded_reports(
    user_id: int, patient_id: int
) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT *
            FROM uploaded_reports
            WHERE user_id = ? AND patient_id = ?
            ORDER BY uploaded_at DESC, id DESC
            """,
            (user_id, patient_id),
        ).fetchall()
        return [dict(row) for row in rows]


DEFAULT_WATER_SETTINGS: dict[str, Any] = {
    "daily_goal_ml": 2000,
    "reminders_enabled": 1,
    "interval_minutes": 120,
    "start_time": "08:00",
    "end_time": "20:00",
}


def get_water_settings(user_id: int, patient_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT patient_id, user_id, daily_goal_ml, reminders_enabled,
                   interval_minutes, start_time, end_time, updated_at
            FROM water_settings
            WHERE user_id = ? AND patient_id = ?
            """,
            (user_id, patient_id),
        ).fetchone()
        if row:
            return dict(row)
    return {
        "patient_id": patient_id,
        "user_id": user_id,
        **DEFAULT_WATER_SETTINGS,
        "updated_at": None,
    }


def upsert_water_settings(
    user_id: int,
    patient_id: int,
    daily_goal_ml: int,
    reminders_enabled: bool,
    interval_minutes: int,
    start_time: str,
    end_time: str,
) -> None:
    patient = get_patient(user_id, patient_id)
    if not patient:
        raise ValueError("Patient not found for current user.")
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO water_settings (
                patient_id, user_id, daily_goal_ml, reminders_enabled,
                interval_minutes, start_time, end_time, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(patient_id) DO UPDATE SET
                daily_goal_ml = excluded.daily_goal_ml,
                reminders_enabled = excluded.reminders_enabled,
                interval_minutes = excluded.interval_minutes,
                start_time = excluded.start_time,
                end_time = excluded.end_time,
                updated_at = excluded.updated_at
            """,
            (
                patient_id,
                user_id,
                int(daily_goal_ml),
                1 if reminders_enabled else 0,
                int(interval_minutes),
                start_time.strip(),
                end_time.strip(),
                _utc_now(),
            ),
        )


def add_water_log(
    user_id: int,
    patient_id: int,
    amount_ml: int,
    logged_date: str,
    logged_time: str,
    note: str = "",
) -> int:
    patient = get_patient(user_id, patient_id)
    if not patient:
        raise ValueError("Patient not found for current user.")
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO water_logs (
                user_id, patient_id, amount_ml, logged_date, logged_time, note, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                patient_id,
                int(amount_ml),
                logged_date.strip(),
                logged_time.strip(),
                note.strip(),
                _utc_now(),
            ),
        )
        return int(cur.lastrowid)


def list_water_logs_for_date(
    user_id: int, patient_id: int, logged_date: str
) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT *
            FROM water_logs
            WHERE user_id = ? AND patient_id = ? AND logged_date = ?
            ORDER BY logged_time DESC, id DESC
            """,
            (user_id, patient_id, logged_date),
        ).fetchall()
        return [dict(row) for row in rows]


def delete_water_log(user_id: int, patient_id: int, log_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM water_logs WHERE id = ? AND patient_id = ? AND user_id = ?",
            (log_id, patient_id, user_id),
        )
        return cur.rowcount > 0


def list_all_water_settings(user_id: int) -> dict[int, dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM water_settings WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        return {int(r["patient_id"]): dict(r) for r in rows}


def get_water_totals_for_date(
    user_id: int, logged_date: str
) -> dict[int, dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT patient_id,
                   COALESCE(SUM(amount_ml), 0) AS total_ml,
                   MAX(logged_time) AS last_time,
                   COUNT(id) AS entry_count
            FROM water_logs
            WHERE user_id = ? AND logged_date = ?
            GROUP BY patient_id
            """,
            (user_id, logged_date),
        ).fetchall()
        return {int(r["patient_id"]): dict(r) for r in rows}
