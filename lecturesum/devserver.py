"""Dev server: real DB under LECTURE_SUM_HOME, worker started, web UI mounted."""
import argparse
import signal
import threading
from pathlib import Path

import uvicorn

from . import config, events, paths, recording
from .db import DB
from .server import create_app
from .worker import Worker

WEB_DIR = Path(__file__).parent / "web"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    db = DB(paths.db_path())
    worker = Worker(db)
    worker.start()
    app = create_app(db, worker, web_dir=WEB_DIR)
    print(f"Lecture Sum dev server: http://127.0.0.1:{args.port}/")
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=args.port, log_level="warning",
                                           timeout_graceful_shutdown=2))

    def stop(*_):
        events.closing.set()
        server.should_exit = True

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    try:
        if config.load().get("sync_enabled"):
            threading.Thread(target=app.state.sync.start, daemon=True, name="sync-start").start()
        server.run()
    finally:
        app.state.sync.stop()
        recording.shutdown()


if __name__ == "__main__":
    main()
