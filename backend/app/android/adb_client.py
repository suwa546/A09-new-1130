"""Android実機（ADB経由）およびデモ端末の制御・内部検査モジュール。

- Windows の `adb.exe`（PATHまたは `C:\\platform-tools\\adb.exe`）を自動検出して実行する。
- 実機がない開発・画面確認時にも動作するよう、`DEMO-*` シリアルに対するシミュレータを備える。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from .constants import RESULT_FAIL, RESULT_NA, RESULT_PASS, RESULT_UNKNOWN, STORAGE_SIZES_GB

COMPANION_PACKAGE = "jp.belong.inspection"
COMPANION_ACTIVITY = f"{COMPANION_PACKAGE}/.MainActivity"
COMPANION_RESULT_REMOTE_PATH = f"/sdcard/Android/data/{COMPANION_PACKAGE}/files/inspection_result.json"
DEFAULT_APK_PATH = (
    Path(__file__).resolve().parents[3]
    / "android-app"
    / "app"
    / "build"
    / "outputs"
    / "apk"
    / "debug"
    / "app-debug.apk"
)

ROOT_PACKAGES = (
    "com.topjohnwu.magisk",
    "io.github.huskydg.magisk",
    "me.weishu.kernelsu",
    "eu.chainfire.supersu",
    "com.noshufou.android.su",
    "com.koushikdutta.superuser",
    "com.kingroot.kinguser",
)


class AdbError(Exception):
    pass


def round_storage_gb(total_bytes: int | None) -> int | None:
    if not total_bytes or total_bytes <= 0:
        return None
    # /data パーティションはシステム領域を除いた容量になるため概算1.12倍で市販容量に丸める
    estimated_gb = (total_bytes / 1e9) * 1.12
    return min(STORAGE_SIZES_GB, key=lambda s: abs(s - estimated_gb))


def parse_parcel_string(raw: str) -> str | None:
    """`service call iphonesubinfo 1` のParcel出力から数字列（IMEI等）を復元する。"""
    chunks = re.findall(r"'([^']*)'", raw)
    if not chunks:
        return None
    joined = "".join(chunks).replace(".", "")
    digits = re.sub(r"\D", "", joined)
    if 14 <= len(digits) <= 16:
        return digits[:15]
    return None


class AdbClient:
    """ADBコマンドとデモ端末を統合管理するクライアント。"""

    def __init__(self, adb_path: str | None = None, timeout: int = 20):
        self.adb_path = adb_path or self._find_adb()
        self.timeout = timeout
        self._demo_devices: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _find_adb() -> str | None:
        found = shutil.which("adb")
        if found:
            return found
        candidates = [
            Path(r"C:\platform-tools\adb.exe"),
            Path(os.environ.get("LOCALAPPDATA", "")) / "Android" / "Sdk" / "platform-tools" / "adb.exe",
        ]
        for c in candidates:
            if c.is_file():
                return str(c)
        return None

    def register_demo_device(self, spec: dict[str, Any]) -> dict[str, Any]:
        idx = len(self._demo_devices) + 1
        serial = spec.get("serial_number") or f"DEMO-ANDROID-{idx:03d}"
        entry = {
            "serial_number": serial,
            "adb_state": "device",
            "model_name": spec.get("model_name", "Google Pixel 8"),
            "capacity_gb": int(spec.get("capacity_gb", 128)),
            "imei": spec.get("imei", f"35123456789012{idx}"),
            "os_version": spec.get("os_version", "Android 14 (API 34)"),
            "has_google_lock": bool(spec.get("has_google_lock", False)),
            "has_passcode": bool(spec.get("has_passcode", True)),
            "has_mdm": bool(spec.get("has_mdm", False)),
            "has_felica": bool(spec.get("has_felica", True)),
            "battery_pct": int(spec.get("battery_pct", 92)),
            "cycle_count": int(spec.get("cycle_count", 185)),
            "is_demo": True,
        }
        self._demo_devices[serial] = entry
        return entry

    def is_demo(self, serial: str | None) -> bool:
        return bool(serial and (serial.startswith("DEMO-") or serial in self._demo_devices))

    def _run(self, args: list[str], serial: str | None = None, timeout: int | None = None) -> str:
        if not self.adb_path:
            raise AdbError("adb が見つかりません。Android Platform-Tools をインストールしてください。")
        cmd = [self.adb_path]
        if serial:
            cmd.extend(["-s", serial])
        cmd.extend(args)
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout or self.timeout,
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired as exc:
            raise AdbError(f"ADBコマンドがタイムアウトしました: {' '.join(args)}") from exc
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout).strip()
            raise AdbError(err or f"ADB終了コード {proc.returncode}")
        return proc.stdout

    def _shell(self, serial: str, command: str, timeout: int | None = None) -> str:
        return self._run(["shell", command], serial=serial, timeout=timeout).strip()

    def _getprop(self, serial: str, prop: str) -> str:
        try:
            return self._shell(serial, f"getprop {prop}")
        except AdbError:
            return ""

    # ------------------------------------------------------------------ 端末検出
    def list_devices(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        if self.adb_path:
            try:
                out = self._run(["devices", "-l"], timeout=10)
                for line in out.splitlines()[1:]:
                    line = line.strip()
                    if not line:
                        continue
                    parts = line.split()
                    if len(parts) < 2:
                        continue
                    serial, adb_state = parts[0], parts[1]
                    kv = {}
                    for token in parts[2:]:
                        if ":" in token:
                            k, v = token.split(":", 1)
                            kv[k] = v
                    model = kv.get("model", "").replace("_", " ") or "Android端末"
                    entry: dict[str, Any] = {
                        "serial_number": serial,
                        "adb_state": adb_state,
                        "model_name": model,
                        "capacity_gb": None,
                        "imei": None,
                        "is_demo": False,
                    }
                    if adb_state == "device":
                        try:
                            basic = self.get_basic_info(serial)
                            entry.update(basic)
                        except AdbError:
                            pass
                    results.append(entry)
            except AdbError:
                pass

        for demo in self._demo_devices.values():
            results.append(dict(demo))
        return results

    # ------------------------------------------------------------------ 基本情報読み取り
    def get_basic_info(self, serial: str) -> dict[str, Any]:
        if self.is_demo(serial):
            d = self._demo_devices.get(serial) or self.register_demo_device({"serial_number": serial})
            return {
                "serial_number": d["serial_number"],
                "model_name": d["model_name"],
                "capacity_gb": d["capacity_gb"],
                "imei": d["imei"],
                "os_version": d["os_version"],
                "battery_pct": d["battery_pct"],
                "cycle_count": d["cycle_count"],
                "is_demo": True,
            }

        manufacturer = self._getprop(serial, "ro.product.manufacturer")
        market = self._getprop(serial, "ro.product.marketname") or self._getprop(serial, "ro.product.vendor.marketname")
        model = self._getprop(serial, "ro.product.model")
        if market:
            model_name = market
        elif manufacturer and model and not model.lower().startswith(manufacturer.lower()):
            model_name = f"{manufacturer} {model}"
        else:
            model_name = model or "Android端末"

        release = self._getprop(serial, "ro.build.version.release")
        sdk = self._getprop(serial, "ro.build.version.sdk")
        os_version = f"Android {release}" + (f" (API {sdk})" if sdk else "") if release else None

        # 容量取得 (df -k /data)
        capacity_gb = None
        try:
            df_out = self._shell(serial, "df -k /data")
            for line in df_out.splitlines()[1:]:
                cols = line.split()
                if len(cols) >= 2 and cols[1].isdigit():
                    capacity_gb = round_storage_gb(int(cols[1]) * 1024)
                    break
        except AdbError:
            pass

        # IMEI取得（Android 10+では権限により取れない機種あり）
        imei = None
        for cmd in ("service call iphonesubinfo 1", "service call iphonesubinfo 1 i32 0", "service call iphonesubinfo 4 i32 0"):
            try:
                raw = self._shell(serial, cmd)
                imei = parse_parcel_string(raw)
                if imei:
                    break
            except AdbError:
                continue

        # バッテリー情報
        battery_pct, cycle_count = self._read_battery_via_adb(serial)

        return {
            "serial_number": self._getprop(serial, "ro.serialno") or serial,
            "adb_serial": serial,
            "model_name": model_name,
            "capacity_gb": capacity_gb,
            "imei": imei,
            "os_version": os_version,
            "battery_pct": battery_pct,
            "cycle_count": cycle_count,
            "is_demo": False,
        }

    def _read_battery_via_adb(self, serial: str) -> tuple[int | None, int | None]:
        battery_pct: int | None = None
        cycle_count: int | None = None
        try:
            dump = self._shell(serial, "dumpsys battery")
            m_cycle = re.search(r"cycle count\s*:\s*(\d+)", dump, re.IGNORECASE)
            if m_cycle:
                cycle_count = int(m_cycle.group(1))
            m_max_cap = re.search(r"Max charging|Charge counter\s*:\s*(\d+)", dump, re.IGNORECASE)
            # Android 14+ dumpsys battery の state of health や sysfs 確認
            m_soh = re.search(r"state of health\s*:\s*(\d+)", dump, re.IGNORECASE)
            if m_soh:
                battery_pct = int(m_soh.group(1))
            if cycle_count is None:
                c_out = self._shell(serial, "cat /sys/class/power_supply/battery/cycle_count 2>/dev/null")
                if c_out.isdigit():
                    cycle_count = int(c_out)
            if battery_pct is None:
                cf = self._shell(serial, "cat /sys/class/power_supply/battery/charge_full 2>/dev/null")
                cfd = self._shell(serial, "cat /sys/class/power_supply/battery/charge_full_design 2>/dev/null")
                if cf.isdigit() and cfd.isdigit() and int(cfd) > 0:
                    ratio = round(int(cf) / int(cfd) * 100)
                    if 1 <= ratio <= 110:
                        battery_pct = min(ratio, 100)
            _ = m_max_cap
        except AdbError:
            pass
        return battery_pct, cycle_count

    # ------------------------------------------------------------------ PC-05: ロック状態確認
    def check_locks(self, serial: str) -> dict[str, Any]:
        if self.is_demo(serial):
            d = self._demo_devices.get(serial) or self.register_demo_device({"serial_number": serial})
            google_on = d["has_google_lock"]
            passcode_on = d["has_passcode"]
            mdm_on = d["has_mdm"]
            return {
                "passcode_enabled": passcode_on,
                "google_account_locked": google_on,
                "google_accounts": ["demo.seller@gmail.com"] if google_on else [],
                "mdm_enrolled": mdm_on,
                "mdm_detail": "Demo MDM Policy" if mdm_on else None,
                "needs_seller_unlock": google_on or mdm_on,
                "can_proceed_with_reset": not (google_on or mdm_on),
                "rows": [
                    {
                        "item": "パスコード（画面ロック）",
                        "status": "あり" if passcode_on else "なし",
                        "meaning": "初期化すれば検査できる" if passcode_on else "ロックなし",
                        "severity": "warn" if passcode_on else "ok",
                    },
                    {
                        "item": "アクティベーションロック（AndroidはGoogleアカウント）",
                        "status": "オン" if google_on else "オフ",
                        "meaning": "売り手の解除が必要" if google_on else "Googleアカウント連携なし",
                        "severity": "danger" if google_on else "ok",
                    },
                    {
                        "item": "MDM（遠隔管理）",
                        "status": "あり" if mdm_on else "なし",
                        "meaning": "売り手（法人管理者）の解除が必要" if mdm_on else "遠隔管理なし",
                        "severity": "danger" if mdm_on else "ok",
                    },
                ],
            }

        # パスコード確認
        passcode_on = False
        try:
            trust = self._shell(serial, "dumpsys trust")
            if re.search(r"deviceLocked=(true|1)|secure=(true|1)", trust, re.IGNORECASE):
                passcode_on = True
        except AdbError:
            pass

        # Googleアカウント / FRP 確認
        google_accounts: list[str] = []
        try:
            acc_dump = self._shell(serial, "dumpsys account")
            for m in re.finditer(r"Account \{name=([^,}]+),\s*type=com\.google\}", acc_dump):
                google_accounts.append(m.group(1))
        except AdbError:
            pass
        google_on = len(google_accounts) > 0

        # MDM（Device Owner / Profile Owner）確認
        mdm_on = False
        mdm_detail = None
        try:
            dp = self._shell(serial, "dumpsys device_policy")
            m_do = re.search(r"Device Owner:\s*\n\s*admin=([^\s]+)", dp)
            m_po = re.search(r"Profile Owner[^\n]*:\s*\n\s*admin=([^\s]+)", dp)
            if m_do:
                mdm_on = True
                mdm_detail = f"Device Owner: {m_do.group(1)}"
            elif m_po:
                mdm_on = True
                mdm_detail = f"Profile Owner: {m_po.group(1)}"
        except AdbError:
            pass

        return {
            "passcode_enabled": passcode_on,
            "google_account_locked": google_on,
            "google_accounts": google_accounts,
            "mdm_enrolled": mdm_on,
            "mdm_detail": mdm_detail,
            "needs_seller_unlock": google_on or mdm_on,
            "can_proceed_with_reset": not (google_on or mdm_on),
            "rows": [
                {
                    "item": "パスコード（画面ロック）",
                    "status": "あり" if passcode_on else "なし",
                    "meaning": "初期化すれば検査できる" if passcode_on else "ロックなし",
                    "severity": "warn" if passcode_on else "ok",
                },
                {
                    "item": "アクティベーションロック（AndroidはGoogleアカウント）",
                    "status": "オン" if google_on else "オフ",
                    "meaning": "売り手の解除が必要" if google_on else "Googleアカウント連携なし",
                    "severity": "danger" if google_on else "ok",
                },
                {
                    "item": "MDM（遠隔管理）",
                    "status": "あり" if mdm_on else "なし",
                    "meaning": f"解除が必要（{mdm_detail}）" if mdm_on else "遠隔管理なし",
                    "severity": "danger" if mdm_on else "ok",
                },
            ],
        }

    # ------------------------------------------------------------------ PC-18: 初期化
    def factory_reset(
        self,
        serial: str,
        execute_real_reset: bool = False,
        simulate_failure: bool = False,
    ) -> dict[str, Any]:
        if simulate_failure:
            return {"status": "FAILED", "error_code": "SIMULATED_RESET_ERROR", "note": "テスト用失敗シミュレーション"}

        if self.is_demo(serial) or not execute_real_reset:
            # 安全ガード: 明示フラグがない場合は実機データ消去コマンドを打たずドライラン完了とする
            if serial in self._demo_devices:
                self._demo_devices[serial]["has_passcode"] = False
            mode = "DEMO" if self.is_demo(serial) else "DRY_RUN"
            return {
                "status": "SUCCEEDED",
                "error_code": None,
                "note": f"初期化処理完了（{mode}モード。実機消去を実行するには execute_real_reset=true を指定）",
            }

        try:
            # Android 10+ Test Harness モード（USBデバッグを保持したまま初期化可能）を試行
            out = self._shell(serial, "cmd testharness enable", timeout=30)
            return {"status": "SUCCEEDED", "error_code": None, "note": f"cmd testharness enable 実行: {out[:200]}"}
        except AdbError as exc:
            return {"status": "FAILED", "error_code": "ADB_RESET_FAILED", "note": str(exc)}

    # ------------------------------------------------------------------ PC-07: 自動内部検査（11項目＋セキュリティ＋FeliCa対応判別）
    def run_internal_auto_scan(
        self,
        serial: str,
        inspection_id: int,
        run_companion_app: bool = True,
        callback_url: str | None = None,
    ) -> dict[str, Any]:
        info = self.get_basic_info(serial)
        locks = self.check_locks(serial)

        if self.is_demo(serial):
            d = self._demo_devices.get(serial) or self.register_demo_device({"serial_number": serial})
            items = [
                {
                    "item_code": "BATTERY",
                    "result": RESULT_PASS if d["battery_pct"] >= 80 else RESULT_FAIL,
                    "value_text": f"最大容量 {d['battery_pct']}% / 充放電 {d['cycle_count']}回",
                    "note": "Kotlin検査アプリ + dumpsys battery より取得（デモ）",
                },
                {
                    "item_code": "JAILBREAK_ROOT",
                    "result": RESULT_PASS,
                    "value_text": "改造なし（release-keys / locked）",
                    "note": "su・Magisk・ブートローダーアンロック検出なし",
                },
                {
                    "item_code": "TECH_COMPLIANCE",
                    "result": RESULT_PASS,
                    "value_text": "国内向けモデル確認済（JP）",
                    "note": "モデル・リージョンプロパティより確認",
                },
                {
                    "item_code": "ACTIVATION_LOCK",
                    "result": RESULT_FAIL if locks["google_account_locked"] else RESULT_PASS,
                    "value_text": "オン" if locks["google_account_locked"] else "なし",
                    "note": "Googleアカウント連携確認",
                },
                {
                    "item_code": "MDM",
                    "result": RESULT_FAIL if locks["mdm_enrolled"] else RESULT_PASS,
                    "value_text": "あり" if locks["mdm_enrolled"] else "なし",
                    "note": "Device/Profile Owner 確認",
                },
                {
                    "item_code": "SIM_LOCK",
                    "result": RESULT_PASS,
                    "value_text": "なし（SIMフリー）",
                    "note": "キャリアロック検出なし",
                },
                {
                    "item_code": "CONNECTOR",
                    "result": RESULT_PASS,
                    "value_text": "USB接続・充電正常（USB-C）",
                    "note": "ADB通信および給電確認済",
                },
                {
                    "item_code": "WIFI",
                    "result": RESULT_PASS,
                    "value_text": "Wi-Fiハードウェア正常（有効）",
                    "note": "dumpsys wifi 確認",
                },
                {
                    "item_code": "BLUETOOTH",
                    "result": RESULT_PASS,
                    "value_text": "Bluetoothアダプタ正常",
                    "note": "dumpsys bluetooth_manager 確認",
                },
                {
                    "item_code": "SIM_RECOGNITION",
                    "result": RESULT_PASS,
                    "value_text": "SIMスロット認識OK（READY）",
                    "note": "gsm.sim.state 確認",
                },
                {
                    "item_code": "CELLULAR_4G_LTE",
                    "result": RESULT_PASS,
                    "value_text": "LTEモデム応答正常",
                    "note": "telephony.registry 確認",
                },
                {
                    "item_code": "SPEAKER",
                    "result": RESULT_PASS,
                    "value_text": "1000Hzテストトーン出力OK（Kotlin検査アプリ自動判定）",
                    "note": "SNR 28.4dB 検出",
                },
                {
                    "item_code": "MICROPHONE",
                    "result": RESULT_PASS,
                    "value_text": "ループバック集音OK（Kotlin検査アプリ自動判定）",
                    "note": "ピーク周波数 1000Hz 一致",
                },
            ]
            return {
                "device_info": info,
                "locks": locks,
                "felica_supported": d["has_felica"],
                "companion_app_used": True,
                "items": items,
            }

        # --- 実機ADB検査 ---
        items: list[dict[str, Any]] = []

        # 1. 改造（root化）
        build_tags = self._getprop(serial, "ro.build.tags")
        verified_boot = self._getprop(serial, "ro.boot.verifiedbootstate")
        flash_locked = self._getprop(serial, "ro.boot.flash.locked")
        su_found = False
        try:
            su_out = self._shell(serial, "which su 2>/dev/null")
            su_found = bool(su_out.strip())
        except AdbError:
            pass
        root_pkgs: list[str] = []
        try:
            pkgs = self._shell(serial, "pm list packages")
            for rp in ROOT_PACKAGES:
                if rp in pkgs:
                    root_pkgs.append(rp)
        except AdbError:
            pass
        is_rooted = su_found or bool(root_pkgs) or ("test-keys" in build_tags) or (verified_boot == "orange") or (flash_locked == "0")
        items.append(
            {
                "item_code": "JAILBREAK_ROOT",
                "result": RESULT_FAIL if is_rooted else RESULT_PASS,
                "value_text": "改造あり" if is_rooted else "改造なし",
                "note": f"tags={build_tags}, boot={verified_boot}, su={su_found}, root_pkgs={root_pkgs}",
            }
        )

        # 2. 技術適格（モデル・リージョン確認）
        region = self._getprop(serial, "ro.csc.countryiso_code") or self._getprop(serial, "ro.boot.hardware.sku")
        items.append(
            {
                "item_code": "TECH_COMPLIANCE",
                "result": RESULT_PASS if info.get("model_name") else RESULT_UNKNOWN,
                "value_text": f"{info.get('model_name')} / SKU:{region or '確認要'}",
                "note": "端末モデル・SKUプロパティから確認",
            }
        )

        # 3. アクティベーションロック・MDM
        items.append(
            {
                "item_code": "ACTIVATION_LOCK",
                "result": RESULT_FAIL if locks["google_account_locked"] else RESULT_PASS,
                "value_text": "オン" if locks["google_account_locked"] else "なし",
                "note": ", ".join(locks["google_accounts"]) or "Googleアカウントなし",
            }
        )
        items.append(
            {
                "item_code": "MDM",
                "result": RESULT_FAIL if locks["mdm_enrolled"] else RESULT_PASS,
                "value_text": "あり" if locks["mdm_enrolled"] else "なし",
                "note": locks["mdm_detail"] or "Device/Profile Ownerなし",
            }
        )

        # 4. SIM認識・SIMロック・4G/LTE
        sim_state = self._getprop(serial, "gsm.sim.state")
        net_type = self._getprop(serial, "gsm.network.type")
        sim_lock_prop = self._getprop(serial, "ro.carrier") or self._getprop(serial, "persist.radio.simlock.status")
        sim_ok = any(s in sim_state.upper() for s in ("READY", "LOADED"))
        items.append(
            {
                "item_code": "SIM_RECOGNITION",
                "result": RESULT_PASS if sim_ok else RESULT_UNKNOWN,
                "value_text": sim_state or "未挿入/不明",
                "note": "gsm.sim.state 確認（検査用SIM挿入時はREADY）",
            }
        )
        items.append(
            {
                "item_code": "SIM_LOCK",
                "result": RESULT_PASS if "locked" not in sim_lock_prop.lower() else RESULT_FAIL,
                "value_text": sim_lock_prop or "なし",
                "note": "キャリアロック状態プロパティ確認",
            }
        )
        lte_ok = any(k in net_type.upper() for k in ("LTE", "NR", "5G", "IWLAN"))
        items.append(
            {
                "item_code": "CELLULAR_4G_LTE",
                "result": RESULT_PASS if lte_ok else RESULT_UNKNOWN,
                "value_text": net_type or "未接続",
                "note": "gsm.network.type 確認",
            }
        )

        # 5. Wi-Fi / Bluetooth / 充電端子
        wifi_res, wifi_val = RESULT_UNKNOWN, "確認不可"
        try:
            wifi_dump = self._shell(serial, "dumpsys wifi | head -n 25")
            if "Wi-Fi is enabled" in wifi_dump or "mWifiEnabled=true" in wifi_dump:
                wifi_res, wifi_val = RESULT_PASS, "Wi-Fi有効・正常"
            elif "Wi-Fi is disabled" in wifi_dump:
                wifi_res, wifi_val = RESULT_PASS, "Wi-Fiドライバ正常（現在OFF）"
        except AdbError:
            pass
        items.append({"item_code": "WIFI", "result": wifi_res, "value_text": wifi_val, "note": "dumpsys wifi"})

        bt_res, bt_val = RESULT_UNKNOWN, "確認不可"
        try:
            bt_dump = self._shell(serial, "dumpsys bluetooth_manager | head -n 20")
            if "address:" in bt_dump.lower() or "enabled:" in bt_dump.lower():
                bt_res, bt_val = RESULT_PASS, "Bluetoothアダプタ検出OK"
        except AdbError:
            pass
        items.append({"item_code": "BLUETOOTH", "result": bt_res, "value_text": bt_val, "note": "dumpsys bluetooth_manager"})

        # USB接続できている＋dumpsys battery で USB powered なら充電端子OK
        conn_res, conn_val = RESULT_PASS, "USB接続OK"
        try:
            bat_dump = self._shell(serial, "dumpsys battery")
            if "USB powered: true" in bat_dump or "AC powered: true" in bat_dump:
                conn_val = "USB接続・給電OK"
        except AdbError:
            pass
        items.append({"item_code": "CONNECTOR", "result": conn_res, "value_text": conn_val, "note": "ADB USB通信・充電確認"})

        # 6. おサイフケータイ（FeliCa）対応機種判別（スライド53）
        felica_supported = self.check_felica_support(serial)

        # 7. Kotlin検査アプリの自動インストール＆実行
        companion_data = None
        if run_companion_app:
            companion_data = self.run_companion_app(serial, inspection_id, callback_url)
            if companion_data:
                if companion_data.get("battery_pct") is not None:
                    info["battery_pct"] = companion_data["battery_pct"]
                if companion_data.get("cycle_count") is not None:
                    info["cycle_count"] = companion_data["cycle_count"]

        # バッテリー判定
        bat_pct = info.get("battery_pct")
        bat_cyc = info.get("cycle_count")
        if bat_pct is not None:
            bat_res = RESULT_PASS if bat_pct >= 80 else RESULT_FAIL
            bat_text = f"最大容量 {bat_pct}%" + (f" / 充放電 {bat_cyc}回" if bat_cyc is not None else "")
        else:
            bat_res = RESULT_UNKNOWN
            bat_text = f"機種制限により最大容量取得不可" + (f"（充放電 {bat_cyc}回）" if bat_cyc is not None else "")
        items.append({"item_code": "BATTERY", "result": bat_res, "value_text": bat_text, "note": "ADB / 検査アプリ取得"})

        # スピーカー・マイク（検査アプリがあれば自動判定、なければWeb動作テストで確認）
        if companion_data:
            items.append(
                {
                    "item_code": "SPEAKER",
                    "result": companion_data.get("speaker_result", RESULT_UNKNOWN),
                    "value_text": companion_data.get("speaker_detail", "検査アプリ判定"),
                    "note": "Android検査アプリによる自動判定",
                }
            )
            items.append(
                {
                    "item_code": "MICROPHONE",
                    "result": companion_data.get("microphone_result", RESULT_UNKNOWN),
                    "value_text": companion_data.get("microphone_detail", "検査アプリ判定"),
                    "note": "Android検査アプリによる自動判定",
                }
            )
        else:
            items.append(
                {
                    "item_code": "SPEAKER",
                    "result": RESULT_UNKNOWN,
                    "value_text": "動作テストで確認（検査APK未ビルド）",
                    "note": "android-appをビルドすると自動判定可能",
                }
            )
            items.append(
                {
                    "item_code": "MICROPHONE",
                    "result": RESULT_UNKNOWN,
                    "value_text": "動作テストで確認（検査APK未ビルド）",
                    "note": "android-appをビルドすると自動判定可能",
                }
            )

        return {
            "device_info": info,
            "locks": locks,
            "felica_supported": felica_supported,
            "companion_app_used": companion_data is not None,
            "items": items,
        }

    def check_felica_support(self, serial: str) -> bool:
        """スライド53: ADBでおサイフケータイ対応機種かを判別する。"""
        if self.is_demo(serial):
            d = self._demo_devices.get(serial)
            return bool(d["has_felica"]) if d else True
        try:
            features = self._shell(serial, "pm list features")
            if "android.hardware.nfc.hcef" in features or "com.felicanetworks" in features:
                return True
            pkgs = self._shell(serial, "pm list packages felica")
            if "felica" in pkgs.lower():
                return True
        except AdbError:
            pass
        return False

    def run_companion_app(
        self,
        serial: str,
        inspection_id: int,
        callback_url: str | None = None,
        apk_path: Path | None = None,
    ) -> dict[str, Any] | None:
        """Kotlin検査アプリを自動インストールし、ADB reverse経由またはファイル経由で結果を取得する。"""
        apk = apk_path or DEFAULT_APK_PATH
        try:
            # 1. APKがあれば自動インストール（なければ既にインストール済みか確認）
            if apk.is_file():
                self._run(["install", "-r", "-g", str(apk)], serial=serial, timeout=60)
            else:
                pkgs = self._shell(serial, f"pm list packages {COMPANION_PACKAGE}")
                if COMPANION_PACKAGE not in pkgs:
                    return None

            # 2. USBケーブル経由でPCのFastAPI (8000) へ通信できるよう adb reverse を設定
            try:
                self._run(["reverse", "tcp:8000", "tcp:8000"], serial=serial, timeout=5)
            except AdbError:
                pass

            # 3. 既存の結果ファイルを消してから自動検査モードでActivity起動
            self._shell(serial, f"rm -f {COMPANION_RESULT_REMOTE_PATH}")
            cb = callback_url or f"http://127.0.0.1:8000/api/android/inspections/{inspection_id}/app-result"
            self._shell(
                serial,
                f"am start -n {COMPANION_ACTIVITY} "
                f"--ei inspection_id {inspection_id} "
                f"--es callback_url '{cb}' "
                f"--ez auto_run true",
            )

            # 4. 最大15秒、結果JSONの書き出しを待機して取得
            for _ in range(15):
                time.sleep(1.0)
                try:
                    raw = self._shell(serial, f"cat {COMPANION_RESULT_REMOTE_PATH} 2>/dev/null")
                    if raw.startswith("{"):
                        return json.loads(raw)
                except (AdbError, json.JSONDecodeError):
                    continue
        except AdbError:
            return None
        return None

    def disable_usb_debugging(self, serial: str) -> dict[str, Any]:
        """スライド51: 検査後は開発者向けオプションのUSBデバッグを無効に戻す。"""
        if self.is_demo(serial):
            return {"ok": True, "message": "USBデバッグを無効化しました（デモ）"}
        try:
            self._shell(serial, "settings put global adb_enabled 0")
            return {"ok": True, "message": "USBデバッグを無効化しました。端末を取り外してください。"}
        except AdbError as exc:
            return {"ok": False, "message": f"自動無効化できませんでした（端末の設定から手動でOFFにしてください）: {exc}"}
