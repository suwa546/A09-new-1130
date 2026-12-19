"""内部検査フロー用 FastAPI ルーター（Android / iPhone 統合対応）。

PC-03（検査台）〜 PC-09（NFC・FeliCa）、PC-18（初期化）、および端末側Web検査（WP-01〜WP-05）
のAPIを提供する。接続端末のOSを自動判別し、Android は ADB + Kotlin検査アプリ、
iPhone は pymobiledevice3（諏訪さん実装）で共通手順のまま検査できる。
"""

from __future__ import annotations

import socket
from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from ..ios.ios_client import IosClient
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
from .db import AndroidInspectionDB, DomainRuleError, configured_env_value
from .felica_bridge import read_felica_idm
from .users import create_users_router
from .schemas import (
    CompanionAppPayload,
    DemoDeviceRequest,
    DemoIosDeviceRequest,
    FelicaReadRequest,
    FelicaWipeRequest,
    InternalScanRequest,
    InventoryRegisterRequest,
    InventorySearch,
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


def _resolve_public_base_url(request: Request) -> str:
    """スマホ用QRコードの公開ベースURLを解決する。

    優先順位:
    1. 環境変数 / .env の PUBLIC_BASE_URL（Cloudflare Tunnel / VS Code ポート転送等の HTTPS URL）
    2. リバースプロキシの X-Forwarded-Proto + X-Forwarded-Host
    3. localhost 以外の Host ヘッダー（LAN IP や独自ドメインで直接アクセス時）
    4. フォールバック: PC の LAN IP
    """
    configured = configured_env_value("PUBLIC_BASE_URL")
    if configured:
        return configured.rstrip("/")

    fwd_host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
    if fwd_host:
        fwd_proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "https").split(",")[0].strip()
        return f"{fwd_proto}://{fwd_host}".rstrip("/")

    raw_host = (request.headers.get("host") or "").strip()
    host_only = raw_host.split(":")[0].lower()
    if raw_host and host_only not in ("127.0.0.1", "localhost", "[::1]", "testserver"):
        scheme = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
        return f"{scheme}://{raw_host}".rstrip("/")

    port = request.url.port or 8000
    scheme = request.url.scheme or "http"
    return f"{scheme}://{_lan_ip()}:{port}"


def _detect_os_type(
    serial_number: str | None = None,
    model_name: str | None = None,
    os_version: str | None = None,
    ios_client: IosClient | None = None,
) -> str:
    """接続情報・端末情報から OS（ios / android）を自動判別する。"""
    sn = serial_number or ""
    if ios_client and (ios_client.is_demo(sn) or sn in ios_client._serial_to_udid):
        return "ios"
    if sn.startswith("DEMO-IOS-"):
        return "ios"
    if os_version and "ios" in str(os_version).lower():
        return "ios"
    if model_name and any(k in str(model_name).lower() for k in ("iphone", "ipad")):
        return "ios"
    return "android"


def _attach_os_to_connections(connections: list[dict[str, Any]], ios_client: IosClient) -> list[dict[str, Any]]:
    enriched: list[dict[str, Any]] = []
    for c in connections:
        item = dict(c)
        item["os_type"] = _detect_os_type(
            item.get("serial_number"),
            item.get("model_name"),
            item.get("os_version"),
            ios_client=ios_client,
        )
        enriched.append(item)
    return enriched


def _attach_os_to_bundle(bundle: dict[str, Any], ios_client: IosClient) -> dict[str, Any]:
    insp = bundle.get("inspection") or {}
    bundle["os_type"] = _detect_os_type(
        insp.get("serial_number"),
        insp.get("model_name"),
        insp.get("os_version"),
        ios_client=ios_client,
    )
    return bundle


def create_android_router(
    db: AndroidInspectionDB | None = None,
    adb: AdbClient | None = None,
    ios: IosClient | None = None,
    *,
    demo: bool = False,
) -> APIRouter:
    if demo and (db is None or db.database_url):
        raise ValueError("デモ専用のSQLiteデータベースが必要です。")
    router = APIRouter(prefix="/api/android", tags=["inspection"])
    _db = db or AndroidInspectionDB()
    _adb = adb or AdbClient()
    _ios = ios or IosClient()
    if demo:
        _adb.adb_path = None
        _ios.exe_path = None
    else:
        router.include_router(create_users_router(_db))

    def _handle_domain_error(exc: DomainRuleError) -> HTTPException:
        return HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})

    def _list_all_connected() -> list[dict[str, Any]]:
        detected = []
        for d in _adb.list_devices():
            d.setdefault("os_type", "android")
            detected.append(d)
        for d in _ios.list_devices():
            d.setdefault("os_type", "ios")
            detected.append(d)
        return detected

    @router.get("/home")
    def home():
        return _db.home_summary()

    @router.post("/inventory/search")
    def search_inventory(body: InventorySearch):
        return _db.search_inventory(**body.model_dump())

    @router.get("/work-time")
    def work_time(start: date, end: date, staff_id: int | None = None, stage: str = Query("", max_length=32)):
        if start > end or start == date.min or end == date.max:
            raise HTTPException(status_code=422, detail="検索期間を確認してください。")
        return _db.work_time(start, end, staff_id, stage)

    @router.get("/meta")
    def get_meta():
        return {
            "adb_available": _adb.adb_path is not None,
            "adb_path": _adb.adb_path,
            "ios_available": _ios.exe_path is not None,
            "ios_path": _ios.exe_path,
            "db_backend": "mariadb" if _db.database_url else "sqlite",
            "lan_ip": _lan_ip(),
            "stage_labels": STAGE_LABELS,
            "items": ANDROID_INSPECTION_ITEMS,
            "manual_test_codes": MANUAL_TEST_ITEM_CODES,
        }

    # ------------------------------------------------------------------ PC-03: 検査台（Android + iPhone 両対応）
    @router.get("/station/devices")
    def list_station_devices(scan: bool = True, station_code: str = "STATION-01"):
        if scan:
            detected = _list_all_connected()
            connections = _db.sync_station_connections(detected, station_code=station_code)
        else:
            connections = _db.list_station_connections(station_code=station_code)
        return {
            "station_code": station_code,
            "adb_available": _adb.adb_path is not None,
            "ios_available": _ios.exe_path is not None,
            "db_backend": "mariadb" if _db.database_url else "sqlite",
            "connections": _attach_os_to_connections(connections, _ios),
        }

    @router.post("/station/demo-device")
    def add_demo_device(body: DemoDeviceRequest, station_code: str = "STATION-01"):
        demo = _adb.register_demo_device(body.model_dump())
        detected = _list_all_connected()
        connections = _db.sync_station_connections(detected, station_code=station_code)
        return {"added": demo, "connections": _attach_os_to_connections(connections, _ios)}

    @router.post("/station/demo-ios-device")
    def add_demo_ios_device(body: DemoIosDeviceRequest, station_code: str = "STATION-01"):
        demo = _ios.register_demo_device(body.model_dump())
        detected = _list_all_connected()
        connections = _db.sync_station_connections(detected, station_code=station_code)
        return {"added": demo, "connections": _attach_os_to_connections(connections, _ios)}

    @router.delete("/station/devices/{connection_id}")
    def disconnect_device(connection_id: int):
        sc = _db.get_station_connection(connection_id)
        if sc:
            sn = sc.get("serial_number")
            if sn in _adb._demo_devices:
                _adb._demo_devices.pop(sn, None)
            if sn in _ios._demo_devices:
                _ios._demo_devices.pop(sn, None)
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
        os_type = _detect_os_type(sc.get("serial_number"), sc.get("model_name"), None, ios_client=_ios)
        info = None
        if sc.get("serial_number"):
            try:
                if os_type == "ios":
                    info = _ios.get_basic_info(sc["serial_number"])
                else:
                    info = _adb.get_basic_info(sc["serial_number"])
                    info["os_type"] = "android"
            except Exception:
                info = {"os_type": os_type}
        try:
            bundle = _db.create_reception(
                connection_id=body.connection_id,
                staff_id=body.staff_id,
                application_id=body.application_id,
                device_info=info,
            )
            return _attach_os_to_bundle(bundle, _ios)
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    @router.post("/devices/{device_id}/link-application")
    def link_application(device_id: int, body: LinkApplicationRequest):
        try:
            bundle = _db.link_application_to_device(device_id, body.application_id, body.staff_id)
            return _attach_os_to_bundle(bundle, _ios)
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    # ------------------------------------------------------------------ 検査詳細取得
    @router.get("/inspections/{inspection_id}")
    def get_inspection(inspection_id: int):
        try:
            bundle = _db.get_inspection_bundle(inspection_id)
            return _attach_os_to_bundle(bundle, _ios)
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    # ------------------------------------------------------------------ PC-05 / PC-06: ロック確認・解除依頼
    @router.post("/inspections/{inspection_id}/lock-check")
    def run_lock_check(inspection_id: int):
        try:
            bundle = _db.get_inspection_bundle(inspection_id)
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)
        insp = bundle["inspection"]
        serial = insp.get("serial_number")
        if not serial:
            raise HTTPException(status_code=400, detail={"code": "NO_SERIAL", "message": "端末シリアルが未取得です。"})

        os_type = _detect_os_type(serial, insp.get("model_name"), insp.get("os_version"), ios_client=_ios)
        if os_type == "ios":
            lock_status = _ios.check_locks(serial)
            _db.record_inspection_results(
                inspection_id=inspection_id,
                items=[
                    {
                        "item_code": "MDM",
                        "result": RESULT_FAIL if lock_status["mdm_enrolled"] else RESULT_PASS,
                        "value_text": lock_status["mdm_detail"] or "なし",
                        "note": "pymobiledevice3 profile / supervised",
                    }
                ],
                source=SOURCE_AUTO,
                recorded_by=insp["inspector_id"],
            )
        else:
            lock_status = _adb.check_locks(serial)
            lock_status["os_type"] = "android"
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
                recorded_by=insp["inspector_id"],
            )
        return {"lock_status": lock_status, "bundle": _attach_os_to_bundle(_db.get_inspection_bundle(inspection_id), _ios)}

    @router.post("/inspections/{inspection_id}/lock-route")
    def set_lock_route(inspection_id: int, body: LockRouteRequest):
        try:
            bundle = _db.set_lock_route(inspection_id, body.lock_route, body.staff_id)
            return _attach_os_to_bundle(bundle, _ios)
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
            return {"unlock_request": req, "bundle": _attach_os_to_bundle(_db.get_inspection_bundle(inspection_id), _ios)}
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

        insp = bundle["inspection"]
        serial = insp.get("serial_number") or ""
        os_type = _detect_os_type(serial, insp.get("model_name"), insp.get("os_version"), ios_client=_ios)
        if os_type == "ios":
            exec_res = _ios.factory_reset(
                identifier=serial,
                execute_real_reset=body.execute_real_reset,
                simulate_failure=body.simulate_failure,
            )
        else:
            exec_res = _adb.factory_reset(
                serial=serial,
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
        return {"reset_job": finished, "bundle": _attach_os_to_bundle(_db.get_inspection_bundle(inspection_id), _ios)}

    # ------------------------------------------------------------------ PC-07: 内部検査（Android: ADB / iPhone: pymobiledevice3）
    @router.post("/inspections/{inspection_id}/internal-scan")
    def run_internal_scan(inspection_id: int, body: InternalScanRequest, request: Request):
        try:
            bundle = _db.get_inspection_bundle(inspection_id)
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

        insp = bundle["inspection"]
        serial = insp.get("serial_number")
        if not serial:
            raise HTTPException(status_code=400, detail={"code": "NO_SERIAL", "message": "端末シリアルが未取得です。"})

        os_type = _detect_os_type(serial, insp.get("model_name"), insp.get("os_version"), ios_client=_ios)
        if os_type == "ios":
            scan_result = _ios.run_internal_auto_scan(serial)
        else:
            prefix = "/demo" if demo else ""
            callback_url = f"http://127.0.0.1:{request.url.port or 8000}{prefix}/api/android/inspections/{inspection_id}/app-result"
            scan_result = _adb.run_internal_auto_scan(
                serial=serial,
                inspection_id=inspection_id,
                run_companion_app=body.run_companion_app,
                callback_url=callback_url,
            )

        _db.update_inspection_device_info(
            inspection_id=inspection_id,
            info=scan_result["device_info"],
            staff_id=body.staff_id,
            advance_stage=STAGE_INTERNAL,
        )
        items_to_save = list(scan_result["items"])
        if os_type == "android" and not scan_result.get("felica_supported", True):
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
                "os_type": os_type,
                "felica_supported": scan_result.get("felica_supported", False),
                "companion_app_used": scan_result.get("companion_app_used", False),
            },
            "bundle": _attach_os_to_bundle(updated_bundle, _ios),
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
            return {"ok": True, "bundle": _attach_os_to_bundle(bundle, _ios)}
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
        local_scheme = request.url.scheme or "http"
        base_url = _resolve_public_base_url(request)
        if body.purpose == "NFC":
            path = f"/web-test/nfc.html?token={session['token']}"
        else:
            path = f"/web-test/index.html?token={session['token']}"
        if demo:
            path = "/demo" + path
        return {
            "session": session,
            "path": path,
            "base_url": base_url,
            "url": f"{base_url}{path}",
            "local_url": f"{local_scheme}://127.0.0.1:{port}{path}",
            "seller_url": f"{base_url}/seller/",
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
            return {"bundle": _attach_os_to_bundle(bundle, _ios)}
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    # ------------------------------------------------------------------ PC-09: NFC・FeliCa
    @router.post("/inspections/{inspection_id}/felica-read")
    def read_felica(inspection_id: int, body: FelicaReadRequest):
        try:
            bundle = _db.get_inspection_bundle(inspection_id)
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

        insp = bundle["inspection"]
        serial = insp.get("serial_number")
        os_type = _detect_os_type(serial, insp.get("model_name"), insp.get("os_version"), ios_client=_ios)
        if os_type == "ios":
            updated = _db.record_inspection_results(
                inspection_id=inspection_id,
                items=[
                    {
                        "item_code": "FELICA",
                        "result": RESULT_NA,
                        "value_text": "iPhoneはNFCタグ読み取りで代用",
                        "note": "Wallet未登録時はFeliCaリーダーに応答しないためNFCで確認",
                    }
                ],
                source=SOURCE_AUTO,
                recorded_by=body.staff_id,
                stage_code=STAGE_NFC_FELICA,
            )
            return {
                "felica": {
                    "ok": True,
                    "idm": None,
                    "card_kind": "N/A",
                    "reader_name": None,
                    "message": "iPhoneはFeliCaリーダー非対応のため、右側のNFCタグ読み取りで確認してください。",
                },
                "bundle": _attach_os_to_bundle(updated, _ios),
            }

        use_demo = demo or body.demo or _adb.is_demo(serial)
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
        return {"felica": res, "bundle": _attach_os_to_bundle(updated, _ios)}

    @router.post("/inspections/{inspection_id}/felica-wipe")
    def record_felica_wipe(inspection_id: int, body: FelicaWipeRequest):
        try:
            bundle = _db.record_felica_wipe(
                inspection_id=inspection_id,
                result=body.result,
                staff_id=body.staff_id,
                note=body.note,
            )
            return {"bundle": _attach_os_to_bundle(bundle, _ios)}
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    @router.post("/inspections/{inspection_id}/disable-usb-debug")
    def disable_usb_debug(inspection_id: int):
        try:
            bundle = _db.get_inspection_bundle(inspection_id)
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)
        insp = bundle["inspection"]
        serial = insp.get("serial_number")
        if not serial:
            raise HTTPException(status_code=400, detail={"code": "NO_SERIAL", "message": "端末シリアルが未取得です。"})
        os_type = _detect_os_type(serial, insp.get("model_name"), insp.get("os_version"), ios_client=_ios)
        if os_type == "ios":
            return {"ok": True, "message": "iPhoneはUSBデバッグ設定がないため操作不要です。"}
        return _adb.disable_usb_debugging(serial)

    # ------------------------------------------------------------------ PC-11 / PC-12: 総合判定・在庫登録
    @router.get("/inspections/{inspection_id}/decision-summary")
    def get_decision_summary(inspection_id: int):
        try:
            return _db.get_decision_summary(inspection_id)
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    @router.post("/inspections/{inspection_id}/register-inventory")
    def register_inventory(inspection_id: int, body: InventoryRegisterRequest):
        try:
            res = _db.register_inventory(
                inspection_id=inspection_id,
                carrier=body.carrier,
                carrier_result=body.carrier_result,
                buy_amount_yen=body.buy_amount_yen,
                sell_amount_yen=body.sell_amount_yen,
                sale_grade=body.sale_grade,
                staff_id=body.staff_id,
            )
            res["bundle"] = _attach_os_to_bundle(_db.get_inspection_bundle(inspection_id), _ios)
            return res
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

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
