"""Desktop shell: uvicorn in a thread + pywebview window, single instance."""
import fcntl
import logging
import logging.handlers
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from . import events, paths, recording

WEB_DIR = Path(__file__).parent / "web"
log = logging.getLogger("lecturesum.desktop")
PERM_GRANT, PERM_DENY = 1, 2  # WKPermissionDecision


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def acquire_lock():
    fd = open(paths.lock_path(), "w")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fd.close()
        return None
    return fd


def release_lock(fd) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
        fd.close()
    except Exception:
        pass


def _port_file() -> Path:
    return paths.home() / "app.port"


def _alive(port: int, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _setup_logging() -> None:
    d = paths.home() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    h = logging.handlers.RotatingFileHandler(d / "app.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(h)
    root.setLevel(logging.INFO)


def _focus_existing() -> int:
    try:
        port = int(_port_file().read_text().strip())
    except Exception:
        print("Lecture Sum เปิดอยู่แล้ว", file=sys.stderr)
        return 0
    if _alive(port):
        r = subprocess.run(["osascript", "-e", 'tell application "Lecture Sum" to activate'],
                           capture_output=True)
        if r.returncode != 0:
            subprocess.run(["open", f"http://127.0.0.1:{port}/"])
    return 0


class Api:
    """Exposed to the web UI as window.pywebview.api."""

    def __init__(self, port: int):
        self.port = port
        self.window = None

    def pick_folder(self):
        import webview
        kind = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
        res = self.window.create_file_dialog(kind)
        return res[0] if res else None

    def open_in_browser(self, path: str) -> None:
        if not isinstance(path, str) or not path.startswith("/") or path.startswith("//"):
            raise ValueError("path must start with a single '/'")
        webbrowser.open(f"http://127.0.0.1:{self.port}{path}")


def _patch_mic_permission() -> None:
    """Grant getUserMedia for 127.0.0.1 in pywebview's WKUIDelegate (macOS)."""
    if sys.platform != "darwin":
        return
    try:
        import objc
        from webview.platforms import cocoa

        def grant(self, webView, origin, frame, mtype, handler):
            try:
                handler(PERM_GRANT if str(origin.host()) == "127.0.0.1" else PERM_DENY)
            except Exception:
                log.exception("media permission handler failed")

        sel = b"webView:requestMediaCapturePermissionForOrigin:initiatedByFrame:type:decisionHandler:"
        # decisionHandler is a block: without metadata PyObjC cannot call it. Index 6 = self, _cmd, 4 args, handler.
        objc.registerMetaDataForSelector(b"NSObject", sel, {"arguments": {6: {"callable": {
            "retval": {"type": b"v"}, "arguments": {0: {"type": b"^v"}, 1: {"type": b"q"}}}}}})
        cocoa.BrowserView.BrowserDelegate.webView_requestMediaCapturePermissionForOrigin_initiatedByFrame_type_decisionHandler_ = \
            objc.selector(grant, selector=sel, signature=b"v@:@@@q@?")
    except Exception:
        log.exception("mic permission patch failed")


def _cleanup(worker, server, lock) -> None:
    for step in (events.closing.set,
                 recording.shutdown,
                 lambda: worker and worker.stop(),
                 lambda: server and setattr(server, "should_exit", True),
                 lambda: _port_file().unlink(missing_ok=True),
                 lambda: release_lock(lock)):  # port file removed BEFORE lock release
        try:
            step()
        except Exception:
            log.exception("cleanup step failed")


def run() -> int:
    lock = acquire_lock()
    if lock is None:
        return _focus_existing()
    worker = server = None
    try:
        try:
            _setup_logging()
        except Exception as e:
            print(f"logging setup failed: {e}", file=sys.stderr)
        import uvicorn
        import webview

        from .db import DB
        from .server import create_app
        from .worker import Worker

        port = free_port()
        _port_file().write_text(str(port))
        db = DB(paths.db_path())
        worker = Worker(db)
        worker.start()
        app = create_app(db, worker, web_dir=WEB_DIR)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                               timeout_graceful_shutdown=2))
        threading.Thread(target=server.run, daemon=True).start()

        deadline = time.time() + 10
        while not _alive(port):
            if time.time() > deadline:
                print("เริ่มเซิร์ฟเวอร์ไม่สำเร็จ", file=sys.stderr)
                return 1
            time.sleep(0.2)

        api = Api(port)
        kwargs = dict(width=1280, height=820, min_size=(900, 620), background_color="#0d0b16",
                      js_api=api, text_select=True)
        url = f"http://127.0.0.1:{port}/"
        try:
            window = webview.create_window("Lecture Sum", url, vibrancy=True, **kwargs)
        except TypeError:
            window = webview.create_window("Lecture Sum", url, **kwargs)
        api.window = window

        def on_closing():
            try:
                busy = db.any_busy()
            except Exception:
                busy = False
            if busy:
                return bool(window.create_confirmation_dialog(
                    "ปิด Lecture Sum?", "มีงานกำลังทำอยู่ — งานจะกลับเข้าคิวตอนเปิดครั้งหน้า"))
            return True

        window.events.closing += on_closing
        _patch_mic_permission()
        webview.start(debug=os.environ.get("LECTURE_SUM_DEBUG") == "1", private_mode=False)
        return 0
    finally:
        _cleanup(worker, server, lock)
