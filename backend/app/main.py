from fastapi import FastAPI

app = FastAPI(
    title="中古スマートフォン検査・査定システム API",
    version="0.1.0",
)


@app.get("/health")
def health_check():
    """サーバー稼働確認用エンドポイント。"""
    return {"status": "ok"}
