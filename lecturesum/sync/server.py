"""Lifecycle of the TLS sync server: uvicorn in a daemon thread + Bonjour."""
from __future__ import annotations

import logging
import threading
import time

import uvicorn

from . import hosts as hosts_mod
from .app import create_sync_app
from .bonjour import Bonjour
from .certs import ensure_cert

log = logging.getLogger(__name__)
DEFAULT_PORT = 47820


class SyncServer:
    def __init__(self, db, catalog, worker, auth, settings_getter, port: int | None = None):
        self.db, self.catalog, self.worker, self.auth = db, catalog, worker, auth
        self._settings = settings_getter
        self._port_override = port
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self._bonjour = Bonjour()
        self._fp = ""
        self._error: str | None = None
        self._lock = threading.RLock()

    @property
    def port(self) -> int:
        return self._port_override or int(self._settings().get("sync_port") or DEFAULT_PORT)

    @property
    def fingerprint(self) -> str:
        if not self._fp:
            self._fp = ensure_cert()[2]
        return self._fp

    @property
    def running(self) -> bool:
        s = self._server
        return bool(s and s.started and self._thread and self._thread.is_alive())

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                if self._server is not None:
                    return  # already running
                self._thread.join(5)  # stale thread from a stop() that timed out
                if self._thread.is_alive():
                    self._error = "เซิร์ฟเวอร์เดิมยังปิดไม่เสร็จ ลองใหม่อีกครั้ง"
                    return
            self._thread = None
            self._error = None
            try:
                cert, key, self._fp = ensure_cert()
                port = self.port
                app = create_sync_app(self.db, self.catalog, self.worker, self.auth, self._fp)
                server = uvicorn.Server(uvicorn.Config(
                    app, host="0.0.0.0", port=port, ssl_certfile=str(cert), ssl_keyfile=str(key),
                    log_level="warning", timeout_graceful_shutdown=2))
                server.install_signal_handlers = lambda: None
            except Exception as e:
                log.exception("sync server setup failed")
                self._error = f"เริ่มเซิร์ฟเวอร์ iPad ไม่สำเร็จ: {e}"
                return
            t = threading.Thread(target=self._run, args=(server,), daemon=True, name="sync-server")
            self._server, self._thread = server, t
            t.start()
            deadline = time.time() + 5
            while not server.started and t.is_alive() and time.time() < deadline:
                time.sleep(0.05)
            if not server.started:
                server.should_exit = True
                if self._error is None:
                    self._error = f"เปิดพอร์ต {port} ไม่ได้ (อาจมีโปรแกรมอื่นใช้อยู่)"
                self._server = None
                if not t.is_alive():
                    self._thread = None
                return
            ips = [h["host"] for h in hosts_mod.discover(use_cache=False) if h["kind"] == "lan"]
            self._bonjour.register(port, self._fp, ips)

    def _run(self, server: uvicorn.Server) -> None:
        try:
            server.run()
        except BaseException as e:  # uvicorn exits via SystemExit when the bind fails
            if not server.started:
                self._error = f"เปิดพอร์ต {self.port} ไม่ได้ (อาจมีโปรแกรมอื่นใช้อยู่): {e}"
            log.warning("sync server stopped: %s", e)

    def stop(self) -> None:
        with self._lock:
            self._bonjour.unregister()
            server, t = self._server, self._thread
            if server:
                server.should_exit = True
            if t:
                t.join(5)
            self._server = None
            if not (t and t.is_alive()):
                self._thread = None

    def status(self) -> dict:
        try:
            hs = hosts_mod.discover() if self.running else []
        except Exception:
            hs = []
        return {"enabled": bool(self._settings().get("sync_enabled")), "running": self.running,
                "port": self.port, "fp": self._fp or (self.fingerprint if self.running else ""),
                "hosts": hs, "error": self._error}
