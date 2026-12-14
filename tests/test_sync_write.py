import pytest
from fastapi.testclient import TestClient

from lecturesum import core, paths, pdfinfo
from lecturesum.catalog import Catalog
from lecturesum.db import DB
from lecturesum.sync import schema, uploads
from lecturesum.sync.app import create_sync_app
from lecturesum.sync.auth import Auth

ID = "a1b2c3d4e5f6"
ID2 = "0123456789ab"


class W:
    woke = 0

    def wake(self):
        W.woke += 1


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(core, "probe_audio", lambda p: ("2026-01-05", 30.0))
    monkeypatch.setattr(pdfinfo, "inspect", lambda p: {"pages": 3})
    from lecturesum import config
    monkeypatch.setattr(config, "load", lambda: {"audio_dir": str(tmp_path / "audio"), "default_lang": "en"})
    db = DB(tmp_path / "t.db")
    cat = Catalog(db)
    schema.install(db)
    auth = Auth(db)
    c = TestClient(create_sync_app(db, cat, W(), auth, "ab" * 32))
    code, _ = auth.new_pair_code()
    tok = c.post("/sync/v1/pair", json={"code": code, "device_name": "iPad"}).json()["token"]
    c.headers["Authorization"] = f"Bearer {tok}"
    return c, db, cat


def test_course_idempotent_and_clash(env):
    c, db, cat = env
    r = c.post("/sync/v1/courses", json={"id": ID, "name": "Math"})
    assert r.status_code == 201 and r.json()["id"] == ID
    r = c.post("/sync/v1/courses", json={"id": ID, "name": "Other"})
    assert r.status_code == 200 and r.json()["name"] == "Math"
    assert len(cat.courses()) == 1
    r = c.post("/sync/v1/courses", json={"id": ID2, "name": "math"})
    assert r.status_code == 409 and r.json()["id"] == ID
    assert c.post("/sync/v1/courses", json={"id": "ABC", "name": "x"}).status_code == 422
    assert c.post("/sync/v1/courses", json={"id": "a1b2c3d4e5f6\n", "name": "x"}).status_code == 422


def test_document_create_idempotent_and_dup(env):
    c, db, cat = env
    cat.create_course("M", course_id=ID)
    f = {"file": ("a.pdf", b"%PDF-1.4 hi", "application/pdf")}
    r = c.post(f"/sync/v1/courses/{ID}/documents", files=f, data={"id": ID2})
    assert r.status_code == 201 and r.json()["id"] == ID2 and "path" not in r.json()
    r = c.post(f"/sync/v1/courses/{ID}/documents", files=f, data={"id": ID2})
    assert r.status_code == 200 and r.json()["id"] == ID2
    r = c.post(f"/sync/v1/courses/{ID}/documents", files=f, data={"id": "ffffffffffff"})
    assert r.status_code == 200 and r.json()["duplicate"] is True and r.json()["id"] == ID2
    assert c.post(f"/sync/v1/courses/{ID}/documents", files=f, data={"id": "zz"}).status_code == 422
    assert c.post("/sync/v1/courses/nope0000000a/documents", files=f, data={"id": ID}).status_code == 404


def test_pack(env):
    c, db, cat = env
    cat.create_course("M", course_id=ID)
    c.post(f"/sync/v1/courses/{ID}/documents", files={"file": ("a.pdf", b"%PDF-1.4", "a/b")}, data={"id": ID2})
    assert c.post(f"/sync/v1/documents/{ID2}/pack").json()["pack_status"] == "queued"
    assert c.post(f"/sync/v1/documents/{ID2}/pack").status_code == 409
    assert c.post("/sync/v1/documents/nope/pack").status_code == 404


def test_upload_resume_finish(env):
    c, db, cat = env
    cat.create_course("M", course_id=ID)
    u = f"/sync/v1/uploads/{ID2}"
    assert c.get(u).json() == {"offset": 0}
    assert c.put(u + "?offset=0", content=b"AAAA").json() == {"offset": 4}
    r = c.put(u + "?offset=0", content=b"BB")
    assert r.status_code == 409 and r.json() == {"offset": 4}
    assert c.put(u + "?offset=4", content=b"BB").json() == {"offset": 6}
    body = {"kind": "job", "id": ID, "course_id": ID, "title": "L1", "type": "lecture", "lang": "en",
            "recorded_at": "2026-01-05T10:00:00", "pins": [{"t": 1.5, "label": "x"}]}
    r = c.post(u + "/finish", json=body)
    assert r.status_code == 201, r.text
    j = r.json()
    assert j["id"] == ID and j["status"] == "queued" and j["pins"] == [{"t": 1.5, "label": "x"}]
    assert j["created_at"] == "2026-01-05T10:00:00.000000" and "audio_path" not in j
    assert not uploads.part_path(ID2).exists()
    assert W.woke >= 1
    r = c.post(u + "/finish", json=body)
    assert r.status_code == 200 and r.json()["id"] == ID and len(db.list()) == 1
    assert db.pins(ID) == [{"t": 1.5, "label": "x"}]


def test_finish_validation(env):
    c, db, cat = env
    u = f"/sync/v1/uploads/{ID2}"
    c.put(u + "?offset=0", content=b"A")
    base = {"kind": "job", "id": ID, "course_id": ID, "title": "t", "type": "lecture"}
    assert c.post(u + "/finish", json=base).status_code == 404
    cat.create_course("M", course_id=ID)
    assert c.post(u + "/finish", json={**base, "type": "bad"}).status_code == 422
    assert c.post(u + "/finish", json={**base, "lang": "xx1"}).status_code == 422
    assert c.post(u + "/finish", json={**base, "pins": [{"t": 1, "label": "a" * 201}]}).status_code == 422
    assert c.post(u + "/finish", json={**base, "pins": [{"t": 1, "label": ""}] * 501}).status_code == 422
    assert c.post(u + "/finish", json={**base, "id": "bad"}).status_code == 422
    assert c.get("/sync/v1/uploads/bad").status_code == 422
    assert c.post(f"/sync/v1/uploads/{ID}/finish", json=base).status_code == 404  # no upload


def test_size_limits(env, monkeypatch):
    c, db, cat = env
    monkeypatch.setattr(uploads, "MAX_CHUNK", 10)
    u = f"/sync/v1/uploads/{ID2}"
    assert c.put(u + "?offset=0", content=b"x" * 11).status_code == 413
    monkeypatch.setattr(uploads, "MAX_TOTAL", 12)
    assert c.put(u + "?offset=0", content=b"x" * 10).status_code == 200
    assert c.put(u + "?offset=10", content=b"x" * 3).status_code == 413
    from lecturesum.sync import api_write
    monkeypatch.setattr(api_write, "MAX_INK", 5)
    cat.create_course("M", course_id=ID)
    c.post(f"/sync/v1/courses/{ID}/documents", files={"file": ("a.pdf", b"%PDF-1.4", "a/b")}, data={"id": ID2})
    h = {"X-Updated-At": "2026-01-01T00:00:00"}
    assert c.put(f"/sync/v1/documents/{ID2}/ink/1", content=b"123456", headers=h).status_code == 413


def test_sweep(env, tmp_path):
    import os
    uploads.append(ID, 0, b"x")
    old = uploads.part_path(ID)
    os.utime(old, (1, 1))
    uploads.append(ID2, 0, b"x")
    uploads.sweep_uploads(48)
    assert not old.exists() and uploads.part_path(ID2).exists()


def test_ink_lww(env):
    c, db, cat = env
    cat.create_course("M", course_id=ID)
    c.post(f"/sync/v1/courses/{ID}/documents", files={"file": ("a.pdf", b"%PDF-1.4", "a/b")}, data={"id": ID2})
    p = f"/sync/v1/documents/{ID2}/ink"
    T = lambda t: {"X-Updated-At": t}
    assert c.put(p + "/1", content=b"new").status_code == 422
    assert c.put(p + "/1", content=b"x", headers=T("garbage")).status_code == 422
    assert c.put(p + "/0", content=b"x", headers=T("2026-01-02T00:00:00")).status_code == 422
    assert c.put(p + "/4", content=b"x", headers=T("2026-01-02T00:00:00")).status_code == 422
    assert c.put(f"/sync/v1/documents/nope/ink/1", content=b"x", headers=T("2026-01-02T00:00:00")).status_code == 404
    assert c.put(p + "/1", content=b"v2", headers=T("2026-01-02T00:00:00")).status_code == 200
    r = c.put(p + "/1", content=b"old", headers=T("2026-01-01T00:00:00"))
    assert r.status_code == 409 and r.json() == {"updated_at": "2026-01-02T00:00:00"}
    assert c.put(p + "/1", content=b"v2", headers=T("2026-01-02T00:00:00")).status_code == 200
    assert c.put(p + "/1", content=b"v3", headers=T("2026-01-03T00:00:00")).status_code == 200
    r = c.get(p + "/1")
    assert r.content == b"v3" and r.headers["x-updated-at"] == "2026-01-03T00:00:00"
    assert r.headers["content-type"] == "application/octet-stream"
    assert c.get(p).json() == [{"page": 1, "updated_at": "2026-01-03T00:00:00", "size": 2}]
    assert db.conn.execute("SELECT device_id FROM ink").fetchone()[0]
    ch = c.get("/sync/v1/changes").json()["items"]
    assert any(i.get("entity") == "ink" for i in ch)
    assert c.delete(p + "/1").status_code == 200 and c.get(p + "/1").status_code == 404


def _race(fn, n=6):
    import threading
    bar = threading.Barrier(n)

    def go():
        bar.wait()
        out.append(fn())
    out, ts = [], [threading.Thread(target=go) for _ in range(n)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return out


def test_concurrent_creates(env):
    c, db, cat = env
    rs = _race(lambda: c.post("/sync/v1/courses", json={"id": ID, "name": "Math"}).status_code)
    assert sorted(set(rs)) in ([200, 201], [201]) and rs.count(201) == 1 and len(cat.courses()) == 1
    f = {"file": ("a.pdf", b"%PDF-1.4 hi", "application/pdf")}
    rs = _race(lambda: c.post(f"/sync/v1/courses/{ID}/documents", files=f, data={"id": ID2}).status_code)
    assert set(rs) <= {200, 201} and rs.count(201) <= 1
    assert len(cat.documents()) == 1
    from pathlib import Path
    assert Path(cat.document(ID2).path).is_file()
    c.put(f"/sync/v1/uploads/{ID2}?offset=0", content=b"A")
    body = {"kind": "job", "id": ID, "course_id": ID, "title": "t"}
    rs = _race(lambda: c.post(f"/sync/v1/uploads/{ID2}/finish", json=body).status_code)
    assert set(rs) <= {200, 201} and rs.count(201) == 1 and len(db.list()) == 1


def test_finish_ext_and_recorded_at(env):
    c, db, cat = env
    cat.create_course("M", course_id=ID)
    u = f"/sync/v1/uploads/{ID2}"
    c.put(u + "?offset=0", content=b"AA")
    base = {"kind": "job", "id": ID, "course_id": ID, "title": "t"}
    assert c.post(u + "/finish", json={**base, "recorded_at": "garbage"}).status_code == 422
    assert c.post(u + "/finish", json={**base, "ext": "exe"}).status_code == 422
    r = c.post(u + "/finish", json={**base, "ext": "mp3"})
    assert r.status_code == 201
    assert db.get(ID).audio_path.endswith(".mp3")
    c.put(f"/sync/v1/uploads/{ID}?offset=0", content=b"AA")
    r = c.post(f"/sync/v1/uploads/{ID}/finish", json={**base, "id": ID2})
    assert db.get(ID2).audio_path.endswith(".m4a")


def test_ink_missing_doc_404(env):
    c, *_ = env
    for m in (c.get, c.delete):
        assert m(f"/sync/v1/documents/{ID}/ink/1").status_code == 404
    assert c.get(f"/sync/v1/documents/{ID}/ink").status_code == 404


def test_put_waits_for_finish(env, monkeypatch):
    import threading, time
    from lecturesum import importers
    c, db, cat = env
    cat.create_course("M", course_id=ID)
    u = f"/sync/v1/uploads/{ID2}"
    c.put(u + "?offset=0", content=b"AAAA")
    real, inside = importers.import_audio, threading.Event()

    def slow(*a, **k):
        inside.set()
        time.sleep(0.5)
        return real(*a, **k)
    monkeypatch.setattr(importers, "import_audio", slow)
    res = {}
    t = threading.Thread(target=lambda: res.update(r=c.post(u + "/finish", json={
        "kind": "job", "id": ID, "course_id": ID, "title": "t"})))
    t.start()
    assert inside.wait(5)
    t0 = time.time()
    r = c.put(u + "?offset=4", content=b"ZZ")
    t.join()
    assert time.time() - t0 > 0.2  # PUT waited for finish
    assert res["r"].status_code == 201
    import os
    assert os.path.getsize(db.get(ID).audio_path) == 4
    assert r.status_code == 409  # part is gone: offset 0 now (orphan swept later)
