# backend/app/android（Android 内部検査・ADB制御）

**担当：田久保**

ADB（Android Debug Bridge）を用いて、Android端末から以下を取得・制御するPython側処理を配置します。

- 機種・容量・IMEI・シリアル番号・OSバージョン
- ロック状態（Googleアカウント / アクティベーションロック、MDM、SIMロック、root化確認）
- 通信・基本機能（Wi-Fi、Bluetooth、SIM認識、充電端子、4G/LTE）
- `android-app/`（Kotlin検査アプリ）の自動インストール・結果取得
- 初期化・おサイフケータイ対応可否の判別
