import json
from lecturesum import config, paths

def test_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path))
    s = config.load()
    assert s["default_lang"] == "auto" and s["folders"]["memo"] == "Voice Memos"

def test_save_merges_and_persists(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path))
    config.save({"folders": {"memo": "02 - Ideas"}, "theme": "dark"})
    s = config.load()
    assert s["folders"] == {"lecture": "Lectures", "meeting": "Meetings", "memo": "02 - Ideas"}
    assert json.loads(paths.settings_path().read_text())["theme"] == "dark"

def test_corrupt_file_falls_back(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path))
    paths.settings_path().write_text("{nope")
    assert config.load()["theme"] == "auto"

def test_non_object_json_falls_back(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path))
    paths.settings_path().write_text("[]")
    s = config.load()
    assert s["theme"] == "auto" and s["folders"]["lecture"] == "Lectures"

def test_non_dict_folders_falls_back(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path))
    paths.settings_path().write_text('{"folders": "oops", "theme": "dark"}')
    s = config.load()
    assert s["folders"]["memo"] == "Voice Memos" and s["theme"] == "dark"


def test_save_atomic_no_leftover_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path))
    import threading
    ts = [threading.Thread(target=config.save, args=({"theme": f"t{i}"},)) for i in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert json.loads(paths.settings_path().read_text())["theme"].startswith("t")
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []
