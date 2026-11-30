# backend（Python / FastAPI サーバー）

検査PC上で動作し、DB・端末通信（iPhone/Android）・FeliCa・外観検査AI・フロントエンドをつなぐバックエンドサーバーです。

## セットアップ（例）

```bash
cd backend
python -m venv .venv
# Windows PowerShell の場合
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## 起動（開発時）

```bash
uvicorn app.main:app --reload
```

## サブフォルダと担当
- `app/models/`：DBモデル定義（後藤）
- `app/ios/`：iPhone連携 `pymobiledevice3`（諏訪）
- `app/android/`：Android連携 ADB・アプリ通信（田久保）
- `app/felica/`：FeliCaリーダー `pyscard` 連携
- `app/vision/`：外観検査AI画像解析
- `app/routers/`：各画面のAPIエンドポイント
