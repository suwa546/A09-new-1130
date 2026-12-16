"""外観写真の品質チェック（暗さ・ブレ）・傷強調前処理・ローカル検出・デモ画像生成（OpenCV専用）。

すべての画像処理に OpenCV (`cv2` + `numpy`) を使用する:
- 品質判定: グレースケール平均輝度 + Laplacian 分散（ピンボケ・ブレ検出）
- 傷強調前処理: CLAHE（局所コントラスト強調）+ Top-Hat / Black-Hat モルフォロジー抽出
- オフライン検出: Top-Hat / Black-Hat 差分 + 二値化 + 輪郭抽出
- JPEG入出力: Windows の日本語パス対応のため np.fromfile / cv2.imdecode / cv2.imencode を使用
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

try:
    import cv2  # type: ignore
    import numpy as np  # type: ignore
except ImportError as exc:
    raise ImportError(
        "OpenCV (opencv-python) がインストールされていません。"
        " 'python -m pip install opencv-python' を実行してください。"
    ) from exc


def get_opencv_version() -> str:
    return str(cv2.__version__)


def _read_image_bgr(image_path: Path) -> np.ndarray | None:
    """日本語・スペースを含むパスでも安全に画像を読み込む。"""
    if not image_path.is_file():
        return None
    data = np.fromfile(str(image_path), dtype=np.uint8)
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def _write_image_jpeg(output_path: Path, img_bgr: np.ndarray, quality: int = 90) -> None:
    """日本語・スペースを含むパスでも安全に JPEG 保存する。"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".jpg", img_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise RuntimeError(f"JPEG エンコードに失敗しました: {output_path}")
    output_path.write_bytes(buf.tobytes())


def _resize_max_side(img: np.ndarray, max_side: int) -> np.ndarray:
    h, w = img.shape[:2]
    scale = min(1.0, max_side / max(h, w, 1))
    if scale >= 1.0:
        return img
    return cv2.resize(img, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)


def assess_image_quality(image_path: Path) -> dict[str, Any]:
    """スライド49「暗い・ぶれた写真がある？」を OpenCV で自動判定する。"""
    img = _read_image_bgr(image_path)
    if img is None:
        return {
            "quality_status": "RETAKE_NEEDED",
            "mean_brightness": 0.0,
            "sharpness": 0.0,
            "reason": "画像を読み込めませんでした",
            "engine": "opencv",
        }

    eval_img = _resize_max_side(img, 960)
    gray = cv2.cvtColor(eval_img, cv2.COLOR_BGR2GRAY)
    mean_b = float(np.mean(gray))
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    blur_threshold = 22.0

    reasons: list[str] = []
    if mean_b < 28.0:
        reasons.append(f"写真が暗すぎます（輝度 {mean_b:.1f}）")
    elif mean_b > 246.0:
        reasons.append(f"白飛びしています（輝度 {mean_b:.1f}）")
    if sharpness < blur_threshold:
        reasons.append(f"ぶれているかピントが合っていません（鮮鋭度 {sharpness:.1f}）")

    ok = len(reasons) == 0
    return {
        "quality_status": "ACCEPTED" if ok else "RETAKE_NEEDED",
        "mean_brightness": round(mean_b, 1),
        "sharpness": round(sharpness, 1),
        "reason": "／".join(reasons) if reasons else "品質OK",
        "engine": "opencv",
    }


def create_enhanced_image_bytes(image_path: Path, max_side: int = 1024) -> bytes:
    """細かい線傷（0.1mmクラス）を浮き立たせる OpenCV 傷強調画像（JPEG）を生成する。"""
    img = _read_image_bgr(image_path)
    if img is None:
        raise ValueError(f"画像を読み込めませんでした: {image_path}")

    resized = _resize_max_side(img, max_side)
    gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)
    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
    cl = clahe.apply(gray)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (11, 11))
    tophat = cv2.morphologyEx(cl, cv2.MORPH_TOPHAT, kernel)
    blackhat = cv2.morphologyEx(cl, cv2.MORPH_BLACKHAT, kernel)
    combined = cv2.addWeighted(cl, 0.55, cv2.add(tophat, blackhat), 1.8, 0)
    ok, buf = cv2.imencode(".jpg", combined, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    if not ok:
        raise RuntimeError("傷強調画像の JPEG エンコードに失敗しました。")
    return buf.tobytes()


def prepare_jpeg_bytes(image_path: Path, max_side: int = 1280) -> bytes:
    """Gemini送信・サムネイル用に適切な解像度の JPEG バイト列へ整える（OpenCV）。"""
    img = _read_image_bgr(image_path)
    if img is None:
        raise ValueError(f"画像を読み込めませんでした: {image_path}")

    resized = _resize_max_side(img, max_side)
    ok, buf = cv2.imencode(".jpg", resized, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    if not ok:
        raise RuntimeError("画像の JPEG エンコードに失敗しました。")
    return buf.tobytes()


def detect_defects_local(image_path: Path) -> list[dict[str, Any]]:
    """APIキー未設定／オフライン時の OpenCV ローカル傷・へこみ・割れ検出エンジン。

    スマホ本体領域（中央 22%〜78% x 14%〜86%）内で、
    - 細線傷向け: (15x15) Top-Hat / Black-Hat
    - 打痕・へこみ向け: (45x45) 楕円カーネル Top-Hat / Black-Hat
    のマルチスケール差分を合成し、二値化＋輪郭形状（面積・縦横比・充填率）から
    SCRATCH / DENT / CRACK を正規化座標（E008 defects形式）で返す。
    """
    img = _read_image_bgr(image_path)
    if img is None:
        return []

    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)

    # 細線傷用（小カーネル）＋ へこみ・打痕用（中カーネル）のマルチスケール抽出
    k_small = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 15))
    diff_small = cv2.max(
        cv2.morphologyEx(blur, cv2.MORPH_TOPHAT, k_small),
        cv2.morphologyEx(blur, cv2.MORPH_BLACKHAT, k_small),
    )
    k_med = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (45, 45))
    diff_med = cv2.max(
        cv2.morphologyEx(blur, cv2.MORPH_TOPHAT, k_med),
        cv2.morphologyEx(blur, cv2.MORPH_BLACKHAT, k_med),
    )
    diff = cv2.max(diff_small, diff_med)

    # 端末中央の内側領域にマスクして背景・外枠の誤検出を抑制
    mask = np.zeros_like(diff)
    x0, x1 = int(w * 0.22), int(w * 0.78)
    y0, y1 = int(h * 0.14), int(h * 0.86)
    mask[y0:y1, x0:x1] = 255
    diff = cv2.bitwise_and(diff, mask)

    roi = diff[y0:y1, x0:x1]
    # 大きな割れや傷が多い場合でもしきい値が上がりすぎないよう中央値ベース＋上限クリップを使用
    median_val = float(np.median(roi))
    mad_val = float(np.median(np.abs(roi.astype(np.float32) - median_val)))
    thresh_val = int(min(90.0, max(36.0, median_val + max(28.0, 5.0 * mad_val))))
    _, bw = cv2.threshold(diff, thresh_val, 255, cv2.THRESH_BINARY)
    bw = cv2.dilate(bw, np.ones((5, 5), np.uint8), iterations=1)
    contours, _ = cv2.findContours(bw, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    candidates: list[dict[str, Any]] = []
    img_area = float(w * h)
    for cnt in contours:
        bx, by, bw_px, bh_px = cv2.boundingRect(cnt)
        bbox_area = float(bw_px * bh_px)
        if bbox_area < img_area * 0.0004 or bbox_area > img_area * 0.60:
            continue
        cnt_area = float(cv2.contourArea(cnt))
        fill_ratio = cnt_area / max(bbox_area, 1.0)
        aspect = max(bw_px / max(bh_px, 1), bh_px / max(bw_px, 1))
        peak = float(np.max(diff[by : by + bh_px, bx : bx + bw_px]))
        conf = min(0.95, max(0.55, peak / 140.0))

        if bbox_area >= img_area * 0.04 and (fill_ratio < 0.45 or aspect >= 2.2):
            dtype = "CRACK"
        elif aspect < 1.8 and fill_ratio >= 0.40 and bbox_area >= img_area * 0.0015:
            dtype = "DENT"
        else:
            dtype = "SCRATCH"
        candidates.append(
            {
                "defect_type": dtype,
                "x": round(bx / w, 7),
                "y": round(by / h, 7),
                "width": round(bw_px / w, 7),
                "height": round(bh_px / h, 7),
                "confidence": round(conf, 4),
                "note": "OpenCVローカル検出",
            }
        )
    candidates.sort(key=lambda d: d["confidence"], reverse=True)
    return candidates[:6]


def _draw_rounded_rect(
    img: np.ndarray,
    pt1: tuple[int, int],
    pt2: tuple[int, int],
    radius: int,
    fill_bgr: tuple[int, int, int],
    outline_bgr: tuple[int, int, int] | None = None,
    outline_width: int = 3,
) -> None:
    """OpenCV で角丸長方形を描画するヘルパー。"""
    x1, y1 = pt1
    x2, y2 = pt2
    r = max(0, min(radius, (x2 - x1) // 2, (y2 - y1) // 2))

    if outline_bgr is not None and outline_width > 0:
        _draw_rounded_rect(
            img,
            (x1 - outline_width, y1 - outline_width),
            (x2 + outline_width, y2 + outline_width),
            r + outline_width,
            outline_bgr,
            outline_bgr=None,
            outline_width=0,
        )

    cv2.rectangle(img, (x1 + r, y1), (x2 - r, y2), fill_bgr, -1)
    cv2.rectangle(img, (x1, y1 + r), (x2, y2 - r), fill_bgr, -1)
    cv2.circle(img, (x1 + r, y1 + r), r, fill_bgr, -1)
    cv2.circle(img, (x2 - r, y1 + r), r, fill_bgr, -1)
    cv2.circle(img, (x1 + r, y2 - r), r, fill_bgr, -1)
    cv2.circle(img, (x2 - r, y2 - r), r, fill_bgr, -1)


def generate_demo_phone_image(
    output_path: Path,
    slot_no: int,
    scenario: str = "grade_b",
) -> None:
    """撮影ボックスなしでも PC-10 / PC-21 の傷枠・撮り直し・拡大表示を確認できる見本画像を OpenCV で生成する。

    scenario:
      - "grade_a": 目立つ傷なしの美品
      - "grade_b": スライドPC-10見本準拠（前面横光に傷2・へこみ1、スロット7「下・上からの光」に暗くぶれた撮り直し要写真）
      - "grade_c": 画面割れ＋複数傷・へこみあり
    """
    w, h = 480, 640
    is_side_light = slot_no % 2 == 0
    # OpenCV は BGR 順
    bg_bgr = (242, 236, 232) if not is_side_light else (234, 224, 218)
    img = np.full((h, w, 3), bg_bgr, dtype=np.uint8)

    # スライドPC-10の見本通り、スロット7（下・上からの光）を暗くぶれた「撮り直し要」にする
    if scenario == "grade_b" and slot_no == 7:
        dark = np.full((h, w, 3), (22, 18, 16), dtype=np.uint8)
        _draw_rounded_rect(dark, (110, 60), (370, 580), 34, fill_bgr=(28, 24, 22), outline_bgr=(36, 32, 30), outline_width=2)
        dark = cv2.GaussianBlur(dark, (21, 21), 6)
        _write_image_jpeg(output_path, dark, quality=85)
        return

    # スマホ筐体描画（前面/背面 vs 側面で形を変える）
    if slot_no <= 4:
        body_fill = (48, 38, 32) if slot_no <= 2 else (82, 66, 56)
        _draw_rounded_rect(img, (100, 50), (380, 590), 38, fill_bgr=body_fill, outline_bgr=(150, 132, 120), outline_width=4)
        _draw_rounded_rect(img, (112, 64), (368, 576), 28, fill_bgr=(38, 29, 24))
    else:
        _draw_rounded_rect(img, (175, 60), (305, 580), 22, fill_bgr=(98, 82, 72), outline_bgr=(168, 152, 140), outline_width=3)

    # シナリオ別の傷・へこみ・割れを描画
    if scenario == "grade_b" and slot_no == 2:
        # スライドPC-10見本（前面・横からの光）：傷2・へこみ1
        cv2.line(img, (150, 165), (255, 190), (255, 245, 240), 4, cv2.LINE_AA)  # 上部の線傷
        cv2.circle(img, (265, 345), 30, (215, 200, 190), -1, cv2.LINE_AA)  # 中央右のへこみ
        cv2.circle(img, (265, 345), 30, (255, 250, 250), 3, cv2.LINE_AA)
        cv2.line(img, (170, 465), (285, 482), (250, 240, 235), 4, cv2.LINE_AA)  # 下部の線傷
    elif scenario == "grade_c" and slot_no in (1, 2, 4):
        # 割れ（大きな斜めクラック）＋傷＋へこみ
        cv2.line(img, (135, 110), (330, 420), (255, 252, 250), 5, cv2.LINE_AA)
        cv2.line(img, (220, 240), (340, 180), (255, 248, 245), 4, cv2.LINE_AA)
        cv2.circle(img, (185, 465), 35, (225, 210, 200), -1, cv2.LINE_AA)
        cv2.circle(img, (185, 465), 35, (255, 255, 255), 3, cv2.LINE_AA)

    _write_image_jpeg(output_path, img, quality=90)
