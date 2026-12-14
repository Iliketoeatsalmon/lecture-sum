import io
import threading
import time

import pytest
from fastapi.testclient import TestClient
from lecturesum import config, core, native_rec, recording
from lecturesum.db import DB
from lecturesum.server import create_app
from lecturesum.worker import Worker


class FakeProc:
    def __init__(self, lines, stderr="", rc=0, block=True):
        self.q = threading.Event()
        self.rc = rc
        self.lines = lines
        self.block = block
        self.stderr = io.StringIO(stderr)
        self.stdin = self
        self.stdout = self._out()
        self.written = []

    def _out(self):
        yield from self.lines
        if self.block:
            self.q.wait(5)

    def write(self, s):
        self.written.append(s)
        self.q.set()

    def flush(self): pass
    def close(self): pass
    def wait(self, timeout=None): return self.rc
    def poll(self): return None
    def terminate(self): self.q.set()
    def kill(self): self.q.set()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path / "home"))
    config.save({"audio_dir": str(tmp_path / "audio")})
    monkeypatch.setattr(recording, "start_caffeinate", lambda: None)
    monkeypatch.setattr(recording, "stop_caffeinate", lambda: None)
    monkeypatch.setattr(core, "probe_audio", lambda p: ("2026-01-05", 30.0))
    db = DB(tmp_path / "t.db")
    client = TestClient(create_app(db, Worker(db, backend=None)), base_url="http://127.0.0.1")
    return client, db, monkeypatch


def wait_for(client, state):
    for _ in range(100):
        s = client.get("/api/native/status").json()
        if s["state"] == state:
            return s
        time.sleep(0.05)
    raise AssertionError(client.get("/api/native/status").json())


def test_start_pin_stop(env):
    client, db, mp = env
    proc = FakeProc(["frame:0\n", "lavfi.astats.Overall.RMS_level=-30.0\n"])
    cmds = []
    mp.setattr(native_rec.subprocess, "Popen", lambda cmd, **kw: cmds.append(cmd) or proc)
    j = client.post("/api/native/start", json={"type": "lecture"}).json()
    assert j["status"] == "recording" and j["audio_path"].endswith(".m4a")
    assert ":default" in cmds[0]
    s = wait_for(client, "recording")
    assert abs(s["level"] - 0.5) < 1e-6 and s["job_id"] == j["id"]
    assert client.post("/api/native/start", json={"type": "lecture"}).status_code == 409
    assert client.post("/api/native/pin", json={"label": "x"}).status_code == 200
    assert len(db.pins(j["id"])) == 1
    open(j["audio_path"], "wb").write(b"data")
    r = client.post("/api/native/stop").json()
    assert proc.written == ["q\n"] and r["status"] == "queued" and r["duration"] == 30.0
    assert client.get("/api/native/status").json()["state"] == "idle"


def test_early_exit_permission(env):
    client, db, mp = env
    proc = FakeProc([], stderr="not authorized", rc=1, block=False)
    mp.setattr(native_rec.subprocess, "Popen", lambda cmd, **kw: proc)
    client.post("/api/native/start", json={"type": "memo"})
    s = wait_for(client, "error")
    assert s["permission"] and "ไมโครโฟน" in s["error"]
    assert db.list() == []


def test_storage_unavailable(env):
    client, db, mp = env
    from lecturesum import storage

    def boom(*a, **k):
        raise storage.StorageUnavailable()
    mp.setattr(storage, "allocate", boom)
    r = client.post("/api/native/start", json={"type": "memo"})
    assert r.status_code == 409 and "storage" in r.json() and db.list() == []


def test_parse_devices_and_level():
    text = """[AVFoundation indev @ 0x1] AVFoundation video devices:
[AVFoundation indev @ 0x1] [0] FaceTime HD Camera
[AVFoundation indev @ 0x1] AVFoundation audio devices:
[AVFoundation indev @ 0x1] [0] Microsoft Teams Audio
[AVFoundation indev @ 0x1] [1] MacBook Pro Microphone
"""
    assert native_rec.parse_devices(text) == [{"index": "0", "name": "Microsoft Teams Audio"},
                                              {"index": "1", "name": "MacBook Pro Microphone"}]
    assert native_rec.db_to_level(-90) == 0 and native_rec.db_to_level(0) == 1
    assert native_rec.parse_db("lavfi.astats.Overall.RMS_level=-inf") == -120.0


def test_device_by_name():
    assert ":MacBook Pro Microphone" in native_rec.build_cmd("MacBook Pro Microphone", "/x.m4a")


def test_silence_warning(env):
    client, db, mp = env
    mp.setattr(native_rec, "SILENCE_S", 0)
    proc = FakeProc(["lavfi.astats.Overall.RMS_level=-inf\n"] * 3)
    mp.setattr(native_rec.subprocess, "Popen", lambda cmd, **kw: proc)
    client.post("/api/native/start", json={"type": "memo"})
    wait_for(client, "recording")
    time.sleep(0.2)
    assert "ไม่ได้ยินเสียง" in client.get("/api/native/status").json()["warning"]
    client.post("/api/native/stop")
