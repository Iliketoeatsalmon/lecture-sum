import errno

import pytest
from fastapi.testclient import TestClient
from lecturesum import config, core, recording
from lecturesum.db import DB
from lecturesum.worker import Worker
from lecturesum.server import create_app

@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path / "home"))
    config.save({"audio_dir": str(tmp_path / "audio")})
    monkeypatch.setattr(recording, "start_caffeinate", lambda: None)
    monkeypatch.setattr(recording, "stop_caffeinate", lambda: None)
    db = DB(tmp_path / "t.db")
    return TestClient(create_app(db, Worker(db, backend=None)), base_url="http://127.0.0.1"), db

def test_chunks_in_order_dupe_and_gap(c, monkeypatch):
    client, db = c
    j = client.post("/api/recordings", json={"type": "lecture", "mime": "audio/mp4"}).json()
    assert j["status"] == "recording" and j["audio_path"].endswith(".m4a")
    assert client.post(f"/api/recordings/{j['id']}/chunk?seq=0", content=b"AA").status_code == 200
    assert client.post(f"/api/recordings/{j['id']}/chunk?seq=0", content=b"AA").json()["skipped"]
    assert client.post(f"/api/recordings/{j['id']}/chunk?seq=2", content=b"CC").status_code == 409
    client.post(f"/api/recordings/{j['id']}/chunk?seq=1", content=b"BB")
    assert open(j["audio_path"], "rb").read() == b"AABB"

def test_pin_and_stop_queues(c, monkeypatch):
    client, db = c
    monkeypatch.setattr(core, "probe_audio", lambda p: ("2026-01-05", 42.0))
    j = client.post("/api/recordings", json={"type": "lecture", "mime": "audio/webm"}).json()
    client.post(f"/api/recordings/{j['id']}/chunk?seq=0", content=b"x")
    client.post(f"/api/recordings/{j['id']}/pin", json={"t": 12.5, "label": "สำคัญ"})
    r = client.post(f"/api/recordings/{j['id']}/stop").json()
    assert r["status"] == "queued" and r["duration"] == 42.0 and db.pins(j["id"])[0]["t"] == 12.5

def test_stop_too_short_discards(c, monkeypatch):
    client, db = c
    monkeypatch.setattr(core, "probe_audio", lambda p: ("2026-01-05", 0.3))
    j = client.post("/api/recordings", json={"type": "memo", "mime": "audio/mp4"}).json()
    assert client.post(f"/api/recordings/{j['id']}/stop").json()["discarded"]  # empty file
    assert db.get(j["id"]) is None

def test_chunk_after_stop_409(c, monkeypatch):
    client, _ = c
    monkeypatch.setattr(core, "probe_audio", lambda p: ("2026-01-05", 5.0))
    j = client.post("/api/recordings", json={"type": "memo", "mime": "audio/mp4"}).json()
    client.post(f"/api/recordings/{j['id']}/chunk?seq=0", content=b"x")
    client.post(f"/api/recordings/{j['id']}/stop")
    assert client.post(f"/api/recordings/{j['id']}/chunk?seq=1", content=b"x").status_code == 409

def test_resume_interrupted_queues(c, monkeypatch):
    client, db = c
    monkeypatch.setattr(core, "probe_audio", lambda p: ("2026-01-05", 9.0))
    j = client.post("/api/recordings", json={"type": "memo", "mime": "audio/mp4"}).json()
    client.post(f"/api/recordings/{j['id']}/chunk?seq=0", content=b"x")
    db.recover()
    r = client.post(f"/api/jobs/{j['id']}/resume")
    assert r.status_code == 200 and r.json()["status"] == "queued"

def test_resume_non_interrupted_409(c):
    client, _ = c
    j = client.post("/api/recordings", json={"type": "memo", "mime": "audio/mp4"}).json()
    assert client.post(f"/api/jobs/{j['id']}/resume").status_code == 409

def test_enospc_finalizes_507(c, monkeypatch):
    client, db = c
    monkeypatch.setattr(core, "probe_audio", lambda p: ("2026-01-05", 30.0))
    j = client.post("/api/recordings", json={"type": "memo", "mime": "audio/mp4"}).json()
    client.post(f"/api/recordings/{j['id']}/chunk?seq=0", content=b"x")
    def boom(path, data):
        raise OSError(errno.ENOSPC, "full")
    monkeypatch.setattr(recording, "_append", boom)
    r = client.post(f"/api/recordings/{j['id']}/chunk?seq=1", content=b"x")
    assert r.status_code == 507 and "ดิสก์เต็ม" in r.json()["detail"]
    assert db.get(j["id"]).status == "queued"


def test_short_nonempty_kept_and_queued(c, monkeypatch):
    client, db = c
    monkeypatch.setattr(core, "probe_audio", lambda p: ("2026-01-05", 0.3))
    j = client.post("/api/recordings", json={"type": "memo", "mime": "audio/mp4"}).json()
    client.post(f"/api/recordings/{j['id']}/chunk?seq=0", content=b"x")
    assert client.post(f"/api/recordings/{j['id']}/stop").json()["status"] == "queued"


def test_probe_zero_kept_queued_without_remux_success(c, monkeypatch):
    client, db = c
    monkeypatch.setattr(core, "probe_audio", lambda p: ("2026-01-05", 0.0))
    monkeypatch.setattr(recording, "_remux", lambda p: 0.0)
    j = client.post("/api/recordings", json={"type": "lecture", "mime": "audio/webm"}).json()
    client.post(f"/api/recordings/{j['id']}/chunk?seq=0", content=b"webmdata")
    r = client.post(f"/api/recordings/{j['id']}/stop").json()
    assert r["status"] == "queued" and r["duration"] == 0.0
    assert open(j["audio_path"], "rb").read() == b"webmdata"


def test_probe_zero_remux_sets_duration(c, monkeypatch):
    client, db = c
    monkeypatch.setattr(core, "probe_audio", lambda p: ("2026-01-05", 0.0))
    monkeypatch.setattr(recording, "_remux", lambda p: 3600.0)
    j = client.post("/api/recordings", json={"type": "lecture", "mime": "audio/webm"}).json()
    client.post(f"/api/recordings/{j['id']}/chunk?seq=0", content=b"webmdata")
    assert client.post(f"/api/recordings/{j['id']}/stop").json()["duration"] == 3600.0


def test_remux_replaces_only_on_success(tmp_path, monkeypatch):
    f = tmp_path / "a.webm"; f.write_bytes(b"orig")
    class R:  # ffmpeg "succeeds" and writes the remuxed file
        returncode = 0
    def fake_run(cmd, **k):
        open(cmd[-1], "wb").write(b"fixed"); return R()
    monkeypatch.setattr(recording.subprocess, "run", fake_run)
    monkeypatch.setattr(core, "probe_audio", lambda p: ("d", 0.0))
    assert recording._remux(str(f)) == 0.0 and f.read_bytes() == b"orig"
    monkeypatch.setattr(core, "probe_audio", lambda p: ("d", 7.0))
    assert recording._remux(str(f)) == 7.0 and f.read_bytes() == b"fixed"
    assert [p.name for p in tmp_path.iterdir()] == ["a.webm"]


def test_pin_label_null(c):
    client, db = c
    j = client.post("/api/recordings", json={"type": "memo", "mime": "audio/mp4"}).json()
    assert client.post(f"/api/recordings/{j['id']}/pin", json={"t": 1.0, "label": None}).status_code == 200
    assert db.pins(j["id"]) == [{"t": 1.0, "label": ""}]


def test_chunk_unknown_job_state_409_expected_null(c):
    client, db = c
    j = client.post("/api/recordings", json={"type": "memo", "mime": "audio/mp4"}).json()
    from lecturesum import recording as rec
    # simulate a fresh process: job says recording but no seq state
    # new app instance has empty seqs
    from lecturesum.server import create_app
    from lecturesum.worker import Worker
    from fastapi.testclient import TestClient
    c2 = TestClient(create_app(db, Worker(db, backend=None)), base_url="http://127.0.0.1")
    resp = c2.post(f"/api/recordings/{j['id']}/chunk?seq=0", content=b"x")
    assert resp.status_code == 409 and resp.json()["expected"] is None


def test_watchdog_interrupts_stale(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path / "home"))
    config.save({"audio_dir": str(tmp_path / "audio")})
    monkeypatch.setattr(recording, "start_caffeinate", lambda: None)
    stopped = []
    monkeypatch.setattr(recording, "stop_caffeinate", lambda: stopped.append(1))
    now = [100.0]
    db = DB(tmp_path / "t.db")
    rt = recording.router(db, Worker(db, backend=None), clock=lambda: now[0])
    from fastapi import FastAPI
    app = FastAPI(); app.include_router(rt)
    cl = TestClient(app, base_url="http://127.0.0.1")
    j = cl.post("/api/recordings", json={"type": "memo", "mime": "audio/mp4"}).json()
    now[0] = 140.0
    cl.post(f"/api/recordings/{j['id']}/chunk?seq=0", content=b"x")
    now[0] = 190.0; rt.watchdog()
    assert db.get(j["id"]).status == "recording"
    now[0] = 201.0; rt.watchdog()
    assert db.get(j["id"]).status == "interrupted" and stopped == [1]
    assert cl.post(f"/api/recordings/{j['id']}/chunk?seq=1", content=b"y").status_code == 409


def test_recording_use_local(c, tmp_path, monkeypatch):
    client, db = c
    client.put("/api/settings", json={"audio_dir": "/Volumes/__nope__/LS"})
    r = client.post("/api/recordings", json={"type": "memo", "mime": "audio/mp4"})
    assert r.status_code == 409 and r.json()["storage"]["volume_name"] == "__nope__"
    local = tmp_path / "local"
    monkeypatch.setitem(config.DEFAULTS, "audio_dir", str(local))
    r = client.post("/api/recordings", json={"type": "memo", "mime": "audio/mp4", "use_local": 1})
    assert r.status_code == 200 and r.json()["audio_path"].startswith(str(local))


def test_recording_validation(c):
    client, _ = c
    assert client.post("/api/recordings", json={"type": "bogus"}).status_code == 422
    assert client.post("/api/recordings", json={"type": "memo", "lang": "xx1"}).status_code == 422
