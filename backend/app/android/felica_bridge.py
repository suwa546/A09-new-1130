"""Android FeliCa（おサイフケータイ）検査用 PaSoRi RC-S300 連携モジュール。

既存の技術検証スクリプト `v7_check.py` の PC/SC (`pyscard`) 読み取り仕様をバックエンドAPIから
呼び出せる形に整理したもの。PaSoRi未接続またはデモ指定時は見本IDmを返却する。
"""

from __future__ import annotations

import time
from typing import Any

GET_DATA = [0xFF, 0xCA, 0x00, 0x00, 0x00]
PCSC_RID = bytes([0xA0, 0x00, 0x00, 0x03, 0x06])


def _hexs(data: bytes | list[int]) -> str:
    return " ".join(f"{b:02X}" for b in data)


def _card_kind(atr: bytes | list[int]) -> str:
    raw = bytes(atr)
    idx = raw.find(PCSC_RID)
    if idx < 0 or len(raw) < idx + 8:
        return "不明"
    ss, nn = raw[idx + 5], raw[idx + 6 : idx + 8]
    if ss == 0x11 or nn == bytes([0x00, 0x3B]):
        return "FeliCa"
    if ss == 0x03:
        return "NFC Type A"
    if ss == 0x07:
        return "NFC Type B"
    return f"その他 (SS={ss:02X})"


def read_felica_idm(timeout_seconds: int = 10, demo: bool = False) -> dict[str, Any]:
    """PaSoRiからFeliCaのIDm（8バイト）を読み取る。"""
    if demo:
        return {
            "ok": True,
            "idm": "01 2E 4C 5A 8B 3F 10 22",
            "card_kind": "FeliCa",
            "reader_name": "見本のPaSoRiリーダー（デモ）",
            "message": "読み取れた（OK）",
        }

    try:
        from smartcard.Exceptions import CardConnectionException, NoCardException
        from smartcard.System import readers
    except ImportError:
        return {
            "ok": False,
            "idm": None,
            "card_kind": None,
            "reader_name": None,
            "message": "pyscardが未インストールです。デモモードで確認するか pyscard をインストールしてください。",
        }

    try:
        found = readers()
    except Exception as exc:
        return {
            "ok": False,
            "idm": None,
            "card_kind": None,
            "reader_name": None,
            "message": f"カードリーダー取得失敗: {exc}",
        }

    if not found:
        return {
            "ok": False,
            "idm": None,
            "card_kind": None,
            "reader_name": None,
            "message": "PaSoRi（カードリーダー）が接続されていません。",
        }

    pick = [r for r in found if any(w in str(r).lower() for w in ("sony", "felica", "pasori", "rc-s"))]
    reader = pick[0] if pick else found[0]

    end = time.time() + timeout_seconds
    while time.time() < end:
        conn = reader.createConnection()
        try:
            conn.connect()
        except (NoCardException, CardConnectionException):
            time.sleep(0.25)
            continue
        try:
            atr = conn.getATR()
            data, sw1, sw2 = conn.transmit(GET_DATA)
            kind = _card_kind(atr)
            if (sw1, sw2) != (0x90, 0x00):
                return {
                    "ok": False,
                    "idm": None,
                    "card_kind": kind,
                    "reader_name": str(reader),
                    "message": f"GET DATA応答エラー ({sw1:02X} {sw2:02X})",
                }
            idm_bytes = bytes(data)
            is_felica = kind == "FeliCa" and len(idm_bytes) == 8
            return {
                "ok": is_felica,
                "idm": _hexs(idm_bytes),
                "card_kind": kind,
                "reader_name": str(reader),
                "message": "読み取れた（OK）" if is_felica else f"FeliCa以外を読み取りました（{kind}）",
            }
        except CardConnectionException as exc:
            return {
                "ok": False,
                "idm": None,
                "card_kind": None,
                "reader_name": str(reader),
                "message": f"読み取り中に端末が離れました: {exc}",
            }
        finally:
            try:
                conn.disconnect()
            except Exception:
                pass

    return {
        "ok": False,
        "idm": None,
        "card_kind": None,
        "reader_name": str(reader),
        "message": f"{timeout_seconds}秒以内に反応がありませんでした（故障またはおサイフケータイロックの可能性）",
    }
