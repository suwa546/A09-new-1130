from __future__ import annotations

import base64
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.android.db import AndroidInspectionDB
from app.prescan.appno import is_valid_application_no, is_valid_imei, make_application_no
from app.prescan.catalog import PriceCatalog
from app.prescan.errors import PrescanError
from app.prescan.service import PrescanService
from app.prescan.signing import TokenSigner


def _rounded(img, x, y, w, h, r, color):
    cv2.rectangle(img, (x + r, y), (x + w - r, y + h), color, -1, cv2.LINE_AA)
    cv2.rectangle(img, (x, y + r), (x + w, y + h - r), color, -1, cv2.LINE_AA)
    for cx, cy in ((x + r, y + r), (x + w - r, y + r), (x + r, y + h - r), (x + w - r, y + h - r)):
        cv2.circle(img, (cx, cy), r, color, -1, cv2.LINE_AA)


def photo(side="front", crack=False, dark=False, device=True, seed=0) -> bytes:
    rng = np.random.default_rng(seed)
    h, w = 1600, 1200
    img = np.full((h, w, 3), 200, np.uint8)
    if device:
        if side in ("front", "back"):
            pw, ph = 560, 1150
        else:
            pw, ph = 900, 110
        x, y = (w - pw) // 2, (h - ph) // 2
        _rounded(img, x, y, pw, ph, min(70, ph // 3), (35, 35, 40))
        if side == "front":
            cv2.rectangle(img, (x + 22, y + 22), (x + pw - 22, y + ph - 22), (12, 12, 14), -1)
        if side == "back":
            for cx, cy in ((x + 100, y + 100), (x + 100, y + 200), (x + 200, y + 150)):
                cv2.circle(img, (cx, cy), 38, (90, 90, 90), 3, cv2.LINE_AA)
        if crack:
            cx, cy = x + pw // 2, y + ph // 2
            for _ in range(8):
                ang = rng.uniform(0, 2 * np.pi)
                px, py = cx, cy
                for _ in range(6):
                    ang += rng.normal(0, 0.35)
                    nx = int(np.clip(px + 45 * np.cos(ang), x + 30, x + pw - 30))
                    ny = int(np.clip(py + 45 * np.sin(ang), y + 30, y + ph - 30))
                    cv2.line(img, (px, py), (nx, ny), (200, 200, 205), 2, cv2.LINE_AA)
                    px, py = nx, ny
    img = np.clip(img.astype(np.int16) + rng.normal(0, 4, img.shape).astype(np.int16), 0, 255).astype(np.uint8)
    if dark:
        img = (img * 0.12).astype(np.uint8)
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()


SIDES = {1: "front", 2: "back", 3: "top", 4: "bottom", 5: "left", 6: "right"}


@pytest.fixture()
def svc(tmp_path: Path) -> PrescanService:
    return PrescanService(
        db=AndroidInspectionDB(db_path=tmp_path / "prescan.sqlite3"),
        catalog=PriceCatalog(),
        signer=TokenSigner(b"test-secret-0123456789abcdef"),
        storage_dir=tmp_path / "storage",
    )


def new_appraisal(svc: PrescanService, symptoms=None) -> str:
    res = svc.create_appraisal(
        {"model_key": "iphone-16", "storage_gb": 128, "color": "ブラック", "symptoms": symptoms or []}
    )
    return res["token"]


def take_all(svc: PrescanService, token: str, **front) -> None:
    for slot, side in SIDES.items():
        kw = front if slot == 1 else {}
        svc.save_photo(token, slot, photo(side, seed=slot, **kw))


def test_application_no_and_imei():
    assert make_application_no(2) == "A0000000026"
    assert is_valid_application_no("A0000000026")
    assert not is_valid_application_no("A0000000027")
    assert not is_valid_application_no("A000000002")
    assert is_valid_imei("490154203237518")
    assert not is_valid_imei("490154203237519")


def test_price_catalog():
    c = PriceCatalog()
    assert len(c.series) == 26
    assert len(c.models) == 384
    assert sum(len(m["storages"]) for m in c.models.values()) == 569
    assert c.prices_by_name("iPhone 16", 128) == {"A": 71000, "B": 19500, "C": 6700}


def test_token_rejects_tampered_forged_and_expired(svc):
    token = new_appraisal(svc)
    other = new_appraisal(svc)
    body, sig = token.split(".")
    payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    payload["a"] = svc.signer.verify(other)["a"]
    forged = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode() + "." + sig
    for bad in (forged, token[:-3] + "abc", "", None):
        with pytest.raises(PrescanError) as e:
            svc.get_state(bad)
        assert e.value.code == "ERR-17"
    later = datetime.now(timezone.utc) + timedelta(days=7, minutes=1)
    with pytest.raises(PrescanError) as e:
        svc.signer.verify(token, now=later)
    assert e.value.code == "ERR-17"


def test_crack_gives_grade_c_and_pc04_finds_application(svc):
    token = new_appraisal(svc)
    take_all(svc, token, crack=True)
    res = svc.analyze(token)
    assert res["result"] == "DONE"
    assert res["appraisal"]["grade"] == "C"
    assert res["appraisal"]["amount_yen"] == 6700
    assert res["appraisal"]["crack_count"] >= 1
    app = svc.apply(token, {"name": "文教三郎", "email": "saburo@example.com", "imei": "490154203237518"})
    number = app["application_no"]
    assert is_valid_application_no(number)
    assert app["already"] is False
    assert set(app) == {"application_no", "already"}
    rows = svc.store.db.search_applications(application_no=number)
    assert len(rows) == 1
    assert rows[0]["grade"] == "C" and rows[0]["amount_yen"] == 6700
    assert rows[0]["model_name"] == "iPhone 16" and rows[0]["capacity_gb"] == 128
    assert rows[0]["declared_imei"] == "490154203237518" and rows[0]["already_received"] == 0
    assert rows[0]["prescan_photo_count"] >= 6
    again = svc.apply(token, {"name": "別の人", "email": "x@example.com"})
    assert again["application_no"] == number and again["already"] is True
    with pytest.raises(PrescanError) as e:
        svc.save_photo(token, 1, photo())
    assert e.value.code == "APPLIED"


def test_no_crack_gives_grade_a(svc):
    token = new_appraisal(svc)
    take_all(svc, token)
    res = svc.analyze(token)
    assert res["appraisal"]["grade"] == "A"
    assert res["appraisal"]["amount_yen"] == 71000


def test_symptom_gives_grade_c(svc):
    token = new_appraisal(svc, ["CAMERA"])
    take_all(svc, token)
    res = svc.analyze(token)
    assert res["appraisal"]["grade"] == "C"
    assert res["appraisal"]["amount_yen"] == 6700


def test_dark_photo_asks_retake_then_passes(svc):
    token = new_appraisal(svc)
    take_all(svc, token, dark=True)
    res = svc.analyze(token)
    assert res["result"] == "RETAKE"
    assert [r["slot"] for r in res["retake"]] == [1]
    svc.save_photo(token, 1, photo("front", seed=9))
    assert svc.analyze(token)["result"] == "DONE"


def test_no_device_is_unjudgeable_but_can_still_apply(svc):
    token = new_appraisal(svc)
    take_all(svc, token, device=False)
    res = svc.analyze(token)
    assert res["result"] == "UNJUDGEABLE"
    assert res["faces"] == ["前面"]
    state = svc.get_state(token)
    assert state["grade"] is None and state["amount_yen"] is None
    app = svc.apply(token, {"name": "文教四郎", "email": "shiro@example.com"})
    assert is_valid_application_no(app["application_no"])


def test_input_errors(svc):
    with pytest.raises(PrescanError) as e:
        svc.create_appraisal({"model_key": "iphone-16", "storage_gb": 128, "color": " "})
    assert (e.value.code, e.value.field) == ("ERR-16", "color")
    with pytest.raises(PrescanError) as e:
        svc.create_appraisal({"model_key": "iphone-16", "storage_gb": 64, "color": "黒"})
    assert e.value.field == "storage"
    token = new_appraisal(svc)
    svc.save_photo(token, 1, photo("front", seed=1))
    with pytest.raises(PrescanError) as e:
        svc.apply(token, {"name": "文教", "email": "a@b.c"})
    assert e.value.field == "photos"
    take_all(svc, token)
    for body, field in (
        ({"name": "", "email": "a@example.com"}, "name"),
        ({"name": "文教", "email": "abc"}, "email"),
        ({"name": "文教", "email": "a@example.com", "imei": "12345"}, "imei"),
    ):
        with pytest.raises(PrescanError) as e:
            svc.apply(token, body)
        assert (e.value.code, e.value.field) == ("ERR-16", field)
    with pytest.raises(PrescanError) as e:
        svc.analyze(new_appraisal(svc))
    assert e.value.field == "photos"


def test_other_symptom_needs_detail_and_shows_it(svc):
    body = {"model_key": "iphone-16", "storage_gb": 128, "color": "白", "symptoms": ["OTHER"]}
    with pytest.raises(PrescanError) as e:
        svc.create_appraisal({**body, "other_text": "  "})
    assert (e.value.code, e.value.field) == ("ERR-16", "other")
    with pytest.raises(PrescanError) as e:
        svc.create_appraisal({**body, "other_text": "あ" * 201})
    assert e.value.field == "other"
    token = svc.create_appraisal({**body, "other_text": "充電ケーブルを\nさしても充電されない"})["token"]
    state = svc.get_state(token)
    assert state["symptoms"] == ["そのほかの不具合がある（充電ケーブルを さしても充電されない）"]
    assert state["symptom_codes"] == ["OTHER"] and state["other_text"] == "充電ケーブルを さしても充電されない"
    take_all(svc, token)
    assert svc.analyze(token)["appraisal"]["grade"] == "C"
    plain = svc.create_appraisal({**body, "symptoms": [], "other_text": "無視される"})["token"]
    assert svc.get_state(plain)["other_text"] == ""


def test_photo_face_names(svc):
    token = new_appraisal(svc)
    names = [p["name"] for p in svc.get_state(token)["photos"].values()]
    assert names == ["前面", "背面", "上側面", "下側面", "左側面", "右側面"]


def test_photo_rows_follow_r06(svc):
    token = new_appraisal(svc)
    take_all(svc, token, dark=True)
    svc.save_photo(token, 1, photo("front", seed=9))
    svc.save_photo(token, 1, photo("front", seed=10))
    aid = svc.signer.verify(token)["a"]
    with svc.store.db.connect() as conn:
        rows = conn.execute(
            "SELECT attempt_no, quality_status FROM photos WHERE appraisal_id = ? AND slot_no = 1 ORDER BY attempt_no", (aid,)
        ).fetchall()
    assert [(r["attempt_no"], r["quality_status"]) for r in rows] == [(1, "RETAKE_NEEDED"), (2, "SUPERSEDED"), (3, "ACCEPTED")]
    assert svc.analyze(token)["result"] == "DONE"
    with svc.store.db.connect() as conn:
        statuses = {r["analysis_status"] for r in conn.execute(
            "SELECT analysis_status FROM photos WHERE appraisal_id = ? AND quality_status = 'ACCEPTED'", (aid,)
        ).fetchall()}
    assert statuses == {"SUCCEEDED"}


def test_symptoms_are_saved_in_db(svc):
    body = {"model_key": "iphone-16", "storage_gb": 128, "color": "白", "symptoms": ["OTHER", "CAMERA"], "other_text": "充電されない"}
    token = svc.create_appraisal(body)["token"]
    aid = svc.signer.verify(token)["a"]
    with svc.store.db.connect() as conn:
        rows = conn.execute(
            "SELECT symptom_code, detail FROM appraisal_symptoms WHERE appraisal_id = ? ORDER BY symptom_code", (aid,)
        ).fetchall()
    assert [(r["symptom_code"], r["detail"]) for r in rows] == [("CAMERA", None), ("OTHER", "充電されない")]
    payload = token.split(".")[0]
    assert json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).keys() == {"a", "e", "n"}
    assert svc.get_state(token)["symptoms"] == ["カメラが写らない・ピントが合わない", "そのほかの不具合がある（充電されない）"]
    plain = svc.create_appraisal({**body, "symptoms": []})["token"]
    with svc.store.db.connect() as conn:
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM appraisal_symptoms WHERE appraisal_id = ?", (svc.signer.verify(plain)["a"],)
        ).fetchone()["n"]
    assert n == 0


def test_apply_without_scan(svc):
    token = new_appraisal(svc)
    state = svc.get_state(token)
    assert state["photo_count"] == 0 and state["grade"] is None and state["amount_yen"] is None
    number = svc.apply(token, {"name": "文教七郎", "email": "nana@example.com"})["application_no"]
    assert is_valid_application_no(number)
    rows = svc.store.db.search_applications(application_no=number)
    assert len(rows) == 1 and rows[0]["grade"] is None and rows[0]["amount_yen"] is None
    assert rows[0]["model_name"] == "iPhone 16" and rows[0]["prescan_photo_count"] == 0
    assert svc.store.latest_photos(svc.signer.verify(token)["a"]) == {}


def test_symptoms_give_c_without_scan_and_keep_it(svc):
    token = new_appraisal(svc, ["WATER"])
    state = svc.get_state(token)
    assert (state["grade"], state["amount_yen"], state["photo_count"]) == ("C", 6700, 0)
    svc.save_photo(token, 1, photo("front", seed=1))
    assert svc.get_state(token)["grade"] == "C"
    take_all(svc, token)
    assert svc.analyze(token)["appraisal"]["grade"] == "C"
    plain = new_appraisal(svc)
    take_all(svc, plain)
    assert svc.analyze(plain)["appraisal"]["grade"] == "A"
    svc.save_photo(plain, 2, photo("back", seed=5))
    assert svc.get_state(plain)["grade"] is None
