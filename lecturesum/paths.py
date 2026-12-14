import os
from pathlib import Path


def home() -> Path:
    p = Path(os.environ.get("LECTURE_SUM_HOME") or "~/Library/Application Support/LectureSum").expanduser()
    p.mkdir(parents=True, exist_ok=True)
    return p


def db_path() -> Path:
    return home() / "lecturesum.db"


def settings_path() -> Path:
    return home() / "settings.json"


def lock_path() -> Path:
    return home() / "app.lock"
