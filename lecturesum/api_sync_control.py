"""Main-API (127.0.0.1) controls for the iPad sync server."""
from __future__ import annotations

import io
import json

import segno
from fastapi import APIRouter, HTTPException

from . import config, events
from .sync import hosts as hosts_mod

_ORDER = {"lan": 0, "tailscale-dns": 1, "tailscale-ip": 2}


def make_router(sync) -> APIRouter:
    r = APIRouter(prefix="/api/sync")

    @r.get("/status")
    def status():
        return sync.status()

    @r.put("/enabled")
    def set_enabled(body: dict):
        en = body.get("enabled")
        if not isinstance(en, bool):
            raise HTTPException(422, "enabled ต้องเป็น true/false")
        config.save({"sync_enabled": en})
        if en:
            sync.start()
        else:
            sync.stop()
        events.bump()
        return sync.status()

    @r.post("/pair-code")
    def pair_code():
        st = sync.status()
        if not st["running"]:
            raise HTTPException(409, "ยังไม่ได้เปิดให้ iPad เชื่อมต่อ")
        code, exp = sync.auth.new_pair_code()
        hs = sorted(st["hosts"], key=lambda h: _ORDER.get(h["kind"], 9))
        payload = json.dumps({"v": 1, "hosts": [h["host"] for h in hs], "port": st["port"],
                              "fp": st["fp"], "code": code}, separators=(",", ":"))
        # Namespaced SVG with a viewBox: svg_inline() omits xmlns, so a DOMParser
        # (image/svg+xml) result is not an SVG element and renders blank.
        buf = io.BytesIO()
        segno.make(payload, error="m").save(buf, kind="svg", xmldecl=False, svgns=True, omitsize=True,
                                           scale=5, dark="#000", light="#fff", border=2)
        svg = buf.getvalue().decode()
        return {"code": code, "expires_at": exp, "payload": payload, "qr_svg": svg}

    @r.get("/devices")
    def devices():
        return [d for d in sync.auth.devices() if not d["revoked"]]

    @r.delete("/devices/{device_id}")
    def revoke(device_id: str):
        sync.auth.revoke(device_id)
        return {"ok": True}

    return r
