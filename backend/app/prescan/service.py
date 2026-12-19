from __future__ import annotations

import os
import re
import secrets
from pathlib import Path
from typing import Any

import cv2

from ..android.db import AndroidInspectionDB, utc_now_iso
from .appno import is_valid_imei
from .catalog import GRADES, OTHER_TEXT_MAX, PHOTO_SLOTS, SYMPTOM_CODES, SYMPTOMS, PriceCatalog
from .errors import PrescanError, input_error, token_error
from .photo_check import analyze_photo, check_quality, decode_image
from .signing import TokenSigner, load_secret
from .store import PrescanStore

DEFAULT_STORAGE_DIR = Path(__file__).resolve().parents[2] / "storage"
CRACK_SLOTS = (1, 2)
MAX_ATTEMPTS = 10
EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
RETAKE_REASONS = {"DARK": "暗い", "BLURRY": "ぶれている"}
SYMPTOM_LABELS = dict(SYMPTOMS)


class PrescanService:
    def __init__(
        self,
        db: AndroidInspectionDB | None = None,
        catalog: PriceCatalog | None = None,
        signer: TokenSigner | None = None,
        storage_dir: str | Path | None = None,
    ):
        self.store = PrescanStore(db or AndroidInspectionDB())
        self.catalog = catalog or PriceCatalog()
        self.signer = signer or TokenSigner(load_secret())
        self.storage_dir = Path(storage_dir or os.environ.get("PRESCAN_STORAGE_DIR") or DEFAULT_STORAGE_DIR)

    def catalog_public(self) -> dict[str, Any]:
        return self.catalog.public()

    def create_appraisal(self, body: dict[str, Any]) -> dict[str, Any]:
        model_key = body.get("model_key")
        if not isinstance(model_key, str) or model_key not in self.catalog.models:
            raise input_error("model", "機種を選んでください")
        storage = body.get("storage_gb")
        found = self.catalog.find(model_key, storage) if isinstance(storage, int) else None
        if not found:
            raise input_error("storage", "容量を選んでください")
        color = body.get("color")
        color = color.strip() if isinstance(color, str) else ""
        if not color:
            raise input_error("color", "色を入れてください")
        if len(color) > 100:
            raise input_error("color", "色は100文字までで入れてください")
        symptoms = body.get("symptoms", [])
        if not isinstance(symptoms, list) or any(s not in SYMPTOM_CODES for s in symptoms):
            raise input_error("symptoms", "症状をもう一度選んでください")
        symptoms = [code for code, _ in SYMPTOMS if code in symptoms]
        other_text = body.get("other_text", "")
        other_text = " ".join(other_text.split()) if isinstance(other_text, str) and "OTHER" in symptoms else ""
        if "OTHER" in symptoms and not other_text:
            raise input_error("other", "どんな不具合か入れてください")
        if len(other_text) > OTHER_TEXT_MAX:
            raise input_error("other", f"不具合の内容は{OTHER_TEXT_MAX}文字までで入れてください")
        model, row = found
        appraisal_id = self.store.create_appraisal(model["name"], storage, color, symptoms, other_text)
        if symptoms:
            self.store.set_result(appraisal_id, "C", row["C"], utc_now_iso())
        token, _ = self.signer.issue(appraisal_id)
        return {"token": token, "appraisal": self.get_state(token)}

    def _claims(self, token: str | None) -> tuple[dict[str, Any], dict[str, Any]]:
        claims = self.signer.verify(token)
        appraisal = self.store.appraisal(claims["a"])
        if not appraisal:
            raise token_error()
        return claims, appraisal

    def get_state(self, token: str | None) -> dict[str, Any]:
        claims, p = self._claims(token)
        aid = claims["a"]
        photos = self.store.latest_photos(aid)
        codes, other = self.store.symptoms(aid)
        return {
            "model_name": p["model_name"],
            "capacity_gb": p["capacity_gb"],
            "color": p["color"],
            "symptoms": [f"{SYMPTOM_LABELS[c]}（{other}）" if c == "OTHER" and other else SYMPTOM_LABELS[c] for c in codes],
            "symptom_codes": codes,
            "other_text": other,
            "grade": p["grade"],
            "grade_label": GRADES.get(p["grade"]) if p["grade"] else None,
            "amount_yen": p["amount_yen"],
            "assessed_at": p["assessed_at"],
            "crack_count": self.store.crack_count(aid),
            "prices": self.catalog.prices_by_name(p["model_name"], int(p["capacity_gb"])),
            "price_date": self.catalog.fetched_on,
            "expires_at": claims["expires_at"].strftime("%Y-%m-%dT%H:%M:%SZ"),
            "photos": {
                str(slot): {
                    "name": name,
                    "attempt": photos[slot]["attempt_no"] if slot in photos else 0,
                    "quality": (
                        None if slot not in photos else "OK" if photos[slot]["quality_status"] == "ACCEPTED" else "RETAKE"
                    ),
                }
                for slot, name in PHOTO_SLOTS.items()
            },
            "photo_count": len(photos),
            "application_no": p["application_no"],
        }

    def save_photo(self, token: str | None, slot: Any, data: bytes) -> dict[str, Any]:
        claims, p = self._claims(token)
        aid = claims["a"]
        try:
            slot_no = int(slot)
        except (TypeError, ValueError):
            slot_no = 0
        if slot_no not in PHOTO_SLOTS:
            raise input_error("photo", "撮る面を選び直してください")
        if p["application_no"]:
            raise PrescanError("APPLIED", "申し込み済みの査定は変えられません", 409)
        img = decode_image(data)
        if img is None:
            raise input_error("photo", "写真を読み込めませんでした。もう一度撮ってください")
        if self.store.attempts(aid, slot_no) >= MAX_ATTEMPTS:
            raise input_error("photo", f"撮り直しは1面{MAX_ATTEMPTS}回までです")
        quality = check_quality(img)
        object_key = f"prescan/{aid}/{slot_no}-{secrets.token_hex(6)}.jpg"
        path = self.storage_dir / object_key
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])
        try:
            if not ok:
                raise OSError("encode")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(buf.tobytes())
        except OSError:
            raise PrescanError("ERR-15", "保存できませんでした。もう一度お試しください", 500) from None
        attempt = self.store.add_photo(aid, slot_no, object_key, quality["status"] == "OK")
        codes, _ = self.store.symptoms(aid)
        if codes:
            prices = self.catalog.prices_by_name(p["model_name"], int(p["capacity_gb"]))
            self.store.set_result(aid, "C", prices["C"] if prices else None, utc_now_iso())
        return {"slot": slot_no, "name": PHOTO_SLOTS[slot_no], "attempt": attempt, "quality": quality["status"]}

    def _read_image(self, object_key: str):
        try:
            return decode_image((self.storage_dir / object_key).read_bytes())
        except OSError:
            return None

    def analyze(self, token: str | None) -> dict[str, Any]:
        claims, p = self._claims(token)
        aid = claims["a"]
        if p["application_no"]:
            return {"result": "DONE", "appraisal": self.get_state(token)}
        photos = self.store.latest_photos(aid)
        missing = [name for slot, name in PHOTO_SLOTS.items() if slot not in photos]
        if missing:
            raise input_error("photos", "まだ撮っていない面があります：" + "・".join(missing))
        retake = []
        for slot in PHOTO_SLOTS:
            if photos[slot]["quality_status"] != "ACCEPTED":
                img = self._read_image(photos[slot]["object_key"])
                status = check_quality(img)["status"] if img is not None else "BLURRY"
                retake.append({"slot": slot, "name": PHOTO_SLOTS[slot], "reason": RETAKE_REASONS.get(status, "見えにくい")})
        if retake:
            return {"result": "RETAKE", "code": "ERR-12", "retake": retake}
        outcomes: dict[int, dict[str, Any]] = {}
        for slot in CRACK_SLOTS:
            img = self._read_image(photos[slot]["object_key"])
            if img is None:
                raise PrescanError("ERR-15", "保存した写真を読めませんでした。撮り直してください", 500)
            outcomes[slot] = analyze_photo(img, True)
        for slot, row in photos.items():
            if slot in outcomes:
                found = bool(outcomes[slot]["device_found"])
                self.store.save_analysis(row["id"], outcomes[slot]["defects"] if found else [], "SUCCEEDED" if found else "FAILED")
            else:
                self.store.save_analysis(row["id"], [], "SUCCEEDED")
        unjudgeable = [PHOTO_SLOTS[s] for s, o in outcomes.items() if not o["device_found"]]
        cracks = sum(len(o["defects"]) for o in outcomes.values())
        codes, _ = self.store.symptoms(aid)
        if codes:
            grade = "C"
        elif unjudgeable:
            grade = None
        else:
            grade = "C" if cracks else "A"
        prices = self.catalog.prices_by_name(p["model_name"], int(p["capacity_gb"]))
        amount = prices[grade] if grade and prices else None
        self.store.set_result(aid, grade, amount, utc_now_iso() if grade else None)
        if grade is None:
            return {"result": "UNJUDGEABLE", "code": "ERR-13", "faces": unjudgeable}
        return {"result": "DONE", "appraisal": self.get_state(token)}

    def apply(self, token: str | None, body: dict[str, Any]) -> dict[str, Any]:
        claims, p = self._claims(token)
        aid = claims["a"]
        name = body.get("name")
        name = name.strip() if isinstance(name, str) else ""
        if not name:
            raise input_error("name", "氏名を入れてください")
        if len(name) > 100:
            raise input_error("name", "氏名は100文字までで入れてください")
        email = body.get("email")
        email = email.strip() if isinstance(email, str) else ""
        if not email:
            raise input_error("email", "メールアドレスを入れてください")
        if len(email) > 254 or not EMAIL_PATTERN.fullmatch(email):
            raise input_error("email", "メールアドレスの形が正しくありません")
        imei = body.get("imei")
        imei = re.sub(r"[\s-]", "", imei) if isinstance(imei, str) else ""
        if imei and not is_valid_imei(imei):
            raise input_error("imei", "IMEIは15桁の数字です。*#06# に電話をかけると表示されます")
        if p["application_no"]:
            return self._application_view(p["application_no"], True)
        taken = len(self.store.latest_photos(aid))
        if 0 < taken < len(PHOTO_SLOTS):
            raise input_error("photos", "写真をすべて撮るか、撮影せずに申し込んでください")
        number, already = self.store.apply(aid, name, email, imei or None)
        return self._application_view(number, already)

    def application(self, token: str | None) -> dict[str, Any]:
        claims, p = self._claims(token)
        if not p["application_no"]:
            raise PrescanError("NOT_APPLIED", "まだ申し込んでいません", 404)
        return self._application_view(p["application_no"], True)

    @staticmethod
    def _application_view(number: str, already: bool) -> dict[str, Any]:
        return {"application_no": number, "already": already}
