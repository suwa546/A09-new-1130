# XAMPP MariaDB 10.4

11テーブル設計書（2026-12-09版）に対応する。論理項目は126、主キーは各表に1本、外部キーは計10本。日時はUTCの DATETIME(6)、傷検出配列は MariaDB の JSON を使う。採用画像・検査台の接続枠・初期化ジョブの条件付き一意制約には不可視生成列を使う。

XAMPP Control Panel で MySQL を起動し、プロジェクトのルートから空のDBに取り込む。

```powershell
C:\xampp\mysql\bin\mysql.exe -u root -e "CREATE DATABASE smartphone_inspection CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
C:\xampp\mysql\bin\mysql.exe -u root --default-character-set=utf8mb4 --abort-source-on-error smartphone_inspection -e "source db/mysql/schema.sql"
python scripts/validate_mysql_schema.py
```

プロジェクト直下に `.env` がなければ、PowerShell で `Copy-Item .env.example .env` を実行する。既存の `.env` がある場合は `DATABASE_URL` の設定を確認する。

MariaDB版の初期状態では従業員も案件も0件。受付には有効な管理者アカウントが必要。開発用SQLiteは従来のスキーマを使用する。
