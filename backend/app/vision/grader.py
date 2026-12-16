"""にこスマ基準（A・B・C）に基づく外観自動等級判定エンジン。

スライド55・PC-10準拠：
- 割れ・欠けあり（CRACK >= 1）: C（割れあり警告フラグを立て、販売基準外として検査員へ明示）
- 目立つ傷・へこみなし（不良0件、または極微小な低面積傷1件のみ）: A
- 軽微な傷・へこみ（合計1〜3件、かつ大きな不良なし）: B
- 目立つ傷・へこみ多数（合計4件以上、または大面積の傷・へこみあり）: C
"""

from __future__ import annotations

from typing import Any


def calculate_nicosuma_grade(all_defects: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {"SCRATCH": 0, "DENT": 0, "CRACK": 0}
    large_defects = 0
    total_area = 0.0

    for d in all_defects:
        dt = str(d.get("defect_type", "SCRATCH")).upper()
        if dt in counts:
            counts[dt] += 1
        else:
            counts["SCRATCH"] += 1
        area = float(d.get("width", 0.0)) * float(d.get("height", 0.0))
        total_area += area
        if area >= 0.025:
            large_defects += 1

    total = sum(counts.values())
    has_crack = counts["CRACK"] > 0

    if has_crack:
        grade = "C"
        reason = f"割れ・欠けを検出（割れ {counts['CRACK']}件／傷 {counts['SCRATCH']}件／へこみ {counts['DENT']}件）。にこスマ販売基準外の可能性あり。"
    elif total == 0:
        grade = "A"
        reason = "目立つ傷・へこみ・割れは検出されませんでした（美品基準 A）。"
    elif total == 1 and counts["DENT"] == 0 and total_area < 0.004:
        grade = "A"
        reason = "極微小な擦れのみ検出（目立つ傷なし基準 A）。"
    elif total <= 3 and large_defects == 0 and counts["DENT"] <= 1:
        grade = "B"
        reason = f"軽微な不良 {total}件（傷 {counts['SCRATCH']}・へこみ {counts['DENT']}）を検出（標準基準 B）。"
    else:
        grade = "C"
        reason = f"複数の傷または目立つへこみ {total}件（傷 {counts['SCRATCH']}・へこみ {counts['DENT']}）を検出（C基準）。"

    return {
        "ai_grade": grade,
        "has_crack": has_crack,
        "defect_counts": counts,
        "total_defects": total,
        "reason": reason,
    }
