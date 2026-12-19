"""Android内部検査フロー（PC-03〜PC-09, PC-18, WP-01〜WP-05）および
DB設計書ルール（R05, R07, R10, R11, R12, R13）の自動テスト。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.android.adb_client import AdbClient, parse_parcel_string, round_storage_gb  # noqa: E402
from app.android.db import AndroidInspectionDB, _split_sql_script  # noqa: E402
from app.android.router import create_android_router  # noqa: E402
from app.ios.ios_client import IosClient  # noqa: E402
from app.vision.router import create_vision_router  # noqa: E402


class SyncAsgiClient:
    """httpx.ASGITransport を使いソケット生成なしでFastAPIを同期テストする軽量クライアント。"""

    def __init__(self, app: FastAPI):
        self.app = app

    def request(self, method: str, url: str, **kwargs) -> httpx.Response:
        async def _call() -> httpx.Response:
            transport = httpx.ASGITransport(app=self.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                return await client.request(method, url, **kwargs)

        return asyncio.run(_call())

    def get(self, url: str, **kwargs) -> httpx.Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs) -> httpx.Response:
        return self.request("POST", url, **kwargs)

    def delete(self, url: str, **kwargs) -> httpx.Response:
        return self.request("DELETE", url, **kwargs)


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SyncAsgiClient:
    # 自動テストでは外部API通信を行わず OpenCV ローカル検出を決定的に検証する
    monkeypatch.setattr("app.vision.router.detect_defects_with_gemini", lambda image_path, slot_no: None)
    db = AndroidInspectionDB(db_path=tmp_path / "test_android.sqlite3")
    adb = AdbClient(adb_path=None)  # テストでは実機ADB非依存で検証
    ios = IosClient(exe_path="")  # テストでは実機pymobiledevice3非依存で検証
    app = FastAPI()
    app.include_router(create_android_router(db=db, adb=adb, ios=ios))
    app.include_router(create_vision_router(db=db, storage_dir=tmp_path / "photos"))
    app.mount("/pc", StaticFiles(directory=str(REPO_ROOT / "frontend" / "pc"), html=True), name="pc_ui")
    app.mount(
        "/web-test",
        StaticFiles(directory=str(REPO_ROOT / "frontend" / "web-test"), html=True),
        name="web_test_ui",
    )
    return SyncAsgiClient(app)


def test_adb_parsers():
    sample_parcel = """Result: Parcel(
  0x00000000: 00000000 0000000f 00350033 00320031 '........3.5.1.2.'
  0x00000010: 00340033 00360035 00380037 00300039 '3.4.5.6.7.8.9.0.'
  0x00000020: 00320031 00000033                   '1.2.3...        ')"""
    assert parse_parcel_string(sample_parcel) == "351234567890123"
    assert round_storage_gb(114_000_000_000) == 128
    assert round_storage_gb(228_000_000_000) == 256


def test_full_android_inspection_flow(client: SyncAsgiClient):
    # 1. PC-03: デモAndroid端末接続
    res = client.post(
        "/api/android/station/demo-device",
        json={"model_name": "Google Pixel 8", "capacity_gb": 128, "imei": "351234567890123"},
    )
    assert res.status_code == 200
    conns = res.json()["connections"]
    assert len(conns) == 1
    conn_id = conns[0]["id"]
    assert conns[0]["slot_no"] == 1

    # 2. PC-04: 申込検索＆受付登録
    search = client.get("/api/android/applications/search", params={"application_no": "A0000000002"})
    assert search.status_code == 200
    apps = search.json()["applications"]
    assert len(apps) == 1
    app_id = apps[0]["id"]

    rec = client.post("/api/android/receptions", json={"connection_id": conn_id, "application_id": app_id})
    assert rec.status_code == 200
    bundle = rec.json()
    insp_id = bundle["inspection"]["id"]
    assert bundle["effective_results"]["SILENT_SWITCH"]["result"] == "NA"
    assert bundle["effective_results"]["FORCE_TOUCH"]["result"] == "NA"

    # 3. PC-05: ロック確認 → 初期化して検査へ分岐
    lk = client.post(f"/api/android/inspections/{insp_id}/lock-check")
    assert lk.status_code == 200
    assert lk.json()["lock_status"]["google_account_locked"] is False

    rt = client.post(f"/api/android/inspections/{insp_id}/lock-route", json={"lock_route": "RESET_AND_INSPECT"})
    assert rt.status_code == 200

    # 4. PC-18: 初期化実行（R10: 失敗→再試行成功で wipe_events と整合）
    fail_rst = client.post(f"/api/android/inspections/{insp_id}/reset", json={"simulate_failure": True})
    assert fail_rst.status_code == 200
    assert fail_rst.json()["reset_job"]["status"] == "FAILED"
    assert fail_rst.json()["reset_job"]["attempt_no"] == 1

    ok_rst = client.post(f"/api/android/inspections/{insp_id}/reset", json={"execute_real_reset": False})
    assert ok_rst.status_code == 200
    assert ok_rst.json()["reset_job"]["status"] == "SUCCEEDED"
    assert ok_rst.json()["reset_job"]["attempt_no"] == 2
    assert ok_rst.json()["reset_job"]["wipe_event_id"] is not None

    # 5. PC-07: 内部検査（ADB自動11項目＋Kotlin検査アプリ連携）
    scan = client.post(f"/api/android/inspections/{insp_id}/internal-scan", json={"run_companion_app": True})
    assert scan.status_code == 200
    eff = scan.json()["bundle"]["effective_results"]
    for code in ("BATTERY", "JAILBREAK_ROOT", "WIFI", "BLUETOOTH", "SIM_RECOGNITION", "SPEAKER", "MICROPHONE", "CONNECTOR"):
        assert eff[code]["result"] == "PASS"

    # 6. Kotlin検査アプリからの直接POST受信
    app_post = client.post(
        f"/api/android/inspections/{insp_id}/app-result",
        json={
            "battery_pct": 91,
            "cycle_count": 190,
            "speaker_result": "PASS",
            "speaker_detail": "1000Hz SNR=30.1dB",
            "microphone_result": "PASS",
            "microphone_detail": "1000Hz集音OK",
            "felica_supported": True,
        },
    )
    assert app_post.status_code == 200
    assert app_post.json()["bundle"]["inspection"]["battery_pct"] == 91
    assert app_post.json()["bundle"]["inspection"]["cycle_count"] == 190

    # 7. PC-08: 手動項目保存（R07: MANUAL優先）＆ Web検査セッション（R12冪等再送・衝突拒否）
    manual = client.post(
        f"/api/android/inspections/{insp_id}/manual-results",
        json={
            "items": [
                {"item_code": "POWER_BUTTON", "result": "PASS"},
                {"item_code": "TOUCHSCREEN", "result": "FAIL", "note": "手動で異常確定"},
            ],
            "advance_to_nfc": False,
        },
    )
    assert manual.status_code == 200

    ws_res = client.post(f"/api/android/inspections/{insp_id}/web-sessions", json={"purpose": "DEVICE_TEST"})
    assert ws_res.status_code == 200
    token = ws_res.json()["session"]["token"]

    payload = {
        "submission_key": "key-abc-001",
        "items": [
            {"item_code": "DISPLAY_UNIFORMITY", "result": "PASS"},
            {"item_code": "TOUCHSCREEN", "result": "PASS"},  # R07: 手動FAILを上書きしてはいけない
        ],
    }
    sub1 = client.post(f"/api/android/web-sessions/{token}/submit", json=payload)
    assert sub1.status_code == 200
    assert sub1.json()["idempotent_replay"] is False

    # R12: 同一キー・同一内容の確定済み再送は既存成功を返す
    sub_replay = client.post(f"/api/android/web-sessions/{token}/submit", json=payload)
    assert sub_replay.status_code == 200
    assert sub_replay.json()["idempotent_replay"] is True

    # R12: 内容違いの再送は 409 拒否
    sub_conflict = client.post(
        f"/api/android/web-sessions/{token}/submit",
        json={"submission_key": "key-abc-001", "items": [{"item_code": "DISPLAY_UNIFORMITY", "result": "FAIL"}]},
    )
    assert sub_conflict.status_code == 409

    # R07検証: TOUCHSCREEN は遅延WebのPASSではなく手動のFAILが優先採用されている
    latest_bundle = client.get(f"/api/android/inspections/{insp_id}").json()
    assert latest_bundle["effective_results"]["TOUCHSCREEN"]["source"] == "MANUAL"
    assert latest_bundle["effective_results"]["TOUCHSCREEN"]["result"] == "FAIL"
    assert latest_bundle["effective_results"]["DISPLAY_UNIFORMITY"]["result"] == "PASS"

    # 8. PC-09: FeliCa IDm読み取り・NFCタグ送信・FeliCa消去記録
    fel = client.post(f"/api/android/inspections/{insp_id}/felica-read", json={"demo": True})
    assert fel.status_code == 200
    assert fel.json()["felica"]["idm"] == "01 2E 4C 5A 8B 3F 10 22"

    nfc_ws = client.post(f"/api/android/inspections/{insp_id}/web-sessions", json={"purpose": "NFC"})
    nfc_token = nfc_ws.json()["session"]["token"]
    nfc_sub = client.post(
        f"/api/android/web-sessions/{nfc_token}/nfc",
        json={"submission_key": "nfc-key-001", "tag_id": "1"},
    )
    assert nfc_sub.status_code == 200

    wipe = client.post(f"/api/android/inspections/{insp_id}/felica-wipe", json={"result": "SUCCESS"})
    assert wipe.status_code == 200
    assert any(w["target"] == "FELICA" and w["result"] == "SUCCESS" for w in wipe.json()["bundle"]["wipe_events"])


def test_r11_unlock_request_without_application(client: SyncAsgiClient):
    """R11: 申込なしの端末は解除依頼のDRAFTのみ許可され、SENTは拒否される。"""
    conn_id = client.post(
        "/api/android/station/demo-device",
        json={"model_name": "Galaxy S23", "has_google_lock": True},
    ).json()["connections"][0]["id"]

    insp_id = client.post(
        "/api/android/receptions",
        json={"connection_id": conn_id, "application_id": None},
    ).json()["inspection"]["id"]

    # 下書き（DRAFT）はOK
    draft = client.post(
        f"/api/android/inspections/{insp_id}/unlock-requests",
        json={"request_text": "Googleアカウント解除をお願いします", "status": "DRAFT"},
    )
    assert draft.status_code == 200
    assert draft.json()["unlock_request"]["status"] == "DRAFT"

    # 送信済み（SENT）は申込なしのため拒否（R11）
    sent_fail = client.post(
        f"/api/android/inspections/{insp_id}/unlock-requests",
        json={"request_text": "解除お願いします", "status": "SENT", "channel": "EMAIL"},
    )
    assert sent_fail.status_code == 400
    assert sent_fail.json()["detail"]["code"] == "R11_NO_APPLICATION"


def test_frontend_ui_pages_served(client: SyncAsgiClient):
    """PC検査画面および端末側Web検査画面（WP-01〜WP-05）が配信されることを確認。"""
    for url in ("/pc/index.html", "/pc/styles.css", "/pc/app.js", "/web-test/index.html", "/web-test/nfc.html"):
        res = client.get(url)
        assert res.status_code == 200, f"Failed to load {url}"


def test_full_ios_inspection_flow(client: SyncAsgiClient):
    """諏訪さんのiPhone検査コード（pymobiledevice3）統合フローを検証する。"""
    # 1. PC-03: デモiPhone端末接続
    res = client.post(
        "/api/android/station/demo-ios-device",
        json={"model_name": "iPhone 13", "capacity_gb": 128, "imei": "356789012345678"},
    )
    assert res.status_code == 200
    conns = res.json()["connections"]
    assert len(conns) == 1
    assert conns[0]["os_type"] == "ios"
    conn_id = conns[0]["id"]

    # 2. PC-04: iPhone用サンプル申込検索＆受付登録
    search = client.get("/api/android/applications/search", params={"application_no": "A0000000001"})
    assert search.status_code == 200
    app_id = search.json()["applications"][0]["id"]

    rec = client.post("/api/android/receptions", json={"connection_id": conn_id, "application_id": app_id})
    assert rec.status_code == 200
    bundle = rec.json()
    assert bundle["os_type"] == "ios"
    insp_id = bundle["inspection"]["id"]
    assert bundle["effective_results"]["FELICA"]["result"] == "NA"

    # 3. PC-05: iPhoneロック確認（パスコード・MDM/監視）
    lk = client.post(f"/api/android/inspections/{insp_id}/lock-check")
    assert lk.status_code == 200
    assert lk.json()["lock_status"]["os_type"] == "ios"
    assert lk.json()["lock_status"]["mdm_enrolled"] is False

    # 4. PC-18: 初期化
    rst = client.post(f"/api/android/inspections/{insp_id}/reset", json={"execute_real_reset": False})
    assert rst.status_code == 200
    assert rst.json()["reset_job"]["status"] == "SUCCEEDED"

    # 5. PC-07: iPhone内部検査（pymobiledevice3 自動6項目＋MDM）
    scan = client.post(f"/api/android/inspections/{insp_id}/internal-scan", json={"run_companion_app": False})
    assert scan.status_code == 200
    assert scan.json()["scan"]["os_type"] == "ios"
    b = scan.json()["bundle"]
    assert b["inspection"]["battery_pct"] == 87
    assert b["inspection"]["cycle_count"] == 412
    eff = b["effective_results"]
    for code in ("BATTERY", "JAILBREAK_ROOT", "TECH_COMPLIANCE", "CONNECTOR", "WIFI", "SIM_RECOGNITION", "MDM"):
        assert eff[code]["result"] == "PASS", f"Expected PASS for {code}, got {eff[code]}"
    assert eff["SPEAKER"]["result"] == "UNKNOWN"
    assert eff["MICROPHONE"]["result"] == "UNKNOWN"

    # 6. PC-09: iPhoneはFeliCa非対応(NA)＆NFCタグで代用
    fel = client.post(f"/api/android/inspections/{insp_id}/felica-read", json={"demo": True})
    assert fel.status_code == 200
    assert fel.json()["bundle"]["effective_results"]["FELICA"]["result"] == "NA"
    decision = client.get(f"/api/android/inspections/{insp_id}/decision-summary").json()
    assert {u["item_code"] for u in decision["unconfirmed_optional_items"]} == {"NFC_TAG"}
    assert all(u["screen_id"] != "PC-09" for u in decision["unconfirmed_items"])


def test_mariadb_schema_file_and_splitter():
    """XAMPP用の11テーブルのDDLを正しく分割できることを確認。"""
    schema = REPO_ROOT / "db" / "mysql" / "schema.sql"
    statements = _split_sql_script(schema.read_text(encoding="utf-8"))
    create_tables = [s for s in statements if s.upper().startswith("CREATE TABLE")]
    assert len(create_tables) == 11
    assert {s.split()[2] for s in create_tables} == {
        "accounts", "device_cases", "inspections", "inspection_results", "photos", "inventory",
        "work_events", "audit_logs", "station_connections", "web_sessions", "unlock_requests",
    }


def test_demo_vision_isolated(client: SyncAsgiClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """デモの模擬iPhoneと撮影画像を通常の検査から分離する。"""
    db = AndroidInspectionDB(tmp_path / "demo.sqlite3")
    client.app.include_router(create_android_router(db=db, demo=True), prefix="/demo")
    client.app.include_router(
        create_vision_router(db=db, storage_dir=tmp_path / "demo-photos", demo=True), prefix="/demo",
    )
    monkeypatch.setattr("app.vision.router.detect_defects_with_gemini", lambda *_: pytest.fail("デモで外部APIを使用"))
    api = "/demo/api/android"
    devices = client.get(api + "/station/devices").json()
    assert not devices["ios_available"] and not devices["adb_available"]
    connection = client.post(api + "/station/demo-ios-device", json={}).json()["connections"][0]
    received = client.post(api + "/receptions", json={"connection_id": connection["id"]}).json()
    assert received["effective_results"]["FELICA"]["result"] == "NA"
    inspection_id = received["inspection"]["id"]
    capture = client.post(
        f"/demo/api/vision/inspections/{inspection_id}/demo-capture",
        json={"scenario": "grade_a", "slot_no": 1},
    )
    assert capture.status_code == 200
    photo = capture.json()["appearance"]["slots_detail"]["1"]["photo"]
    for key in ("image_url", "enhanced_image_url"):
        url = photo[key]
        assert url.startswith("/demo/api/vision/photos/")
        assert client.get(url).status_code == 200
        assert client.get(url.removeprefix("/demo")).status_code == 404
    assert client.get("/api/android/home").json()["counts"]["ongoing"] == 0


def test_appearance_vision_flow_and_r06(client: SyncAsgiClient):
    """外観検査（PC-10 / PC-21）：12枚撮影・暗さブレ検出・R06撮り直し・傷検出・等級確定理由必須を検証。"""
    conn_id = client.post(
        "/api/android/station/demo-device",
        json={"model_name": "Google Pixel 8", "capacity_gb": 128},
    ).json()["connections"][0]["id"]
    insp_id = client.post(
        "/api/android/receptions",
        json={"connection_id": conn_id, "application_id": None},
    ).json()["inspection"]["id"]

    # 1. デモ12枚撮影（grade_bシナリオ：スロット7が暗いブレ写真 RETAKE_NEEDED、スロット2に傷・へこみ）
    cap = client.post(f"/api/vision/inspections/{insp_id}/demo-capture", json={"scenario": "grade_b"})
    assert cap.status_code == 200
    assert cap.json()["engines_used"] == ["opencv-local"]
    ap = cap.json()["appearance"]
    assert ap["opencv_available"] is True
    assert ap["opencv_version"]
    assert "opencv" in ap["engine_mode"].lower()
    assert ap["captured_count"] == 12
    assert 7 in ap["retake_slots"]
    assert ap["slots_detail"]["7"]["photo"]["quality_status"] == "RETAKE_NEEDED"
    assert ap["slots_detail"]["2"]["photo"]["quality_status"] == "ACCEPTED"
    assert len(ap["slots_detail"]["2"]["photo"]["defects"]) >= 1
    assert ap["ai_grade"] in ("A", "B", "C")

    # 2. 元画像と傷強調画像の両方が配信される（PC-21対応）
    photo_id = ap["slots_detail"]["2"]["photo"]["id"]
    img_res = client.get(f"/api/vision/photos/{photo_id}/image")
    assert img_res.status_code == 200
    assert img_res.headers["content-type"] == "image/jpeg"
    enh_res = client.get(f"/api/vision/photos/{photo_id}/image", params={"enhanced": "true"})
    assert enh_res.status_code == 200
    assert enh_res.headers["content-type"] == "image/jpeg"

    # 3. R06: スロット7を撮り直し（attempt_no=2、ACCEPTEDへ昇格し12枚全採用になる）
    retake = client.post(
        f"/api/vision/inspections/{insp_id}/demo-capture",
        json={"scenario": "retake_clean", "slot_no": 7},
    )
    assert retake.status_code == 200
    ap2 = retake.json()["appearance"]
    assert ap2["slots_detail"]["7"]["photo"]["attempt_no"] == 2
    assert ap2["slots_detail"]["7"]["photo"]["quality_status"] == "ACCEPTED"
    assert ap2["accepted_count"] == 12

    # 4. E005制約: AI等級から別等級へ変更する際に理由なしは400拒否
    ai_grade = ap2["ai_grade"]
    diff_grade = "A" if ai_grade != "A" else "B"
    bad_confirm = client.post(
        f"/api/vision/inspections/{insp_id}/confirm-grade",
        json={"verified_grade": diff_grade, "grade_reason": ""},
    )
    assert bad_confirm.status_code == 400
    assert bad_confirm.json()["detail"]["code"] == "R_GRADE_REASON_REQUIRED"

    # 理由ありなら確定成功
    ok_confirm = client.post(
        f"/api/vision/inspections/{insp_id}/confirm-grade",
        json={"verified_grade": diff_grade, "grade_reason": "目視確認により軽微と判断"},
    )
    assert ok_confirm.status_code == 200
    assert ok_confirm.json()["appearance"]["verified_grade"] == diff_grade
    assert ok_confirm.json()["bundle"]["effective_results"]["APPEARANCE"]["result"] == "PASS"


@pytest.mark.parametrize(
    "internal_scan,read_felica,read_nfc",
    [
        ("complete", True, True),
        ("complete", False, False),
        ("partial", True, False),
        ("skipped", False, True),
        ("skipped", False, False),
    ],
)
def test_decision_and_inventory_registration_rules(
    client: SyncAsgiClient, internal_scan: str, read_felica: bool, read_nfc: bool,
):
    """PC-07・09 は任意。PC-08・10 の必須項目、登録履歴、確定後の保護を検証。"""
    conn_id = client.post(
        "/api/android/station/demo-device",
        json={"model_name": "Google Pixel 8", "capacity_gb": 128, "imei": "351234567890123"},
    ).json()["connections"][0]["id"]
    insp_id = client.post(
        "/api/android/receptions",
        json={"connection_id": conn_id, "application_id": 1},
    ).json()["inspection"]["id"]

    # 未確認項目が残っている状態では can_register=False で在庫登録拒否
    dec0 = client.get(f"/api/android/inspections/{insp_id}/decision-summary").json()
    assert dec0["can_register"] is False
    assert {u["screen_id"] for u in dec0["unconfirmed_items"]} == {"PC-08", "PC-10"}
    assert {u["item_code"] for u in dec0["unconfirmed_optional_items"]} == {
        "BATTERY", "WIFI", "CONNECTOR", "NFC_TAG", "FELICA",
    }
    blocked = client.post(
        f"/api/android/inspections/{insp_id}/register-inventory",
        json={
            "carrier": "SIMフリー",
            "carrier_result": "○",
            "buy_amount_yen": 18000,
            "sell_amount_yen": 29800,
            "sale_grade": "B",
        },
    )
    assert blocked.status_code == 400
    assert blocked.json()["detail"]["code"] == "UNCONFIRMED_ITEMS"

    # 自動取得の成功、一部取得不可、内部検査自体のスキップを区別する。
    if internal_scan == "complete":
        scan = client.post(f"/api/android/inspections/{insp_id}/internal-scan", json={"run_companion_app": True})
        assert scan.status_code == 200
    elif internal_scan == "partial":
        scan = client.post(
            f"/api/android/inspections/{insp_id}/app-result",
            json={"battery_pct": 85, "extra_items": [{"item_code": "WIFI", "result": "UNKNOWN"}]},
        )
        assert scan.status_code == 200
    ws_tok = client.post(
        f"/api/android/inspections/{insp_id}/web-sessions", json={"purpose": "DEVICE_TEST"}
    ).json()["session"]["token"]
    client.post(
        f"/api/android/web-sessions/{ws_tok}/submit",
        json={
            "submission_key": "sub-full-01",
            "items": [
                {"item_code": "DISPLAY_UNIFORMITY", "result": "PASS"},
                {"item_code": "TOUCHSCREEN", "result": "PASS"},
                {"item_code": "CAMERA_REAR", "result": "PASS"},
                {"item_code": "SPEAKER", "result": "PASS"},
                {"item_code": "MICROPHONE", "result": "PASS"},
            ],
        },
    )
    client.post(
        f"/api/android/inspections/{insp_id}/manual-results",
        json={
            "items": [
                {"item_code": "POWER_BUTTON", "result": "PASS"},
                {"item_code": "VOLUME_BUTTON", "result": "PASS"},
                {"item_code": "VIBRATION", "result": "PASS"},
                {"item_code": "PROXIMITY_SENSOR", "result": "PASS"},
                {"item_code": "RECEIVER", "result": "PASS"},
                {"item_code": "BLUETOOTH", "result": "PASS"},
            ],
            "advance_to_nfc": True,
        },
    )
    if read_felica:
        client.post(f"/api/android/inspections/{insp_id}/felica-read", json={"demo": True})
    if read_nfc:
        nfc_tok = client.post(
            f"/api/android/inspections/{insp_id}/web-sessions", json={"purpose": "NFC"}
        ).json()["session"]["token"]
        client.post(
            f"/api/android/web-sessions/{nfc_tok}/nfc",
            json={"submission_key": "nfc-full-01", "tag_id": "1"},
        )
    client.post(f"/api/vision/inspections/{insp_id}/demo-capture", json={"scenario": "grade_a"})
    client.post(
        f"/api/vision/inspections/{insp_id}/confirm-grade",
        json={"verified_grade": "A", "grade_reason": None},
    )

    dec1 = client.get(f"/api/android/inspections/{insp_id}/decision-summary").json()
    assert dec1["can_register"] is True
    assert dec1["unconfirmed_items"] == []
    expected_missing = {
        "complete": set(),
        "partial": {"WIFI", "CONNECTOR"},
        "skipped": {"BATTERY", "WIFI", "CONNECTOR"},
    }[internal_scan]
    if not read_felica:
        expected_missing.add("FELICA")
    if not read_nfc:
        expected_missing.add("NFC_TAG")
    assert {u["item_code"] for u in dec1["unconfirmed_optional_items"]} == expected_missing
    assert dec1["three_star_status"] == "PENDING"

    # R08: 在庫登録（販売等級B、外観等級Aとは別保存、three_star_status=PENDING、初回履歴old=NULL/new=INSPECTED）
    reg = client.post(
        f"/api/android/inspections/{insp_id}/register-inventory",
        json={
            "carrier": "docomo",
            "carrier_result": "○",
            "buy_amount_yen": 38000,
            "sell_amount_yen": 54800,
            "sale_grade": "B",
        },
    )
    assert reg.status_code == 200
    results = reg.json()["bundle"]["effective_results"]
    assert not any(event["target"] == "FELICA" for event in reg.json()["bundle"]["wipe_events"])
    for code in expected_missing:
        if internal_scan == "partial" and code == "WIFI":
            assert results[code]["result"] == "UNKNOWN"
        else:
            assert code not in results
    inv = reg.json()["inventory"]
    events = reg.json()["inventory_events"]
    assert inv["inventory_code"] == "000001"
    assert inv["sale_grade"] == "B"
    assert inv["three_star_status"] == "PENDING"
    assert inv["status"] == "INSPECTED"
    assert len(events) == 1
    assert events[0]["old_status"] is None
    assert events[0]["new_status"] == "INSPECTED"

    # R07: 在庫採用後の検査結果は変更できない（409保護）
    post_edit = client.post(
        f"/api/android/inspections/{insp_id}/manual-results",
        json={"items": [{"item_code": "POWER_BUTTON", "result": "FAIL"}]},
    )
    assert post_edit.status_code == 409
    assert post_edit.json()["detail"]["code"] == "R07_LOCKED_BY_INVENTORY"


def test_web_session_public_url_and_https_tunnel_headers(client: SyncAsgiClient, monkeypatch: pytest.MonkeyPatch):
    """大学Wi-Fi等のHTTPSトンネル経由でPC-08/PC-09のQR URLとログインOrigin検証が機能することを検証。"""
    conn_id = client.post(
        "/api/android/station/demo-device",
        json={"model_name": "Google Pixel 8", "capacity_gb": 128},
    ).json()["connections"][0]["id"]
    insp_id = client.post(
        "/api/android/receptions",
        json={"connection_id": conn_id, "application_id": None},
    ).json()["inspection"]["id"]

    # 1. X-Forwarded-Proto / X-Forwarded-Host から HTTPS トンネルURLを自動反映
    res_fwd = client.post(
        f"/api/android/inspections/{insp_id}/web-sessions",
        json={"purpose": "DEVICE_TEST", "ttl_minutes": 15},
        headers={
            "x-forwarded-proto": "https",
            "x-forwarded-host": "demo-tunnel.trycloudflare.com",
        },
    )
    assert res_fwd.status_code == 200
    body_fwd = res_fwd.json()
    assert body_fwd["url"].startswith("https://demo-tunnel.trycloudflare.com/web-test/index.html?token=")
    assert body_fwd["seller_url"] == "https://demo-tunnel.trycloudflare.com/seller/"

    # 2. PUBLIC_BASE_URL 環境変数が最優先される
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://univ-demo.devtunnels.ms/")
    res_env = client.post(
        f"/api/android/inspections/{insp_id}/web-sessions",
        json={"purpose": "NFC", "ttl_minutes": 15},
    )
    assert res_env.status_code == 200
    body_env = res_env.json()
    assert body_env["url"].startswith("https://univ-demo.devtunnels.ms/web-test/nfc.html?token=")
    assert body_env["seller_url"] == "https://univ-demo.devtunnels.ms/seller/"

    # 3. HTTPSトンネル経由のログインも _same_origin で403にならない
    login_res = client.post(
        "/api/android/users/login",
        json={"email": "jiro@example.com", "password": "demo-admin-password"},
        headers={
            "origin": "https://demo-tunnel.trycloudflare.com",
            "x-forwarded-proto": "https",
            "x-forwarded-host": "demo-tunnel.trycloudflare.com",
            "sec-fetch-site": "same-origin",
        },
    )
    assert login_res.status_code == 200
