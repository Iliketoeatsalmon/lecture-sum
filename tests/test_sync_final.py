"""Final-review fixes: pre-body auth gate, epoch/reset, streaming uploads, minors."""
import asyncio
import tomllib
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lecturesum import core, paths, pdfinfo
from lecturesum.catalog import Catalog
from lecturesum.db import DB
from lecturesum.sync import app as sync_app, schema, uploads
from lecturesum.sync.app import create_sync_app
from lecturesum.sync.auth import Auth, PairError

ID = "a1b2c3d4e5f6"
ID2 = "0123456789ab"
ID3 = "fedcba987654"


class W:
    def wake(self):
        pass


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
    app = create_sync_app(db, cat, W(), auth, "ab" * 32)
    c = TestClient(app)
    code, _ = auth.new_pair_code()
    tok = c.post("/sync/v1/pair", json={"code": code, "device_name": "iPad"}).json()["token"]
    c.headers["Authorization"] = f"Bearer {tok}"
    return c, db, cat, auth, app, tok


# ---- C1
def test_unauth_bodies_rejected_before_read(env):
    c, db, cat, auth, app, tok = env
    anon = TestClient(app)
    for path, ctype in (("/sync/v1/courses", "application/json"),
                        ("/sync/v1/uploads/a1b2c3d4e5f6/finish", "application/json"),
                        ("/sync/v1/courses/a1b2c3d4e5f6/documents", "multipart/form-data; boundary=XyZ")):
        pulled = [0]

        def gen():
            yield b'{"x":"'
            for _ in range(64):
                pulled[0] += 1 << 20
                yield b"a" * (1 << 20)
        r = anon.post(path, content=gen(), headers={"content-type": ctype})
        assert r.status_code == 401 and r.json() == {"detail": "unauthorized"}, path
        assert r.headers["www-authenticate"] == "Bearer"
        assert pulled[0] <= 4 << 20, (path, pulled[0] >> 20)


def test_pair_and_json_size_caps(env):
    c, db, cat, auth, app, tok = env
    anon = TestClient(app)
    r = anon.post("/sync/v1/pair", json={"code": "x" * 5000})
    assert r.status_code == 413

    def gen():
        yield b'{"code":"x"}'
    assert anon.post("/sync/v1/pair", content=gen(), headers={"content-type": "application/json"}).status_code == 413
    r = c.post("/sync/v1/courses", json={"id": ID, "name": "x" * 70000})
    assert r.status_code == 413
    assert c.post("/sync/v1/courses", json={"id": ID, "name": "Math"}).status_code == 201


# ---- I1
def test_epoch_in_hello_and_changes(env):
    c, db, *_ = env
    h = TestClient(c.app).get("/sync/v1/hello").json()
    assert h["epoch"] == schema.epoch(db) and len(h["epoch"]) >= 8
    datetime.fromisoformat(h["server_time"]).utcoffset() is not None
    d = c.get("/sync/v1/changes").json()
    assert d["epoch"] == h["epoch"] and d["reset"] is False and d["server_time"]
    schema.install(db)
    assert schema.epoch(db) == h["epoch"]


def test_reset_when_since_beyond_latest(env):
    c, db, cat, *_ = env
    cat.create_course("M", course_id=ID)
    latest = schema.latest_seq(db)
    d = c.get(f"/sync/v1/changes?since={latest + 50}").json()
    assert d["reset"] is True and d["cursor"] == 0 and d["more"] is True and d["items"] == []
    assert d["epoch"] and d["server_time"]
    d = c.get(f"/sync/v1/changes?since={latest + 50}&wait=5").json()
    assert d["reset"] is True


def test_existing_install_gets_epoch(tmp_path):
    db = DB(tmp_path / "o.db")
    Catalog(db)
    schema.install(db)
    with db.lock:
        db.conn.execute("DELETE FROM meta WHERE key='sync_epoch'")
        db.conn.commit()
    schema.install(db)
    assert schema.epoch(db)


# ---- I2
def _put_stream(app, tok, upload_id, offset, chunks, disconnect=False):
    scope = {"type": "http", "method": "PUT", "path": f"/sync/v1/uploads/{upload_id}", "raw_path": b"",
             "query_string": f"offset={offset}".encode(), "headers": [(b"authorization", f"Bearer {tok}".encode())],
             "http_version": "1.1", "scheme": "https", "server": ("t", 1), "client": ("t", 2), "root_path": ""}
    msgs = [{"type": "http.request", "body": ch, "more_body": True} for ch in chunks]
    if not disconnect:
        msgs.append({"type": "http.request", "body": b"", "more_body": False})
    out = []

    async def receive():
        if msgs:
            return msgs.pop(0)
        if disconnect:
            return {"type": "http.disconnect"}
        await asyncio.sleep(10)

    async def send(m):
        out.append(m)
    asyncio.run(app(scope, receive, send))
    return out


def test_disconnect_keeps_partial_bytes(env):
    c, db, cat, auth, app, tok = env
    _put_stream(app, tok, ID2, 0, [b"AAAA", b"BB"], disconnect=True)
    assert uploads.part_path(ID2).read_bytes() == b"AAAABB"
    assert c.get(f"/sync/v1/uploads/{ID2}").json() == {"offset": 6}
    assert uploads.acquire(ID2)  # busy flag released after the disconnect
    uploads.release(ID2)
    assert c.put(f"/sync/v1/uploads/{ID2}?offset=6", content=b"CC").json() == {"offset": 8}


def test_whole_file_single_put_and_mismatch(env):
    c, *_ = env
    big = b"z" * (9 << 20)  # larger than the old 8 MB chunk cap
    assert c.put(f"/sync/v1/uploads/{ID2}?offset=0", content=big).json() == {"offset": len(big)}
    r = c.put(f"/sync/v1/uploads/{ID2}?offset=5", content=b"x")
    assert r.status_code == 409 and r.json() == {"offset": len(big)}


def test_concurrent_put_and_finish_busy(env):
    c, db, cat, *_ = env
    cat.create_course("M", course_id=ID)
    c.put(f"/sync/v1/uploads/{ID2}?offset=0", content=b"AA")
    assert uploads.acquire(ID2)
    try:
        r = c.put(f"/sync/v1/uploads/{ID2}?offset=2", content=b"B")
        assert r.status_code == 409 and r.json() == {"detail": "busy", "offset": 2}
        r = c.post(f"/sync/v1/uploads/{ID2}/finish", json={"kind": "job", "id": ID, "course_id": ID})
        assert r.status_code == 409 and r.json()["detail"] == "busy"
    finally:
        uploads.release(ID2)


def test_total_cap_413(env, monkeypatch):
    c, *_ = env
    monkeypatch.setattr(uploads, "MAX_TOTAL", 8)
    r = c.put(f"/sync/v1/uploads/{ID2}?offset=0", content=b"x" * 9)
    assert r.status_code == 413


def test_document_finish(env):
    c, db, cat, *_ = env
    cat.create_course("M", course_id=ID)
    u = f"/sync/v1/uploads/{ID2}"
    c.put(u + "?offset=0", content=b"%PDF-1.4 hello")
    body = {"kind": "document", "id": ID3, "course_id": ID, "title": "Slides 1"}
    r = c.post(u + "/finish", json=body)
    assert r.status_code == 201, r.text
    assert r.json()["id"] == ID3 and r.json()["title"] == "Slides 1" and "path" not in r.json()
    assert not uploads.part_path(ID2).exists() and Path(cat.document(ID3).path).is_file()
    assert c.post(u + "/finish", json=body).status_code == 200  # idempotent
    # same content under a different id -> duplicate with the existing id
    c.put(f"/sync/v1/uploads/{ID}?offset=0", content=b"%PDF-1.4 hello")
    r = c.post(f"/sync/v1/uploads/{ID}/finish", json={**body, "id": ID2})
    assert r.status_code == 200 and r.json()["duplicate"] is True and r.json()["id"] == ID3
    # invalid PDF -> 422
    monkey = pdfinfo.inspect
    def bad(p):
        raise pdfinfo.PdfError("bad pdf")
    pdfinfo.inspect = bad
    try:
        c.put(f"/sync/v1/uploads/{ID2}?offset=0", content=b"junk")
        r = c.post(f"/sync/v1/uploads/{ID2}/finish", json={**body, "id": "111111111111"})
        assert r.status_code == 422
    finally:
        pdfinfo.inspect = monkey


# ---- minors
def test_version_matches_pyproject():
    py = tomllib.loads((Path(__file__).resolve().parent.parent / "pyproject.toml").read_text())
    assert sync_app._version() == py["project"]["version"]


def test_pair_non_string_values(env):
    c, db, cat, auth, app, tok = env
    anon = TestClient(app)
    for body in ({"code": 123}, {"code": ["a"], "device_name": "x"}, {"code": "A", "device_name": 5},
                 {"code": "A", "device_id": 7}, {"code": None}):
        assert anon.post("/sync/v1/pair", json=body).status_code == 401
    code, _ = auth.new_pair_code()
    r = anon.post("/sync/v1/pair", json={"code": code, "device_name": "iPad"})
    assert r.status_code == 200 and not db.conn.in_transaction
    with pytest.raises(PairError):
        auth.pair(1, "x", None)


def test_doc_delete_cascades_ink_with_tombstones(env):
    c, db, cat, *_ = env
    cat.create_course("M", course_id=ID)
    c.post(f"/sync/v1/courses/{ID}/documents", files={"file": ("a.pdf", b"%PDF-1.4 x", "a/b")}, data={"id": ID2})
    c.put(f"/sync/v1/documents/{ID2}/ink/1", content=b"i", headers={"X-Updated-At": "2026-01-01T00:00:00"})
    cur = c.get("/sync/v1/changes").json()["cursor"]
    with db.lock:
        db.conn.execute("DELETE FROM documents WHERE id=?", (ID2,))
        db.conn.commit()
        assert db.conn.execute("SELECT COUNT(*) FROM ink").fetchone()[0] == 0
    items = c.get(f"/sync/v1/changes?since={cur}").json()["items"]
    assert {(i["entity"], i["id"], i["op"]) for i in items} == {("document", ID2, "delete"),
                                                                 ("ink", f"{ID2}:1", "delete")}


def test_feed_payload_no_stale_fields_and_no_segment_parse(env, monkeypatch):
    c, db, cat, *_ = env
    cat.create_course("M", course_id=ID)
    c.post(f"/sync/v1/courses/{ID}/documents", files={"file": ("a.pdf", b"%PDF-1.4 x", "a/b")}, data={"id": ID2})
    job = db.create_job(title="t", type="lecture", course="M", lang="en", audio_path="/x", course_id=ID,
                        job_id=ID3)
    db.update(job.id, segments=[{"start": 0, "end": 1, "text": "hi"}])
    from lecturesum import db as dbmod

    class NoLoads:
        def __getattr__(self, n):
            if n == "loads":
                raise AssertionError("segments parsed")
            return getattr(__import__("json"), n)
    with monkeypatch.context() as m:
        m.setattr(dbmod, "json", NoLoads())
        d = c.get("/sync/v1/changes").json()
    by = {i["entity"]: i["data"] for i in d["items"]}
    assert "lecture_count" not in by["course"] and "document_count" not in by["course"]
    assert "course_name" not in by["document"]
    assert by["job"]["segment_count"] == 1 and "segments" not in by["job"]
    assert "lecture_count" not in c.get("/sync/v1/courses").json()[0]


def test_ink_future_timestamp_422(env):
    c, db, cat, *_ = env
    cat.create_course("M", course_id=ID)
    c.post(f"/sync/v1/courses/{ID}/documents", files={"file": ("a.pdf", b"%PDF-1.4 x", "a/b")}, data={"id": ID2})
    fut = (datetime.now().astimezone() + timedelta(days=2)).isoformat()
    assert c.put(f"/sync/v1/documents/{ID2}/ink/1", content=b"i", headers={"X-Updated-At": fut}).status_code == 422
    ok = (datetime.now().astimezone() + timedelta(hours=1)).isoformat()
    assert c.put(f"/sync/v1/documents/{ID2}/ink/1", content=b"i", headers={"X-Updated-At": ok}).status_code == 200
