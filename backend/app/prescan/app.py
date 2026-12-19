from __future__ import annotations

from pathlib import Path

from starlette.applications import Starlette
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from ..android.db import AndroidInspectionDB
from .handlers import PrescanHandlers
from .service import PrescanService

SELLER_DIR = Path(__file__).resolve().parents[3] / "frontend" / "seller"


def create_prescan_app(db: AndroidInspectionDB | None = None, service: PrescanService | None = None) -> Starlette:
    handlers = PrescanHandlers(service or PrescanService(db=db))
    routes = [Route("/api/prescan" + path, endpoint, methods=[method]) for path, method, endpoint in handlers.routes()]
    routes.append(Mount("/", StaticFiles(directory=str(SELLER_DIR), html=True), name="seller"))
    return Starlette(routes=routes)
