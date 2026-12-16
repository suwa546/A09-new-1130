"""外観検査（PC-10 / PC-21）用 FastAPI ルーター。

- 6面×2光（12スロット）の写真取り込み・暗さ/ブレ品質チェック・傷検出（Gemini Vision API＋ローカルフォールバック）
- にこスマ基準（A/B/C）自動判定と検査員による確定（変更時は理由必須）
- PC-21 用の元画像／傷強調画像配信
"""

from __future__ import annotations

import base64
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..android.db import AndroidInspectionDB, DomainRuleError
from .gemini_client import detect_defects_with_gemini, get_gemini_model, is_gemini_configured
from .grader import calculate_nicosuma_grade
from .preprocessor import (
    assess_image_quality,
    create_enhanced_image_bytes,
    detect_defects_local,
    generate_demo_phone_image,
    get_opencv_version,
    prepare_jpeg_bytes,
)
from .slots import DEFECT_TYPE_LABELS, FACES, LIGHTS, SLOT_DEFINITIONS

DEFAULT_STORAGE_DIR = Path(__file__).resolve().parents[2] / "storage" / "photos"


class PhotoUploadRequest(BaseModel):
    slot_no: int = Field(ge=1, le=12)
    image_base64: str = Field(min_length=16)
    filename: str | None = "capture.jpg"
    staff_id: int = 1
    force_accept: bool = False


class DemoCaptureRequest(BaseModel):
    scenario: str = Field(default="grade_b")  # grade_a / grade_b / grade_c
    slot_no: int | None = Field(default=None, ge=1, le=12)  # 指定時はそのスロットだけ撮り直し
    staff_id: int = 1


class ConfirmGradeRequest(BaseModel):
    verified_grade: str = Field(min_length=1, max_length=1)
    grade_reason: str | None = None
    staff_id: int = 1


def _decode_data_url_or_b64(raw: str) -> bytes:
    text = raw.strip()
    if "," in text and text.lower().startswith("data:"):
        text = text.split(",", 1)[1]
    return base64.b64decode(text)


def create_vision_router(
    db: AndroidInspectionDB | None = None,
    storage_dir: Path | None = None,
    *,
    demo: bool = False,
) -> APIRouter:
    if demo and (db is None or db.database_url or storage_dir is None):
        raise ValueError("デモ専用のSQLiteデータベースと写真保存先が必要です。")
    router = APIRouter(prefix="/api/vision", tags=["vision"])
    image_base = "/demo/api/vision/photos" if demo else "/api/vision/photos"
    _db = db or AndroidInspectionDB()
    _storage = storage_dir or DEFAULT_STORAGE_DIR
    _storage.mkdir(parents=True, exist_ok=True)

    def _handle_domain_error(exc: DomainRuleError) -> HTTPException:
        return HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})

    def _run_defect_detection(image_path: Path, slot_no: int) -> tuple[str, list[dict[str, Any]]]:
        gem = None if demo else detect_defects_with_gemini(image_path, slot_no)
        if gem is not None:
            return f"opencv+{gem['engine']}", gem["defects"]
        return "opencv-local", detect_defects_local(image_path)

    def _recompute_ai_grade(inspection_id: int) -> dict[str, Any]:
        summary = _db.get_appearance_summary(inspection_id)
        all_defects: list[dict[str, Any]] = []
        for p in summary["slots"].values():
            if p["quality_status"] == "ACCEPTED":
                all_defects.extend(p.get("defects", []))
        grade_info = calculate_nicosuma_grade(all_defects)
        _db.update_inspection_ai_grade(inspection_id, grade_info["ai_grade"])
        updated = _db.get_appearance_summary(inspection_id)
        updated["grade_explanation"] = grade_info["reason"]
        return updated

    def _enrich_summary(summary: dict[str, Any]) -> dict[str, Any]:
        all_defects: list[dict[str, Any]] = []
        enriched_slots: dict[str, Any] = {}
        for slot_no in range(1, 13):
            meta = dict(SLOT_DEFINITIONS[slot_no])
            photo = summary["slots"].get(slot_no)
            if photo:
                p_copy = dict(photo)
                p_copy["image_url"] = f"{image_base}/{photo['id']}/image"
                p_copy["enhanced_image_url"] = p_copy["image_url"] + "?enhanced=true"
                if photo["quality_status"] == "ACCEPTED":
                    all_defects.extend(photo.get("defects", []))
                meta["photo"] = p_copy
            else:
                meta["photo"] = None
            enriched_slots[str(slot_no)] = meta

        grade_info = calculate_nicosuma_grade(all_defects)
        summary["slots_detail"] = enriched_slots
        summary["grade_explanation"] = summary.get("grade_explanation") or grade_info["reason"]
        summary["engine_mode"] = (
            f"OpenCV + gemini:{get_gemini_model()}"
            if not demo and is_gemini_configured()
            else "opencv-local"
        )
        summary["gemini_configured"] = not demo and is_gemini_configured()
        summary["opencv_available"] = True
        summary["opencv_version"] = get_opencv_version()
        return summary

    @router.get("/meta")
    def get_vision_meta():
        return {
            "faces": FACES,
            "lights": LIGHTS,
            "slots": SLOT_DEFINITIONS,
            "defect_labels": DEFECT_TYPE_LABELS,
            "opencv_available": True,
            "opencv_version": get_opencv_version(),
            "gemini_configured": not demo and is_gemini_configured(),
            "gemini_model": get_gemini_model(),
            "engine_mode": (
                f"OpenCV + gemini:{get_gemini_model()}"
                if not demo and is_gemini_configured()
                else "opencv-local"
            ),
        }

    @router.get("/inspections/{inspection_id}")
    def get_appearance(inspection_id: int):
        try:
            summary = _db.get_appearance_summary(inspection_id)
            return _enrich_summary(summary)
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    @router.post("/inspections/{inspection_id}/photos")
    def upload_and_analyze_photo(inspection_id: int, body: PhotoUploadRequest):
        """1スロット分の写真を保存し、暗さ/ブレ判定→傷検出→AI等級再計算を行う。"""
        try:
            raw_bytes = _decode_data_url_or_b64(body.image_base64)
        except Exception as exc:
            raise HTTPException(status_code=400, detail={"code": "INVALID_IMAGE", "message": f"画像デコード失敗: {exc}"})

        rel_key = f"inspections/{inspection_id}/slot_{body.slot_no:02d}_{uuid.uuid4().hex[:10]}.jpg"
        dest_path = _storage / rel_key
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(raw_bytes)

        quality = assess_image_quality(dest_path)
        q_status = "ACCEPTED" if (body.force_accept or quality["quality_status"] == "ACCEPTED") else "RETAKE_NEEDED"

        try:
            saved_photo = _db.save_appearance_photo(
                inspection_id=inspection_id,
                slot_no=body.slot_no,
                object_key=rel_key,
                quality_status=q_status,
                analysis_status="PROCESSING" if q_status == "ACCEPTED" else "PENDING",
                staff_id=body.staff_id,
            )
            engine_used = "skipped_retake"
            if q_status == "ACCEPTED":
                engine_used, defects = _run_defect_detection(dest_path, body.slot_no)
                saved_photo = _db.save_photo_defects(saved_photo["id"], defects, analysis_status="SUCCEEDED")
            summary = _recompute_ai_grade(inspection_id)
            return {
                "photo": saved_photo,
                "quality": quality,
                "engine_used": engine_used,
                "appearance": _enrich_summary(summary),
            }
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    @router.post("/inspections/{inspection_id}/demo-capture")
    def demo_capture(inspection_id: int, body: DemoCaptureRequest):
        """撮影ボックスなしで PC-10 / PC-21 を動作確認できる見本画像の一括撮影または1枠撮り直し。"""
        slots_to_capture = [body.slot_no] if body.slot_no else list(range(1, 13))
        engines_used: set[str] = set()
        try:
            for slot_no in slots_to_capture:
                # 1スロットだけ撮り直す場合は綺麗な画像（grade_a相当）に改善する
                eff_scenario = "grade_a" if (body.slot_no is not None and body.scenario == "retake_clean") else body.scenario
                rel_key = f"inspections/{inspection_id}/demo_slot_{slot_no:02d}_{uuid.uuid4().hex[:8]}.jpg"
                dest_path = _storage / rel_key
                generate_demo_phone_image(dest_path, slot_no=slot_no, scenario=eff_scenario)

                quality = assess_image_quality(dest_path)
                q_status = quality["quality_status"]
                saved = _db.save_appearance_photo(
                    inspection_id=inspection_id,
                    slot_no=slot_no,
                    object_key=rel_key,
                    quality_status=q_status,
                    analysis_status="PROCESSING" if q_status == "ACCEPTED" else "PENDING",
                    staff_id=body.staff_id,
                )
                if q_status == "ACCEPTED":
                    eng, defects = _run_defect_detection(dest_path, slot_no)
                    engines_used.add(eng)
                    _db.save_photo_defects(saved["id"], defects, analysis_status="SUCCEEDED")

            summary = _recompute_ai_grade(inspection_id)
            return {
                "captured_slots": slots_to_capture,
                "engines_used": sorted(engines_used),
                "appearance": _enrich_summary(summary),
            }
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    @router.post("/inspections/{inspection_id}/analyze")
    def reanalyze_all(inspection_id: int):
        """現在の採用画像をすべて再解析してAI等級を再算出する。"""
        try:
            summary = _db.get_appearance_summary(inspection_id)
            engines_used: set[str] = set()
            for slot_no, photo in summary["slots"].items():
                if photo["quality_status"] != "ACCEPTED":
                    continue
                img_path = _storage / photo["object_key"]
                if not img_path.is_file():
                    continue
                eng, defects = _run_defect_detection(img_path, int(slot_no))
                engines_used.add(eng)
                _db.save_photo_defects(photo["id"], defects, analysis_status="SUCCEEDED")
            updated = _recompute_ai_grade(inspection_id)
            return {"engines_used": sorted(engines_used), "appearance": _enrich_summary(updated)}
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    @router.post("/inspections/{inspection_id}/confirm-grade")
    def confirm_grade(inspection_id: int, body: ConfirmGradeRequest):
        """PC-10: 確定等級（A/B/C）と変更理由を保存する（AI等級変更時は理由必須）。"""
        try:
            bundle = _db.confirm_appearance_grade(
                inspection_id=inspection_id,
                verified_grade=body.verified_grade,
                grade_reason=body.grade_reason,
                staff_id=body.staff_id,
            )
            summary = _db.get_appearance_summary(inspection_id)
            return {"bundle": bundle, "appearance": _enrich_summary(summary)}
        except DomainRuleError as exc:
            raise _handle_domain_error(exc)

    @router.get("/photos/{photo_id}/image")
    def get_photo_image(photo_id: int, enhanced: bool = False):
        """PC-10 サムネイルおよび PC-21 拡大表示用の画像を配信する。"""
        photo = _db.get_photo_by_id(photo_id)
        if not photo:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "画像が見つかりません。"})
        img_path = _storage / photo["object_key"]
        if not img_path.is_file():
            raise HTTPException(status_code=404, detail={"code": "FILE_MISSING", "message": "画像ファイルが存在しません。"})
        data = create_enhanced_image_bytes(img_path) if enhanced else prepare_jpeg_bytes(img_path)
        return Response(content=data, media_type="image/jpeg")

    return router
