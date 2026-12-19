"""中古スマートフォン検査・査定システム FastAPI エントリーポイント。"""

from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from .android.db import AndroidInspectionDB
from .android.router import create_android_router
from .prescan.app import create_prescan_app
from .vision.router import create_vision_router

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_PC_DIR = REPO_ROOT / "frontend" / "pc"
FRONTEND_WEB_TEST_DIR = REPO_ROOT / "frontend" / "web-test"

app = FastAPI(
    title="中古スマートフォン検査・査定システム API",
    version="0.3.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 共通DBインスタンスを内部検査・外観検査ルーターで共有
_shared_db = AndroidInspectionDB()
app.include_router(create_android_router(db=_shared_db))
app.include_router(create_vision_router(db=_shared_db))
app.mount("/seller", create_prescan_app(db=_shared_db))

# デモの検査データはサーバープロセス単位で分離し、XAMPPには書き込まない。
demo_dir = TemporaryDirectory(prefix="pc-inspection-demo-")
demo_db = AndroidInspectionDB(Path(demo_dir.name) / "demo.sqlite3")
app.include_router(create_android_router(db=demo_db, demo=True), prefix="/demo")
app.include_router(
    create_vision_router(db=demo_db, storage_dir=Path(demo_dir.name) / "photos", demo=True),
    prefix="/demo",
)


@app.get("/health")
def health_check():
    """サーバー稼働確認用エンドポイント。"""
    return {"status": "ok"}


@app.get("/")
def root_redirect():
    """トップアクセス時はPCホーム（PC-02）へリダイレクト。"""
    return RedirectResponse(url="/pc/index.html")


if FRONTEND_PC_DIR.is_dir():
    app.mount("/pc", StaticFiles(directory=str(FRONTEND_PC_DIR), html=True), name="pc_ui")

if FRONTEND_WEB_TEST_DIR.is_dir():
    app.mount("/web-test", StaticFiles(directory=str(FRONTEND_WEB_TEST_DIR), html=True), name="web_test_ui")
    app.mount("/demo/web-test", StaticFiles(directory=str(FRONTEND_WEB_TEST_DIR), html=True), name="demo_web_test_ui")
