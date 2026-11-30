# db（データベース定義・SQL）

**担当：後藤**

PostgreSQL / SQLite 用のテーブル定義SQL、マイグレーションスクリプト、テスト用シードデータなどを配置するフォルダです。

## 設計書準拠対象エンティティ（18テーブル）
- `E001`: `accounts`（アカウント）
- `E002`: `pre_appraisals`（仮査定）
- `E003`: `applications`（買取申込）
- `E004`: `received_devices`（受付端末）
- `E005`: `inspections`（検査）
- `E006`: `inspection_results`（検査項目結果）
- `E007`: `photos`（撮影画像）
- `E008`: `defects`（傷検出）
- `E009`: `restriction_checks`（利用制限照会）
- `E011`: `inventory`（在庫・最終判定）
- `E012`: `stage_runs`（工程別作業時間）
- `E013`: `wipe_events`（消去記録）
- `E014`: `audit_logs`（操作履歴）
- `E015`: `station_connections`（検査台接続）
- `E016`: `web_sessions`（Web検査セッション）
- `E017`: `inventory_events`（在庫状態変更履歴）
- `E019`: `unlock_requests`（解除依頼）
- `E020`: `reset_jobs`（初期化ジョブ）

> 制約・処理ルール `R01`〜`R14`（複合FK、排他CHECK制約、ユニーク制約など）もこのフォルダの定義および `backend/app/models/` に反映します。
