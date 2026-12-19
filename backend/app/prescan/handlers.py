from __future__ import annotations

from typing import Any, Awaitable, Callable

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from .errors import PrescanError, input_error
from .service import PrescanService

TOKEN_HEADER = "x-prescan-token"
MAX_PHOTO_BYTES = 10 * 1024 * 1024
NO_STORE = {"Cache-Control": "no-store"}


class PrescanHandlers:
    def __init__(self, service: PrescanService):
        self.service = service

    def routes(self) -> list[tuple[str, str, Callable[..., Any]]]:
        return [
            ("/catalog", "GET", self.catalog),
            ("/appraisals", "POST", self.create_appraisal),
            ("/appraisal", "GET", self.appraisal),
            ("/photos", "POST", self.upload_photo),
            ("/analyze", "POST", self.analyze),
            ("/applications", "POST", self.apply),
            ("/application", "GET", self.application),
        ]

    @staticmethod
    async def _respond(work: Callable[[], Awaitable[dict[str, Any]]]) -> JSONResponse:
        try:
            return JSONResponse(await work(), headers=NO_STORE)
        except PrescanError as exc:
            return JSONResponse({"detail": exc.to_dict()}, status_code=exc.status_code, headers=NO_STORE)

    @staticmethod
    async def _json(request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
        except ValueError:
            raise input_error("body", "送った内容を読み取れませんでした") from None
        if not isinstance(body, dict):
            raise input_error("body", "送った内容を読み取れませんでした")
        return body

    @staticmethod
    def _token(request: Request):
        return request.headers.get(TOKEN_HEADER)

    async def catalog(self, request: Request):
        async def work():
            return self.service.catalog_public()
        return await self._respond(work)

    async def create_appraisal(self, request: Request):
        async def work():
            body = await self._json(request)
            return await run_in_threadpool(self.service.create_appraisal, body)
        return await self._respond(work)

    async def appraisal(self, request: Request):
        async def work():
            return await run_in_threadpool(self.service.get_state, self._token(request))
        return await self._respond(work)

    async def upload_photo(self, request: Request):
        async def work():
            data = bytearray()
            async for chunk in request.stream():
                data.extend(chunk)
                if len(data) > MAX_PHOTO_BYTES:
                    raise input_error("photo", "写真が大きすぎます")
            return await run_in_threadpool(
                self.service.save_photo, self._token(request), request.query_params.get("slot"), bytes(data)
            )
        return await self._respond(work)

    async def analyze(self, request: Request):
        async def work():
            return await run_in_threadpool(self.service.analyze, self._token(request))
        return await self._respond(work)

    async def apply(self, request: Request):
        async def work():
            body = await self._json(request)
            return await run_in_threadpool(self.service.apply, self._token(request), body)
        return await self._respond(work)

    async def application(self, request: Request):
        async def work():
            return await run_in_threadpool(self.service.application, self._token(request))
        return await self._respond(work)
