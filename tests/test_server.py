import io, wave, struct, pytest
from fastapi.testclient import TestClient
from lecturesum import core, config
from lecturesum.db import DB
from lecturesum.worker import Worker
from lecturesum.server import create_app

def wav_bytes(seconds=1.0, rate=8000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", (i % 200) * 50) for i in range(int(rate * seconds))))
    return buf.getvalue()

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path / "home"))
    config.save({"audio_dir": str(tmp_path / "audio")})
    db = DB(tmp_path / "t.db")
    w = Worker(db, backend=None, summarize=lambda **k: "# s")
    return TestClient(create_app(db, w), base_url="http://127.0.0.1"), db

def test_import_and_get(client):
    c, db = client
    r = c.post("/api/jobs", files={"file": ("lec.wav", wav_bytes(), "audio/wav")}, data={"type": "lecture", "course": "CS101"})
    assert r.status_code == 200, r.text
    j = r.json(); assert j["title"] == "lec" and j["status"] == "queued" and j["audio_reachable"]
    assert c.get(f"/api/jobs/{j['id']}").json()["course"] == "CS101"
    assert len(c.get("/api/jobs").json()) == 1

def test_import_garbage_422(client):
    c, _ = client
    r = c.post("/api/jobs", files={"file": ("x.m4a", b"not audio", "audio/mp4")})
    assert r.status_code == 422

def test_import_storage_missing_409(client):
    c, _ = client
    c.put("/api/settings", json={"audio_dir": "/Volumes/__nope__/LS"})
    r = c.post("/api/jobs", files={"file": ("lec.wav", wav_bytes(), "audio/wav")})
    assert r.status_code == 409 and r.json()["storage"]["available"] is False

def test_audio_range_and_peaks(client):
    c, _ = client
    j = c.post("/api/jobs", files={"file": ("lec.wav", wav_bytes(2), "audio/wav")}).json()
    r = c.get(f"/api/jobs/{j['id']}/audio", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100
    p = c.get(f"/api/jobs/{j['id']}/peaks").json()
    assert len(p["peaks"]) == 600 and max(p["peaks"]) == pytest.approx(1.0)

def test_patch_delete_retry(client):
    c, db = client
    j = c.post("/api/jobs", files={"file": ("lec.wav", wav_bytes(), "audio/wav")}).json()
    assert c.patch(f"/api/jobs/{j['id']}", json={"title": "New"}).json()["title"] == "New"
    db.update(j["id"], status="error", error="x")
    assert c.post(f"/api/jobs/{j['id']}/retry").json()["status"] == "queued"
    assert c.delete(f"/api/jobs/{j['id']}?delete_audio=1").status_code == 200
    assert c.get(f"/api/jobs/{j['id']}").status_code == 404

def test_settings_roundtrip_and_suggest(client, tmp_path):
    c, _ = client
    vault = tmp_path / "v"; (vault / "Lectures" / "CS101 Circuits").mkdir(parents=True)
    c.put("/api/settings", json={"vault_path": str(vault)})
    assert c.get("/api/settings").json()["vault_path"] == str(vault)
    assert c.get("/api/courses/suggest").json() == ["CS101 Circuits"]

def test_status_shape(client, monkeypatch):
    from lecturesum import health
    monkeypatch.setattr(health, "claude_status", lambda refresh=False: {"installed": True, "ok": True, "detail": ""})
    monkeypatch.setattr(health, "model_status", lambda m: {"ready": True, "downloading": False, "error": None})
    s = client[0].get("/api/status").json()
    assert s["claude"]["ok"] and s["model"]["ready"] and "available" in s["storage"]

def test_retry_and_delete_409_while_transcribing(client):
    c, db = client
    j = c.post("/api/jobs", files={"file": ("lec.wav", wav_bytes(), "audio/wav")}).json()
    db.update(j["id"], status="transcribing")
    assert c.post(f"/api/jobs/{j['id']}/retry").status_code == 409
    assert c.delete(f"/api/jobs/{j['id']}").status_code == 409

def test_peaks_compute_silent(tmp_path):
    from lecturesum import peaks
    p = tmp_path / "s.wav"
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 8000)
    out = peaks.compute(str(p), n=600)
    assert len(out) == 600 and max(out) == 0.0

def test_settings_put_ignores_unknown(client):
    c, _ = client
    r = c.put("/api/settings", json={"bogus": 1, "theme": "dark"})
    assert r.status_code == 200
    s = c.get("/api/settings").json()
    assert "bogus" not in s and s["theme"] == "dark"

def test_import_unexpected_error_leaves_no_job(client, monkeypatch):
    from lecturesum import storage
    c, db = client
    def boom(*a, **k): raise RuntimeError("x")
    monkeypatch.setattr(storage, "import_file", boom)
    with pytest.raises(RuntimeError):
        c.post("/api/jobs", files={"file": ("lec.wav", wav_bytes(), "audio/wav")})
    assert db.list() == []

def test_peaks_decode_failure_raises(tmp_path):
    from lecturesum import peaks
    p = tmp_path / "bad.wav"; p.write_bytes(b"garbage")
    with pytest.raises(RuntimeError):
        peaks.compute(str(p))


def test_foreign_origin_and_host_rejected(client):
    c, _ = client
    assert c.post("/api/claude/check", headers={"Origin": "http://evil.com"}).status_code == 403
    assert c.get("/api/settings", headers={"Origin": "http://evil.com"}).status_code == 200
    assert c.put("/api/settings", json={"theme": "dark"}, headers={"Origin": "http://127.0.0.1:5555"}).status_code == 200
    assert c.get("/api/settings", headers={"Host": "evil.com"}).status_code == 400


def test_list_has_no_segments_but_count(client):
    c, db = client
    j = c.post("/api/jobs", files={"file": ("lec.wav", wav_bytes(), "audio/wav")}).json()
    db.update(j["id"], segments=[{"start": 0, "end": 1, "text": "a"}, {"start": 1, "end": 2, "text": "b"}])
    lst = c.get("/api/jobs").json()[0]
    assert "segments" not in lst and lst["segment_count"] == 2
    one = c.get(f"/api/jobs/{j['id']}").json()
    assert len(one["segments"]) == 2 and one["segment_count"] == 2
    assert db.any_busy() is False
    db.update(j["id"], status="transcribing")
    assert db.any_busy() is True


def test_import_use_local(client, tmp_path, monkeypatch):
    from lecturesum import config as cfg
    c, _ = client
    c.put("/api/settings", json={"audio_dir": "/Volumes/__nope__/LS"})
    monkeypatch.setitem(cfg.DEFAULTS, "audio_dir", str(tmp_path / "local"))
    r = c.post("/api/jobs", files={"file": ("lec.wav", wav_bytes(), "audio/wav")}, data={"use_local": "1"})
    assert r.status_code == 200 and r.json()["audio_path"].startswith(str(tmp_path / "local"))


def test_validation_422(client):
    c, _ = client
    f = {"file": ("lec.wav", wav_bytes(), "audio/wav")}
    assert c.post("/api/jobs", files=f, data={"type": "bogus"}).status_code == 422
    assert c.post("/api/jobs", files=f, data={"lang": "english"}).status_code == 422
    j = c.post("/api/jobs", files=f, data={"lang": "th"}).json()
    assert c.patch(f"/api/jobs/{j['id']}", json={"type": "x"}).status_code == 422
    assert c.patch(f"/api/jobs/{j['id']}", json={"lang": "EN!"}).status_code == 422
    assert c.patch(f"/api/jobs/{j['id']}", json={"lang": "auto", "type": "memo"}).status_code == 200


def test_settings_validation_and_move_rejected_while_recording(client, tmp_path):
    c, db = client
    assert c.put("/api/settings", json={"audio_dir": ""}).status_code == 422
    assert c.put("/api/settings", json={"audio_dir": "rel/path"}).status_code == 422
    assert c.put("/api/settings", json={"vault_path": str(tmp_path / "nonexistent")}).status_code == 422
    db.create_job(title="r", type="memo", course=None, lang="auto", audio_path=None, status="recording")
    r = c.put("/api/settings", json={"audio_dir": str(tmp_path / "other"), "move_existing": True})
    assert r.status_code == 409
    assert c.get("/api/settings").json()["audio_dir"] == str(tmp_path / "audio")


def test_peaks_timeout_422(client, monkeypatch):
    import subprocess
    from lecturesum import peaks
    c, _ = client
    j = c.post("/api/jobs", files={"file": ("lec.wav", wav_bytes(), "audio/wav")}).json()
    def boom(*a, **k): raise subprocess.TimeoutExpired("ffmpeg", 1)
    monkeypatch.setattr(peaks, "compute", boom)
    assert c.get(f"/api/jobs/{j['id']}/peaks").status_code == 422


def test_sse_stops_when_closing(client):
    from lecturesum import events
    c, _ = client
    events.closing.set()  # a stream opened now must end instead of looping forever
    with c.stream("GET", "/api/events") as r:
        assert r.status_code == 200
        assert list(r.iter_text()) == []


def test_fs_guard_timeout_and_suggest_pending(tmp_path, monkeypatch):
    import time
    from lecturesum import fs_guard, config, storage
    assert fs_guard.run(lambda: 5) == (True, 5)
    t0 = time.monotonic()
    assert fs_guard.run(lambda: time.sleep(2), timeout=0.1) == (False, None)
    assert time.monotonic() - t0 < 1
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path / "h"))
    config.save({"vault_path": str(tmp_path)})
    real = fs_guard.timed_out
    monkeypatch.setattr(fs_guard, "timed_out", lambda fn, timeout=3.0, key=None: real(lambda: time.sleep(1), 0.1))
    from fastapi.testclient import TestClient
    from lecturesum.db import DB
    from lecturesum.server import create_app
    from lecturesum.worker import Worker
    db = DB(tmp_path / "t.db")
    c = TestClient(create_app(db, Worker(db, backend=None)), base_url="http://127.0.0.1")
    r = c.get("/api/courses/suggest")
    assert r.json() == [] and r.headers["X-Vault-Pending"] == "1"
    assert c.put("/api/settings", json={"vault_path": str(tmp_path / "nope")}).status_code == 200
    st = storage.status(str(tmp_path))
    assert st.pending and not st.available


def test_fs_guard_concurrent_callers_share_result():
    import threading, time
    from lecturesum import fs_guard
    fs_guard._cache.clear(); fs_guard._inflight.clear()
    calls, out = [], []

    def fn():
        calls.append(1)
        time.sleep(0.2)
        return "x"
    ts = [threading.Thread(target=lambda: out.append(fs_guard.timed_out(fn, 2, key="k"))) for _ in range(2)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert out == [(True, "x", False)] * 2 and len(calls) == 1


def test_fs_guard_slow_then_late_cache():
    import time
    from lecturesum import fs_guard
    fs_guard._cache.clear(); fs_guard._inflight.clear()
    calls = []

    def slow():
        calls.append(1)
        time.sleep(0.4)
        return "x"
    assert fs_guard.timed_out(slow, 0.05, key="k2") == (False, None, True)
    assert fs_guard.timed_out(slow, 0.05, key="k2") == (False, None, True)
    assert len(calls) == 1
    time.sleep(0.6)
    assert fs_guard.timed_out(slow, 0.05, key="k2") == (True, "x", False)
    assert len(calls) == 1


def test_slow_used_scan_not_pending(tmp_path, monkeypatch):
    import time
    from lecturesum import storage, fs_guard
    fs_guard._cache.clear(); fs_guard._inflight.clear()
    monkeypatch.setattr(storage, "_used_bytes", lambda p: time.sleep(0.5) or 7)
    st = storage.status(str(tmp_path), timeout=0.1)
    assert st.available and not st.pending and st.used_bytes == 0

def test_patch_job_course_syncs_course_id(client):
    c, db = client
    j = c.post("/api/jobs", files={"file": ("lec.wav", wav_bytes(), "audio/wav")}).json()
    r = c.patch(f"/api/jobs/{j['id']}", json={"course": "NewC"}).json()
    cid = c.get("/api/courses").json()[0]["id"]
    assert r["course"] == "NewC" and db.get(j["id"]).course_id == cid
    c.patch(f"/api/jobs/{j['id']}", json={"course": ""})
    assert db.get(j["id"]).course_id is None
    c.patch(f"/api/jobs/{j['id']}", json={"course_id": cid})
    assert db.get(j["id"]).course == "NewC"
