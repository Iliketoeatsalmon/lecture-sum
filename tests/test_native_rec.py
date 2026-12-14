import io
import struct
import threading
import time

import pytest
from fastapi.testclient import TestClient
from lecturesum import config, core, native_rec, recording
from lecturesum.db import DB
from lecturesum.server import create_app
from lecturesum.worker import Worker


def pcm(amp):
    return struct.pack("<800h", *([amp, -amp] * 400))


class FakeProc:
    pid = 0

    def __init__(self, chunks, stderr=b"", rc=0, block=True, fail_reads=0):
        self.q = threading.Event()
        self.rc, self.chunks, self.block, self.fail_reads = rc, list(chunks), block, fail_reads
        self.err = io.BytesIO(stderr)
        self.stdin = self
        self.stdout = self
        self.stderr = self.err
        self.written = []

    def read(self, n):
        if self.fail_reads:
            self.fail_reads -= 1
            raise OSError("boom")
        if self.chunks:
            return self.chunks.pop(0)
        if self.block:
            self.q.wait(5)
        return b""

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
    proc = FakeProc([pcm(1000)], fail_reads=2)
    cmds = []
    mp.setattr(native_rec.subprocess, "Popen", lambda cmd, **kw: cmds.append(cmd) or proc)
    j = client.post("/api/native/start", json={"type": "lecture"}).json()
    assert j["status"] == "recording" and j["audio_path"].endswith(".m4a")
    assert ":default" in cmds[0]
    s = wait_for(client, "recording")
    assert 0.4 < s["level"] < 0.6 and s["job_id"] == j["id"]  # reader survived read errors
    assert client.post("/api/native/start", json={"type": "lecture"}).status_code == 409
    assert client.post("/api/native/pin", json={"label": "x"}).status_code == 200
    assert len(db.pins(j["id"])) == 1
    open(j["audio_path"], "wb").write(b"data")
    r = client.post("/api/native/stop").json()
    assert proc.written == [b"q\n"] and r["status"] == "queued" and r["duration"] == 30.0
    assert client.get("/api/native/status").json()["state"] == "idle"


def test_early_exit_permission(env):
    client, db, mp = env
    proc = FakeProc([], stderr=b"not authorized", rc=1, block=False)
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
    assert native_rec.pcm_db(pcm(0)) == -120.0 and native_rec.pcm_db(b"") is None
    assert abs(native_rec.pcm_db(pcm(16384)) - (-6.02)) < 0.05


def test_device_by_name():
    assert ":MacBook Pro Microphone" in native_rec.build_cmd("MacBook Pro Microphone", "/x.m4a")


def test_build_cmd_overwrites_without_prompt():
    cmd = native_rec.build_cmd("0", "/x.m4a")
    assert "-y" in cmd and cmd.index("-y") < cmd.index("-i")


def test_mp4_output_flushes_fragments_every_second():
    cmd = native_rec.build_cmd("0", "/x.m4a")
    start = cmd.index("-movflags")
    path_idx = cmd.index("/x.m4a")
    opts = cmd[start:path_idx]
    assert "-frag_duration" in opts and opts[opts.index("-frag_duration") + 1] == "1000000"
    assert "-flush_packets" in opts and opts[opts.index("-flush_packets") + 1] == "1"


def test_silence_warning(env):
    client, db, mp = env
    mp.setattr(native_rec, "SILENCE_S", 0)
    proc = FakeProc([pcm(0)] * 3)
    mp.setattr(native_rec.subprocess, "Popen", lambda cmd, **kw: proc)
    client.post("/api/native/start", json={"type": "memo"})
    wait_for(client, "recording")
    time.sleep(0.2)
    assert "ไม่ได้ยินเสียง" in client.get("/api/native/status").json()["warning"]
    client.post("/api/native/stop")


def test_bad_device_is_not_permission(env):
    client, db, mp = env
    proc = FakeProc([], stderr=b"Error opening input: Input/output? no such device", rc=1, block=False)
    mp.setattr(native_rec.subprocess, "Popen", lambda cmd, **kw: proc)
    client.post("/api/native/start", json={"type": "memo"})
    s = wait_for(client, "error")
    assert not s["permission"] and "Error opening input" in s["error"] and db.list() == []


def test_finalize_missing_dir_keeps_job(env, tmp_path):
    client, db, mp = env
    proc = FakeProc([pcm(1000)])
    mp.setattr(native_rec.subprocess, "Popen", lambda cmd, **kw: proc)
    j = client.post("/api/native/start", json={"type": "lecture"}).json()
    wait_for(client, "recording")
    import shutil
    shutil.rmtree(tmp_path / "audio")
    r = client.post("/api/native/stop")
    assert r.status_code == 409 and r.json()["detail"] == "ที่เก็บเสียงไม่พร้อม" and "storage" in r.json()
    assert db.get(j["id"]).status == "interrupted"
    assert client.get("/api/native/status").json()["state"] == "idle"


def test_stall_warning_with_clock(env):
    client, db, mp = env
    now = [100.0]
    rec = native_rec.NativeRecorder(db, None, lambda j: {}, clock=lambda: now[0])
    rec.state, rec.t0, rec.last_pcm = "recording", 100.0, 100.0
    assert rec.status()["warning"] is None
    now[0] = 111.0
    assert rec.status()["warning"] == native_rec.STALL_MSG


def test_reader_error_cap_keeps_draining(env):
    client, db, mp = env
    proc = FakeProc([pcm(1000)], fail_reads=8)  # more failures than the cap, then data
    mp.setattr(native_rec.subprocess, "Popen", lambda cmd, **kw: proc)
    client.post("/api/native/start", json={"type": "memo"})
    wait_for(client, "recording")  # data was still read after the cap
    client.post("/api/native/stop")


def test_cancel_while_starting_discards(env):
    client, db, mp = env
    proc = FakeProc([], block=True)  # no PCM ever (permission prompt pending)
    mp.setattr(native_rec.subprocess, "Popen", lambda cmd, **kw: proc)
    client.post("/api/native/start", json={"type": "memo"})
    assert client.get("/api/native/status").json()["state"] == "starting"
    assert client.post("/api/native/stop").json() == {"discarded": True}
    assert db.list() == [] and client.get("/api/native/status").json()["state"] == "idle"
