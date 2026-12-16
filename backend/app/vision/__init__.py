"""外観検査・画像判定AIモジュール（OpenCV前処理 ＋ Gemini Vision API）。"""

from .router import create_vision_router

__all__ = ["create_vision_router"]
