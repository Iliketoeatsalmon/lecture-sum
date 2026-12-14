import json
import os
import tempfile
import threading
from pathlib import Path

from . import paths

_save_lock = threading.Lock()

DEFAULTS = {
    "vault_path": None,
    "audio_dir": str(Path("~/Music/LectureSum").expanduser()),
    "default_lang": "auto",
    "theme": "auto",
    "courses": [],
    "folders": {"lecture": "Lectures", "meeting": "Meetings", "memo": "Voice Memos"},
    "whisper_rate": 0.03,
    "onboarded": False,
    "input_device": "default",
    "claude_model": "sonnet",
    "whisper_model": "mlx-community/whisper-large-v3-turbo",
    "sync_enabled": False,
    "sync_port": 47820,
}


def _read() -> dict:
    try:
        data = json.loads(paths.settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _merge(base: dict, over: dict) -> dict:
    out = {**base, **over}
    f = over.get("folders")
    out["folders"] = {**base["folders"], **(f if isinstance(f, dict) else {})}
    return out


def load() -> dict:
    d = {**DEFAULTS, "folders": dict(DEFAULTS["folders"]), "courses": list(DEFAULTS["courses"])}
    return _merge(d, _read())


def save(patch: dict) -> dict:
    with _save_lock:
        merged = _merge(load(), patch)
        p = paths.settings_path()
        fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=p.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(merged, ensure_ascii=False, indent=2))
            os.replace(tmp, p)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return merged
