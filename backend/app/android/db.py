"""DB設計書（E001〜E020・制約R01〜R14）に準拠したSQLiteデータベース層。

後藤さん担当の `db/` や `backend/app/models/` と衝突しないよう、Androidモジュール内で完結させつつ
テーブル名・カラム名・複合FK・CHECK制約・業務ルール（R01〜R14）を設計書通り厳密に実装している。
将来PostgreSQL/SQLAlchemyへ移行する際もテーブル・カラム定義が一致するためそのまま統合可能。
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from .constants import (
    LOCK_ROUTE_DEFECTIVE,
    LOCK_ROUTE_RESET,
    LOCK_ROUTE_UNLOCK_REQUEST,
    RESULT_FAIL,
    RESULT_NA,
    RESULT_PASS,
    RESULT_UNKNOWN,
    SOURCE_AUTO,
    SOURCE_MANUAL,
    SOURCE_WEB,
    STAGE_FUNCTION_TEST,
    STAGE_INTERNAL,
    STAGE_LOCK_CHECK,
    STAGE_NFC_FELICA,
    STAGE_RECEPTION,
    STAGE_RESET,
    VALID_RESULTS,
    VALID_SOURCES,
)

DEFAULT_DB_PATH = Path(__file__).resolve().parents[2] / "android_inspection_dev.sqlite3"


def utc_now_iso() -> str:
    """UTCのISO-8601文字列を返す（DB設計書の全TIMESTAMPはUTC）。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

-- E001: アカウント (accounts)
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role VARCHAR(16) NOT NULL CHECK (role IN ('INSPECTOR', 'ADMIN')),
    display_name VARCHAR(100) NOT NULL,
    email_normalized VARCHAR(254) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT 1,
    created_at TIMESTAMP NOT NULL,
    last_login_at TIMESTAMP NULL
);

-- E002: 仮査定 (pre_appraisals)
CREATE TABLE IF NOT EXISTS pre_appraisals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    model_name VARCHAR(100) NOT NULL,
    capacity_gb SMALLINT NOT NULL,
    color VARCHAR(100) NOT NULL,
    grade CHAR(1) NULL,
    amount_yen INTEGER NULL CHECK (amount_yen IS NULL OR amount_yen >= 0),
    assessed_at TIMESTAMP NULL
);

-- E003: 買取申込 (applications)
CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_no VARCHAR(32) NOT NULL UNIQUE,
    appraisal_id INTEGER NOT NULL UNIQUE,
    applicant_name VARCHAR(100) NOT NULL,
    applicant_email VARCHAR(254) NOT NULL,
    declared_imei VARCHAR(15) NULL,
    submitted_at TIMESTAMP NOT NULL,
    FOREIGN KEY (appraisal_id) REFERENCES pre_appraisals(id)
);

-- E004: 受付端末 (received_devices)
CREATE TABLE IF NOT EXISTS received_devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER NULL UNIQUE,
    received_by INTEGER NOT NULL,
    received_at TIMESTAMP NOT NULL,
    FOREIGN KEY (application_id) REFERENCES applications(id),
    FOREIGN KEY (received_by) REFERENCES accounts(id)
);

-- E005: 検査 (inspections)  R03: UNIQUE(device_id, id)
CREATE TABLE IF NOT EXISTS inspections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id INTEGER NOT NULL,
    inspector_id INTEGER NOT NULL,
    model_name VARCHAR(100) NULL,
    capacity_gb SMALLINT NULL,
    imei VARCHAR(15) NULL,
    serial_number VARCHAR(80) NULL,
    os_version VARCHAR(100) NULL,
    battery_pct SMALLINT NULL,
    cycle_count INTEGER NULL,
    ai_grade CHAR(1) NULL,
    verified_grade CHAR(1) NULL,
    grade_reason VARCHAR(500) NULL,
    lock_route VARCHAR(24) NULL,
    started_at TIMESTAMP NOT NULL,
    completed_at TIMESTAMP NULL,
    UNIQUE (device_id, id),
    FOREIGN KEY (device_id) REFERENCES received_devices(id),
    FOREIGN KEY (inspector_id) REFERENCES accounts(id)
);

-- E006: 検査項目結果 (inspection_results)  R07
CREATE TABLE IF NOT EXISTS inspection_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inspection_id INTEGER NOT NULL,
    item_code VARCHAR(24) NOT NULL,
    source VARCHAR(12) NOT NULL CHECK (source IN ('AUTO', 'WEB', 'MANUAL')),
    result VARCHAR(16) NOT NULL CHECK (result IN ('PASS', 'FAIL', 'UNKNOWN', 'NA')),
    value_text VARCHAR(500) NULL,
    note VARCHAR(500) NULL,
    recorded_by INTEGER NULL,
    recorded_at TIMESTAMP NOT NULL,
    FOREIGN KEY (inspection_id) REFERENCES inspections(id),
    FOREIGN KEY (recorded_by) REFERENCES accounts(id)
);
CREATE INDEX IF NOT EXISTS idx_inspection_results_lookup
    ON inspection_results(inspection_id, item_code, recorded_at, id);

-- E007: 撮影画像 (photos)  R06
CREATE TABLE IF NOT EXISTS photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    appraisal_id INTEGER NULL,
    inspection_id INTEGER NULL,
    slot_no SMALLINT NOT NULL CHECK (slot_no BETWEEN 1 AND 12),
    attempt_no SMALLINT NOT NULL CHECK (attempt_no >= 1),
    object_key VARCHAR(512) NOT NULL UNIQUE,
    quality_status VARCHAR(16) NOT NULL,
    analysis_status VARCHAR(16) NOT NULL,
    captured_at TIMESTAMP NOT NULL,
    CHECK (
        (appraisal_id IS NOT NULL AND inspection_id IS NULL) OR
        (appraisal_id IS NULL AND inspection_id IS NOT NULL)
    ),
    FOREIGN KEY (appraisal_id) REFERENCES pre_appraisals(id),
    FOREIGN KEY (inspection_id) REFERENCES inspections(id)
);

-- E008: 傷検出 (defects)
CREATE TABLE IF NOT EXISTS defects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    photo_id INTEGER NOT NULL,
    defect_type VARCHAR(16) NOT NULL,
    x NUMERIC NOT NULL,
    y NUMERIC NOT NULL,
    width NUMERIC NOT NULL,
    height NUMERIC NOT NULL,
    confidence NUMERIC NOT NULL,
    detected_at TIMESTAMP NOT NULL,
    FOREIGN KEY (photo_id) REFERENCES photos(id)
);

-- E009: 利用制限照会 (restriction_checks)  R04: UNIQUE(inspection_id, id)
CREATE TABLE IF NOT EXISTS restriction_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inspection_id INTEGER NOT NULL,
    carrier VARCHAR(50) NOT NULL,
    source VARCHAR(12) NOT NULL,
    result VARCHAR(16) NOT NULL,
    carrier_result VARCHAR(40) NULL,
    checked_by INTEGER NULL,
    checked_at TIMESTAMP NOT NULL,
    UNIQUE (inspection_id, id),
    FOREIGN KEY (inspection_id) REFERENCES inspections(id),
    FOREIGN KEY (checked_by) REFERENCES accounts(id)
);

-- E011: 在庫・最終判定 (inventory)  R03, R04, R08, R09
CREATE TABLE IF NOT EXISTS inventory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id INTEGER NOT NULL UNIQUE,
    inspection_id INTEGER NOT NULL,
    restriction_check_id INTEGER NOT NULL,
    inventory_code VARCHAR(32) NOT NULL UNIQUE,
    buy_amount_yen INTEGER NOT NULL CHECK (buy_amount_yen >= 0),
    sell_amount_yen INTEGER NOT NULL CHECK (sell_amount_yen >= 0),
    sale_grade CHAR(1) NOT NULL CHECK (sale_grade IN ('A', 'B', 'C')),
    three_star_status VARCHAR(16) NOT NULL DEFAULT 'PENDING',
    status VARCHAR(16) NOT NULL,
    decided_by INTEGER NOT NULL,
    decided_at TIMESTAMP NOT NULL,
    registered_at TIMESTAMP NOT NULL,
    FOREIGN KEY (device_id) REFERENCES received_devices(id),
    FOREIGN KEY (device_id, inspection_id) REFERENCES inspections(device_id, id),
    FOREIGN KEY (inspection_id, restriction_check_id) REFERENCES restriction_checks(inspection_id, id),
    FOREIGN KEY (decided_by) REFERENCES accounts(id)
);

-- E012: 工程別作業時間 (stage_runs)  R05, R13
CREATE TABLE IF NOT EXISTS stage_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inspection_id INTEGER NULL,
    device_id INTEGER NOT NULL,
    staff_id INTEGER NOT NULL,
    stage_code VARCHAR(24) NOT NULL,
    started_at TIMESTAMP NOT NULL,
    finished_at TIMESTAMP NULL,
    CHECK (finished_at IS NULL OR finished_at >= started_at),
    FOREIGN KEY (device_id) REFERENCES received_devices(id),
    FOREIGN KEY (device_id, inspection_id) REFERENCES inspections(device_id, id),
    FOREIGN KEY (staff_id) REFERENCES accounts(id)
);

-- E013: 消去記録 (wipe_events)  R10: UNIQUE(device_id, id)
CREATE TABLE IF NOT EXISTS wipe_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id INTEGER NOT NULL,
    target VARCHAR(16) NOT NULL CHECK (target IN ('DEVICE', 'FELICA')),
    result VARCHAR(16) NOT NULL CHECK (result IN ('SUCCESS', 'FAIL', 'UNKNOWN')),
    performed_by INTEGER NOT NULL,
    performed_at TIMESTAMP NOT NULL,
    note VARCHAR(500) NULL,
    UNIQUE (device_id, id),
    FOREIGN KEY (device_id) REFERENCES received_devices(id),
    FOREIGN KEY (performed_by) REFERENCES accounts(id)
);

-- E014: 操作履歴 (audit_logs)  R13
CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id INTEGER NULL,
    actor_type VARCHAR(16) NOT NULL,
    action_code VARCHAR(40) NOT NULL,
    target_type VARCHAR(32) NOT NULL,
    target_id INTEGER NULL,
    outcome VARCHAR(16) NOT NULL,
    occurred_at TIMESTAMP NOT NULL,
    detail VARCHAR(500) NULL,
    FOREIGN KEY (actor_id) REFERENCES accounts(id)
);

-- E015: 検査台接続 (station_connections)  R05, R13
CREATE TABLE IF NOT EXISTS station_connections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    station_code VARCHAR(32) NOT NULL,
    slot_no SMALLINT NOT NULL,
    model_name VARCHAR(100) NULL,
    capacity_gb SMALLINT NULL,
    imei VARCHAR(15) NULL,
    serial_number VARCHAR(80) NULL,
    device_id INTEGER NULL,
    inspection_id INTEGER NULL,
    state VARCHAR(20) NOT NULL,
    current_stage VARCHAR(24) NULL,
    connected_at TIMESTAMP NOT NULL,
    disconnected_at TIMESTAMP NULL,
    CHECK (inspection_id IS NULL OR device_id IS NOT NULL),
    CHECK (disconnected_at IS NULL OR disconnected_at >= connected_at),
    FOREIGN KEY (device_id) REFERENCES received_devices(id),
    FOREIGN KEY (device_id, inspection_id) REFERENCES inspections(device_id, id)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_station_active_slot
    ON station_connections(station_code, slot_no)
    WHERE disconnected_at IS NULL;

-- E016: Web検査セッション (web_sessions)  R12
CREATE TABLE IF NOT EXISTS web_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inspection_id INTEGER NOT NULL,
    token_hash VARCHAR(128) NOT NULL UNIQUE,
    expires_at TIMESTAMP NOT NULL,
    completed_at TIMESTAMP NULL,
    purpose VARCHAR(12) NOT NULL CHECK (purpose IN ('DEVICE_TEST', 'NFC')),
    submission_key VARCHAR(64) NULL UNIQUE,
    payload_hash VARCHAR(128) NULL,
    received_at TIMESTAMP NULL,
    CHECK (
        (completed_at IS NULL AND submission_key IS NULL AND payload_hash IS NULL AND received_at IS NULL) OR
        (completed_at IS NOT NULL AND submission_key IS NOT NULL AND payload_hash IS NOT NULL AND received_at IS NOT NULL)
    ),
    FOREIGN KEY (inspection_id) REFERENCES inspections(id)
);

-- E017: 在庫状態変更履歴 (inventory_events)  R09
CREATE TABLE IF NOT EXISTS inventory_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inventory_id INTEGER NOT NULL,
    old_status VARCHAR(16) NULL,
    new_status VARCHAR(16) NOT NULL,
    actor_id INTEGER NOT NULL,
    occurred_at TIMESTAMP NOT NULL,
    FOREIGN KEY (inventory_id) REFERENCES inventory(id),
    FOREIGN KEY (actor_id) REFERENCES accounts(id)
);

-- E019: 解除依頼 (unlock_requests)  R11
CREATE TABLE IF NOT EXISTS unlock_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inspection_id INTEGER NOT NULL,
    request_text TEXT NOT NULL,
    note VARCHAR(1000) NULL,
    status VARCHAR(16) NOT NULL CHECK (status IN ('DRAFT', 'SENT', 'RESOLVED')),
    channel VARCHAR(20) NULL,
    sent_at TIMESTAMP NULL,
    created_by INTEGER NOT NULL,
    created_at TIMESTAMP NOT NULL,
    CHECK (
        (status = 'DRAFT') OR
        (status IN ('SENT', 'RESOLVED') AND channel IS NOT NULL AND sent_at IS NOT NULL)
    ),
    FOREIGN KEY (inspection_id) REFERENCES inspections(id),
    FOREIGN KEY (created_by) REFERENCES accounts(id)
);

-- E020: 初期化ジョブ (reset_jobs)  R05, R10
CREATE TABLE IF NOT EXISTS reset_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id INTEGER NOT NULL,
    inspection_id INTEGER NOT NULL,
    attempt_no INTEGER NOT NULL CHECK (attempt_no >= 1),
    status VARCHAR(16) NOT NULL CHECK (status IN ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'UNKNOWN')),
    requested_by INTEGER NOT NULL,
    started_at TIMESTAMP NULL,
    finished_at TIMESTAMP NULL,
    error_code VARCHAR(80) NULL,
    wipe_event_id INTEGER NULL,
    UNIQUE (device_id, attempt_no),
    CHECK (finished_at IS NULL OR started_at IS NULL OR finished_at >= started_at),
    FOREIGN KEY (device_id) REFERENCES received_devices(id),
    FOREIGN KEY (device_id, inspection_id) REFERENCES inspections(device_id, id),
    FOREIGN KEY (requested_by) REFERENCES accounts(id),
    FOREIGN KEY (device_id, wipe_event_id) REFERENCES wipe_events(device_id, id)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_reset_jobs_active_device
    ON reset_jobs(device_id)
    WHERE status IN ('QUEUED', 'RUNNING');
"""


class DomainRuleError(Exception):
    """DB設計書の制約・業務ルール（R01〜R14）違反を表す例外。"""

    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class AndroidInspectionDB:
    """Android内部検査フローのDB操作を提供するリポジトリクラス。"""

    def __init__(self, db_path: str | Path | None = None):
        env_path = os.environ.get("ANDROID_INSPECTION_DB_PATH")
        self.db_path = Path(db_path) if db_path else Path(env_path or DEFAULT_DB_PATH)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path))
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

    def init_db(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)
            self._seed_defaults(conn)

    def _seed_defaults(self, conn: sqlite3.Connection) -> None:
        """開発・画面確認用の初期データ（画面レイアウト資料の文教太郎・サンプル申込）を初回のみ作成。"""
        row = conn.execute("SELECT COUNT(*) AS cnt FROM accounts").fetchone()
        if row and row["cnt"] > 0:
            return
        now = utc_now_iso()
        conn.execute(
            """
            INSERT INTO accounts (id, role, display_name, email_normalized, password_hash, is_active, created_at)
            VALUES
                (1, 'INSPECTOR', '文教太郎', 'taro@example.com', ?, 1, ?),
                (2, 'ADMIN', '文教次郎', 'jiro@example.com', ?, 1, ?)
            """,
            (sha256_hex("demo-inspector-password"), now, sha256_hex("demo-admin-password"), now),
        )
        # 資料PC-04に準拠したサンプル仮査定・買取申込
        conn.execute(
            """
            INSERT INTO pre_appraisals (id, model_name, capacity_gb, color, grade, amount_yen, assessed_at)
            VALUES
                (1, 'Google Pixel 8', 128, 'Obsidian', 'B', 38000, ?),
                (2, 'Galaxy S23', 256, 'Phantom Black', 'A', 52000, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO applications
                (id, application_no, appraisal_id, applicant_name, applicant_email, declared_imei, submitted_at)
            VALUES
                (1, 'A0000000002', 1, '文教太郎', 'seller-pixel@example.com', '351234567890123', ?),
                (2, 'A0000000003', 2, '文教花子', 'seller-galaxy@example.com', '359876543210987', ?)
            """,
            (now, now),
        )

    def _log_audit(
        self,
        conn: sqlite3.Connection,
        actor_id: int | None,
        actor_type: str,
        action_code: str,
        target_type: str,
        target_id: int | None,
        outcome: str,
        detail: str | None = None,
    ) -> None:
        conn.execute(
            """
            INSERT INTO audit_logs
                (actor_id, actor_type, action_code, target_type, target_id, outcome, occurred_at, detail)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (actor_id, actor_type, action_code, target_type, target_id, outcome, utc_now_iso(), detail),
        )

    def _start_or_switch_stage(
        self,
        conn: sqlite3.Connection,
        device_id: int,
        inspection_id: int | None,
        staff_id: int,
        stage_code: str,
    ) -> None:
        now = utc_now_iso()
        # 未完了の直前工程を終了させる
        conn.execute(
            """
            UPDATE stage_runs
            SET finished_at = ?
            WHERE device_id = ? AND finished_at IS NULL
            """,
            (now, device_id),
        )
        conn.execute(
            """
            INSERT INTO stage_runs (inspection_id, device_id, staff_id, stage_code, started_at, finished_at)
            VALUES (?, ?, ?, ?, ?, NULL)
            """,
            (inspection_id, device_id, staff_id, stage_code, now),
        )

    def _assert_inspection_editable(self, conn: sqlite3.Connection, inspection_id: int) -> sqlite3.Row:
        """R07: 在庫で採用済みの検査結果は変更禁止。"""
        insp = conn.execute("SELECT * FROM inspections WHERE id = ?", (inspection_id,)).fetchone()
        if not insp:
            raise DomainRuleError("NOT_FOUND", f"検査ID {inspection_id} が見つかりません。", 404)
        inv = conn.execute("SELECT id FROM inventory WHERE inspection_id = ?", (inspection_id,)).fetchone()
        if inv:
            raise DomainRuleError(
                "R07_LOCKED_BY_INVENTORY",
                "在庫に採用済みの検査結果は変更できません。明示的な再検査を開始してください。",
                409,
            )
        return insp

    # ------------------------------------------------------------------ PC-03: 検査台接続 (E015)
    def sync_station_connections(
        self,
        detected_devices: list[dict[str, Any]],
        station_code: str = "STATION-01",
    ) -> list[dict[str, Any]]:
        """ADB検出端末を E015 station_connections と同期し、アクティブな一覧を返す。"""
        now = utc_now_iso()
        with self.connect() as conn:
            active_rows = conn.execute(
                """
                SELECT * FROM station_connections
                WHERE station_code = ? AND disconnected_at IS NULL
                ORDER BY slot_no ASC
                """,
                (station_code,),
            ).fetchall()

            by_serial = {r["serial_number"]: dict(r) for r in active_rows if r["serial_number"]}
            used_slots = {r["slot_no"] for r in active_rows}
            detected_serials = {d["serial_number"] for d in detected_devices if d.get("serial_number")}

            # 切断された実機端末（DEMO- で始まらないもの）を切断扱いへ
            for row in active_rows:
                sn = row["serial_number"] or ""
                if sn and not sn.startswith("DEMO-") and sn not in detected_serials:
                    conn.execute(
                        "UPDATE station_connections SET state = 'DISCONNECTED', disconnected_at = ? WHERE id = ?",
                        (now, row["id"]),
                    )
                    used_slots.discard(row["slot_no"])

            # 新規・既存接続端末を更新
            for dev in detected_devices:
                sn = dev["serial_number"]
                if sn in by_serial:
                    existing = by_serial[sn]
                    conn.execute(
                        """
                        UPDATE station_connections
                        SET model_name = COALESCE(?, model_name),
                            capacity_gb = COALESCE(?, capacity_gb),
                            imei = COALESCE(?, imei)
                        WHERE id = ?
                        """,
                        (dev.get("model_name"), dev.get("capacity_gb"), dev.get("imei"), existing["id"]),
                    )
                else:
                    slot = 1
                    while slot in used_slots:
                        slot += 1
                    used_slots.add(slot)
                    conn.execute(
                        """
                        INSERT INTO station_connections
                            (station_code, slot_no, model_name, capacity_gb, imei, serial_number,
                             device_id, inspection_id, state, current_stage, connected_at, disconnected_at)
                        VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, 'NEW', NULL, ?, NULL)
                        """,
                        (
                            station_code,
                            slot,
                            dev.get("model_name"),
                            dev.get("capacity_gb"),
                            dev.get("imei"),
                            sn,
                            now,
                        ),
                    )

            rows = conn.execute(
                """
                SELECT sc.*, i.os_version, i.lock_route
                FROM station_connections sc
                LEFT JOIN inspections i ON i.id = sc.inspection_id
                WHERE sc.station_code = ? AND sc.disconnected_at IS NULL
                ORDER BY sc.slot_no ASC
                """,
                (station_code,),
            ).fetchall()
            return [dict(r) for r in rows]

    def list_station_connections(self, station_code: str = "STATION-01") -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT sc.*, i.os_version, i.lock_route
                FROM station_connections sc
                LEFT JOIN inspections i ON i.id = sc.inspection_id
                WHERE sc.station_code = ? AND sc.disconnected_at IS NULL
                ORDER BY sc.slot_no ASC
                """,
                (station_code,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_station_connection(self, connection_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM station_connections WHERE id = ?", (connection_id,)).fetchone()
            return dict(row) if row else None

    def disconnect_station_connection(self, connection_id: int) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE station_connections SET state = 'DISCONNECTED', disconnected_at = ? WHERE id = ?",
                (utc_now_iso(), connection_id),
            )

    # ------------------------------------------------------------------ PC-04: 申込検索・受付 (E003, E004, E005)
    def search_applications(
        self,
        application_no: str | None = None,
        imei: str | None = None,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            query = """
                SELECT
                    a.id,
                    a.application_no,
                    a.appraisal_id,
                    a.applicant_name,
                    a.applicant_email,
                    a.declared_imei,
                    a.submitted_at,
                    p.model_name,
                    p.capacity_gb,
                    p.color,
                    p.grade,
                    p.amount_yen,
                    CASE WHEN rd.id IS NOT NULL THEN 1 ELSE 0 END AS already_received
                FROM applications a
                JOIN pre_appraisals p ON p.id = a.appraisal_id
                LEFT JOIN received_devices rd ON rd.application_id = a.id
                WHERE 1 = 1
            """
            params: list[Any] = []
            if application_no:
                query += " AND a.application_no LIKE ?"
                params.append(f"%{application_no.strip()}%")
            if imei:
                query += " AND a.declared_imei = ?"
                params.append(imei.strip())
            query += " ORDER BY a.submitted_at DESC LIMIT 20"
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    def create_reception(
        self,
        connection_id: int,
        staff_id: int = 1,
        application_id: int | None = None,
        device_info: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """PC-04: 受付登録（E004 received_devices + E005 inspections + E012 stage_runs + E015更新）。"""
        now = utc_now_iso()
        with self.connect() as conn:
            sc = conn.execute("SELECT * FROM station_connections WHERE id = ?", (connection_id,)).fetchone()
            if not sc:
                raise DomainRuleError("NOT_FOUND", "指定された検査台接続が見つかりません。", 404)
            if sc["inspection_id"] is not None:
                return self._get_inspection_bundle(conn, sc["inspection_id"])

            if application_id is not None:
                used = conn.execute(
                    "SELECT id FROM received_devices WHERE application_id = ?", (application_id,)
                ).fetchone()
                if used:
                    raise DomainRuleError(
                        "R11_DUPLICATE_APPLICATION",
                        "この申込IDはすでに別の受付端末にひも付いています。",
                        409,
                    )

            info = device_info or {}
            model_name = info.get("model_name") or sc["model_name"]
            capacity_gb = info.get("capacity_gb") or sc["capacity_gb"]
            imei = info.get("imei") or sc["imei"]
            serial_number = info.get("serial_number") or sc["serial_number"]
            os_version = info.get("os_version")

            cur_rd = conn.execute(
                """
                INSERT INTO received_devices (application_id, received_by, received_at)
                VALUES (?, ?, ?)
                """,
                (application_id, staff_id, now),
            )
            device_id = int(cur_rd.lastrowid)

            cur_insp = conn.execute(
                """
                INSERT INTO inspections
                    (device_id, inspector_id, model_name, capacity_gb, imei, serial_number, os_version, started_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (device_id, staff_id, model_name, capacity_gb, imei, serial_number, os_version, now),
            )
            inspection_id = int(cur_insp.lastrowid)

            # Android対象外2項目（サイレントスイッチ・3Dタッチ）を初期記録
            for na_code in ("SILENT_SWITCH", "FORCE_TOUCH"):
                conn.execute(
                    """
                    INSERT INTO inspection_results
                        (inspection_id, item_code, source, result, value_text, note, recorded_by, recorded_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (inspection_id, na_code, SOURCE_AUTO, RESULT_NA, "Android非搭載", "Android対象外項目", staff_id, now),
                )

            conn.execute(
                """
                UPDATE station_connections
                SET device_id = ?, inspection_id = ?, model_name = ?, capacity_gb = ?,
                    imei = ?, serial_number = ?, state = 'IN_PROGRESS', current_stage = ?
                WHERE id = ?
                """,
                (device_id, inspection_id, model_name, capacity_gb, imei, serial_number, STAGE_LOCK_CHECK, connection_id),
            )

            self._start_or_switch_stage(conn, device_id, inspection_id, staff_id, STAGE_RECEPTION)
            self._start_or_switch_stage(conn, device_id, inspection_id, staff_id, STAGE_LOCK_CHECK)
            self._log_audit(
                conn,
                staff_id,
                "STAFF",
                "RECEPTION_CREATED",
                "inspections",
                inspection_id,
                "SUCCESS",
                f"device_id={device_id}, application_id={application_id}",
            )
            return self._get_inspection_bundle(conn, inspection_id)

    def link_application_to_device(self, device_id: int, application_id: int, staff_id: int = 1) -> dict[str, Any]:
        """R11: 申込なしで受け付けた端末に後から申込をひも付ける。"""
        with self.connect() as conn:
            rd = conn.execute("SELECT * FROM received_devices WHERE id = ?", (device_id,)).fetchone()
            if not rd:
                raise DomainRuleError("NOT_FOUND", "受付端末が見つかりません。", 404)
            dup = conn.execute(
                "SELECT id FROM received_devices WHERE application_id = ? AND id != ?",
                (application_id, device_id),
            ).fetchone()
            if dup:
                raise DomainRuleError("R11_DUPLICATE_APPLICATION", "その申込はすでに別の端末にひも付いています。", 409)
            conn.execute("UPDATE received_devices SET application_id = ? WHERE id = ?", (application_id, device_id))
            self._log_audit(
                conn,
                staff_id,
                "STAFF",
                "APPLICATION_LINKED",
                "received_devices",
                device_id,
                "SUCCESS",
                f"application_id={application_id}",
            )
            insp = conn.execute(
                "SELECT id FROM inspections WHERE device_id = ? ORDER BY id DESC LIMIT 1", (device_id,)
            ).fetchone()
            return self._get_inspection_bundle(conn, insp["id"])

    # ------------------------------------------------------------------ PC-05 / PC-06: ロック分岐・解除依頼 (E019)
    def set_lock_route(self, inspection_id: int, lock_route: str, staff_id: int = 1) -> dict[str, Any]:
        if lock_route not in (LOCK_ROUTE_RESET, LOCK_ROUTE_UNLOCK_REQUEST, LOCK_ROUTE_DEFECTIVE):
            raise DomainRuleError("INVALID_LOCK_ROUTE", f"不正なロック分岐です: {lock_route}")

        with self.connect() as conn:
            insp = self._assert_inspection_editable(conn, inspection_id)
            device_id = insp["device_id"]
            conn.execute("UPDATE inspections SET lock_route = ? WHERE id = ?", (lock_route, inspection_id))

            if lock_route == LOCK_ROUTE_RESET:
                next_stage, state = STAGE_RESET, "IN_PROGRESS"
            elif lock_route == LOCK_ROUTE_UNLOCK_REQUEST:
                next_stage, state = STAGE_LOCK_CHECK, "ON_HOLD"
            else:
                next_stage, state = STAGE_LOCK_CHECK, "DEFECTIVE"
                conn.execute("UPDATE inspections SET completed_at = ? WHERE id = ?", (utc_now_iso(), inspection_id))

            conn.execute(
                """
                UPDATE station_connections
                SET state = ?, current_stage = ?
                WHERE inspection_id = ? AND disconnected_at IS NULL
                """,
                (state, next_stage, inspection_id),
            )
            self._start_or_switch_stage(conn, device_id, inspection_id, staff_id, next_stage)
            self._log_audit(
                conn, staff_id, "STAFF", "LOCK_ROUTE_SET", "inspections", inspection_id, "SUCCESS", lock_route
            )
            return self._get_inspection_bundle(conn, inspection_id)

    def create_or_update_unlock_request(
        self,
        inspection_id: int,
        request_text: str,
        note: str | None,
        status: str,
        channel: str | None,
        staff_id: int = 1,
    ) -> dict[str, Any]:
        """R11: application_idがNULLの端末はDRAFTのみ許可。SENT/RESOLVEDは申込連絡先・channel・sent_at必須。"""
        if status not in ("DRAFT", "SENT", "RESOLVED"):
            raise DomainRuleError("INVALID_STATUS", f"不正な状態です: {status}")

        with self.connect() as conn:
            insp = self._assert_inspection_editable(conn, inspection_id)
            rd = conn.execute("SELECT * FROM received_devices WHERE id = ?", (insp["device_id"],)).fetchone()

            sent_at: str | None = None
            if status in ("SENT", "RESOLVED"):
                if not rd or rd["application_id"] is None:
                    raise DomainRuleError(
                        "R11_NO_APPLICATION",
                        "申込なしの端末は解除依頼の下書き・保留保存（DRAFT）のみ可能です。先に申込をひも付けてください。",
                        400,
                    )
                app_row = conn.execute(
                    "SELECT applicant_name, applicant_email FROM applications WHERE id = ?",
                    (rd["application_id"],),
                ).fetchone()
                if not app_row or not app_row["applicant_name"] or not app_row["applicant_email"]:
                    raise DomainRuleError(
                        "R11_MISSING_CONTACT",
                        "申込の氏名・メールアドレスが不足しているため送信できません。",
                        400,
                    )
                if not channel:
                    raise DomainRuleError(
                        "R11_MISSING_CHANNEL",
                        "送信済み（SENT）または解除完了（RESOLVED）にするには連絡方法（channel）が必要です。",
                        400,
                    )
                sent_at = utc_now_iso()

            now = utc_now_iso()
            cur = conn.execute(
                """
                INSERT INTO unlock_requests
                    (inspection_id, request_text, note, status, channel, sent_at, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (inspection_id, request_text, note, status, channel, sent_at, staff_id, now),
            )
            req_id = int(cur.lastrowid)

            conn.execute(
                "UPDATE inspections SET lock_route = ? WHERE id = ?",
                (LOCK_ROUTE_UNLOCK_REQUEST, inspection_id),
            )
            conn.execute(
                """
                UPDATE station_connections
                SET state = 'ON_HOLD', current_stage = ?
                WHERE inspection_id = ? AND disconnected_at IS NULL
                """,
                (STAGE_LOCK_CHECK, inspection_id),
            )
            self._log_audit(
                conn,
                staff_id,
                "STAFF",
                f"UNLOCK_REQUEST_{status}",
                "unlock_requests",
                req_id,
                "SUCCESS",
                f"inspection_id={inspection_id}",
            )
            row = conn.execute("SELECT * FROM unlock_requests WHERE id = ?", (req_id,)).fetchone()
            return dict(row)

    # ------------------------------------------------------------------ PC-18: 初期化ジョブ & 消去記録 (E020, E013, R10)
    def start_reset_job(self, inspection_id: int, staff_id: int = 1) -> dict[str, Any]:
        """R10: 端末ごとにQUEUED/RUNNINGは最大1件、(device_id, attempt_no)はUQ。"""
        with self.connect() as conn:
            insp = self._assert_inspection_editable(conn, inspection_id)
            device_id = insp["device_id"]

            active = conn.execute(
                "SELECT id FROM reset_jobs WHERE device_id = ? AND status IN ('QUEUED', 'RUNNING')",
                (device_id,),
            ).fetchone()
            if active:
                raise DomainRuleError(
                    "R10_CONCURRENT_RESET",
                    "この端末ではすでに初期化ジョブが進行中です。",
                    409,
                )

            max_row = conn.execute(
                "SELECT COALESCE(MAX(attempt_no), 0) AS max_no FROM reset_jobs WHERE device_id = ?",
                (device_id,),
            ).fetchone()
            attempt_no = int(max_row["max_no"]) + 1
            now = utc_now_iso()

            cur = conn.execute(
                """
                INSERT INTO reset_jobs
                    (device_id, inspection_id, attempt_no, status, requested_by, started_at, finished_at)
                VALUES (?, ?, ?, 'RUNNING', ?, ?, NULL)
                """,
                (device_id, inspection_id, attempt_no, staff_id, now),
            )
            job_id = int(cur.lastrowid)
            conn.execute(
                """
                UPDATE station_connections
                SET state = 'RESETTING', current_stage = ?
                WHERE inspection_id = ? AND disconnected_at IS NULL
                """,
                (STAGE_RESET, inspection_id),
            )
            self._start_or_switch_stage(conn, device_id, inspection_id, staff_id, STAGE_RESET)
            return dict(conn.execute("SELECT * FROM reset_jobs WHERE id = ?", (job_id,)).fetchone())

    def finish_reset_job(
        self,
        job_id: int,
        status: str,
        staff_id: int = 1,
        error_code: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """R10: SUCCEEDED->SUCCESS / FAILED->FAIL / UNKNOWNでは成功記録を作らない。同一トランザクション確定。"""
        if status not in ("SUCCEEDED", "FAILED", "UNKNOWN"):
            raise DomainRuleError("INVALID_RESET_STATUS", f"不正な初期化結果状態です: {status}")

        now = utc_now_iso()
        with self.connect() as conn:
            job = conn.execute("SELECT * FROM reset_jobs WHERE id = ?", (job_id,)).fetchone()
            if not job:
                raise DomainRuleError("NOT_FOUND", f"初期化ジョブ {job_id} が見つかりません。", 404)

            device_id = job["device_id"]
            inspection_id = job["inspection_id"]
            wipe_event_id: int | None = None

            if status in ("SUCCEEDED", "FAILED"):
                wipe_result = "SUCCESS" if status == "SUCCEEDED" else "FAIL"
                cur_w = conn.execute(
                    """
                    INSERT INTO wipe_events (device_id, target, result, performed_by, performed_at, note)
                    VALUES (?, 'DEVICE', ?, ?, ?, ?)
                    """,
                    (device_id, wipe_result, staff_id, now, note),
                )
                wipe_event_id = int(cur_w.lastrowid)
            elif status == "UNKNOWN":
                # R10: UNKNOWNで成功記録を作らない（UNKNOWN記録のみ、またはNULL）
                cur_w = conn.execute(
                    """
                    INSERT INTO wipe_events (device_id, target, result, performed_by, performed_at, note)
                    VALUES (?, 'DEVICE', 'UNKNOWN', ?, ?, ?)
                    """,
                    (device_id, staff_id, now, note or "初期化結果不明"),
                )
                wipe_event_id = int(cur_w.lastrowid)

            conn.execute(
                """
                UPDATE reset_jobs
                SET status = ?, finished_at = ?, error_code = ?, wipe_event_id = ?
                WHERE id = ?
                """,
                (status, now, error_code, wipe_event_id, job_id),
            )

            next_stage = STAGE_INTERNAL if status == "SUCCEEDED" else STAGE_RESET
            next_state = "IN_PROGRESS" if status == "SUCCEEDED" else "RESET_FAILED"
            conn.execute(
                """
                UPDATE station_connections
                SET state = ?, current_stage = ?
                WHERE inspection_id = ? AND disconnected_at IS NULL
                """,
                (next_state, next_stage, inspection_id),
            )
            if status == "SUCCEEDED":
                self._start_or_switch_stage(conn, device_id, inspection_id, staff_id, STAGE_INTERNAL)

            self._log_audit(
                conn,
                staff_id,
                "STAFF",
                f"RESET_JOB_{status}",
                "reset_jobs",
                job_id,
                "SUCCESS" if status == "SUCCEEDED" else "FAIL",
                f"wipe_event_id={wipe_event_id}, error_code={error_code}",
            )
            return dict(conn.execute("SELECT * FROM reset_jobs WHERE id = ?", (job_id,)).fetchone())

    # ------------------------------------------------------------------ PC-07 / PC-08 / PC-09: 検査情報・項目結果 (E005, E006)
    def update_inspection_device_info(
        self,
        inspection_id: int,
        info: dict[str, Any],
        staff_id: int = 1,
        advance_stage: str | None = None,
    ) -> dict[str, Any]:
        with self.connect() as conn:
            insp = self._assert_inspection_editable(conn, inspection_id)
            conn.execute(
                """
                UPDATE inspections
                SET model_name = COALESCE(?, model_name),
                    capacity_gb = COALESCE(?, capacity_gb),
                    imei = COALESCE(?, imei),
                    serial_number = COALESCE(?, serial_number),
                    os_version = COALESCE(?, os_version),
                    battery_pct = COALESCE(?, battery_pct),
                    cycle_count = COALESCE(?, cycle_count)
                WHERE id = ?
                """,
                (
                    info.get("model_name"),
                    info.get("capacity_gb"),
                    info.get("imei"),
                    info.get("serial_number"),
                    info.get("os_version"),
                    info.get("battery_pct"),
                    info.get("cycle_count"),
                    inspection_id,
                ),
            )
            conn.execute(
                """
                UPDATE station_connections
                SET model_name = COALESCE(?, model_name),
                    capacity_gb = COALESCE(?, capacity_gb),
                    imei = COALESCE(?, imei),
                    serial_number = COALESCE(?, serial_number)
                WHERE inspection_id = ? AND disconnected_at IS NULL
                """,
                (
                    info.get("model_name"),
                    info.get("capacity_gb"),
                    info.get("imei"),
                    info.get("serial_number"),
                    inspection_id,
                ),
            )
            if advance_stage:
                conn.execute(
                    """
                    UPDATE station_connections
                    SET current_stage = ?, state = 'IN_PROGRESS'
                    WHERE inspection_id = ? AND disconnected_at IS NULL
                    """,
                    (advance_stage, inspection_id),
                )
                self._start_or_switch_stage(conn, insp["device_id"], inspection_id, staff_id, advance_stage)
            return self._get_inspection_bundle(conn, inspection_id)

    def record_inspection_results(
        self,
        inspection_id: int,
        items: list[dict[str, Any]],
        source: str,
        recorded_by: int | None = None,
        stage_code: str | None = None,
    ) -> dict[str, Any]:
        """E006 inspection_results へ追記する（R07: 全履歴を保持し、採用判定時にMANUAL最新を優先）。"""
        if source not in VALID_SOURCES:
            raise DomainRuleError("INVALID_SOURCE", f"不正な取得方法です: {source}")

        now = utc_now_iso()
        with self.connect() as conn:
            insp = self._assert_inspection_editable(conn, inspection_id)
            for item in items:
                code = str(item["item_code"]).strip()
                res = str(item["result"]).strip().upper()
                if res not in VALID_RESULTS:
                    raise DomainRuleError("INVALID_RESULT", f"不正な結果値です: {res}")
                conn.execute(
                    """
                    INSERT INTO inspection_results
                        (inspection_id, item_code, source, result, value_text, note, recorded_by, recorded_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        inspection_id,
                        code,
                        source,
                        res,
                        item.get("value_text"),
                        item.get("note"),
                        recorded_by,
                        now,
                    ),
                )
            if stage_code:
                conn.execute(
                    """
                    UPDATE station_connections
                    SET current_stage = ?, state = 'IN_PROGRESS'
                    WHERE inspection_id = ? AND disconnected_at IS NULL
                    """,
                    (stage_code, inspection_id),
                )
                if recorded_by:
                    self._start_or_switch_stage(conn, insp["device_id"], inspection_id, recorded_by, stage_code)
            return self._get_inspection_bundle(conn, inspection_id)

    def record_felica_wipe(
        self,
        inspection_id: int,
        result: str = "SUCCESS",
        staff_id: int = 1,
        note: str | None = None,
    ) -> dict[str, Any]:
        """PC-09: FeliCaデータ消去記録（E013 wipe_events target='FELICA' + E012作業時間）。"""
        if result not in ("SUCCESS", "FAIL", "UNKNOWN"):
            raise DomainRuleError("INVALID_RESULT", f"不正な消去結果です: {result}")
        now = utc_now_iso()
        with self.connect() as conn:
            insp = self._assert_inspection_editable(conn, inspection_id)
            device_id = insp["device_id"]
            cur = conn.execute(
                """
                INSERT INTO wipe_events (device_id, target, result, performed_by, performed_at, note)
                VALUES (?, 'FELICA', ?, ?, ?, ?)
                """,
                (device_id, result, staff_id, now, note),
            )
            wipe_id = int(cur.lastrowid)
            # FeliCa消去時刻を工程別作業時間にも反映（スライド48処理フロー⑤）
            conn.execute(
                """
                INSERT INTO stage_runs (inspection_id, device_id, staff_id, stage_code, started_at, finished_at)
                VALUES (?, ?, ?, 'FELICA_WIPE', ?, ?)
                """,
                (inspection_id, device_id, staff_id, now, now),
            )
            self._log_audit(
                conn,
                staff_id,
                "STAFF",
                "FELICA_WIPE_RECORDED",
                "wipe_events",
                wipe_id,
                result,
                f"inspection_id={inspection_id}",
            )
            return self._get_inspection_bundle(conn, inspection_id)

    # ------------------------------------------------------------------ E016: Web検査セッション (R12)
    def create_web_session(
        self,
        inspection_id: int,
        purpose: str = "DEVICE_TEST",
        ttl_minutes: int = 30,
        staff_id: int = 1,
    ) -> dict[str, Any]:
        if purpose not in ("DEVICE_TEST", "NFC"):
            raise DomainRuleError("INVALID_PURPOSE", f"不正な用途です: {purpose}")

        raw_token = secrets.token_urlsafe(24)
        token_hash = sha256_hex(raw_token)
        expires_at = (datetime.now(timezone.utc) + timedelta(minutes=ttl_minutes)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        with self.connect() as conn:
            insp = self._assert_inspection_editable(conn, inspection_id)
            cur = conn.execute(
                """
                INSERT INTO web_sessions (inspection_id, token_hash, expires_at, purpose)
                VALUES (?, ?, ?, ?)
                """,
                (inspection_id, token_hash, expires_at, purpose),
            )
            session_id = int(cur.lastrowid)
            target_stage = STAGE_FUNCTION_TEST if purpose == "DEVICE_TEST" else STAGE_NFC_FELICA
            conn.execute(
                """
                UPDATE station_connections
                SET current_stage = ?, state = 'IN_PROGRESS'
                WHERE inspection_id = ? AND disconnected_at IS NULL
                """,
                (target_stage, inspection_id),
            )
            self._start_or_switch_stage(conn, insp["device_id"], inspection_id, staff_id, target_stage)
            return {
                "id": session_id,
                "inspection_id": inspection_id,
                "token": raw_token,
                "purpose": purpose,
                "expires_at": expires_at,
            }

    def get_web_session_by_token(self, token: str) -> dict[str, Any]:
        token_hash = sha256_hex(token)
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT ws.*, i.model_name, i.imei, i.serial_number, i.os_version,
                       rd.application_id, a.application_no
                FROM web_sessions ws
                JOIN inspections i ON i.id = ws.inspection_id
                JOIN received_devices rd ON rd.id = i.device_id
                LEFT JOIN applications a ON a.id = rd.application_id
                WHERE ws.token_hash = ?
                """,
                (token_hash,),
            ).fetchone()
            if not row:
                raise DomainRuleError("SESSION_NOT_FOUND", "Web検査セッションが見つかりません。", 404)
            data = dict(row)
            now = utc_now_iso()
            data["is_expired"] = now > data["expires_at"]
            data["is_completed"] = data["completed_at"] is not None
            return data

    def submit_web_session(
        self,
        token: str,
        submission_key: str,
        items: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """R12: 期限検証・全フィールド同時確定・同一キー同一内容再送は既存成功・内容違いは409拒否。
        R07: 遅延Web結果で手動確定を上書きしない（履歴追記し採用解決でMANUALを優先）。
        """
        token_hash = sha256_hex(token)
        canonical_payload = json.dumps(
            sorted(
                [
                    {
                        "item_code": str(x["item_code"]),
                        "result": str(x["result"]).upper(),
                        "value_text": x.get("value_text"),
                        "note": x.get("note"),
                    }
                    for x in items
                ],
                key=lambda d: d["item_code"],
            ),
            ensure_ascii=False,
            sort_keys=True,
        )
        payload_hash = sha256_hex(canonical_payload)
        now = utc_now_iso()

        with self.connect() as conn:
            ws = conn.execute("SELECT * FROM web_sessions WHERE token_hash = ?", (token_hash,)).fetchone()
            if not ws:
                raise DomainRuleError("SESSION_NOT_FOUND", "Web検査セッションが見つかりません。", 404)

            # 確定済みセッションへの再送チェック（R12）
            if ws["completed_at"] is not None:
                if ws["submission_key"] == submission_key and ws["payload_hash"] == payload_hash:
                    return {
                        "idempotent_replay": True,
                        "session_id": ws["id"],
                        "inspection_id": ws["inspection_id"],
                        "completed_at": ws["completed_at"],
                    }
                raise DomainRuleError(
                    "R12_SUBMISSION_CONFLICT",
                    "このセッションはすでに別内容（または別キー）で確定済みです。確定済み内容は変更できません。",
                    409,
                )

            # 期限切れチェック（R12）
            if now > ws["expires_at"]:
                raise DomainRuleError(
                    "R12_SESSION_EXPIRED",
                    "有効期限が切れています。PCから検査をやり直してください。",
                    410,
                )

            # 送信キー重複チェック（他セッションで使用済みなら拒否）
            dup_key = conn.execute(
                "SELECT id FROM web_sessions WHERE submission_key = ?", (submission_key,)
            ).fetchone()
            if dup_key:
                raise DomainRuleError("R12_DUPLICATE_KEY", "同じ送信キーがすでに使われています。", 409)

            self._assert_inspection_editable(conn, ws["inspection_id"])

            # 結果保存とセッション確定を同一トランザクションで実行（R12）
            for item in items:
                res = str(item["result"]).upper()
                if res not in VALID_RESULTS:
                    raise DomainRuleError("INVALID_RESULT", f"不正な結果値です: {res}")
                conn.execute(
                    """
                    INSERT INTO inspection_results
                        (inspection_id, item_code, source, result, value_text, note, recorded_by, recorded_at)
                    VALUES (?, ?, ?, ?, ?, ?, NULL, ?)
                    """,
                    (
                        ws["inspection_id"],
                        str(item["item_code"]),
                        SOURCE_WEB,
                        res,
                        item.get("value_text"),
                        item.get("note"),
                        now,
                    ),
                )

            conn.execute(
                """
                UPDATE web_sessions
                SET completed_at = ?, submission_key = ?, payload_hash = ?, received_at = ?
                WHERE id = ?
                """,
                (now, submission_key, payload_hash, now, ws["id"]),
            )
            self._log_audit(
                conn,
                None,
                "DEVICE_WEB",
                "WEB_SESSION_SUBMITTED",
                "web_sessions",
                ws["id"],
                "SUCCESS",
                f"purpose={ws['purpose']}, items={len(items)}",
            )
            return {
                "idempotent_replay": False,
                "session_id": ws["id"],
                "inspection_id": ws["inspection_id"],
                "completed_at": now,
            }

    # ------------------------------------------------------------------ R07: 採用結果の解決・検査バンドル取得
    def get_inspection_bundle(self, inspection_id: int) -> dict[str, Any]:
        with self.connect() as conn:
            return self._get_inspection_bundle(conn, inspection_id)

    def _get_inspection_bundle(self, conn: sqlite3.Connection, inspection_id: int) -> dict[str, Any]:
        insp = conn.execute("SELECT * FROM inspections WHERE id = ?", (inspection_id,)).fetchone()
        if not insp:
            raise DomainRuleError("NOT_FOUND", f"検査ID {inspection_id} が見つかりません。", 404)

        rd = conn.execute("SELECT * FROM received_devices WHERE id = ?", (insp["device_id"],)).fetchone()
        app_row = None
        if rd and rd["application_id"]:
            app_row = conn.execute(
                """
                SELECT a.*, p.model_name AS appraisal_model, p.capacity_gb AS appraisal_capacity_gb,
                       p.grade AS appraisal_grade, p.amount_yen AS appraisal_amount_yen
                FROM applications a
                JOIN pre_appraisals p ON p.id = a.appraisal_id
                WHERE a.id = ?
                """,
                (rd["application_id"],),
            ).fetchone()

        conn_row = conn.execute(
            """
            SELECT * FROM station_connections
            WHERE inspection_id = ?
            ORDER BY id DESC LIMIT 1
            """,
            (inspection_id,),
        ).fetchone()

        raw_results = [
            dict(r)
            for r in conn.execute(
                """
                SELECT * FROM inspection_results
                WHERE inspection_id = ?
                ORDER BY recorded_at DESC, id DESC
                """,
                (inspection_id,),
            ).fetchall()
        ]
        effective_results = self._resolve_effective_results(raw_results)

        reset_jobs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM reset_jobs WHERE inspection_id = ? ORDER BY attempt_no DESC",
                (inspection_id,),
            ).fetchall()
        ]
        wipe_events = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM wipe_events WHERE device_id = ? ORDER BY id DESC",
                (insp["device_id"],),
            ).fetchall()
        ]
        unlock_requests = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM unlock_requests WHERE inspection_id = ? ORDER BY id DESC",
                (inspection_id,),
            ).fetchall()
        ]
        web_sessions = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, inspection_id, expires_at, completed_at, purpose, submission_key, received_at
                FROM web_sessions
                WHERE inspection_id = ?
                ORDER BY id DESC
                """,
                (inspection_id,),
            ).fetchall()
        ]
        stage_runs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM stage_runs WHERE device_id = ? ORDER BY id DESC",
                (insp["device_id"],),
            ).fetchall()
        ]

        return {
            "inspection": dict(insp),
            "received_device": dict(rd) if rd else None,
            "application": dict(app_row) if app_row else None,
            "station_connection": dict(conn_row) if conn_row else None,
            "effective_results": effective_results,
            "raw_results": raw_results,
            "reset_jobs": reset_jobs,
            "wipe_events": wipe_events,
            "unlock_requests": unlock_requests,
            "web_sessions": web_sessions,
            "stage_runs": stage_runs,
        }

    @staticmethod
    def _resolve_effective_results(raw_results: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """R07: 同じ inspection_id・item_code では MANUAL の最新を優先。
        MANUALがなければ recorded_at・id の降順で採用する。
        """
        by_code: dict[str, list[dict[str, Any]]] = {}
        for row in raw_results:
            by_code.setdefault(row["item_code"], []).append(row)

        resolved: dict[str, dict[str, Any]] = {}
        for code, rows in by_code.items():
            # rowsはすでに recorded_at DESC, id DESC 順
            manual_rows = [r for r in rows if r["source"] == SOURCE_MANUAL]
            resolved[code] = manual_rows[0] if manual_rows else rows[0]
        return resolved
