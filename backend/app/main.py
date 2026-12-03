"""中古スマートフォン検査・査定システム FastAPI エントリーポイント。"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from .android.router import create_android_router

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_PC_DIR = REPO_ROOT / "frontend" / "pc"
FRONTEND_WEB_TEST_DIR = REPO_ROOT / "frontend" / "web-test"

app = FastAPI(
    title="中古スマートフォン検査・査定システム API",
    version="0.2.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Android内部検査ルーターを登録
app.include_router(create_android_router())


@app.get("/health")
def health_check():
    """サーバー稼働確認用エンドポイント。"""
    return {"status": "ok"}


@app.get("/")
def root_redirect():
    """トップアクセス時はPC検査画面（PC-03 検査台）へリダイレクト。"""
    return RedirectResponse(url="/pc/index.html")


if FRONTEND_PC_DIR.is_dir():
    app.mount("/pc", StaticFiles(directory=str(FRONTEND_PC_DIR), html=True), name="pc_ui")

if FRONTEND_WEB_TEST_DIR.is_dir():
    app.mount("/web-test", StaticFiles(directory=str(FRONTEND_WEB_TEST_DIR), html=True), name="web_test_ui")
