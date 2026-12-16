"""Gemini Vision REST API クライアント（外観検査の傷・割れ・へこみ検出）。

- 環境変数または `.env` の `GEMINI_API_KEY` を読み込み、`httpx` で直接 Gemini API を呼び出す。
- 元画像＋OpenCV傷強調画像の2枚を同時送信し、DB設計書 E008 (`defects`) と完全一致する
  構造化JSON（種別・正規化座標 x, y, width, height・信頼度）を取得する。
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import httpx

from ..android.db import configured_env_value
from .preprocessor import create_enhanced_image_bytes, prepare_jpeg_bytes
from .slots import SLOT_DEFINITIONS

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"

SYSTEM_PROMPT = """あなたは中古スマートフォン検品センター（にこスマ基準）の専門外観検査AIです。
提供される「1枚目：撮影元画像」と「2枚目：細かい線傷を強調した画像」を比較し、
スマートフォン本体にある本物の外装不良（傷・へこみ・割れ）だけを検出してください。

【重要な注意】
- ホコリ、指紋の薄い曇り、照明の正常な反射、メーカーロゴ、カメラレンズ枠、ボタン・端子穴、背景は絶対に検出しないでください。
- 種別(defect_type)は次の3種類のみ使用してください：
  - "SCRATCH": 擦り傷、線傷、塗装剥がれ
  - "DENT": 打痕、へこみ、フレームの凹み・欠け
  - "CRACK": ガラスのひび割れ、液晶割れ
- 座標(x, y, width, height)は画像全体に対する 0.0〜1.0 の正規化小数（左上が 0,0）で返してください。
- 不良が一切ない場合は defects を空配列 [] にしてください。

必ず次のJSON形式のみで返答してください：
{
  "defects": [
    {
      "defect_type": "SCRATCH" | "DENT" | "CRACK",
      "x": 0.0,
      "y": 0.0,
      "width": 0.0,
      "height": 0.0,
      "confidence": 0.0,
      "note": "簡潔な日本語説明"
    }
  ],
  "summary": "この面の外観状態を一言で"
}"""


def is_gemini_configured() -> bool:
    return bool(configured_env_value("GEMINI_API_KEY"))


def get_gemini_model() -> str:
    return configured_env_value("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL


def detect_defects_with_gemini(image_path: Path, slot_no: int) -> dict[str, Any] | None:
    """Gemini Vision API で1枚の写真から傷・割れ・へこみを検出する。

    APIキー未設定または通信エラー時は None を返し、呼び出し元がローカル検出へフォールバックできるようにする。
    """
    api_key = configured_env_value("GEMINI_API_KEY")
    if not api_key:
        return None

    model = get_gemini_model()
    slot_info = SLOT_DEFINITIONS.get(slot_no, {})
    slot_desc = slot_info.get("display_name", f"スロット {slot_no}")

    orig_b64 = base64.b64encode(prepare_jpeg_bytes(image_path)).decode("ascii")
    enh_b64 = base64.b64encode(create_enhanced_image_bytes(image_path)).decode("ascii")

    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": (
                            f"撮影対象：{slot_desc}。"
                            "1枚目が元画像、2枚目が細かい傷強調画像です。"
                            "スマートフォン本体の傷・へこみ・割れを検出し、指定JSONで返してください。"
                        )
                    },
                    {"inlineData": {"mimeType": "image/jpeg", "data": orig_b64}},
                    {"inlineData": {"mimeType": "image/jpeg", "data": enh_b64}},
                ],
            }
        ],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }

    try:
        with httpx.Client(timeout=30.0) as client:
            res = client.post(endpoint, params={"key": api_key}, json=payload)
            res.raise_for_status()
            body = res.json()
    except Exception:
        return None

    try:
        text = body["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(text)
    except Exception:
        return None

    cleaned: list[dict[str, Any]] = []
    for raw in parsed.get("defects", []):
        dtype = str(raw.get("defect_type", "SCRATCH")).upper()
        if dtype not in ("SCRATCH", "DENT", "CRACK"):
            dtype = "SCRATCH"
        try:
            x = max(0.0, min(0.99, float(raw["x"])))
            y = max(0.0, min(0.99, float(raw["y"])))
            w = max(0.01, min(1.0 - x, float(raw["width"])))
            h = max(0.01, min(1.0 - y, float(raw["height"])))
            conf = max(0.1, min(1.0, float(raw.get("confidence", 0.75))))
        except (KeyError, TypeError, ValueError):
            continue
        cleaned.append(
            {
                "defect_type": dtype,
                "x": round(x, 7),
                "y": round(y, 7),
                "width": round(w, 7),
                "height": round(h, 7),
                "confidence": round(conf, 4),
                "note": str(raw.get("note") or f"Gemini Vision ({model})")[:200],
            }
        )

    return {
        "engine": f"gemini:{model}",
        "defects": cleaned,
        "summary": str(parsed.get("summary") or ""),
    }
