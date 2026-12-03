"""Android内部検査フロー用 FastAPI ルーター。

PC-03（検査台）〜 PC-09（NFC・FeliCa）、PC-18（初期化）、および端末側Web検査（WP-01〜WP-05）
のAPIを提供する。
"""

from __future__ import annotations

import socket
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from .adb_client import AdbClient
from .constants import (
    ANDROID_INSPECTION_ITEMS,
    MANUAL_TEST_ITEM_CODES,
    RESULT_FAIL,
    RESULT_NA,
    RESULT_PASS,
    SOURCE_AUTO,
    SOURCE_MANUAL,
    STAGE_FUNCTION_TEST,
    STAGE_INTERNAL,
    STAGE_LABELS,
    STAGE_NFC_FELICA,
)
from .db import AndroidInspectionDB, DomainRuleError
from .felica_bridge import read_felica_idm
from .schemas import (
    CompanionAppPayload,
    DemoDeviceRequest,
    FelicaReadRequest,
    FelicaWipeRequest,
    InternalScanRequest,
    LinkApplicationRequest,
    LockRouteRequest,
    ManualResultsRequest,
    NfcSubmitRequest,
    ReceptionCreateRequest,
    ResetExecuteRequest,
    UnlockRequestCreate,
    WebSessionCreateRequest,
    WebSessionSubmitRequest,
)


def _lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def create_android_router(
    db: AndroidInspectionDB | None = None,
    adb: AdbClient | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/android", tags=["android"])
    _db = db or AndroidInspectionDB()
    _adb = adb or AdbClient()

    def _handle_domain_error(exc: DomainRuleError) -> HTTPException:
        return HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})

    @router.get("/meta")
    def get_meta():
        return {
            "adb_available": _adb.adb_path is not None,
            "adb_path": _adb.adb_path,
            "lan_ip": _lan_ip(),
            "stage_labels": STAGE_LABELS,
            "items": ANDROID_INSPECTION_ITEMS,
            "manual_test_codes": MANUAL_TEST_ITEM_CODES,
        }

    # ------------------------------------------------------------------ PC-03: 検査台
    @router.get("/station/devices")
    def list_station_devices(scan: bool = True, station_code: str = "STATION-01"):
        if scan:
            detected = _adb.list_devices()
            connections = _db.sync_station_connections(detected, station_code=station_code)
        else:
            connections = _db.list_station_connections(station_code=station_code)
        return {"station_code": station_code, "adb_available": _adb.adb_path is not None, "connections": connections}

    @router.post("/station/demo-device")
    def add_demo_device(body: DemoDeviceRequest, station_code: str = "STATION-01"):
        demo = _adb.register_demo_device(body.model_dump())
        detected = _adb.list_devices()
        connections = _db.sync_station_connections(detected, station_code=station_code)
        return {"added": demo, "connections": connections}

    @router.delete("/station/devices/{connection_id}")
    def disconnect_device(connection_id: int):
        sc = _db.get_station_connection(connection_id)
        if sc and sc.get("serial_number") in _adb._demo_devices:
            _adb._demo_devices.pop(sc["serial_number"], None)
        _db.disconnect_station_connection(connection_id)
        return {"ok": True}

    # ------------------------------------------------------------------ PC-04: 申込検索・受付
    @router.get("/applications/search")
    def search_applications(application_no: str | None = None, imei: str | None = None):
        rows = _db.search_applications(application_no=application_no, imei=imei)
        return {"applications": rows}

    @router.post("/receptions")
    def create_reception(body: ReceptionCreateRequest):
        sc = _db.get_station_connection(body.connection_id)
        if not sc:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "接続端末が見つかりません。"})
        info = None
        if sc.get("serial_number"):
            try:
                info = _adb.get_basic_info(sc["serial_number"])
            except Exception:
                info = None
        try:
            return _db.create_reception(
                connection_id=body.connection_id,
                staff_id=body.staff_id,
                application_id=body.application_id,
                device_info=info,
            )
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    @router.post("/devices/{device_id}/link-application")
    def link_application(device_id: int, body: LinkApplicationRequest):
        try:
            return _db.link_application_to_device(device_id, body.application_id, body.staff_id)
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    # ------------------------------------------------------------------ 検査詳細取得
    @router.get("/inspections/{inspection_id}")
    def get_inspection(inspection_id: int):
        try:
            return _db.get_inspection_bundle(inspection_id)
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    # ------------------------------------------------------------------ PC-05 / PC-06: ロック確認・解除依頼
    @router.post("/inspections/{inspection_id}/lock-check")
    def run_lock_check(inspection_id: int):
        try:
            bundle = _db.get_inspection_bundle(inspection_id)
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)
        serial = bundle["inspection"].get("serial_number")
        if not serial:
            raise HTTPException(status_code=400, detail={"code": "NO_SERIAL", "message": "端末シリアルが未取得です。"})
        lock_status = _adb.check_locks(serial)
        # ロック確認結果を自動検査項目としても記録
        _db.record_inspection_results(
            inspection_id=inspection_id,
            items=[
                {
                    "item_code": "ACTIVATION_LOCK",
                    "result": RESULT_FAIL if lock_status["google_account_locked"] else RESULT_PASS,
                    "value_text": "オン" if lock_status["google_account_locked"] else "オフ",
                    "note": ", ".join(lock_status["google_accounts"]) or "Googleアカウント連携なし",
                },
                {
                    "item_code": "MDM",
                    "result": RESULT_FAIL if lock_status["mdm_enrolled"] else RESULT_PASS,
                    "value_text": "あり" if lock_status["mdm_enrolled"] else "なし",
                    "note": lock_status["mdm_detail"] or "MDMなし",
                },
            ],
            source=SOURCE_AUTO,
            recorded_by=bundle["inspection"]["inspector_id"],
        )
        return {"lock_status": lock_status, "bundle": _db.get_inspection_bundle(inspection_id)}

    @router.post("/inspections/{inspection_id}/lock-route")
    def set_lock_route(inspection_id: int, body: LockRouteRequest):
        try:
            return _db.set_lock_route(inspection_id, body.lock_route, body.staff_id)
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    @router.post("/inspections/{inspection_id}/unlock-requests")
    def create_unlock_request(inspection_id: int, body: UnlockRequestCreate):
        try:
            req = _db.create_or_update_unlock_request(
                inspection_id=inspection_id,
                request_text=body.request_text,
                note=body.note,
                status=body.status,
                channel=body.channel,
                staff_id=body.staff_id,
            )
            return {"unlock_request": req, "bundle": _db.get_inspection_bundle(inspection_id)}
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    # ------------------------------------------------------------------ PC-18: 初期化
    @router.post("/inspections/{inspection_id}/reset")
    def execute_reset(inspection_id: int, body: ResetExecuteRequest):
        try:
            bundle = _db.get_inspection_bundle(inspection_id)
            job = _db.start_reset_job(inspection_id, staff_id=body.staff_id)
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

        serial = bundle["inspection"].get("serial_number")
        exec_res = _adb.factory_reset(
            serial=serial or "",
            execute_real_reset=body.execute_real_reset,
            simulate_failure=body.simulate_failure,
        )
        finished = _db.finish_reset_job(
            job_id=job["id"],
            status=exec_res["status"],
            staff_id=body.staff_id,
            error_code=exec_res.get("error_code"),
            note=exec_res.get("note"),
        )
        return {"reset_job": finished, "bundle": _db.get_inspection_bundle(inspection_id)}

    # ------------------------------------------------------------------ PC-07: 内部検査（ADB + Kotlin検査アプリ）
    @router.post("/inspections/{inspection_id}/internal-scan")
    def run_internal_scan(inspection_id: int, body: InternalScanRequest, request: Request):
        try:
            bundle = _db.get_inspection_bundle(inspection_id)
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

        serial = bundle["inspection"].get("serial_number")
        if not serial:
            raise HTTPException(status_code=400, detail={"code": "NO_SERIAL", "message": "端末シリアルが未取得です。"})

        callback_url = f"http://127.0.0.1:{request.url.port or 8000}/api/android/inspections/{inspection_id}/app-result"
        scan_result = _adb.run_internal_auto_scan(
            serial=serial,
            inspection_id=inspection_id,
            run_companion_app=body.run_companion_app,
            callback_url=callback_url,
        )

        # E005 端末情報更新
        _db.update_inspection_device_info(
            inspection_id=inspection_id,
            info=scan_result["device_info"],
            staff_id=body.staff_id,
            advance_stage=STAGE_INTERNAL,
        )
        # E006 自動テスト結果保存
        items_to_save = list(scan_result["items"])
        if not scan_result["felica_supported"]:
            items_to_save.append(
                {
                    "item_code": "FELICA",
                    "result": RESULT_NA,
                    "value_text": "おサイフケータイ非対応機種",
                    "note": "ADBによる対応機種判別で非対応のため省略",
                }
            )
        updated_bundle = _db.record_inspection_results(
            inspection_id=inspection_id,
            items=items_to_save,
            source=SOURCE_AUTO,
            recorded_by=body.staff_id,
            stage_code=STAGE_INTERNAL,
        )
        return {
            "scan": {
                "felica_supported": scan_result["felica_supported"],
                "companion_app_used": scan_result["companion_app_used"],
            },
            "bundle": updated_bundle,
        }

    @router.post("/inspections/{inspection_id}/app-result")
    def receive_companion_app_result(inspection_id: int, payload: CompanionAppPayload):
        """Android Kotlin検査アプリから直接POSTされた検査結果をDBへ反映する。"""
        try:
            _db.update_inspection_device_info(
                inspection_id=inspection_id,
                info={
                    "model_name": payload.model_name,
                    "capacity_gb": payload.capacity_gb,
                    "os_version": payload.os_version,
                    "battery_pct": payload.battery_pct,
                    "cycle_count": payload.cycle_count,
                },
            )
            items: list[dict[str, Any]] = [
                {
                    "item_code": "SPEAKER",
                    "result": payload.speaker_result,
                    "value_text": payload.speaker_detail or "検査アプリ自動判定",
                    "note": "Android検査アプリより受信",
                },
                {
                    "item_code": "MICROPHONE",
                    "result": payload.microphone_result,
                    "value_text": payload.microphone_detail or "検査アプリ自動判定",
                    "note": "Android検査アプリより受信",
                },
            ]
            if payload.battery_pct is not None:
                items.append(
                    {
                        "item_code": "BATTERY",
                        "result": RESULT_PASS if payload.battery_pct >= 80 else RESULT_FAIL,
                        "value_text": f"最大容量 {payload.battery_pct}% / 充放電 {payload.cycle_count or '-'}回",
                        "note": payload.battery_health_status or "Android検査アプリより取得",
                    }
                )
            if payload.felica_supported is False:
                items.append(
                    {
                        "item_code": "FELICA",
                        "result": RESULT_NA,
                        "value_text": "非対応機種",
                        "note": "Android検査アプリ判別",
                    }
                )
            for extra in payload.extra_items:
                items.append(extra.model_dump())

            bundle = _db.record_inspection_results(
                inspection_id=inspection_id,
                items=items,
                source=SOURCE_AUTO,
                recorded_by=None,
            )
            return {"ok": True, "bundle": bundle}
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    # ------------------------------------------------------------------ PC-08: 動作テスト（Webセッション発行・手動項目保存）
    @router.post("/inspections/{inspection_id}/web-sessions")
    def create_web_session(inspection_id: int, body: WebSessionCreateRequest, request: Request):
        try:
            session = _db.create_web_session(
                inspection_id=inspection_id,
                purpose=body.purpose,
                ttl_minutes=body.ttl_minutes,
                staff_id=body.staff_id,
            )
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

        port = request.url.port or 8000
        host = _lan_ip()
        scheme = request.url.scheme or "http"
        if body.purpose == "NFC":
            path = f"/web-test/nfc.html?token={session['token']}"
        else:
            path = f"/web-test/index.html?token={session['token']}"
        return {
            "session": session,
            "url": f"{scheme}://{host}:{port}{path}",
            "local_url": f"{scheme}://127.0.0.1:{port}{path}",
        }

    @router.post("/inspections/{inspection_id}/manual-results")
    def save_manual_results(inspection_id: int, body: ManualResultsRequest):
        try:
            stage = STAGE_NFC_FELICA if body.advance_to_nfc else STAGE_FUNCTION_TEST
            bundle = _db.record_inspection_results(
                inspection_id=inspection_id,
                items=[x.model_dump() for x in body.items],
                source=SOURCE_MANUAL,
                recorded_by=body.staff_id,
                stage_code=stage,
            )
            return {"bundle": bundle}
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    # ------------------------------------------------------------------ PC-09: NFC・FeliCa
    @router.post("/inspections/{inspection_id}/felica-read")
    def read_felica(inspection_id: int, body: FelicaReadRequest):
        try:
            bundle = _db.get_inspection_bundle(inspection_id)
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

        serial = bundle["inspection"].get("serial_number")
        use_demo = body.demo or _adb.is_demo(serial)
        res = read_felica_idm(timeout_seconds=body.timeout_seconds, demo=use_demo)

        updated = _db.record_inspection_results(
            inspection_id=inspection_id,
            items=[
                {
                    "item_code": "FELICA",
                    "result": RESULT_PASS if res["ok"] else RESULT_FAIL,
                    "value_text": res["idm"] or res["message"],
                    "note": f"{res.get('card_kind') or ''} / {res.get('reader_name') or ''}".strip(" /"),
                }
            ],
            source=SOURCE_AUTO,
            recorded_by=body.staff_id,
            stage_code=STAGE_NFC_FELICA,
        )
        return {"felica": res, "bundle": updated}

    @router.post("/inspections/{inspection_id}/felica-wipe")
    def record_felica_wipe(inspection_id: int, body: FelicaWipeRequest):
        try:
            bundle = _db.record_felica_wipe(
                inspection_id=inspection_id,
                result=body.result,
                staff_id=body.staff_id,
                note=body.note,
            )
            return {"bundle": bundle}
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    @router.post("/inspections/{inspection_id}/disable-usb-debug")
    def disable_usb_debug(inspection_id: int):
        try:
            bundle = _db.get_inspection_bundle(inspection_id)
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)
        serial = bundle["inspection"].get("serial_number")
        if not serial:
            raise HTTPException(status_code=400, detail={"code": "NO_SERIAL", "message": "端末シリアルが未取得です。"})
        return _adb.disable_usb_debugging(serial)

    # ------------------------------------------------------------------ WP-01〜WP-05: 端末側 Web検査API
    @router.get("/web-sessions/{token}")
    def get_web_session(token: str):
        try:
            ws = _db.get_web_session_by_token(token)
            return {"session": ws}
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    @router.post("/web-sessions/{token}/submit")
    def submit_web_session(token: str, body: WebSessionSubmitRequest):
        try:
            res = _db.submit_web_session(
                token=token,
                submission_key=body.submission_key,
                items=[x.model_dump() for x in body.items],
            )
            return res
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    @router.post("/web-sessions/{token}/nfc")
    def submit_nfc_session(token: str, body: NfcSubmitRequest):
        try:
            res = _db.submit_web_session(
                token=token,
                submission_key=body.submission_key,
                items=[
                    {
                        "item_code": "NFC_TAG",
                        "result": RESULT_PASS,
                        "value_text": f"NFCタグ読取OK (tag={body.tag_id})",
                        "note": body.user_agent,
                    }
                ],
            )
            return res
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    return router
