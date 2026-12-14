import json
import os
from pathlib import Path

from . import paths

DEFAULTS = {
    "vault_path": None,
    "audio_dir": str(Path("~/Music/LectureSum").expanduser()),
    "default_lang": "auto",
    "theme": "auto",
    "courses": [],
    "folders": {"lecture": "Lectures", "meeting": "Meetings", "memo": "Voice Memos"},
    "whisper_rate": 0.03,
    "onboarded": False,
    "claude_model": "sonnet",
    "whisper_model": "mlx-community/whisper-large-v3-turbo",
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
    merged = _merge(load(), patch)
    p = paths.settings_path()
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    return merged
