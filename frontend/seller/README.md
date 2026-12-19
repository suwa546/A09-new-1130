# frontend/seller（売り手向け事前スキャン画面）

顧客が発送前に自分のスマホから外観を簡易スキャンして仮査定を行う画面 `SC-01`〜`SC-16` を配置します（ログイン不要）。

- `index.html`・`seller.js`・`seller.css`。見た目は Web検査ページ（`frontend/web-test`）と同じ色・部品
- サーバーを起動して `http://127.0.0.1:8000/seller/` で開く（スマホは `--host 0.0.0.0` で起動し、PCのIPアドレスで開く）
- APIは同じ場所の `api/prescan/...` を呼ぶ。中身は `backend/app/prescan/README.md`
