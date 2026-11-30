# 中古スマートフォン検査・査定システム (A09-new-1130)

中古スマートフォンの検品センター向け、内部検査・外観検査・在庫管理支援システムの開発リポジトリです。

## フォルダ構成と担当

他の人のファイルを触ってGitのコンフリクトが起きないよう、役割ごとにフォルダを分けています。**原則として自分の担当フォルダ内で作業してください。**

| フォルダ | 内容 | 主な担当 |
| :--- | :--- | :--- |
| `db/` | SQLスキーマ・マイグレーション・初期データ定義 | 後藤 |
| `backend/` | Python (FastAPI) サーバー本体 | 全員（下記サブフォルダで分担） |
| `backend/app/models/` | DBモデル定義 (`E001`〜`E020`) | 後藤 |
| `backend/app/ios/` | iPhone接続・情報取得・初期化 (`pymobiledevice3`) | 諏訪 |
| `backend/app/android/` | Android接続・ADB制御・アプリ連携 | 田久保 |
| `backend/app/felica/` | FeliCaリーダー (`PaSoRi RC-S300` / `pyscard`) 連携 | 担当 |
| `backend/app/vision/` | 外観検査AI (PyTorch / ONNX Runtime / OpenCV) | 担当 |
| `backend/app/routers/` | 各画面向けのFastAPIルーター | 担当 |
| `android-app/` | Android内部検査用 Kotlinアプリ | 田久保 |
| `frontend/pc/` | 検査員・管理者用PC画面 (`PC-01`〜`PC-21`) | 担当 |
| `frontend/web-test/` | 検査端末側 Web検査ページ (`WP-01`〜`WP-05`) | 担当 |
| `frontend/seller/` | 売り手向け事前スキャン画面 (`SC-01`〜`SC-16`) | 担当 |
| `docs/` | 設計書・ER図・画面遷移図・仕様書 | 全員 |
| `scripts/` | 動作確認用・検証用スクリプト | 全員 |

> ※ ルート直下にある `v1_check.py` / `v7_check.py` は既存の技術検証用スクリプトです。

---

## Gitの運用ルール（初心者向け最低限ルール）

1. **`main` ブランチに直接プッシュしない**
   - 作業を始める前に、自分の個人ブランチ（または機能ブランチ）を作成します。
   - 例: `feature/takubo-android`, `feature/suwa-ios`, `feature/goto-db`
2. **作業開始前に最新の `main` を取り込む**
   ```bash
   git checkout main
   git pull origin main
   git checkout -b feature/自分の名前-機能名
   ```
3. **こまめにコミット＆プッシュし、区切りがついたら Pull Request を出す**
   - 自分の担当フォルダだけを編集していれば、マージ時のコンフリクトはほぼ起きません。
   - `.env` や仮想環境 (`venv/`)、ビルド生成物は `.gitignore` で除外されるようにしてあります。
