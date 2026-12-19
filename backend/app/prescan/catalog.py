from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

DEFAULT_PRICE_CSV = Path(__file__).resolve().parent / "data" / "buyback_prices_20261217.csv"

SYMPTOMS: list[tuple[str, str]] = [
    ("POWER", "電源が入らない・勝手に切れる"),
    ("WATER", "水に濡れたことがある"),
    ("ACTIVATION_LOCK", "「探す」やGoogleアカウントのロックを外せない"),
    ("DISPLAY", "画面に線・シミ・映らない所がある、タッチが効かない"),
    ("AUDIO", "スピーカーから音が出ない、マイクが使えない"),
    ("CAMERA", "カメラが写らない・ピントが合わない"),
    ("BUTTON", "ボタンが効かない"),
    ("OTHER", "そのほかの不具合がある"),
]
SYMPTOM_CODES = {code for code, _ in SYMPTOMS}

GRADES: dict[str, str] = {
    "A": "傷・割れなし",
    "B": "軽い傷・へこみ",
    "C": "割れ・機能不良など",
}

PHOTO_SLOTS: dict[int, str] = {1: "前面", 2: "背面", 3: "上側面", 4: "下側面", 5: "左側面", 6: "右側面"}
OTHER_TEXT_MAX = 200


class PriceCatalog:
    def __init__(self, csv_path: str | Path | None = None):
        self.path = Path(csv_path or DEFAULT_PRICE_CSV)
        self.series: list[dict[str, Any]] = []
        self.models: dict[str, dict[str, Any]] = {}
        self.by_name: dict[str, str] = {}
        self.fetched_on: str | None = None
        seen_series: set[str] = set()
        with self.path.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if r["series_key"] not in seen_series:
                    seen_series.add(r["series_key"])
                    self.series.append({"key": r["series_key"], "name": r["series_name"], "models": []})
                model = self.models.get(r["model_key"])
                if model is None:
                    model = {"key": r["model_key"], "name": r["model_name"], "series": r["series_key"], "storages": {}}
                    self.models[r["model_key"]] = model
                    self.by_name[r["model_name"]] = r["model_key"]
                    self.series[-1]["models"].append(r["model_key"])
                gb = int(r["storage_gb"])
                model["storages"][gb] = {
                    "label": r["storage"],
                    "A": int(r["price_a_yen"]),
                    "B": int(r["price_b_yen"]),
                    "C": int(r["price_c_yen"]),
                }
                self.fetched_on = r["fetched_on"]

    def public(self) -> dict[str, Any]:
        return {
            "fetched_on": self.fetched_on,
            "series": [
                {
                    "key": s["key"],
                    "name": s["name"],
                    "models": [
                        {
                            "key": k,
                            "name": self.models[k]["name"],
                            "storages": [{"gb": gb, "label": v["label"]} for gb, v in self.models[k]["storages"].items()],
                        }
                        for k in s["models"]
                    ],
                }
                for s in self.series
            ],
            "symptoms": [{"code": c, "label": l} for c, l in SYMPTOMS],
            "grades": GRADES,
            "photo_slots": PHOTO_SLOTS,
        }

    def find(self, model_key: str, storage_gb: int) -> tuple[dict[str, Any], dict[str, Any]] | None:
        model = self.models.get(model_key)
        if not model or storage_gb not in model["storages"]:
            return None
        return model, model["storages"][storage_gb]

    def prices_by_name(self, model_name: str, storage_gb: int) -> dict[str, int] | None:
        key = self.by_name.get(model_name)
        found = self.find(key, storage_gb) if key else None
        if not found:
            return None
        row = found[1]
        return {"A": row["A"], "B": row["B"], "C": row["C"]}
