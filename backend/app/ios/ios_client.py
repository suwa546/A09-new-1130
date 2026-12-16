"""iPhone 内部検査・pymobiledevice3 制御モジュール。

諏訪さん作成の `v1_check.py`（pymobiledevice3 による端末情報・バッテリー・MDM・監視・
ジェイルブレイク・パスコード・技術適格・充電端子・SIM認識・Wi-Fiの自動判定ロジック）を
バックエンドAPIおよびPC/Web画面から Android と共通手順で呼び出せる形に統合したモジュール。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from typing import Any

from ..android.constants import RESULT_FAIL, RESULT_NA, RESULT_PASS, RESULT_UNKNOWN

TIMEOUT = 60

MODEL_NAMES: dict[str, str] = {
    "iPhone10,1": "iPhone 8",
    "iPhone10,4": "iPhone 8",
    "iPhone10,2": "iPhone 8 Plus",
    "iPhone10,5": "iPhone 8 Plus",
    "iPhone10,3": "iPhone X",
    "iPhone10,6": "iPhone X",
    "iPhone11,2": "iPhone XS",
    "iPhone11,4": "iPhone XS Max",
    "iPhone11,6": "iPhone XS Max",
    "iPhone11,8": "iPhone XR",
    "iPhone12,1": "iPhone 11",
    "iPhone12,3": "iPhone 11 Pro",
    "iPhone12,5": "iPhone 11 Pro Max",
    "iPhone12,8": "iPhone SE (第2世代)",
    "iPhone13,1": "iPhone 12 mini",
    "iPhone13,2": "iPhone 12",
    "iPhone13,3": "iPhone 12 Pro",
    "iPhone13,4": "iPhone 12 Pro Max",
    "iPhone14,2": "iPhone 13 Pro",
    "iPhone14,3": "iPhone 13 Pro Max",
    "iPhone14,4": "iPhone 13 mini",
    "iPhone14,5": "iPhone 13",
    "iPhone14,6": "iPhone SE (第3世代)",
    "iPhone14,7": "iPhone 14",
    "iPhone14,8": "iPhone 14 Plus",
    "iPhone15,2": "iPhone 14 Pro",
    "iPhone15,3": "iPhone 14 Pro Max",
    "iPhone15,4": "iPhone 15",
    "iPhone15,5": "iPhone 15 Plus",
    "iPhone16,1": "iPhone 15 Pro",
    "iPhone16,2": "iPhone 15 Pro Max",
    "iPhone17,1": "iPhone 16 Pro",
    "iPhone17,2": "iPhone 16 Pro Max",
    "iPhone17,3": "iPhone 16",
    "iPhone17,4": "iPhone 16 Plus",
    "iPhone17,5": "iPhone 16e",
    "iPhone18,1": "iPhone 17 Pro",
    "iPhone18,2": "iPhone 17 Pro Max",
    "iPhone18,3": "iPhone 17",
    "iPhone18,4": "iPhone Air",
    "iPhone18,5": "iPhone 17e",
    "iPhone19,2": "iPhone 18 Pro",
    "iPhone19,3": "iPhone 18 Pro Max",
    "iPhone19,7": "iPhone 18 Pro Max",
    "iPhone19,4": "iPhone Duo",
}

STORAGE_SIZES = (16, 32, 64, 128, 256, 512, 1024, 2048)

JAILBREAK_APPS: dict[str, str] = {
    "com.saurik.Cydia": "Cydia",
    "org.coolstar.SileoStore": "Sileo",
    "org.coolstar.sileo": "Sileo",
    "xyz.willy.Zebra": "Zebra",
    "com.opa334.Dopamine": "Dopamine",
    "com.opa334.TrollStore": "TrollStore",
    "com.tigisoftware.Filza": "Filza",
    "me.palera1n.palera1nLoader": "palera1n",
    "com.serena.unc0ver": "unc0ver",
    "science.xnu.undecimus": "unc0ver",
    "org.coolstar.electra1141": "Electra",
    "com.chimera.app": "Chimera",
}


class IosError(Exception):
    pass


def find_key(d: Any, key: str) -> Any:
    if isinstance(d, dict):
        if key in d and d[key] is not None:
            return d[key]
        for v in d.values():
            found = find_key(v, key)
            if found is not None:
                return found
    return None


def storage_gb(total_bytes: int | None) -> int | None:
    if not total_bytes or total_bytes <= 0:
        return None
    gb = total_bytes / 1e9
    return min(STORAGE_SIZES, key=lambda s: abs(s - gb))


def battery_candidates(bat: dict[str, Any]) -> dict[str, float]:
    c: dict[str, float] = {}
    pct = find_key(bat, "MaximumCapacityPercent")
    if pct is not None:
        c["MaximumCapacityPercent"] = float(pct)
    design = find_key(bat, "DesignCapacity")
    if design:
        for key in ("NominalChargeCapacity", "AppleRawMaxCapacity", "FullChargeCapacity"):
            v = find_key(bat, key)
            if v:
                c[f"{key} ÷ DesignCapacity"] = round(v / design * 100, 1)
    return c


def parse_json_output(text: str) -> Any:
    if text.strip() == "null":
        return {}
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    if start < 0:
        raise IosError("pymobiledevice3 出力にJSONがありません")
    return json.loads(text[start:])


# ------------------------------------------------------------------ 諏訪さん実装の自動判定ロジック
def check_passcode(info: dict[str, Any], err: str | None) -> tuple[str | None, str, str]:
    if not info and err and re.search(r"passcode|password", err, re.IGNORECASE):
        return ("ロック中で読めない", "あり", "パスコードがわからないと「信頼」できず、USBでは読めない")
    pp = info.get("PasswordProtected")
    if pp is None:
        return (None, "取れない", "")
    if pp:
        return ("ロック中", "あり", "")
    return (
        "ロックされていない",
        "未確認",
        "パスコードの有無まではわからない。設定 ＞ Face ID（Touch ID）とパスコード で確かめる",
    )


def check_region(info: dict[str, Any]) -> tuple[str | None, str, str]:
    region = info.get("RegionInfo")
    if not region:
        return (None, "取れない", "")
    value = f"{info.get('ModelNumber') or ''}{region}"
    if region.strip().upper() == "J/A":
        return (value, "合格（国内モデル）", "")
    return (value, "未確認", "国内モデル以外。設定 ＞ 一般 ＞ 法律に基づく情報及び認証 で技適マークを確かめる")


def check_connector(bat: dict[str, Any], err: str | None) -> tuple[str | None, str, str]:
    ext = find_key(bat, "ExternalConnected")
    if ext is None:
        return (None, "取れない", err or "")
    if ext:
        charging = find_key(bat, "IsCharging")
        return ("USBの給電を認識" + ("（充電中）" if charging else ""), "合格", "USBで通信もできている")
    return ("USBの給電を認識していない", "不合格", "ケーブルを替えても同じなら充電端子の不良を疑う")


def check_sim(info: dict[str, Any]) -> tuple[str | None, str, str]:
    status = info.get("SIMStatus")
    tray = info.get("SIMTrayStatus")
    if status is None and tray is None:
        return (None, "取れない", "")
    value = "／".join(str(v) for v in (status, tray) if v is not None)
    if status and "Ready" in status:
        return (value, "合格", "")
    if (status and "NotInserted" in status) or (tray and "NoSIM" in tray):
        return (value, "未確認", "検査用SIMを入れて読み直す。SIMトレイのない機種（eSIMだけ）は対象外")
    return (value, "要確認", "Ready以外の値。SIMの差し直しや、ほかのSIMで確かめる")


def check_wifi(wifi: dict[str, Any] | None, info: dict[str, Any], err: str | None) -> tuple[str | None, str, str]:
    mac = info.get("WiFiAddress")
    if wifi:
        name = find_key(wifi, "IOInterfaceName") or find_key(wifi, "BSD Name")
        value = "Wi-Fiの部品を認識" + (f"（{name}）" if name else "") + (f"／MAC {mac}" if mac else "")
        return (value, "合格（部品）", "つながるかはWeb検査ページの結果がWi-Fiで届いたかで確かめる")
    if err:
        return (f"MAC {mac}" if mac else None, "取れない", err)
    return (f"MAC {mac}" if mac else None, "要確認", "Wi-Fiの部品の情報が返ってこなかった")


def _verdict_to_result(verdict: str) -> str:
    if verdict.startswith("合格"):
        return RESULT_PASS
    if verdict.startswith("不合格"):
        return RESULT_FAIL
    return RESULT_UNKNOWN


class IosClient:
    """pymobiledevice3 実機およびデモiPhone端末を統合管理するクライアント。"""

    def __init__(self, exe_path: str | None = None, timeout: int = TIMEOUT):
        self.exe_path = exe_path if exe_path is not None else shutil.which("pymobiledevice3")
        self.timeout = timeout
        self._demo_devices: dict[str, dict[str, Any]] = {}
        self._serial_to_udid: dict[str, str] = {}

    def register_demo_device(self, spec: dict[str, Any]) -> dict[str, Any]:
        idx = len(self._demo_devices) + 1
        udid = spec.get("serial_number") or f"DEMO-IOS-{idx:03d}"
        pt = spec.get("product_type") or "iPhone14,5"
        model_name = spec.get("model_name") or MODEL_NAMES.get(pt, "iPhone 13")
        entry = {
            "serial_number": udid,
            "udid": udid,
            "os_type": "ios",
            "product_type": pt,
            "model_name": model_name,
            "capacity_gb": int(spec.get("capacity_gb", 128)),
            "imei": spec.get("imei", "356789012345678"),
            "os_version": spec.get("os_version", "iOS 17.5"),
            "battery_pct": int(spec.get("battery_pct", 87)),
            "cycle_count": int(spec.get("cycle_count", 412)),
            "has_passcode": bool(spec.get("has_passcode", False)),
            "has_mdm": bool(spec.get("has_mdm", False)),
            "is_supervised": bool(spec.get("is_supervised", False)),
            "has_jailbreak": bool(spec.get("has_jailbreak", False)),
            "region_info": spec.get("region_info", "J/A"),
            "sim_ready": bool(spec.get("sim_ready", True)),
            "is_demo": True,
        }
        self._demo_devices[udid] = entry
        return entry

    def is_demo(self, identifier: str | None) -> bool:
        return bool(identifier and (identifier.startswith("DEMO-IOS-") or identifier in self._demo_devices))

    def _resolve_udid(self, identifier: str) -> str:
        return self._serial_to_udid.get(identifier, identifier)

    def _run(self, args: list[str], udid: str | None = None) -> Any:
        if not self.exe_path:
            raise IosError("pymobiledevice3 が見つかりません。")
        env = dict(os.environ)
        env["NO_COLOR"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        if udid:
            env["PYMOBILEDEVICE3_UDID"] = udid
        try:
            proc = subprocess.run(
                [self.exe_path, *args],
                capture_output=True,
                env=env,
                timeout=self.timeout,
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired as exc:
            raise IosError("iPhoneからの応答がタイムアウトしました（「信頼」をタップしてください）。") from exc
        out = proc.stdout.decode("utf-8", errors="replace")
        err = proc.stderr.decode("utf-8", errors="replace")
        if proc.returncode != 0:
            lines = [line for line in err.strip().splitlines() if line.strip()]
            raise IosError(lines[-1] if lines else f"終了コード {proc.returncode}")
        return parse_json_output(out)

    # ------------------------------------------------------------------ 端末検出
    def list_devices(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        if self.exe_path:
            try:
                devices = self._run(["usbmux", "list", "--usb"]) or []
                for dev in devices:
                    if isinstance(dev, str):
                        dev = {"UniqueDeviceID": dev}
                    udid = dev.get("UniqueDeviceID") or dev.get("Identifier")
                    if not udid:
                        continue
                    pt = dev.get("ProductType")
                    entry: dict[str, Any] = {
                        "serial_number": udid,
                        "udid": udid,
                        "os_type": "ios",
                        "model_name": MODEL_NAMES.get(pt, dev.get("DeviceName") or "iPhone"),
                        "capacity_gb": None,
                        "imei": None,
                        "os_version": f"iOS {dev['ProductVersion']}" if dev.get("ProductVersion") else None,
                        "is_demo": False,
                    }
                    try:
                        basic = self.get_basic_info(udid)
                        entry.update(basic)
                    except IosError:
                        pass
                    results.append(entry)
            except IosError:
                pass

        for demo in self._demo_devices.values():
            results.append(dict(demo))
        return results

    # ------------------------------------------------------------------ 端末データ一括読込（v1_check準拠）
    def _read_raw_bundle(self, identifier: str) -> tuple[dict[str, Any], dict[str, str]]:
        if self.is_demo(identifier):
            d = self._demo_devices.get(identifier) or self.register_demo_device({"serial_number": identifier})
            info = {
                "ProductType": d["product_type"],
                "ProductVersion": str(d["os_version"]).replace("iOS ", ""),
                "SerialNumber": d["serial_number"],
                "InternationalMobileEquipmentIdentity": d["imei"],
                "DeviceName": d["model_name"],
                "ModelNumber": "MLNG3",
                "RegionInfo": d["region_info"],
                "UniqueDeviceID": d["udid"],
                "PasswordProtected": d["has_passcode"],
                "WiFiAddress": "a0:b1:c2:d3:e4:f5",
                "SIMStatus": "kCTSIMSupportSIMStatusReady" if d["sim_ready"] else "kCTSIMSupportSIMStatusNotInserted",
                "SIMTrayStatus": (
                    "kCTSIMSupportSIMTrayInsertedWithSIM" if d["sim_ready"] else "kCTSIMSupportSIMTrayInsertedNoSIM"
                ),
            }
            disk = {"TotalDiskCapacity": d["capacity_gb"] * 1_000_000_000}
            bat = {
                "CycleCount": d["cycle_count"],
                "DesignCapacity": 3227,
                "NominalChargeCapacity": int(3227 * d["battery_pct"] / 100),
                "ExternalConnected": True,
                "IsCharging": True,
                "BatteryData": {"MaximumCapacityPercent": d["battery_pct"], "CycleCount": d["cycle_count"]},
            }
            wifi = {"IOInterfaceName": "en0", "IOMACAddress": "a0:b1:c2:d3:e4:f5"}
            prof = {"ProfileMetadata": {"mdm.demo": {"PayloadDisplayName": "Demo MDM"}} if d["has_mdm"] else {}}
            cloud = {"IsSupervised": d["is_supervised"]}
            apps = {"com.apple.mobilesafari": {"CFBundleDisplayName": "Safari"}}
            if d["has_jailbreak"]:
                apps["com.opa334.Dopamine"] = {"CFBundleDisplayName": "Dopamine"}
            return (
                {"info": info, "disk": disk, "bat": bat, "wifi": wifi, "prof": prof, "cloud": cloud, "apps": apps},
                {},
            )

        udid = self._resolve_udid(identifier)
        errors: dict[str, str] = {}

        def call(label: str, args: list[str]) -> Any:
            try:
                return self._run(args, udid=udid)
            except IosError as exc:
                errors[label] = str(exc)
                return None

        info = call("lockdown info", ["lockdown", "info"]) or {}
        if info.get("SerialNumber"):
            self._serial_to_udid[info["SerialNumber"]] = udid

        disk = None
        for domain in ("com.apple.disk_usage", "com.apple.disk_usage.factory"):
            disk = call("容量", ["lockdown", "get", domain])
            if disk and disk.get("TotalDiskCapacity"):
                errors.pop("容量", None)
                break

        bat = call("バッテリー", ["diagnostics", "battery", "single"]) or {}
        wifi = call("Wi-Fi", ["diagnostics", "wifi"])
        prof = call("MDM", ["profile", "list"])
        cloud = call("監視", ["profile", "cloud-configuration"])
        apps = call("ジェイルブレイク", ["apps", "list", "--type", "Any"])
        return (
            {"info": info, "disk": disk or {}, "bat": bat, "wifi": wifi, "prof": prof, "cloud": cloud, "apps": apps},
            errors,
        )

    def get_basic_info(self, identifier: str) -> dict[str, Any]:
        raw, _ = self._read_raw_bundle(identifier)
        info = raw["info"]
        pt = info.get("ProductType")
        model_name = MODEL_NAMES.get(pt, info.get("DeviceName") or pt or "iPhone") if pt else info.get("DeviceName") or "iPhone"
        ver = info.get("ProductVersion")
        os_version = f"iOS {ver}" if ver and not str(ver).startswith("iOS") else ver

        cap_gb = storage_gb(raw["disk"].get("TotalDiskCapacity"))
        cands = battery_candidates(raw["bat"])
        bat_pct = round(next(iter(cands.values()))) if cands else None
        cyc = find_key(raw["bat"], "CycleCount")

        serial = info.get("SerialNumber") or identifier
        if not self.is_demo(identifier):
            self._serial_to_udid[serial] = self._resolve_udid(identifier)

        return {
            "serial_number": serial,
            "udid": self._resolve_udid(identifier),
            "os_type": "ios",
            "model_name": model_name,
            "capacity_gb": cap_gb,
            "imei": info.get("InternationalMobileEquipmentIdentity"),
            "os_version": os_version,
            "battery_pct": int(bat_pct) if bat_pct is not None else None,
            "cycle_count": int(cyc) if cyc is not None else None,
            "is_demo": self.is_demo(identifier),
        }

    # ------------------------------------------------------------------ PC-05: ロック確認
    def check_locks(self, identifier: str) -> dict[str, Any]:
        raw, errors = self._read_raw_bundle(identifier)
        info = raw["info"]
        pc_val, pc_verdict, pc_note = check_passcode(info, errors.get("lockdown info"))
        passcode_on = pc_verdict == "あり"

        prof = raw["prof"]
        mdm_names = (
            [m.get("PayloadDisplayName") or k for k, m in (prof.get("ProfileMetadata") or {}).items()]
            if isinstance(prof, dict)
            else []
        )
        supervised = bool(raw["cloud"].get("IsSupervised")) if isinstance(raw["cloud"], dict) else False
        mdm_on = bool(mdm_names) or supervised
        mdm_detail = "／".join(
            [p for p in [f"プロファイル:{'、'.join(mdm_names)}" if mdm_names else "", "監視(Supervised):あり" if supervised else ""] if p]
        )

        return {
            "os_type": "ios",
            "passcode_enabled": passcode_on,
            "google_account_locked": False,
            "google_accounts": [],
            "mdm_enrolled": mdm_on,
            "mdm_detail": mdm_detail or None,
            "needs_seller_unlock": mdm_on,
            "can_proceed_with_reset": not mdm_on,
            "rows": [
                {
                    "item": "パスコード",
                    "status": pc_verdict,
                    "meaning": pc_note or (pc_val or "初期化すれば検査できる"),
                    "severity": "warn" if passcode_on else "ok",
                },
                {
                    "item": "アクティベーションロック（iPhone「探す」）",
                    "status": "手動確認",
                    "meaning": "iPhoneはUSB単体取得不可。設定 ＞ Apple Account ＞「探す」または初期化後画面でオフを確認",
                    "severity": "warn",
                },
                {
                    "item": "MDM（構成プロファイル）／監視（Supervised）",
                    "status": "あり" if mdm_on else "なし",
                    "meaning": f"売り手の解除が必要（{mdm_detail}）" if mdm_on else "構成プロファイル・監視なし",
                    "severity": "danger" if mdm_on else "ok",
                },
            ],
        }

    # ------------------------------------------------------------------ PC-18: 初期化
    def factory_reset(
        self,
        identifier: str,
        execute_real_reset: bool = False,
        simulate_failure: bool = False,
    ) -> dict[str, Any]:
        if simulate_failure:
            return {"status": "FAILED", "error_code": "SIMULATED_IOS_RESET_ERROR", "note": "テスト用失敗シミュレーション"}
        mode = "DEMO" if self.is_demo(identifier) else ("REAL" if execute_real_reset else "DRY_RUN")
        return {
            "status": "SUCCEEDED",
            "error_code": None,
            "note": f"iPhone初期化記録完了（{mode}モード。iPhone実機は「設定 ＞ 一般 ＞ 転送またはiPhoneをリセット」またはApple Configuratorで実施）",
        }

    # ------------------------------------------------------------------ PC-07: 自動内部検査（諏訪さんv1_checkロジック統合）
    def run_internal_auto_scan(self, identifier: str) -> dict[str, Any]:
        raw, errors = self._read_raw_bundle(identifier)
        info = raw["info"]
        basic = self.get_basic_info(identifier)
        locks = self.check_locks(identifier)

        items: list[dict[str, Any]] = []

        # 1. バッテリー
        cands = battery_candidates(raw["bat"])
        bat_pct = basic.get("battery_pct")
        cyc = basic.get("cycle_count")
        cand_note = "／".join(f"{k}={v}%" for k, v in cands.items())
        if bat_pct is not None:
            bat_res = RESULT_PASS if bat_pct >= 80 else RESULT_FAIL
            bat_val = f"最大容量 {bat_pct}%" + (f" / 充放電 {cyc}回" if cyc is not None else "")
        else:
            bat_res = RESULT_UNKNOWN
            bat_val = "取得不可"
        items.append({"item_code": "BATTERY", "result": bat_res, "value_text": bat_val, "note": cand_note or "pymobiledevice3"})

        # 2. MDM / 監視（Supervised）
        items.append(
            {
                "item_code": "MDM",
                "result": RESULT_FAIL if locks["mdm_enrolled"] else RESULT_PASS,
                "value_text": locks["mdm_detail"] or "なし（プロファイル・監視なし）",
                "note": "profile list / cloud-configuration",
            }
        )

        # 3. ジェイルブレイク
        apps = raw["apps"]
        if isinstance(apps, dict):
            hits = sorted({name for bid, name in JAILBREAK_APPS.items() if bid in apps})
            jb_res = RESULT_FAIL if hits else RESULT_PASS
            jb_val = f"改造用アプリあり：{'、'.join(hits)}" if hits else f"改造なし（アプリ{len(apps)}個確認）"
        else:
            jb_res = RESULT_UNKNOWN
            jb_val = errors.get("ジェイルブレイク", "取得不可")
        items.append({"item_code": "JAILBREAK_ROOT", "result": jb_res, "value_text": jb_val, "note": "pymobiledevice3 apps list"})

        # 4. 技術適格（check_region）
        reg_val, reg_verdict, reg_note = check_region(info)
        items.append(
            {
                "item_code": "TECH_COMPLIANCE",
                "result": _verdict_to_result(reg_verdict),
                "value_text": f"{reg_val or '不明'} ({reg_verdict})",
                "note": reg_note or "RegionInfo確認",
            }
        )

        # 5. アクティベーションロック（iPhoneは手動確認項目）
        items.append(
            {
                "item_code": "ACTIVATION_LOCK",
                "result": RESULT_UNKNOWN,
                "value_text": "動作テスト画面で手動確認（iPhone仕様）",
                "note": "設定 ＞「探す」がオフであることを確認",
            }
        )

        # 6. SIMロック（目安）
        items.append(
            {
                "item_code": "SIM_LOCK",
                "result": RESULT_UNKNOWN,
                "value_text": "設定 ＞ 情報 ＞ SIMロック欄で確認",
                "note": "「SIMロックなし」表示を確認",
            }
        )

        # 7. 充電端子（check_connector）
        con_val, con_verdict, con_note = check_connector(raw["bat"], errors.get("バッテリー"))
        items.append(
            {
                "item_code": "CONNECTOR",
                "result": _verdict_to_result(con_verdict),
                "value_text": con_val or con_verdict,
                "note": con_note,
            }
        )

        # 8. Wi-Fi（check_wifi）
        wifi_val, wifi_verdict, wifi_note = check_wifi(raw["wifi"], info, errors.get("Wi-Fi"))
        items.append(
            {
                "item_code": "WIFI",
                "result": _verdict_to_result(wifi_verdict),
                "value_text": wifi_val or wifi_verdict,
                "note": wifi_note,
            }
        )

        # 9. SIM認識（check_sim）
        sim_val, sim_verdict, sim_note = check_sim(info)
        items.append(
            {
                "item_code": "SIM_RECOGNITION",
                "result": _verdict_to_result(sim_verdict),
                "value_text": sim_val or sim_verdict,
                "note": sim_note,
            }
        )

        # 10. iPhoneでは動作テスト／手動で確認する項目（スライド52準拠）
        items.append(
            {"item_code": "SPEAKER", "result": RESULT_UNKNOWN, "value_text": "動作テストで確認（Web検査）", "note": "iPhoneはWeb検査で確認"}
        )
        items.append(
            {"item_code": "MICROPHONE", "result": RESULT_UNKNOWN, "value_text": "動作テストで確認（Web検査）", "note": "iPhoneはWeb検査で確認"}
        )
        items.append(
            {"item_code": "BLUETOOTH", "result": RESULT_UNKNOWN, "value_text": "動作テスト画面で手動確認", "note": "iPhone手動項目"}
        )
        items.append(
            {"item_code": "CELLULAR_4G_LTE", "result": RESULT_UNKNOWN, "value_text": "動作テスト画面で手動確認", "note": "iPhone手動項目"}
        )
        # 11. FeliCaはiPhoneではNFCタグで代用（スライド53）
        items.append(
            {
                "item_code": "FELICA",
                "result": RESULT_NA,
                "value_text": "iPhoneはNFCタグ読み取りで代用",
                "note": "Wallet未登録時はFeliCaリーダーに応答しないためNFCで代用",
            }
        )

        return {
            "os_type": "ios",
            "device_info": basic,
            "locks": locks,
            "felica_supported": False,
            "companion_app_used": False,
            "items": items,
        }
