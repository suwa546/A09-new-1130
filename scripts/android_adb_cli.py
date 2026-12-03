#!/usr/bin/env python3
"""Android実機のADB読み取り・ロック確認・自動検査を手元で単体確認するCLIツール。

使い方:
  python scripts/android_adb_cli.py          # USB接続中のAndroid実機をスキャン
  python scripts/android_adb_cli.py --demo   # 実機なしでデモ端末のデータを確認
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.android.adb_client import AdbClient  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Android ADB 内部検査 CLI チェックツール")
    parser.add_argument("--demo", action="store_true", help="デモ端末データで動作確認する")
    parser.add_argument("--no-app", action="store_true", help="Kotlin検査アプリの自動起動をスキップする")
    args = parser.parse_args()

    client = AdbClient()
    if args.demo:
        client.register_demo_device({"model_name": "Google Pixel 8", "capacity_gb": 128})

    devices = client.list_devices()
    if not devices:
        print("接続中のAndroid端末が見つかりませんでした。USBデバッグを有効にして接続するか --demo を付けて実行してください。")
        return

    for dev in devices:
        serial = dev["serial_number"]
        print(f"\n=== 端末: {dev.get('model_name')} (serial={serial}, state={dev.get('adb_state')}) ===")
        if dev.get("adb_state") != "device":
            print("  ※ 端末側で「USBデバッグを許可」をタップしてください。")
            continue
        result = client.run_internal_auto_scan(
            serial=serial,
            inspection_id=0,
            run_companion_app=not args.no_app,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
