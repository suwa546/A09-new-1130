# backend/app/prescan（事前スキャン A1〜A4）

売り手の事前スキャン（SC-01〜SC-16）。`app/main.py` で `/seller` にまとめて載せている（画面は `frontend/seller`、APIは `/seller/api/prescan/...`）。
DBは内部検査・外観検査と同じ `AndroidInspectionDB` を使うので、申し込んだものは PC-04 の申込検索にそのまま出る。

## 開き方

```powershell
cd backend
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

- PCで開く：`http://127.0.0.1:8000/seller/`
- スマホで開く：同じWi-Fiにつないで `http://（PCのIPアドレス）:8000/seller/`
- PC-04 で申込番号を検索すると、事前スキャンの申込が出る

## DBへの書き込み

| | XAMPP MariaDB（`DATABASE_URL` あり） | 開発用 SQLite（なし） |
| :--- | :--- | :--- |
| 仮査定 | `device_cases` に `DRAFT` で作り、`appraisal_*` に機種・容量・色・等級・金額 | `pre_appraisals` |
| 申込 | 同じ行を `APPLIED` にし、`application_no`・氏名・メール・IMEI・日時 | `applications` |
| 写真 | `photos`（`purpose='APPRAISAL'`、`case_id`） | `photos`（`appraisal_id`） |
| 症状 | `appraisal_symptoms`（`case_id`） | `appraisal_symptoms`（`appraisal_id`） |
| 割れの検出 | `photos.defects`（JSON） | `defects` |

- 写真の状態は外観検査と同じ。暗い・ぶれは `RETAKE_NEEDED`、使える写真は `ACCEPTED`。同じ面を撮り直すと前の `ACCEPTED` は `SUPERSEDED` になる（R06）
- 判定の状態は `PENDING` → `SUCCEEDED`。前面・背面で端末が見つからないときは `FAILED`
- 割れの保存は `AndroidInspectionDB.save_photo_defects` を使う
- `appraisal_symptoms` は11テーブルとは別の追加の表。サーバー起動時になければ自動で作る（MariaDB用のDDLは `db/mysql/prescan_symptoms.sql`）。1行＝1つの症状で、「そのほかの不具合がある」だけ `detail` に内容が入る
- 受付で申込を後からひも付けると、写真と一緒に症状も受付側の案件へ移る（`link_application_to_device` に1行追加）
- PC-04 の申込検索には「事前スキャン」の列があり、事前スキャン用の写真が1枚以上あれば「あり」、0枚なら「なし」と出る（`search_applications` が `prescan_photo_count` を返す）

## 決まり

- 等級：検品システムの外観判定（`app/vision/grader.py`）に合わせ、割れがあれば C。症状を1つでも選んだときも C。どちらもなければ A。事前スキャンは傷・へこみを見ないので B は出ない
- 仮査定額：`data/buyback_prices_20261217.csv`（2026-12-17時点、384機種・569行）の 機種×容量×等級（A・B・C列をそのまま等級の金額として使う）
- 判定できない：前面か背面で端末が見つからない（ERR-13）。等級・金額は空のまま申し込める
- 事前スキャンなし（情報入力のみ）：SC-03 か SC-06（1枚も撮っていないとき）で「撮影せずに申し込む」を選ぶと、SC-04・SC-05 のあと SC-12 に進む。写真0枚のまま申し込め、DBの列は増やさない（写真が0枚＝事前スキャンなし）。症状を選んでいれば等級 C と金額を出し、なければ等級・金額は空
- 写真は 0枚（撮影なし）か 6面すべて のときだけ申し込める。途中まで撮ったときは撮りきるよう求める
- 署名トークン：仮査定から7日。ヘッダー `X-Prescan-Token` で送り、URLには出さない。期限切れ・改ざんは ERR-17
- 申込番号：`A` ＋ 9桁の連番 ＋ 1桁のチェック数字（IMEIと同じ計算）。連番は MariaDB では案件ID、SQLite では申込ID。QRコードは使わず、受付（PC-04）は申込番号だけで探す
- 1つの仮査定から申し込めるのは1回。2回目は同じ申込番号を返す。申込のあとは写真を変えられない

## API（`/seller` の下）

| メソッド | パス | 内容 |
| :--- | :--- | :--- |
| GET | `/api/prescan/catalog` | シリーズ・機種・容量・症状・等級の一覧 |
| POST | `/api/prescan/appraisals` | 仮査定を作り、署名トークンを返す |
| GET | `/api/prescan/appraisal` | 今の仮査定 |
| POST | `/api/prescan/photos?slot=1〜6` | 写真を1枚送る（本文はJPEG） |
| POST | `/api/prescan/analyze` | 6面を判定し、等級と仮査定額を入れる |
| POST | `/api/prescan/applications` | 申し込む |
| GET | `/api/prescan/application` | 申込番号 |

## ファイル

| ファイル | 内容 |
| :--- | :--- |
| `app.py` | `/seller` に載せるアプリ（API＋画面） |
| `handlers.py` | API |
| `service.py` | 仮査定・写真・判定・申込の処理 |
| `store.py` | DBの読み書き（MariaDB と SQLite の両方） |
| `photo_check.py` | 写真の明るさ・ぶれ、端末の位置、割れの検出（OpenCV） |
| `catalog.py` | 買取額の表と、症状・等級・撮影面 |
| `signing.py` | 署名トークン |
| `appno.py` | 申込番号とIMEIのチェック数字 |

起動すると `backend/prescan_secret.key`（トークンの鍵）と `backend/storage/prescan/`（写真）ができる。どちらもGitには入らない。

## テスト

```powershell
python -m pytest backend/tests/test_prescan_flow.py
```

## まだのこと

- PC-04 の画面には、まだ症状を出していない（DBには入っている）
- 割れの検出は作った画像で調整した画像処理。売り手が手で撮った写真向けで、外観検査（`app/vision`）の検出とは別
