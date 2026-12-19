"""Android検査の永続化。XAMPPは11テーブル版、開発用SQLiteは従来形式を使う。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import parse_qs, unquote, urlparse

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
    STAGE_LABELS,
    STAGE_APPEARANCE,
    STAGE_LOCK_CHECK,
    STAGE_NFC_FELICA,
    STAGE_RECEPTION,
    STAGE_RESET,
    VALID_RESULTS,
    VALID_SOURCES,
)

DEFAULT_DB_PATH = Path(__file__).resolve().parents[2] / "android_inspection_dev.sqlite3"

LOCAL_ENV_PATH = Path(__file__).resolve().parents[3] / ".env"
MYSQL_COMPATIBLE_SCHEMES = {"mysql", "mysql+pymysql", "mariadb", "mariadb+pymysql"}
INVENTORY_STATUSES = {"INSPECTED": "検査済", "LISTED": "出品中", "出品済": "出品中", "SOLD": "販売済"}
WORK_STAGES = {**STAGE_LABELS, STAGE_APPEARANCE: "外観検査", "FELICA_WIPE": "FeliCa消去"}
RESTRICTION_LABELS = {
    "○": "○", "〇": "○", "◯": "○", "△": "△", "×": "×", "✕": "×",
    "OK": "○", "NG": "×", "UNKNOWN": "不明", "-": "不明", "不明": "不明",
}


def utc_now_iso() -> str:
    """UTCのISO-8601文字列を返す（DB設計書の全TIMESTAMPはUTC）。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def configured_env_value(key_name: str) -> str | None:
    """環境変数、またはリポジトリ直下の.envから指定キーの値を取得する。"""
    environment_value = os.environ.get(key_name)
    if environment_value:
        return environment_value
    if not LOCAL_ENV_PATH.is_file():
        return None
    for raw_line in LOCAL_ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() == key_name:
            return value.strip().strip("'\"") or None
    return None


def configured_database_url() -> str | None:
    """環境変数、またはリポジトリ直下の.envからDATABASE_URLを取得する。"""
    return configured_env_value("DATABASE_URL")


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


def _split_sql_script(script: str) -> list[str]:
    """単純なDDLファイルをMySQLへ順番に渡せる文へ分割する。"""
    without_comments = "\n".join(
        line for line in script.splitlines() if not line.lstrip().startswith("--")
    )
    return [statement.strip() for statement in without_comments.split(";") if statement.strip()]


def _mysql_parameter(value: Any) -> Any:
    """UTC ISO文字列をMySQL DATETIMEへ渡せるdatetimeへ変換する。"""
    if isinstance(value, str) and re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", value
    ):
        return datetime.fromisoformat(value[:-1])
    return value


def _portable_row(row: dict[str, Any]) -> dict[str, Any]:
    """MySQLのDATETIMEを既存SQLite経路と同じUTC ISO文字列にそろえる。"""
    result: dict[str, Any] = {}
    for key, value in row.items():
        if isinstance(value, datetime):
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            else:
                value = value.astimezone(timezone.utc)
            value = value.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        result[key] = value
    return result


class _BufferedResult:
    """sqlite3.Cursor互換の最小限の結果オブジェクト。"""

    def __init__(
        self,
        rows: list[dict[str, Any]],
        lastrowid: int | None,
        rowcount: int,
    ) -> None:
        self._rows = rows
        self._index = 0
        self.lastrowid = lastrowid
        self.rowcount = rowcount

    def fetchone(self) -> dict[str, Any] | None:
        if self._index >= len(self._rows):
            return None
        row = self._rows[self._index]
        self._index += 1
        return row

    def fetchall(self) -> list[dict[str, Any]]:
        rows = self._rows[self._index :]
        self._index = len(self._rows)
        return rows

    def __iter__(self):
        return iter(self.fetchall())


class _MySQLConnection:
    """既存のqmark SQLをXAMPP MariaDBへ橋渡しする薄いDB-APIアダプター。"""

    def __init__(self, database_url: str) -> None:
        try:
            import pymysql
            from pymysql.cursors import DictCursor
        except ImportError as exc:
            raise RuntimeError(
                "MySQLを使用するには `pip install -r backend/requirements.txt` を実行してください。"
            ) from exc

        parsed = urlparse(database_url)
        if parsed.scheme not in MYSQL_COMPATIBLE_SCHEMES:
            raise ValueError("DATABASE_URLはmysql+pymysql://またはmariadb+pymysql://を指定してください。")
        database = unquote(parsed.path.lstrip("/"))
        if not database:
            raise ValueError("DATABASE_URLにデータベース名がありません。")
        query = parse_qs(parsed.query)
        charset = query.get("charset", ["utf8mb4"])[0]
        self._connection = pymysql.connect(
            host=parsed.hostname or "127.0.0.1",
            port=parsed.port or 3306,
            user=unquote(parsed.username or ""),
            password=unquote(parsed.password or ""),
            database=database,
            charset=charset,
            cursorclass=DictCursor,
            autocommit=False,
        )

    def execute(self, sql: str, parameters: Any = ()) -> _BufferedResult:
        mysql_sql = sql.replace("?", "%s")
        params = tuple(_mysql_parameter(value) for value in parameters)
        with self._connection.cursor() as cursor:
            cursor.execute(mysql_sql, params)
            rows = (
                [_portable_row(dict(row)) for row in cursor.fetchall()]
                if cursor.description
                else []
            )
            return _BufferedResult(rows, cursor.lastrowid, cursor.rowcount)

    def executescript(self, script: str) -> None:
        for statement in _split_sql_script(script):
            self.execute(statement)

    def commit(self) -> None:
        self._connection.commit()

    def rollback(self) -> None:
        self._connection.rollback()

    def close(self) -> None:
        self._connection.close()


class AndroidInspectionDB:
    """Android内部検査フローのDB操作を提供するリポジトリクラス。"""

    def __init__(self, db_path: str | Path | None = None):
        self.database_url = None if db_path is not None else configured_database_url()
        env_path = os.environ.get("ANDROID_INSPECTION_DB_PATH")
        self.db_path = None
        if self.database_url:
            if urlparse(self.database_url).scheme not in MYSQL_COMPATIBLE_SCHEMES:
                raise ValueError("DATABASE_URLはmysql+pymysql://またはmariadb+pymysql://を指定してください。")
        else:
            self.db_path = Path(db_path) if db_path else Path(env_path or DEFAULT_DB_PATH)
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # Keep response field names stable for the PC and Android clients.
        if self.database_url:
            self.inspections_read = """(SELECT i.*, i.case_id AS device_id, c.received_by AS inspector_id
                                        FROM inspections i JOIN device_cases c ON c.id=i.case_id)"""
            self.devices_read = """(SELECT c.*, IF(application_no IS NULL,NULL,id) AS application_id
                                    FROM device_cases c WHERE case_status='RECEIVED')"""
            self.applications_read = """(SELECT c.*, id AS appraisal_id FROM device_cases c
                                         WHERE application_no IS NOT NULL)"""
            self.appraisals_read = """(SELECT id, appraisal_model_name AS model_name, appraisal_color AS color,
                                       appraisal_capacity_gb AS capacity_gb, appraisal_grade AS grade,
                                       appraisal_amount_yen AS amount_yen FROM device_cases)"""
            self.station_read = "(SELECT sc.*, case_id AS device_id FROM station_connections sc)"
            self.results_read = "(SELECT r.* FROM inspection_results r WHERE record_kind='ITEM')"
            self.jobs_read = """(SELECT e.*, case_id AS device_id, reset_status AS status,
                                 IF(performed_at IS NULL,NULL,id) AS wipe_event_id
                                 FROM work_events e WHERE event_type='RESET')"""
            self.wipes_read = """(SELECT e.*, case_id AS device_id, wipe_target AS target, wipe_result AS result
                                  FROM work_events e WHERE performed_at IS NOT NULL AND wipe_result IS NOT NULL)"""
            self.stages_read = "(SELECT e.*, case_id AS device_id FROM work_events e WHERE event_type='STAGE')"
        else:
            self.inspections_read = "inspections"
            self.devices_read = "received_devices"
            self.applications_read = "applications"
            self.appraisals_read = "pre_appraisals"
            self.station_read = "station_connections"
            self.results_read = "inspection_results"
            self.jobs_read = "reset_jobs"
            self.wipes_read = "wipe_events"
            self.stages_read = "stage_runs"
        self.init_db()

    @contextmanager
    def connect(self) -> Iterator[Any]:
        if self.database_url:
            conn: Any = _MySQLConnection(self.database_url)
        else:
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
            if self.database_url:
                # 旧DBに異なる世代の表を混在させない。
                conn.execute("SELECT case_id FROM inspections LIMIT 0")
                conn.execute("SELECT case_status FROM device_cases LIMIT 0")
            else:
                conn.executescript(SCHEMA_SQL)
                self._seed_defaults(conn)

    def _seed_defaults(self, conn: Any) -> None:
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
        # 資料PC-04に準拠したサンプル仮査定・買取申込（Android / iPhone両対応）
        conn.execute(
            """
            INSERT INTO pre_appraisals (id, model_name, capacity_gb, color, grade, amount_yen, assessed_at)
            VALUES
                (1, 'Google Pixel 8', 128, 'Obsidian', 'B', 38000, ?),
                (2, 'Galaxy S23', 256, 'Phantom Black', 'A', 52000, ?),
                (3, 'iPhone 13', 128, 'Midnight', 'B', 42000, ?)
            """,
            (now, now, now),
        )
        conn.execute(
            """
            INSERT INTO applications
                (id, application_no, appraisal_id, applicant_name, applicant_email, declared_imei, submitted_at)
            VALUES
                (1, 'A0000000002', 1, '文教太郎', 'seller-pixel@example.com', '351234567890123', ?),
                (2, 'A0000000003', 2, '文教花子', 'seller-galaxy@example.com', '359876543210987', ?),
                (3, 'A0000000001', 3, '文教一郎', 'seller-iphone@example.com', '356789012345678', ?)
            """,
            (now, now, now),
        )

    def _record_item(self, conn, inspection_id, code, source, result, value, note, recorded_by, now):
        fields = (inspection_id, code, source, result, value, note)
        if self.database_url:
            conn.execute("""INSERT INTO inspection_results
                (inspection_id,item_code,source,result,value_text,note,record_kind,recorded_at)
                VALUES (?,?,?,?,?,?,'ITEM',?)""", (*fields,now))
        else:
            conn.execute("""INSERT INTO inspection_results
                (inspection_id,item_code,source,result,value_text,note,recorded_by,recorded_at)
                VALUES (?,?,?,?,?,?,?,?)""", (*fields,recorded_by,now))

    def _log_audit(
        self,
        conn: Any,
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
        conn: Any,
        device_id: int,
        inspection_id: int | None,
        staff_id: int,
        stage_code: str,
    ) -> None:
        now = utc_now_iso()
        # 未完了の直前工程を終了させる
        if self.database_url:
            conn.execute("UPDATE work_events SET finished_at=? WHERE case_id=? AND event_type='STAGE' AND finished_at IS NULL", (now, device_id))
            conn.execute("""INSERT INTO work_events (event_type,inspection_id,case_id,stage_code,started_at,finished_at)
                            VALUES ('STAGE',?,?,?,?,NULL)""", (inspection_id,device_id,stage_code,now))
        else:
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

    def _assert_inspection_editable(self, conn: Any, inspection_id: int) -> Any:
        """R07: 在庫で採用済みの検査結果は変更禁止。"""
        insp = conn.execute(f"SELECT * FROM {self.inspections_read} AS inspections WHERE id = ?", (inspection_id,)).fetchone()
        if not insp:
            raise DomainRuleError("NOT_FOUND", f"検査ID {inspection_id} が見つかりません。", 404)
        adopted_sql = ("SELECT v.id FROM inventory v JOIN inspection_results r ON r.id=v.restriction_check_id "
                       "WHERE r.record_kind='RESTRICTION' AND r.inspection_id=?") if self.database_url else (
                           "SELECT id FROM inventory WHERE inspection_id=?")
        inv = conn.execute(adopted_sql, (inspection_id,)).fetchone()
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
                f"""
                SELECT * FROM {self.station_read} AS station_connections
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
                        f"""
                        INSERT INTO station_connections
                            (station_code, slot_no, model_name, capacity_gb, imei, serial_number,
                             {'case_id' if self.database_url else 'device_id'}, inspection_id, state, current_stage, connected_at, disconnected_at)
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
                f"""
                SELECT sc.*, i.os_version, i.lock_route
                FROM {self.station_read} sc
                LEFT JOIN {self.inspections_read} i ON i.id = sc.inspection_id
                WHERE sc.station_code = ? AND sc.disconnected_at IS NULL
                ORDER BY sc.slot_no ASC
                """,
                (station_code,),
            ).fetchall()
            return [dict(r) for r in rows]

    def work_time(self, start: date, end: date, staff_id: int | None = None, stage: str = "") -> dict[str, Any]:
        """PC-15。開始日の日本時間で抽出し、終了済みの工程だけを集計する。"""
        jst = timezone(timedelta(hours=9))
        bounds = [datetime(day.year, day.month, day.day, tzinfo=jst).astimezone(timezone.utc)
                  for day in (start, end + timedelta(days=1))]
        params = [bound.strftime("%Y-%m-%dT%H:%M:%S.%fZ") for bound in bounds]
        # 11テーブル版には工程別の担当者列がないため、案件の受付担当者を参照する。
        if self.database_url:
            source = "work_events w JOIN device_cases c ON c.id=w.case_id"
            staff = "c.received_by"
            key = "case_id"
            where = ["w.event_type='STAGE'"]
        else:
            source, staff, key = "stage_runs w", "w.staff_id", "device_id"
            where = []
        where.extend(["w.started_at >= ?", "w.started_at < ?"])
        if staff_id is not None:
            where.append(f"{staff} = ?")
            params.append(staff_id)
        if stage:
            where.append("w.stage_code = ?")
            params.append(stage)
        with self.connect() as conn:
            people = conn.execute("SELECT id, display_name FROM accounts ORDER BY display_name, id").fetchall()
            rows = conn.execute(f"""
                SELECT w.stage_code, w.started_at, w.finished_at, a.display_name, v.inventory_code
                FROM {source}
                LEFT JOIN accounts a ON a.id={staff}
                LEFT JOIN inventory v ON v.{key}=w.{key}
                WHERE {' AND '.join(where)}
                ORDER BY w.started_at DESC, w.id DESC
            """, params).fetchall()

        stages = WORK_STAGES.copy()
        records = []
        totals = {}
        for row in rows:
            code = row["stage_code"]
            label = stages.setdefault(code, code)
            seconds = None
            if row["finished_at"] is not None:
                elapsed = datetime.fromisoformat(row["finished_at"]) - datetime.fromisoformat(row["started_at"])
                seconds = elapsed.total_seconds()
                group = totals.setdefault(code, {"stage": label, "count": 0, "total": 0})
                group["count"] += 1
                group["total"] += seconds
            records.append({"started_at": row["started_at"], "inventory_code": row["inventory_code"],
                            "staff": row["display_name"], "stage": label, "seconds": seconds})
        summary = [totals[code] for code in stages if code in totals]
        for group in summary:
            group["average"] = group["total"] / group["count"]
        return {"staff": [dict(person) for person in people], "stages": stages,
                "staff_source": "reception" if self.database_url else "stage",
                "summary": summary, "records": records}

    def _inventory_join(self) -> str:
        """在庫で採用した照会と同じ案件の検査だけを表示する。"""
        if self.database_url:
            return """
                LEFT JOIN inspection_results r ON r.id=v.restriction_check_id AND r.record_kind='RESTRICTION'
                LEFT JOIN inspections i ON i.id=r.inspection_id AND i.case_id=v.case_id"""
        return """
            LEFT JOIN restriction_checks r ON r.id=v.restriction_check_id AND r.inspection_id=v.inspection_id
            LEFT JOIN inspections i ON i.id=v.inspection_id AND i.device_id=v.device_id"""

    def search_inventory(self, keyword: str, model: str, status: str, grade: str, restriction: str) -> dict[str, Any]:
        """PC-13。検索には元のIMEIを使い、応答では先頭2桁と末尾1桁だけを表示する。"""
        join = self._inventory_join()
        conditions = []
        params = []
        if keyword.strip():
            conditions.append("(INSTR(LOWER(v.inventory_code), LOWER(?)) > 0 OR INSTR(i.imei, ?) > 0)")
            params.extend([keyword.strip(), keyword.strip()])
        if model:
            conditions.append("i.model_name = ?")
            params.append(model)
        if grade:
            conditions.append("v.sale_grade = ?")
            params.append(grade)
        where = "WHERE " + " AND ".join(conditions) if conditions else ""
        with self.connect() as conn:
            models = conn.execute(f"""
                SELECT DISTINCT i.model_name FROM inventory v {join}
                WHERE i.model_name IS NOT NULL AND i.model_name <> '' ORDER BY i.model_name
            """).fetchall()
            rows = conn.execute(f"""
                SELECT v.inventory_code, i.model_name, i.imei, i.capacity_gb, v.sale_grade,
                       v.status, v.registered_at, v.buy_amount_yen,
                       CASE WHEN i.id IS NOT NULL THEN r.result END AS restriction_result,
                       CASE WHEN i.id IS NOT NULL THEN r.carrier_result END AS carrier_result
                FROM inventory v {join} {where}
                ORDER BY v.registered_at DESC, v.id DESC
            """, params).fetchall()
        items = []
        for raw in rows:
            row = dict(raw)
            row["status"] = INVENTORY_STATUSES.get(row["status"], row["status"])
            result = row.pop("restriction_result")
            original = row.pop("carrier_result")
            row["restriction"] = RESTRICTION_LABELS.get(original) or RESTRICTION_LABELS.get(result, "不明")
            if status and row["status"] != status:
                continue
            if restriction and row["restriction"] != restriction:
                continue
            imei = row["imei"] or ""
            row["imei"] = imei[:2] + "×" * (len(imei) - 3) + imei[-1:] if len(imei) > 3 else None
            items.append(row)
        return {"items": items, "models": [r["model_name"] for r in models]}

    def home_summary(self) -> dict[str, Any]:
        """PC-02。検査台数は案件単位、本日は日本時間で集計する。"""
        jst = timezone(timedelta(hours=9))
        midnight = datetime.now(jst).replace(hour=0, minute=0, second=0, microsecond=0)
        bounds = tuple(day.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
                       for day in (midnight, midnight + timedelta(days=1)))
        key = "case_id" if self.database_url else "device_id"
        inspection_join = self._inventory_join()
        with self.connect() as conn:
            counts = dict(conn.execute(f"""
                SELECT COUNT(DISTINCT CASE WHEN started_at >= ? AND started_at < ? THEN {key} END) AS today,
                       COUNT(DISTINCT CASE WHEN completed_at IS NULL THEN {key} END) AS ongoing
                FROM inspections""", bounds).fetchone())
            totals = {"検査済": 0, "出品中": 0, "販売済": 0}
            for row in conn.execute("SELECT status, COUNT(*) AS n FROM inventory GROUP BY status").fetchall():
                label = INVENTORY_STATUSES.get(row["status"], row["status"])
                if label in totals:
                    totals[label] += row["n"]
            rows = conn.execute(f"""
                SELECT v.inventory_code, i.model_name, v.sale_grade, v.status, v.registered_at
                FROM inventory v {inspection_join}
                ORDER BY v.registered_at DESC, v.id DESC LIMIT 5""").fetchall()
        recent = [dict(row) for row in rows]
        for row in recent:
            row["status"] = INVENTORY_STATUSES.get(row["status"], row["status"])
        return {"counts": {**counts, "inspected": totals["検査済"], "listed": totals["出品中"],
                           "sold": totals["販売済"]}, "recent": recent}

    def list_station_connections(self, station_code: str = "STATION-01") -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT sc.*, i.os_version, i.lock_route
                FROM {self.station_read} sc
                LEFT JOIN {self.inspections_read} i ON i.id = sc.inspection_id
                WHERE sc.station_code = ? AND sc.disconnected_at IS NULL
                ORDER BY sc.slot_no ASC
                """,
                (station_code,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_station_connection(self, connection_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(f"SELECT * FROM {self.station_read} AS station_connections WHERE id = ?", (connection_id,)).fetchone()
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
            prescan_photos = (
                "(SELECT COUNT(*) FROM photos ph WHERE ph.case_id = p.id AND ph.purpose = 'APPRAISAL')"
                if self.database_url
                else "(SELECT COUNT(*) FROM photos ph WHERE ph.appraisal_id = p.id)"
            )
            query = f"""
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
                    {prescan_photos} AS prescan_photo_count,
                    CASE WHEN rd.id IS NOT NULL THEN 1 ELSE 0 END AS already_received
                FROM {self.applications_read} a
                JOIN {self.appraisals_read} p ON p.id = a.appraisal_id
                LEFT JOIN {self.devices_read} rd ON rd.application_id = a.id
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
            sc = conn.execute(f"SELECT * FROM {self.station_read} AS station_connections WHERE id = ?", (connection_id,)).fetchone()
            if not sc:
                raise DomainRuleError("NOT_FOUND", "指定された検査台接続が見つかりません。", 404)
            if sc["inspection_id"] is not None:
                return self._get_inspection_bundle(conn, sc["inspection_id"])

            if application_id is not None:
                used = conn.execute(
                    f"SELECT id FROM {self.devices_read} AS received_devices WHERE application_id = ?", (application_id,)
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

            if self.database_url:
                admin = conn.execute("SELECT id FROM accounts WHERE id=? AND role='ADMIN' AND is_active=1 FOR UPDATE", (staff_id,)).fetchone()
                if not admin:
                    raise DomainRuleError("INVALID_STAFF", "有効な管理者を指定してください。", 403)
                if application_id is None:
                    cur = conn.execute("INSERT INTO device_cases (case_status,received_by,received_at) VALUES ('RECEIVED',?,?)", (staff_id, now))
                    device_id = int(cur.lastrowid)
                else:
                    cur = conn.execute("UPDATE device_cases SET case_status='RECEIVED',received_by=?,received_at=? WHERE id=? AND case_status='APPLIED'", (staff_id, now, application_id))
                    if cur.rowcount != 1:
                        raise DomainRuleError("INVALID_APPLICATION", "受付可能な申込がありません。", 409)
                    device_id = application_id
                cur_insp = conn.execute("""INSERT INTO inspections
                    (case_id,model_name,capacity_gb,imei,serial_number,os_version,started_at)
                    VALUES (?,?,?,?,?,?,?)""", (device_id,model_name,capacity_gb,imei,serial_number,os_version,now))
            else:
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

            # OSごとの対象外項目を初期記録（Android: サイレントスイッチ/3Dタッチ、iPhone: FeliCaはNFCで代用）
            os_type = str(info.get("os_type") or "").lower()
            is_ios = (
                os_type == "ios"
                or (os_version and "ios" in str(os_version).lower())
                or (model_name and "iphone" in str(model_name).lower())
            )
            if is_ios:
                self._record_item(
                    conn, inspection_id, "FELICA", SOURCE_AUTO, RESULT_NA,
                    "iPhoneはNFCタグ読み取りで代用", "iPhone仕様（Wallet未登録時はFeliCaリーダー非応答）",
                    staff_id, now,
                )
            else:
                for na_code in ("SILENT_SWITCH", "FORCE_TOUCH"):
                    self._record_item(conn, inspection_id, na_code, SOURCE_AUTO, RESULT_NA, "Android非搭載", "Android対象外項目", staff_id, now)

            conn.execute(
                f"""
                UPDATE station_connections
                SET {'case_id' if self.database_url else 'device_id'} = ?, inspection_id = ?, model_name = ?, capacity_gb = ?,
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
            rd = conn.execute(f"SELECT * FROM {self.devices_read} AS received_devices WHERE id = ?", (device_id,)).fetchone()
            if not rd:
                raise DomainRuleError("NOT_FOUND", "受付端末が見つかりません。", 404)
            dup = conn.execute(
                f"SELECT id FROM {self.devices_read} AS received_devices WHERE application_id = ? AND id != ?",
                (application_id, device_id),
            ).fetchone()
            if dup:
                raise DomainRuleError("R11_DUPLICATE_APPLICATION", "その申込はすでに別の端末にひも付いています。", 409)
            if self.database_url:
                if rd["application_id"] is not None:
                    raise DomainRuleError("R11_DUPLICATE_APPLICATION", "案件には申込が登録済みです。", 409)
                source = conn.execute("SELECT * FROM device_cases WHERE id=? AND case_status='APPLIED' FOR UPDATE", (application_id,)).fetchone()
                if not source:
                    raise DomainRuleError("INVALID_APPLICATION", "未受付の申込を指定してください。", 409)
                fields = ("application_no","applicant_name","applicant_email","submitted_at","declared_imei",
                          "appraisal_model_name","appraisal_capacity_gb","appraisal_color","appraisal_grade",
                          "appraisal_amount_yen","appraisal_assessed_at")
                conn.execute("UPDATE photos SET case_id=? WHERE case_id=? AND purpose='APPRAISAL'", (device_id,application_id))
                conn.execute("UPDATE appraisal_symptoms SET case_id=? WHERE case_id=?", (device_id,application_id))
                conn.execute("DELETE FROM device_cases WHERE id=? AND case_status='APPLIED'", (application_id,))
                assignments = ", ".join(name+"=?" for name in fields)
                changed = conn.execute(f"UPDATE device_cases SET {assignments} WHERE id=? AND application_no IS NULL AND received_by=?",
                                       tuple(source[name] for name in fields)+(device_id,staff_id))
                if changed.rowcount != 1:
                    raise DomainRuleError("CASE_CONFLICT", "受付担当者と申込状態を確認してください。", 409)
            else:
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
                f"SELECT id FROM {self.inspections_read} AS inspections WHERE device_id = ? ORDER BY id DESC LIMIT 1", (device_id,)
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
            rd = conn.execute(f"SELECT * FROM {self.devices_read} AS received_devices WHERE id = ?", (insp["device_id"],)).fetchone()

            sent_at: str | None = None
            if status in ("SENT", "RESOLVED"):
                if not rd or rd["application_id"] is None:
                    raise DomainRuleError(
                        "R11_NO_APPLICATION",
                        "申込なしの端末は解除依頼の下書き・保留保存（DRAFT）のみ可能です。先に申込をひも付けてください。",
                        400,
                    )
                app_row = conn.execute(
                    f"SELECT applicant_name, applicant_email FROM {self.applications_read} AS applications WHERE id = ?",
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
            if self.database_url:
                cur = conn.execute("""INSERT INTO unlock_requests (inspection_id,request_text,note,status,channel,sent_at,created_at)
                                      VALUES (?,?,?,?,?,?,?)""", (inspection_id,request_text,note,status,channel,sent_at,now))
            else:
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
                f"SELECT id FROM {self.jobs_read} AS reset_jobs WHERE device_id = ? AND status IN ('QUEUED', 'RUNNING')",
                (device_id,),
            ).fetchone()
            if active:
                raise DomainRuleError(
                    "R10_CONCURRENT_RESET",
                    "この端末ではすでに初期化ジョブが進行中です。",
                    409,
                )

            max_row = conn.execute(
                f"SELECT COALESCE(MAX(attempt_no), 0) AS max_no FROM {self.jobs_read} AS reset_jobs WHERE device_id = ?",
                (device_id,),
            ).fetchone()
            attempt_no = int(max_row["max_no"]) + 1
            now = utc_now_iso()

            if self.database_url:
                cur = conn.execute("""INSERT INTO work_events (event_type,case_id,inspection_id,attempt_no,reset_status,wipe_target,started_at)
                                      VALUES ('RESET',?,?,?,'RUNNING','DEVICE',?)""", (device_id,inspection_id,attempt_no,now))
            else:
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
            return dict(conn.execute(f"SELECT * FROM {self.jobs_read} AS reset_jobs WHERE id = ?", (job_id,)).fetchone())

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
            job = conn.execute(f"SELECT * FROM {self.jobs_read} AS reset_jobs WHERE id = ?", (job_id,)).fetchone()
            if not job:
                raise DomainRuleError("NOT_FOUND", f"初期化ジョブ {job_id} が見つかりません。", 404)

            device_id = job["device_id"]
            inspection_id = job["inspection_id"]
            wipe_event_id: int | None = None

            if self.database_url:
                wipe_result = {"SUCCEEDED":"SUCCESS", "FAILED":"FAIL", "UNKNOWN":"UNKNOWN"}[status]
                changed = conn.execute("""UPDATE work_events SET reset_status=?,finished_at=?,error_code=?,
                                          performed_at=?,wipe_result=?,note=? WHERE id=? AND event_type='RESET'
                                          AND reset_status IN ('QUEUED','RUNNING')""", (status,now,error_code,now,wipe_result,note,job_id))
                if changed.rowcount != 1:
                    raise DomainRuleError("RESET_COMPLETE", "初期化結果は確定済みです。", 409)
                wipe_event_id = job_id
            else:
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
            return dict(conn.execute(f"SELECT * FROM {self.jobs_read} AS reset_jobs WHERE id = ?", (job_id,)).fetchone())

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
                self._record_item(conn, inspection_id, code, source, res, item.get("value_text"), item.get("note"), recorded_by, now)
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
            if self.database_url:
                cur = conn.execute("""INSERT INTO work_events (case_id,inspection_id,event_type,wipe_target,wipe_result,performed_at,note)
                                      VALUES (?,?,'WIPE','FELICA',?,?,?)""", (device_id,inspection_id,result,now,note))
                wipe_id = int(cur.lastrowid)
                conn.execute("""INSERT INTO work_events (case_id,inspection_id,event_type,stage_code,started_at,finished_at)
                                VALUES (?,?,'STAGE','FELICA_WIPE',?,?)""", (device_id,inspection_id,now,now))
            else:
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
                f"""
                SELECT ws.*, i.model_name, i.imei, i.serial_number, i.os_version,
                       rd.application_id, a.application_no
                FROM web_sessions ws
                JOIN {self.inspections_read} i ON i.id = ws.inspection_id
                JOIN {self.devices_read} rd ON rd.id = i.device_id
                LEFT JOIN {self.applications_read} a ON a.id = rd.application_id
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
                self._record_item(conn, ws["inspection_id"], str(item["item_code"]), SOURCE_WEB, res, item.get("value_text"), item.get("note"), None, now)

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

    def _get_inspection_bundle(self, conn: Any, inspection_id: int) -> dict[str, Any]:
        insp = conn.execute(f"SELECT * FROM {self.inspections_read} AS inspections WHERE id = ?", (inspection_id,)).fetchone()
        if not insp:
            raise DomainRuleError("NOT_FOUND", f"検査ID {inspection_id} が見つかりません。", 404)

        rd = conn.execute(f"SELECT * FROM {self.devices_read} AS received_devices WHERE id = ?", (insp["device_id"],)).fetchone()
        app_row = None
        if rd and rd["application_id"]:
            app_row = conn.execute(
                f"""
                SELECT a.*, p.model_name AS appraisal_model, p.capacity_gb AS appraisal_capacity_gb,
                       p.grade AS appraisal_grade, p.amount_yen AS appraisal_amount_yen
                FROM {self.applications_read} a
                JOIN {self.appraisals_read} p ON p.id = a.appraisal_id
                WHERE a.id = ?
                """,
                (rd["application_id"],),
            ).fetchone()

        conn_row = conn.execute(
            f"""
            SELECT * FROM {self.station_read} AS station_connections
            WHERE inspection_id = ?
            ORDER BY id DESC LIMIT 1
            """,
            (inspection_id,),
        ).fetchone()

        raw_results = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT * FROM {self.results_read} AS inspection_results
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
                f"SELECT * FROM {self.jobs_read} AS reset_jobs WHERE inspection_id = ? ORDER BY attempt_no DESC",
                (inspection_id,),
            ).fetchall()
        ]
        wipe_events = [
            dict(r)
            for r in conn.execute(
                f"SELECT * FROM {self.wipes_read} AS wipe_events WHERE device_id = ? ORDER BY id DESC",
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
                f"SELECT * FROM {self.stages_read} AS stage_runs WHERE device_id = ? ORDER BY id DESC",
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

    # ------------------------------------------------------------------ PC-10 / PC-21: 外観検査 (E007, E008, R06)
    def save_appearance_photo(
        self,
        inspection_id: int,
        slot_no: int,
        object_key: str,
        quality_status: str = "ACCEPTED",
        analysis_status: str = "PENDING",
        staff_id: int = 1,
    ) -> dict[str, Any]:
        """R06: slot_noは1〜12、attempt_noは同枠で撮り直すたびに加算。
        同じ inspection_id・slot_no で quality_status='ACCEPTED' は最大1枚とし、
        同一トランザクションで旧画像の採用解除と新画像の保存を行う。
        """
        if not (1 <= slot_no <= 12):
            raise DomainRuleError("R06_INVALID_SLOT", f"撮影枠スロットは1〜12を指定してください: {slot_no}")
        if quality_status not in ("ACCEPTED", "RETAKE_NEEDED", "SUPERSEDED"):
            raise DomainRuleError("R06_INVALID_QUALITY", f"不正な画像品質状態です: {quality_status}")

        now = utc_now_iso()
        with self.connect() as conn:
            insp = self._assert_inspection_editable(conn, inspection_id)
            max_row = conn.execute(
                "SELECT COALESCE(MAX(attempt_no), 0) AS max_att FROM photos WHERE inspection_id = ? AND slot_no = ?",
                (inspection_id, slot_no),
            ).fetchone()
            attempt_no = int(max_row["max_att"]) + 1

            # R06: 新規画像が ACCEPTED の場合、同スロットの旧 ACCEPTED を SUPERSEDED へ解除
            if quality_status == "ACCEPTED":
                conn.execute(
                    """
                    UPDATE photos
                    SET quality_status = 'SUPERSEDED'
                    WHERE inspection_id = ? AND slot_no = ? AND quality_status = 'ACCEPTED'
                    """,
                    (inspection_id, slot_no),
                )

            fields = (inspection_id, slot_no, attempt_no, object_key, quality_status, analysis_status, now)
            if self.database_url:
                cur = conn.execute("""
                    INSERT INTO photos
                        (case_id, purpose, inspection_id, slot_no, attempt_no, object_key,
                         quality_status, analysis_status, captured_at)
                    VALUES (?, 'INSPECTION', ?, ?, ?, ?, ?, ?, ?)
                """, (insp["device_id"], *fields))
            else:
                cur = conn.execute("""
                    INSERT INTO photos
                        (inspection_id, slot_no, attempt_no, object_key, quality_status, analysis_status, captured_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, fields)
            photo_id = int(cur.lastrowid)

            conn.execute(
                """
                UPDATE station_connections
                SET current_stage = 'APPEARANCE', state = 'IN_PROGRESS'
                WHERE inspection_id = ? AND disconnected_at IS NULL
                """,
                (inspection_id,),
            )
            self._start_or_switch_stage(conn, insp["device_id"], inspection_id, staff_id, "APPEARANCE")
            photo = dict(conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone())
            photo["defects"] = []
            return photo

    def save_photo_defects(
        self,
        photo_id: int,
        defects: list[dict[str, Any]],
        analysis_status: str = "SUCCEEDED",
    ) -> dict[str, Any]:
        """E008 defects を保存し、対象 photos 行の analysis_status を更新する。"""
        now = utc_now_iso()
        with self.connect() as conn:
            photo = conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
            if not photo:
                raise DomainRuleError("NOT_FOUND", f"画像ID {photo_id} が見つかりません。", 404)
            if photo["inspection_id"] is not None:
                self._assert_inspection_editable(conn, photo["inspection_id"])

            normalized = [
                {
                    "photo_id": photo_id,
                    "defect_type": str(d["defect_type"]).upper()[:16],
                    "x": round(float(d["x"]), 7),
                    "y": round(float(d["y"]), 7),
                    "width": round(float(d["width"]), 7),
                    "height": round(float(d["height"]), 7),
                    "confidence": round(float(d["confidence"]), 4),
                    "detected_at": now,
                }
                for d in defects
            ]
            if self.database_url:
                conn.execute(
                    "UPDATE photos SET defects = ?, analysis_status = ? WHERE id = ?",
                    (json.dumps(normalized, allow_nan=False), analysis_status, photo_id),
                )
            else:
                conn.execute("DELETE FROM defects WHERE photo_id = ?", (photo_id,))
                for d in normalized:
                    conn.execute("""
                        INSERT INTO defects
                            (photo_id, defect_type, x, y, width, height, confidence, detected_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (photo_id, d["defect_type"], d["x"], d["y"], d["width"], d["height"], d["confidence"], now))
                conn.execute("UPDATE photos SET analysis_status = ? WHERE id = ?", (analysis_status, photo_id))
            updated_photo = dict(conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone())
            self._load_defects(conn, [updated_photo])
            return updated_photo

    def _load_defects(self, conn: Any, photos: list[dict[str, Any]]) -> None:
        """MariaDB の JSON と SQLite の傷検出行を同じ形式で返す。"""
        if not photos:
            return
        if self.database_url:
            for photo in photos:
                photo["defects"] = sorted(json.loads(photo["defects"]), key=lambda d: d["confidence"], reverse=True)
            return
        by_id = {p["id"]: p for p in photos}
        for photo in photos:
            photo["defects"] = []
        placeholders = ",".join("?" for _ in photos)
        for d in conn.execute(
            f"SELECT * FROM defects WHERE photo_id IN ({placeholders}) ORDER BY confidence DESC",
            list(by_id),
        ).fetchall():
            by_id[d["photo_id"]]["defects"].append(dict(d))

    def update_inspection_ai_grade(self, inspection_id: int, ai_grade: str) -> dict[str, Any]:
        """E005 inspections.ai_grade を更新する。"""
        grade = ai_grade.strip().upper()
        if grade not in ("A", "B", "C"):
            raise DomainRuleError("INVALID_GRADE", f"AI判定等級は A/B/C を指定してください: {grade}")
        with self.connect() as conn:
            self._assert_inspection_editable(conn, inspection_id)
            conn.execute("UPDATE inspections SET ai_grade = ? WHERE id = ?", (grade, inspection_id))
            return dict(conn.execute("SELECT * FROM inspections WHERE id = ?", (inspection_id,)).fetchone())

    def confirm_appearance_grade(
        self,
        inspection_id: int,
        verified_grade: str,
        grade_reason: str | None = None,
        staff_id: int = 1,
    ) -> dict[str, Any]:
        """PC-10: 確定等級を保存する（DB設計書 E005: AI等級を変更する場合は grade_reason 必須）。"""
        grade = verified_grade.strip().upper()
        if grade not in ("A", "B", "C"):
            raise DomainRuleError("INVALID_GRADE", f"確定等級は A/B/C を指定してください: {grade}")

        with self.connect() as conn:
            insp = self._assert_inspection_editable(conn, inspection_id)
            ai_grade = insp["ai_grade"]
            reason = (grade_reason or "").strip() or None
            if ai_grade and ai_grade != grade and not reason:
                raise DomainRuleError(
                    "R_GRADE_REASON_REQUIRED",
                    f"AI判定等級（{ai_grade}）から変更する場合は「直した理由」の入力が必須です。",
                    400,
                )

            now = utc_now_iso()
            conn.execute(
                "UPDATE inspections SET verified_grade = ?, grade_reason = ? WHERE id = ?",
                (grade, reason, inspection_id),
            )
            self._record_item(
                conn, inspection_id, "APPEARANCE", SOURCE_MANUAL, RESULT_PASS,
                f"等級 {grade}（AI判定: {ai_grade or '未判定'}）", reason, staff_id, now,
            )
            conn.execute(
                """
                UPDATE station_connections
                SET current_stage = 'DECISION', state = 'IN_PROGRESS'
                WHERE inspection_id = ? AND disconnected_at IS NULL
                """,
                (inspection_id,),
            )
            self._start_or_switch_stage(conn, insp["device_id"], inspection_id, staff_id, "DECISION")
            self._log_audit(
                conn,
                staff_id,
                "STAFF",
                "APPEARANCE_GRADE_CONFIRMED",
                "inspections",
                inspection_id,
                "SUCCESS",
                f"ai_grade={ai_grade}, verified_grade={grade}, reason={reason}",
            )
            return self._get_inspection_bundle(conn, inspection_id)

    def get_photo_by_id(self, photo_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
            if not row:
                return None
            data = dict(row)
            self._load_defects(conn, [data])
            return data

    def get_appearance_summary(self, inspection_id: int) -> dict[str, Any]:
        """PC-10 / PC-21 用：全12スロットの最新画像・採用画像・傷検出一覧・集計を返す。"""
        with self.connect() as conn:
            insp = conn.execute("SELECT * FROM inspections WHERE id = ?", (inspection_id,)).fetchone()
            if not insp:
                raise DomainRuleError("NOT_FOUND", f"検査ID {inspection_id} が見つかりません。", 404)

            all_photos = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT * FROM photos
                    WHERE inspection_id = ?
                    ORDER BY slot_no ASC, attempt_no DESC
                    """,
                    (inspection_id,),
                ).fetchall()
            ]
            self._load_defects(conn, all_photos)

            # 各スロットで採用中(ACCEPTED)があればそれ、なければ最新試行を現在表示用にする
            slots: dict[int, dict[str, Any]] = {}
            for p in all_photos:
                sn = int(p["slot_no"])
                if sn not in slots:
                    slots[sn] = p
                elif p["quality_status"] == "ACCEPTED" and slots[sn]["quality_status"] != "ACCEPTED":
                    slots[sn] = p

            active_photos = list(slots.values())
            accepted_count = sum(1 for p in active_photos if p["quality_status"] == "ACCEPTED")
            retake_slots = sorted(int(p["slot_no"]) for p in active_photos if p["quality_status"] == "RETAKE_NEEDED")

            defect_counts = {"SCRATCH": 0, "DENT": 0, "CRACK": 0}
            for p in active_photos:
                if p["quality_status"] != "ACCEPTED":
                    continue
                for d in p.get("defects", []):
                    dt = str(d["defect_type"]).upper()
                    if dt in defect_counts:
                        defect_counts[dt] += 1
                    else:
                        defect_counts["SCRATCH"] += 1

            return {
                "inspection_id": inspection_id,
                "model_name": insp["model_name"],
                "ai_grade": insp["ai_grade"],
                "verified_grade": insp["verified_grade"],
                "grade_reason": insp["grade_reason"],
                "captured_count": len(active_photos),
                "accepted_count": accepted_count,
                "retake_slots": retake_slots,
                "defect_counts": defect_counts,
                "total_defects": sum(defect_counts.values()),
                "has_crack": defect_counts["CRACK"] > 0,
                "slots": slots,
            }

    # ------------------------------------------------------------------ PC-11 / PC-12: 総合判定・在庫登録 (E009, E011, E017, R03, R04, R08, R09)
    def get_decision_summary(self, inspection_id: int) -> dict[str, Any]:
        """PC-11 総合判定画面用のサマリー・未確認項目一覧・既存在庫情報を返す。"""
        with self.connect() as conn:
            bundle = self._get_inspection_bundle(conn, inspection_id)
            insp = bundle["inspection"]
            eff = bundle["effective_results"]

            case_key = "case_id" if self.database_url else "device_id"
            inv_row = conn.execute(
                f"SELECT * FROM inventory WHERE {case_key} = ?", (insp["device_id"],)
            ).fetchone()
            checks = ("(SELECT * FROM inspection_results WHERE record_kind='RESTRICTION') AS rc"
                      if self.database_url else "restriction_checks")
            rc_row = conn.execute(
                f"SELECT * FROM {checks} WHERE inspection_id = ? ORDER BY id DESC LIMIT 1",
                (inspection_id,),
            ).fetchone()

            photos = [dict(r) for r in conn.execute(
                "SELECT * FROM photos WHERE inspection_id = ? AND quality_status = 'ACCEPTED'",
                (inspection_id,),
            ).fetchall()]
            self._load_defects(conn, photos)
            has_crack = any(d["defect_type"] == "CRACK" for p in photos for d in p["defects"])

            # OS判別（未確認項目の対象をOSに合わせる）
            is_ios = bool(
                (insp.get("os_version") and "ios" in str(insp["os_version"]).lower())
                or (insp.get("model_name") and "iphone" in str(insp["model_name"]).lower())
            )

            # PC-07・PC-09 の未確認項目は案内のみ。検査結果や消去記録は変更しない。
            optional_checks = [
                ("BATTERY", "バッテリー", "PC-07"),
                ("WIFI", "Wi-Fi", "PC-07"),
                ("CONNECTOR", "充電端子", "PC-07"),
                ("NFC_TAG", "NFCタグ", "PC-09"),
            ]
            if not is_ios:
                optional_checks.append(("FELICA", "FeliCa", "PC-09"))

            required_checks: list[tuple[str, str, str]] = [
                ("DISPLAY_UNIFORMITY", "画面の色むら（動作テスト）", "PC-08"),
                ("TOUCHSCREEN", "タッチ（動作テスト）", "PC-08"),
                ("CAMERA_REAR", "カメラ（動作テスト）", "PC-08"),
                ("SPEAKER", "スピーカー（動作テスト）", "PC-08"),
                ("MICROPHONE", "マイク（動作テスト）", "PC-08"),
                ("POWER_BUTTON", "電源ボタン（動作テスト）", "PC-08"),
                ("VOLUME_BUTTON", "音量ボタン（動作テスト）", "PC-08"),
                ("VIBRATION", "バイブレーション（動作テスト）", "PC-08"),
                ("PROXIMITY_SENSOR", "近接センサー（動作テスト）", "PC-08"),
                ("RECEIVER", "レシーバー（動作テスト）", "PC-08"),
                ("BLUETOOTH", "Bluetooth（動作テスト）", "PC-08"),
            ]

            def missing_checks(checks: list[tuple[str, str, str]]) -> list[dict[str, str]]:
                return [
                    {"item_code": code, "label": label, "screen_id": screen_id}
                    for code, label, screen_id in checks
                    if code not in eff or eff[code]["result"] == RESULT_UNKNOWN
                ]

            unconfirmed = missing_checks(required_checks)
            if not insp.get("verified_grade"):
                unconfirmed.append(
                    {"item_code": "APPEARANCE", "label": "外観の等級確定（外観検査）", "screen_id": "PC-10"}
                )

            # 仮査定額があれば買取価格の初期候補として返す
            suggested_buy_yen = None
            if bundle.get("application") and bundle["application"].get("appraisal_amount_yen") is not None:
                suggested_buy_yen = int(bundle["application"]["appraisal_amount_yen"])

            return {
                "inspection_id": inspection_id,
                "device_id": insp["device_id"],
                "model_name": insp["model_name"],
                "capacity_gb": insp["capacity_gb"],
                "imei": insp["imei"],
                "battery_pct": insp["battery_pct"],
                "cycle_count": insp["cycle_count"],
                "verified_grade": insp["verified_grade"],
                "ai_grade": insp["ai_grade"],
                "sim_lock": eff.get("SIM_LOCK"),
                "has_crack": has_crack,
                "three_star_status": "PENDING",
                "restriction_check": dict(rc_row) if rc_row else None,
                "unconfirmed_items": unconfirmed,
                "unconfirmed_optional_items": missing_checks(optional_checks),
                "can_register": len(unconfirmed) == 0 and inv_row is None,
                "suggested_buy_yen": suggested_buy_yen,
                "inventory": dict(inv_row) if inv_row else None,
            }

    def register_inventory(
        self,
        inspection_id: int,
        carrier: str,
        carrier_result: str,
        buy_amount_yen: int,
        sell_amount_yen: int,
        sale_grade: str,
        staff_id: int = 1,
    ) -> dict[str, Any]:
        """PC-11→PC-12: 利用制限照会・在庫・初回履歴を同一トランザクションで保存する（R03/R04/R08/R09）。"""
        # R08: サーバー側入力検証
        if buy_amount_yen is None or buy_amount_yen < 0:
            raise DomainRuleError("R08_INVALID_BUY_AMOUNT", "買取価格は0以上の整数（円）で入力してください。", 400)
        if sell_amount_yen is None or sell_amount_yen < 0:
            raise DomainRuleError("R08_INVALID_SELL_AMOUNT", "販売価格は0以上の整数（円）で入力してください。", 400)
        grade = (sale_grade or "").strip().upper()
        if grade not in ("A", "B", "C"):
            raise DomainRuleError("R08_INVALID_SALE_GRADE", "販売等級は A / B / C を選択してください。", 400)

        norm_map = {"○": "CLEAR", "△": "TRIANGLE", "×": "BLOCKED", "-": "NA"}
        raw_mark = (carrier_result or "").strip()
        if raw_mark not in norm_map:
            raise DomainRuleError("R04_INVALID_RESTRICTION", "ネットワーク利用制限の照会結果（○ / △ / × / -）を選択してください。", 400)
        norm_result = norm_map[raw_mark]

        # 総合判定画面と同じ条件で必須項目と登録済み在庫を確認する。
        summary = self.get_decision_summary(inspection_id)
        if summary["inventory"] is not None:
            raise DomainRuleError("R09_ALREADY_REGISTERED", "この端末はすでに在庫に登録済みです。", 409)
        if not summary["can_register"]:
            labels = "、".join(u["label"] for u in summary["unconfirmed_items"][:3])
            raise DomainRuleError(
                "UNCONFIRMED_ITEMS",
                f"未確認の項目があるため在庫登録できません（{labels} など {len(summary['unconfirmed_items'])}件）。",
                400,
            )

        now = utc_now_iso()
        with self.connect() as conn:
            insp = self._assert_inspection_editable(conn, inspection_id)
            device_id = insp["device_id"]

            carrier_name = (carrier or "SIMフリー").strip()
            if self.database_url:
                cur_rc = conn.execute("""
                    INSERT INTO inspection_results
                        (inspection_id, record_kind, carrier, source, result, carrier_result, recorded_at)
                    VALUES (?, 'RESTRICTION', ?, 'MANUAL', ?, ?, ?)
                """, (inspection_id, carrier_name, norm_result, raw_mark, now))
            else:
                cur_rc = conn.execute("""
                    INSERT INTO restriction_checks
                        (inspection_id, carrier, source, result, carrier_result, checked_by, checked_at)
                    VALUES (?, ?, 'MANUAL', ?, ?, ?, ?)
                """, (inspection_id, carrier_name, norm_result, raw_mark, staff_id, now))
            restriction_check_id = int(cur_rc.lastrowid)

            # 2. 管理番号（先頭ゼロ保持の6桁連番）を採番
            max_row = conn.execute("SELECT COALESCE(MAX(id), 0) AS max_id FROM inventory").fetchone()
            next_num = int(max_row["max_id"]) + 1
            inventory_code = f"{next_num:06d}"

            amounts = (restriction_check_id, inventory_code, int(buy_amount_yen), int(sell_amount_yen), grade)
            if self.database_url:
                cur_inv = conn.execute("""
                    INSERT INTO inventory
                        (case_id, restriction_check_id, inventory_code, buy_amount_yen, sell_amount_yen,
                         sale_grade, three_star_status, status, decided_at, registered_at)
                    VALUES (?, ?, ?, ?, ?, ?, 'PENDING', 'INSPECTED', ?, ?)
                """, (device_id, *amounts, now, now))
            else:
                cur_inv = conn.execute("""
                    INSERT INTO inventory
                        (device_id, inspection_id, restriction_check_id, inventory_code, buy_amount_yen,
                         sell_amount_yen, sale_grade, three_star_status, status, decided_by, decided_at, registered_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING', 'INSPECTED', ?, ?, ?)
                """, (device_id, inspection_id, *amounts, staff_id, now, now))
            inventory_id = int(cur_inv.lastrowid)

            # 5. 検査完了・接続状態更新・作業時間終了・監査ログ記録
            conn.execute("UPDATE inspections SET completed_at = ? WHERE id = ?", (now, inspection_id))
            conn.execute(
                """
                UPDATE station_connections
                SET state = 'COMPLETED', current_stage = 'DECISION'
                WHERE inspection_id = ? AND disconnected_at IS NULL
                """,
                (inspection_id,),
            )
            detail = f"inventory_code={inventory_code}, inspection_id={inspection_id}, sale_grade={grade}"
            if self.database_url:
                conn.execute("""
                    UPDATE work_events SET finished_at = ?
                    WHERE case_id = ? AND event_type = 'STAGE' AND finished_at IS NULL
                """, (now, device_id))
                # 11テーブル版では監査ログが在庫変更履歴を兼ねる。
                conn.execute("""
                    INSERT INTO audit_logs
                        (actor_id, actor_type, action_code, target_type, target_id, outcome,
                         occurred_at, detail, old_status, new_status)
                    VALUES (?, 'STAFF', 'INVENTORY_REGISTERED', 'inventory', ?, 'SUCCESS', ?, ?, NULL, 'INSPECTED')
                """, (staff_id, inventory_id, now, detail))
                events_sql = """
                    SELECT id, target_id AS inventory_id, old_status, new_status, actor_id, occurred_at
                    FROM audit_logs WHERE target_type = 'inventory' AND target_id = ? AND new_status IS NOT NULL
                    ORDER BY id
                """
            else:
                conn.execute(
                    "UPDATE stage_runs SET finished_at = ? WHERE device_id = ? AND finished_at IS NULL",
                    (now, device_id),
                )
                conn.execute("""
                    INSERT INTO inventory_events (inventory_id, old_status, new_status, actor_id, occurred_at)
                    VALUES (?, NULL, 'INSPECTED', ?, ?)
                """, (inventory_id, staff_id, now))
                self._log_audit(conn, staff_id, "STAFF", "INVENTORY_REGISTERED", "inventory", inventory_id, "SUCCESS", detail)
                events_sql = "SELECT * FROM inventory_events WHERE inventory_id = ? ORDER BY id"

            inv_row = dict(conn.execute("SELECT * FROM inventory WHERE id = ?", (inventory_id,)).fetchone())
            ev_rows = [dict(r) for r in conn.execute(events_sql, (inventory_id,)).fetchall()]
            return {"inventory": inv_row, "inventory_events": ev_rows}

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
