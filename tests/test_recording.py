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
    return TestClient(create_app(db, Worker(db, backend=None))), db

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
    assert client.post(f"/api/recordings/{j['id']}/stop").json()["discarded"]
    assert db.get(j["id"]) is None

def test_chunk_after_stop_409(c, monkeypatch):
    client, _ = c
    monkeypatch.setattr(core, "probe_audio", lambda p: ("2026-01-05", 5.0))
    j = client.post("/api/recordings", json={"type": "memo", "mime": "audio/mp4"}).json()
    client.post(f"/api/recordings/{j['id']}/stop")
    assert client.post(f"/api/recordings/{j['id']}/chunk?seq=0", content=b"x").status_code == 409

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
    def boom(path, data):
        raise OSError(errno.ENOSPC, "full")
    monkeypatch.setattr(recording, "_append", boom)
    r = client.post(f"/api/recordings/{j['id']}/chunk?seq=0", content=b"x")
    assert r.status_code == 507 and "ดิสก์เต็ม" in r.json()["detail"]
    assert db.get(j["id"]).status == "queued"
