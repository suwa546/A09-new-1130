from __future__ import annotations

import json
import secrets
from typing import Any

from ..android.db import AndroidInspectionDB, utc_now_iso
from .appno import make_application_no
from .catalog import SYMPTOMS
from .errors import PrescanError

_CODES = ",".join(f"'{code}'" for code, _ in SYMPTOMS)
_SYMPTOM_CHECKS = (
    f"CHECK (symptom_code IN ({_CODES})),\n"
    "    CHECK ((symptom_code = 'OTHER' AND detail IS NOT NULL) OR (symptom_code <> 'OTHER' AND detail IS NULL))"
)
SYMPTOM_TABLE_MARIADB = f"""CREATE TABLE IF NOT EXISTS appraisal_symptoms (
    id INT NOT NULL AUTO_INCREMENT,
    case_id INT NOT NULL,
    symptom_code VARCHAR(32) NOT NULL,
    detail VARCHAR(200) NULL,
    recorded_at DATETIME(6) NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY (case_id) REFERENCES device_cases (id),
    UNIQUE (case_id, symptom_code),
    {_SYMPTOM_CHECKS}
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"""
SYMPTOM_TABLE_SQLITE = f"""CREATE TABLE IF NOT EXISTS appraisal_symptoms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    appraisal_id INTEGER NOT NULL,
    symptom_code VARCHAR(32) NOT NULL,
    detail VARCHAR(200) NULL,
    recorded_at TIMESTAMP NOT NULL,
    FOREIGN KEY (appraisal_id) REFERENCES pre_appraisals(id),
    UNIQUE (appraisal_id, symptom_code),
    {_SYMPTOM_CHECKS}
)"""


class PrescanStore:
    def __init__(self, db: AndroidInspectionDB):
        self.db = db
        with self.db.connect() as conn:
            conn.execute(SYMPTOM_TABLE_MARIADB if self.mariadb else SYMPTOM_TABLE_SQLITE)

    @property
    def mariadb(self) -> bool:
        return bool(self.db.database_url)

    def _owner(self) -> str:
        return "case_id = ? AND purpose = 'APPRAISAL'" if self.mariadb else "appraisal_id = ?"

    def _symptom_owner(self) -> str:
        return "case_id" if self.mariadb else "appraisal_id"

    def create_appraisal(
        self, model_name: str, capacity_gb: int, color: str, symptoms: list[str], other_text: str
    ) -> int:
        now = utc_now_iso()
        with self.db.connect() as conn:
            if self.mariadb:
                cur = conn.execute(
                    "INSERT INTO device_cases (case_status, appraisal_model_name, appraisal_capacity_gb, appraisal_color) "
                    "VALUES ('DRAFT', ?, ?, ?)",
                    (model_name, capacity_gb, color),
                )
            else:
                cur = conn.execute(
                    "INSERT INTO pre_appraisals (model_name, capacity_gb, color, grade, amount_yen, assessed_at) "
                    "VALUES (?, ?, ?, NULL, NULL, NULL)",
                    (model_name, capacity_gb, color),
                )
            appraisal_id = int(cur.lastrowid)
            for code in symptoms:
                conn.execute(
                    f"INSERT INTO appraisal_symptoms ({self._symptom_owner()}, symptom_code, detail, recorded_at) "
                    "VALUES (?, ?, ?, ?)",
                    (appraisal_id, code, other_text if code == "OTHER" else None, now),
                )
            return appraisal_id

    def symptoms(self, appraisal_id: int) -> tuple[list[str], str]:
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT symptom_code, detail FROM appraisal_symptoms WHERE {self._symptom_owner()} = ?",
                (appraisal_id,),
            ).fetchall()
        found = {r["symptom_code"]: r["detail"] for r in rows}
        codes = [code for code, _ in SYMPTOMS if code in found]
        return codes, found.get("OTHER") or ""

    def appraisal(self, appraisal_id: int) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            if self.mariadb:
                row = conn.execute(
                    "SELECT id, appraisal_model_name AS model_name, appraisal_capacity_gb AS capacity_gb, "
                    "appraisal_color AS color, appraisal_grade AS grade, appraisal_amount_yen AS amount_yen, "
                    "appraisal_assessed_at AS assessed_at, application_no "
                    "FROM device_cases WHERE id = ? AND appraisal_model_name IS NOT NULL",
                    (appraisal_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT p.id, p.model_name, p.capacity_gb, p.color, p.grade, p.amount_yen, p.assessed_at, a.application_no "
                    "FROM pre_appraisals p LEFT JOIN applications a ON a.appraisal_id = p.id WHERE p.id = ?",
                    (appraisal_id,),
                ).fetchone()
        return dict(row) if row else None

    def set_result(self, appraisal_id: int, grade: str | None, amount_yen: int | None, assessed_at: str | None) -> None:
        with self.db.connect() as conn:
            if self.mariadb:
                conn.execute(
                    "UPDATE device_cases SET appraisal_grade = ?, appraisal_amount_yen = ?, appraisal_assessed_at = ? "
                    "WHERE id = ? AND application_no IS NULL",
                    (grade, amount_yen, assessed_at, appraisal_id),
                )
            else:
                conn.execute(
                    "UPDATE pre_appraisals SET grade = ?, amount_yen = ?, assessed_at = ? WHERE id = ?",
                    (grade, amount_yen, assessed_at, appraisal_id),
                )

    def latest_photos(self, appraisal_id: int) -> dict[int, dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM photos WHERE {self._owner()} ORDER BY slot_no, attempt_no",
                (appraisal_id,),
            ).fetchall()
        return {int(r["slot_no"]): dict(r) for r in rows}

    def attempts(self, appraisal_id: int, slot_no: int) -> int:
        with self.db.connect() as conn:
            row = conn.execute(
                f"SELECT MAX(attempt_no) AS n FROM photos WHERE {self._owner()} AND slot_no = ?",
                (appraisal_id, slot_no),
            ).fetchone()
        return int(row["n"] or 0)

    def add_photo(self, appraisal_id: int, slot_no: int, object_key: str, accepted: bool) -> int:
        now = utc_now_iso()
        status = "ACCEPTED" if accepted else "RETAKE_NEEDED"
        with self.db.connect() as conn:
            last = conn.execute(
                f"SELECT MAX(attempt_no) AS n FROM photos WHERE {self._owner()} AND slot_no = ?",
                (appraisal_id, slot_no),
            ).fetchone()
            attempt = int(last["n"] or 0) + 1
            conn.execute(
                f"UPDATE photos SET quality_status = 'SUPERSEDED' WHERE {self._owner()} AND slot_no = ? AND quality_status = 'ACCEPTED'",
                (appraisal_id, slot_no),
            )
            if self.mariadb:
                conn.execute(
                    "INSERT INTO photos (case_id, purpose, inspection_id, slot_no, attempt_no, object_key, "
                    "quality_status, analysis_status, captured_at) VALUES (?, 'APPRAISAL', NULL, ?, ?, ?, ?, 'PENDING', ?)",
                    (appraisal_id, slot_no, attempt, object_key, status, now),
                )
                conn.execute(
                    "UPDATE device_cases SET appraisal_grade = NULL, appraisal_amount_yen = NULL, appraisal_assessed_at = NULL "
                    "WHERE id = ? AND application_no IS NULL",
                    (appraisal_id,),
                )
            else:
                conn.execute(
                    "INSERT INTO photos (appraisal_id, inspection_id, slot_no, attempt_no, object_key, "
                    "quality_status, analysis_status, captured_at) VALUES (?, NULL, ?, ?, ?, ?, 'PENDING', ?)",
                    (appraisal_id, slot_no, attempt, object_key, status, now),
                )
                conn.execute(
                    "UPDATE pre_appraisals SET grade = NULL, amount_yen = NULL, assessed_at = NULL WHERE id = ?",
                    (appraisal_id,),
                )
        return attempt

    def save_analysis(self, photo_id: int, defects: list[dict[str, Any]], status: str) -> None:
        self.db.save_photo_defects(photo_id, defects, status)

    def crack_count(self, appraisal_id: int) -> int:
        photos = self.latest_photos(appraisal_id)
        if not photos:
            return 0
        if self.mariadb:
            total = 0
            for p in photos.values():
                raw = p.get("defects") or "[]"
                items = json.loads(raw) if isinstance(raw, str) else raw
                total += sum(1 for d in items if str(d.get("defect_type", "")).upper() == "CRACK")
            return total
        ids = [p["id"] for p in photos.values()]
        marks = ",".join("?" for _ in ids)
        with self.db.connect() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS n FROM defects WHERE defect_type = 'CRACK' AND photo_id IN ({marks})", ids
            ).fetchone()
        return int(row["n"])

    def apply(self, appraisal_id: int, name: str, email: str, imei: str | None) -> tuple[str, bool]:
        now = utc_now_iso()
        with self.db.connect() as conn:
            if self.mariadb:
                row = conn.execute("SELECT application_no FROM device_cases WHERE id = ?", (appraisal_id,)).fetchone()
                if row and row["application_no"]:
                    return row["application_no"], True
                number = make_application_no(appraisal_id)
                cur = conn.execute(
                    "UPDATE device_cases SET case_status = 'APPLIED', application_no = ?, applicant_name = ?, "
                    "applicant_email = ?, declared_imei = ?, submitted_at = ? "
                    "WHERE id = ? AND case_status = 'DRAFT' AND application_no IS NULL",
                    (number, name, email, imei, now, appraisal_id),
                )
                if cur.rowcount != 1:
                    again = conn.execute("SELECT application_no FROM device_cases WHERE id = ?", (appraisal_id,)).fetchone()
                    if again and again["application_no"]:
                        return again["application_no"], True
                    raise PrescanError("ERR-15", "保存できませんでした。もう一度お試しください", 500)
                return number, False
            row = conn.execute("SELECT application_no FROM applications WHERE appraisal_id = ?", (appraisal_id,)).fetchone()
            if row:
                return row["application_no"], True
            cur = conn.execute(
                "INSERT INTO applications (application_no, appraisal_id, applicant_name, applicant_email, declared_imei, submitted_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                ("TMP-" + secrets.token_hex(8), appraisal_id, name, email, imei, now),
            )
            app_id = int(cur.lastrowid)
            number = make_application_no(app_id)
            conn.execute("UPDATE applications SET application_no = ? WHERE id = ?", (number, app_id))
            return number, False
