"""Android内部検査システムで使用する定数定義。

DB設計書（E001〜E020, R01〜R14）およびスライドの検査項目区分（Android 25項目＋FeliCa）に準拠。
"""

from __future__ import annotations

STORAGE_SIZES_GB = (16, 32, 64, 128, 256, 512, 1024, 2048)

# 工程コード（E012 stage_runs / E015 station_connections）
STAGE_RECEPTION = "RECEPTION"
STAGE_LOCK_CHECK = "LOCK_CHECK"
STAGE_RESET = "RESET"
STAGE_INTERNAL = "INTERNAL"
STAGE_FUNCTION_TEST = "FUNCTION_TEST"
STAGE_NFC_FELICA = "NFC_FELICA"
STAGE_APPEARANCE = "APPEARANCE"
STAGE_DECISION = "DECISION"

STAGE_LABELS = {
    STAGE_RECEPTION: "受付",
    STAGE_LOCK_CHECK: "ロック",
    STAGE_RESET: "初期化",
    STAGE_INTERNAL: "内部検査",
    STAGE_FUNCTION_TEST: "動作テスト",
    STAGE_NFC_FELICA: "NFC",
    STAGE_APPEARANCE: "外観",
    STAGE_DECISION: "判定",
}

# ロック分岐（E005 inspections.lock_route）
LOCK_ROUTE_RESET = "RESET_AND_INSPECT"
LOCK_ROUTE_UNLOCK_REQUEST = "UNLOCK_REQUEST"
LOCK_ROUTE_DEFECTIVE = "DEFECTIVE"

# 検査結果の取得方法（E006 inspection_results.source, R07）
SOURCE_AUTO = "AUTO"
SOURCE_WEB = "WEB"
SOURCE_MANUAL = "MANUAL"

# 検査結果の値（E006 inspection_results.result, R07）
RESULT_PASS = "PASS"
RESULT_FAIL = "FAIL"
RESULT_UNKNOWN = "UNKNOWN"
RESULT_NA = "NA"

VALID_RESULTS = {RESULT_PASS, RESULT_FAIL, RESULT_UNKNOWN, RESULT_NA}
VALID_SOURCES = {SOURCE_AUTO, SOURCE_WEB, SOURCE_MANUAL}

# 想定クライアント（にこスマ）27項目＋FeliCaのAndroid向け定義
# category: AUTO (自動11), WEB (Web半自動), MANUAL (手動案内確認), FELICA (追加), NA (Android対象外2)
ANDROID_INSPECTION_ITEMS: dict[str, dict[str, str]] = {
    # --- 自動（操作なしで判定：11個） ---
    "BATTERY": {"label": "バッテリー", "category": "AUTO", "group": "device"},
    "JAILBREAK_ROOT": {"label": "改造（root化）", "category": "AUTO", "group": "security"},
    "TECH_COMPLIANCE": {"label": "技術適格（技適）", "category": "AUTO", "group": "security"},
    "ACTIVATION_LOCK": {"label": "アクティベーションロック（Google）", "category": "AUTO", "group": "security"},
    "CELLULAR_4G_LTE": {"label": "4G/LTE", "category": "AUTO", "group": "auto_test"},
    "WIFI": {"label": "Wi-Fi", "category": "AUTO", "group": "auto_test"},
    "BLUETOOTH": {"label": "Bluetooth", "category": "AUTO", "group": "auto_test"},
    "SIM_RECOGNITION": {"label": "SIM認識", "category": "AUTO", "group": "auto_test"},
    "SPEAKER": {"label": "スピーカー", "category": "AUTO", "group": "auto_test"},
    "MICROPHONE": {"label": "マイク", "category": "AUTO", "group": "auto_test"},
    "CONNECTOR": {"label": "充電端子（コネクター）", "category": "AUTO", "group": "auto_test"},
    # --- 追加のセキュリティ自動確認（PC-07表示用） ---
    "MDM": {"label": "MDM（遠隔管理）", "category": "AUTO", "group": "security"},
    "SIM_LOCK": {"label": "SIMロック", "category": "AUTO", "group": "security"},
    # --- 半自動：Web検査ページで確認 ---
    "DISPLAY_UNIFORMITY": {"label": "画面の色むら（バックライト）", "category": "WEB", "group": "web_test"},
    "LCD_CRACK": {"label": "画面割れおよびLCD", "category": "WEB", "group": "web_test"},
    "TOUCHSCREEN": {"label": "タッチスクリーン", "category": "WEB", "group": "web_test"},
    "CAMERA_REAR": {"label": "カメラ（背面）", "category": "WEB", "group": "web_test"},
    "CAMERA_FRONT": {"label": "フロントカメラ", "category": "WEB", "group": "web_test"},
    "FLASH": {"label": "フラッシュ（ライト）", "category": "WEB", "group": "web_test"},
    # --- 半自動：PC-08 手動案内で確認 ---
    "POWER_BUTTON": {"label": "電源ボタン", "category": "MANUAL", "group": "manual_test"},
    "VOLUME_BUTTON": {"label": "音量ボタン", "category": "MANUAL", "group": "manual_test"},
    "HOME_BUTTON": {"label": "ホームボタン※", "category": "MANUAL", "group": "manual_test"},
    "VIBRATION": {"label": "バイブレーション", "category": "MANUAL", "group": "manual_test"},
    "PROXIMITY_SENSOR": {"label": "近接センサー", "category": "MANUAL", "group": "manual_test"},
    "EARPHONE": {"label": "イヤホン※", "category": "MANUAL", "group": "manual_test"},
    "RECEIVER": {"label": "レシーバー", "category": "MANUAL", "group": "manual_test"},
    # --- Android対象外（2個） ---
    "SILENT_SWITCH": {"label": "サイレントスイッチ", "category": "NA", "group": "na"},
    "FORCE_TOUCH": {"label": "3Dタッチ", "category": "NA", "group": "na"},
    # --- NFC / FeliCa（PC-09） ---
    "NFC_TAG": {"label": "NFCタグ", "category": "WEB", "group": "nfc_felica"},
    "FELICA": {"label": "FeliCa（おサイフケータイ）", "category": "FELICA", "group": "nfc_felica"},
    # --- 外観（PC-10・別担当だが参照用コード定義） ---
    "APPEARANCE": {"label": "外観", "category": "VISION", "group": "appearance"},
}

MANUAL_TEST_ITEM_CODES = [
    "POWER_BUTTON",
    "VOLUME_BUTTON",
    "HOME_BUTTON",
    "VIBRATION",
    "PROXIMITY_SENSOR",
    "EARPHONE",
    "RECEIVER",
    "BLUETOOTH",
]
