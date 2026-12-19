from __future__ import annotations

from typing import Any

import cv2
import numpy as np

WORK_SIZE = 800
DARK_MEAN = 40.0
BLUR_SCORE = 0.25
MIN_DEVICE_AREA = 0.08
MAX_DEVICE_AREA = 0.95
INSET = 0.07
CANNY_LOW = 20
CANNY_HIGH = 60
ROUND_SHAPE = 0.7
AXIS_TOLERANCE = 4.0
MIN_CRACK_SEGMENTS = 6
MIN_CRACK_DIRECTIONS = 3


def decode_image(data: bytes) -> np.ndarray | None:
    if not data:
        return None
    arr = np.frombuffer(data, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None or img.size == 0:
        return None
    return img


def _gray_small(img: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    h, w = gray.shape[:2]
    scale = WORK_SIZE / max(h, w)
    if scale < 1:
        gray = cv2.resize(gray, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    return gray


def check_quality(img: np.ndarray) -> dict[str, Any]:
    gray = _gray_small(img)
    brightness = float(gray.mean())
    lo, hi = np.percentile(gray, [1, 99])
    contrast = max(float(hi - lo), 1.0)
    lap = np.abs(cv2.Laplacian(gray, cv2.CV_32F, ksize=3))
    sharpness = float(np.percentile(lap, 99.5)) / contrast
    if brightness < DARK_MEAN:
        status = "DARK"
    elif sharpness < BLUR_SCORE:
        status = "BLURRY"
    else:
        status = "OK"
    return {"status": status, "brightness": round(brightness, 1), "sharpness": round(sharpness, 3)}


def find_device(gray: np.ndarray) -> np.ndarray | None:
    h, w = gray.shape[:2]
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 20, 60)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=2)
    edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best = None
    best_area = 0.0
    for c in contours:
        hull = cv2.convexHull(c)
        area = cv2.contourArea(hull)
        bx, by, bw, bh = cv2.boundingRect(hull)
        if bx <= 1 and by <= 1 and bx + bw >= w - 1 and by + bh >= h - 1:
            continue
        if area > best_area:
            best, best_area = hull, area
    if best is None:
        return None
    ratio = best_area / float(h * w)
    if ratio < MIN_DEVICE_AREA or ratio > MAX_DEVICE_AREA:
        return None
    return best


def _upright(gray: np.ndarray, hull: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    rect = cv2.minAreaRect(hull)
    box = cv2.boxPoints(rect).astype(np.float32)
    s = box.sum(axis=1)
    d = np.diff(box, axis=1).ravel()
    src = np.array([box[np.argmin(s)], box[np.argmin(d)], box[np.argmax(s)], box[np.argmax(d)]], np.float32)
    bw = int(round(max(np.linalg.norm(src[0] - src[1]), np.linalg.norm(src[3] - src[2]))))
    bh = int(round(max(np.linalg.norm(src[0] - src[3]), np.linalg.norm(src[1] - src[2]))))
    bw, bh = max(bw, 2), max(bh, 2)
    dst = np.array([[0, 0], [bw - 1, 0], [bw - 1, bh - 1], [0, bh - 1]], np.float32)
    m = cv2.getPerspectiveTransform(src, dst)
    return cv2.warpPerspective(gray, m, (bw, bh)), np.linalg.inv(m)


def _direction_bins(segments: np.ndarray) -> set[int]:
    bins = set()
    for x1, y1, x2, y2 in segments:
        ang = np.degrees(np.arctan2(y2 - y1, x2 - x1)) % 180.0
        bins.add(int(((ang + 15.0) % 180.0) // 30.0))
    return bins


def _on_one_circle(points: np.ndarray, size: float) -> bool:
    x, y = points[:, 0].astype(np.float64), points[:, 1].astype(np.float64)
    a = np.column_stack([x, y, np.ones_like(x)])
    b = -(x**2 + y**2)
    (d, e, f), *_ = np.linalg.lstsq(a, b, rcond=None)
    cx, cy = -d / 2, -e / 2
    r2 = cx**2 + cy**2 - f
    if r2 <= 0:
        return False
    r = np.sqrt(r2)
    resid = np.abs(np.hypot(x - cx, y - cy) - r)
    return r < 0.3 * size and float(resid.mean()) < 0.08 * r


def detect_cracks(gray: np.ndarray, hull: np.ndarray) -> list[dict[str, Any]]:
    crop, inv = _upright(gray, hull)
    ch, cw = crop.shape[:2]
    mx, my = int(cw * INSET), int(ch * INSET)
    inner = crop[my:ch - my, mx:cw - mx]
    if inner.size == 0:
        return []
    ih, iw = inner.shape[:2]
    edges = cv2.Canny(cv2.GaussianBlur(inner, (3, 3), 0), CANNY_LOW, CANNY_HIGH)
    min_shape = 0.0005 * ih * iw
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
    for c in contours:
        area = cv2.contourArea(c)
        perimeter = cv2.arcLength(c, True)
        if area >= min_shape and perimeter > 0 and 4 * np.pi * area / perimeter**2 >= ROUND_SHAPE:
            cv2.drawContours(edges, [c], -1, 0, 3)
    min_len = max(12, int(0.05 * min(ih, iw)))
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, 20, minLineLength=min_len, maxLineGap=3)
    if lines is None:
        return []
    segs = lines.reshape(-1, 4)
    ang = np.degrees(np.arctan2(segs[:, 3] - segs[:, 1], segs[:, 2] - segs[:, 0])) % 90.0
    segs = segs[np.minimum(ang, 90.0 - ang) > AXIS_TOLERANCE]
    if len(segs) < MIN_CRACK_SEGMENTS or len(_direction_bins(segs)) < MIN_CRACK_DIRECTIONS:
        return []
    mask = np.zeros((ih, iw), np.uint8)
    for x1, y1, x2, y2 in segs:
        cv2.line(mask, (int(x1), int(y1)), (int(x2), int(y2)), 255, 2)
    k = max(5, int(0.05 * min(ih, iw)))
    mask = cv2.dilate(mask, np.ones((k, k), np.uint8))
    n, labels = cv2.connectedComponents(mask)
    oh, ow = gray.shape[:2]
    found = []
    for label in range(1, n):
        members = [s for s in segs if labels[int((s[1] + s[3]) // 2), int((s[0] + s[2]) // 2)] == label]
        if len(members) < 3 or len(_direction_bins(np.array(members))) < 2:
            continue
        pts = np.array([[x, y] for s in members for x, y in ((s[0], s[1]), (s[2], s[3]))], np.float32)
        if _on_one_circle(pts, min(ih, iw)):
            continue
        pts += np.array([mx, my], np.float32)
        orig = cv2.perspectiveTransform(pts.reshape(-1, 1, 2), inv).reshape(-1, 2)
        x0, y0 = orig.min(axis=0)
        x1, y1 = orig.max(axis=0)
        found.append({
            "defect_type": "CRACK",
            "x": round(max(float(x0), 0.0) / ow, 4),
            "y": round(max(float(y0), 0.0) / oh, 4),
            "width": round(float(x1 - x0) / ow, 4),
            "height": round(float(y1 - y0) / oh, 4),
            "confidence": round(min(0.95, 0.4 + 0.05 * len(members)), 2),
        })
    return found


def analyze_photo(img: np.ndarray, look_for_cracks: bool) -> dict[str, Any]:
    quality = check_quality(img)
    result: dict[str, Any] = {"quality": quality, "device_found": None, "defects": []}
    if quality["status"] != "OK" or not look_for_cracks:
        return result
    gray = _gray_small(img)
    hull = find_device(gray)
    result["device_found"] = hull is not None
    if hull is not None:
        result["defects"] = detect_cracks(gray, hull)
    return result
