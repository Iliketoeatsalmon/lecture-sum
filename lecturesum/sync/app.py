"""FastAPI factory for the iPad sync server (HTTPS, bearer-token auth)."""
from __future__ import annotations

from fastapi import Depends, FastAPI, Header, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from . import api_read, api_uploads, api_write, uploads
from . import schema
from .feed import server_time as feed_time
from .auth import PairError

OPEN_PATHS = ("/sync/v1/hello", "/sync/v1/pair")
MAX_PAIR_BODY = 4096
MAX_JSON_BODY = 64 * 1024


def _bearer(authorization: str | None) -> str:
    return authorization[7:].strip() if authorization and authorization[:7].lower() == "bearer " else ""


def _version() -> str:
    try:
        from importlib.metadata import version
        return version("lecturesum")
    except Exception:
        return "0"


def create_sync_app(db, catalog, worker, auth, fingerprint) -> FastAPI:
    app = FastAPI(title="Lecture Sum Sync", docs_url=None, redoc_url=None, openapi_url=None)

    def require(authorization: str | None = Header(None)):
        did = auth.verify(_bearer(authorization))
        if did is None:
            from fastapi import HTTPException
            raise HTTPException(401, "unauthorized", headers={"WWW-Authenticate": "Bearer"})
        return did

    def _too_big():
        return JSONResponse({"detail": "ข้อมูลใหญ่เกินไป"}, status_code=413)

    @app.middleware("http")
    async def gate(request: Request, call_next):
        """Reject before FastAPI reads any body: auth first, then body-size caps."""
        path = request.url.path
        try:
            clen = int(request.headers.get("content-length", ""))
        except ValueError:
            clen = None
        if path == "/sync/v1/pair":
            if request.method == "POST" and (clen is None or clen > MAX_PAIR_BODY):
                return _too_big()
        elif path != "/sync/v1/hello":
            did = await run_in_threadpool(auth.verify, _bearer(request.headers.get("authorization")))
            if did is None:
                return JSONResponse({"detail": "unauthorized"}, status_code=401,
                                    headers={"WWW-Authenticate": "Bearer"})
            if request.headers.get("content-type", "").lower().startswith("application/json") and \
                    request.method in ("POST", "PUT", "PATCH") and (clen is None or clen > MAX_JSON_BODY):
                return _too_big()
        return await call_next(request)

    @app.get("/sync/v1/hello")
    def hello():
        return {"name": "Lecture Sum", "version": _version(), "fp": fingerprint,
                "epoch": schema.epoch(db), "server_time": feed_time()}

    @app.post("/sync/v1/pair")
    def pair(body: dict):
        try:
            did, token = auth.pair(body.get("code"), body.get("device_name"), body.get("device_id"))
        except PairError as e:
            reason = e.args[0]
            return JSONResponse({"detail": reason}, status_code=423 if reason == "locked" else 401)
        return {"device_id": did, "token": token}

    uploads.sweep_uploads(48)
    app.include_router(api_read.make_router(db, catalog), dependencies=[Depends(require)])
    app.include_router(api_write.make_router(db, catalog, worker, require), dependencies=[Depends(require)])
    app.include_router(api_uploads.make_router(db, catalog, worker), dependencies=[Depends(require)])
    return app
