"""外観検査の12撮影スロット定義（スライド59・PC-10・PC-21準拠）。

6面（前面・背面・上・下・左・右） × 2照明（上からの光・横からの低い光）＝ 12枚。
"""

from __future__ import annotations

FACES = [
    {"code": "FRONT", "label": "前面", "placement": "平らに置く"},
    {"code": "BACK", "label": "背面", "placement": "裏返す"},
    {"code": "TOP", "label": "上", "placement": "溝に立てる"},
    {"code": "BOTTOM", "label": "下", "placement": "溝に立てる"},
    {"code": "LEFT", "label": "左", "placement": "溝に立てる"},
    {"code": "RIGHT", "label": "右", "placement": "溝に立てる"},
]

LIGHTS = [
    {"code": "TOP", "label": "上からの光"},
    {"code": "SIDE", "label": "横からの低い光"},
]

# スライド59の表と同じ番号付け（1・2 前面、3・4 背面、5・6 上、7・8 下、9・10 左、11・12 右）
SLOT_DEFINITIONS: dict[int, dict[str, str | int]] = {}
_slot = 1
for _face in FACES:
    for _light in LIGHTS:
        SLOT_DEFINITIONS[_slot] = {
            "slot_no": _slot,
            "face_code": _face["code"],
            "face_label": _face["label"],
            "light_code": _light["code"],
            "light_label": _light["label"],
            "placement": _face["placement"],
            "display_name": f"{_face['label']}（{_light['label']}）",
        }
        _slot += 1

DEFECT_TYPE_LABELS = {
    "SCRATCH": "傷",
    "DENT": "へこみ",
    "CRACK": "割れ",
}
