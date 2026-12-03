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
from app.android.db import AndroidInspectionDB  # noqa: E402
from app.android.router import create_android_router  # noqa: E402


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
def client(tmp_path: Path) -> SyncAsgiClient:
    db = AndroidInspectionDB(db_path=tmp_path / "test_android.sqlite3")
    adb = AdbClient(adb_path=None)  # テストでは実機ADB非依存で検証
    app = FastAPI()
    app.include_router(create_android_router(db=db, adb=adb))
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
