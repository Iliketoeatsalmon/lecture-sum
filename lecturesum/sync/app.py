"""FastAPI factory for the iPad sync server (HTTPS, bearer-token auth)."""
from __future__ import annotations

from fastapi import Depends, FastAPI, Header
from fastapi.responses import JSONResponse

from . import api_read, api_write, uploads
from .auth import PairError


def _version() -> str:
    try:
        from importlib.metadata import version
        return version("lecture-sum")
    except Exception:
        return "0"


def create_sync_app(db, catalog, worker, auth, fingerprint) -> FastAPI:
    app = FastAPI(title="Lecture Sum Sync", docs_url=None, redoc_url=None, openapi_url=None)

    def require(authorization: str | None = Header(None)):
        tok = authorization[7:].strip() if authorization and authorization[:7].lower() == "bearer " else ""
        did = auth.verify(tok)
        if did is None:
            from fastapi import HTTPException
            raise HTTPException(401, "unauthorized", headers={"WWW-Authenticate": "Bearer"})
        return did

    @app.get("/sync/v1/hello")
    def hello():
        return {"name": "Lecture Sum", "version": _version(), "fp": fingerprint}

    @app.post("/sync/v1/pair")
    def pair(body: dict):
        try:
            did, token = auth.pair(str(body.get("code") or ""), body.get("device_name") or "",
                                   body.get("device_id"))
        except PairError as e:
            reason = e.args[0]
            return JSONResponse({"detail": reason}, status_code=423 if reason == "locked" else 401)
        return {"device_id": did, "token": token}

    uploads.sweep_uploads(48)
    app.include_router(api_read.make_router(db, catalog), dependencies=[Depends(require)])
    app.include_router(api_write.make_router(db, catalog, worker, require), dependencies=[Depends(require)])
    return app
