# android-app（Android 内部検査用 Kotlin アプリ）

**担当：田久保**

検査PC（`backend/app/android/adb_client.py`）からADB経由でAndroid端末に自動インストールし、ADBコマンド単体では取得・判定できない内部検査を実行するためのKotlinアプリです。

## 主な機能
- **バッテリー詳細取得**（`BatteryInspector.kt`）：Android 14+ `EXTRA_CYCLE_COUNT`・sysfsフォールバックによる最大容量率／充放電回数・健康状態取得
- **スピーカー・マイク自動判定**（`AudioLoopbackInspector.kt`）：1000Hzテストトーン再生＋同時録音＋Goertzel周波数解析によるSNR自動判定
- **端末基本・おサイフケータイ対応判別**（`DeviceInfoInspector.kt`）
- **検査PCへの結果連携**（`ResultReporter.kt`）：
  1. `/sdcard/Android/data/jp.belong.inspection/files/inspection_result.json` へ出力（ADB経由でPCから直接取得）
  2. `adb reverse tcp:8000 tcp:8000` 経由で `POST /api/android/inspections/{id}/app-result` へ送信

## ビルド手順（Android Studio）
1. Android Studio で `android-app` フォルダを開く
2. **Build > Build Bundle(s) / APK(s) > Build APK(s)** を実行
3. 生成された `app/build/outputs/apk/debug/app-debug.apk` をそのまま置いておくと、PC側バックエンドが自動で検出し `adb install -r -g` で端末にインストールして起動します。
