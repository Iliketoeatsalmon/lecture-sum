import re
import threading
import time

import pytest
from fastapi.testclient import TestClient

from lecturesum import events
from lecturesum.catalog import Catalog
from lecturesum.db import DB
from lecturesum.sync import schema
from lecturesum.sync.app import create_sync_app
from lecturesum.sync.auth import Auth

PDF = b"%PDF-1.4\n" + b"x" * 200


@pytest.fixture
def env(tmp_path):
    db = DB(tmp_path / "t.db")
    cat = Catalog(db)
    schema.install(db)
    auth = Auth(db)
    app = create_sync_app(db, cat, None, auth, "ab" * 32)
    c = TestClient(app)
    code, _ = auth.new_pair_code()
    tok = c.post("/sync/v1/pair", json={"code": code, "device_name": "iPad"}).json()["token"]
    c.headers["Authorization"] = f"Bearer {tok}"
    return c, db, cat, auth, tmp_path


def test_hello_and_pair_errors(env):
    c, *_ = env
    anon = TestClient(c.app)
    h = anon.get("/sync/v1/hello").json()
    assert h["name"] == "Lecture Sum" and h["fp"] == "ab" * 32 and h["version"]
    r = anon.post("/sync/v1/pair", json={"code": "BAD", "device_name": "x"})
    assert r.status_code == 401 and r.json() == {"detail": "invalid"}
    for _ in range(6):
        r = anon.post("/sync/v1/pair", json={"code": "BAD", "device_name": "x"})
    assert r.status_code == 423


def test_protected_routes_401(env):
    c, *_ = env
    for path in ("changes", "courses", "jobs/x", "jobs/x/audio", "documents/x", "documents/x/file"):
        for hdr in ({}, {"Authorization": "Bearer nope"}):
            r = TestClient(c.app).get(f"/sync/v1/{path}", headers=hdr)
            assert r.status_code == 401 and r.json() == {"detail": "unauthorized"}


def _doc(cat, tmp, course):
    p = tmp / "a.pdf"
    p.write_bytes(PDF)
    return cat.create_document(course_id=course.id, title="D", filename="a.pdf", path=str(p),
                               pages=1, size=len(PDF), sha256="s")


def test_changes_upserts_and_tombstone(env):
    c, db, cat, _, tmp = env
    course = cat.create_course("Math")
    doc = _doc(cat, tmp, course)
    job = db.create_job(title="L", type="lecture", course="Math", lang="en", audio_path=None)
    out = c.get("/sync/v1/changes?since=0").json()
    got = {(i["entity"], i["id"]): i for i in out["items"]}
    assert got[("course", course.id)]["data"]["name"] == "Math"
    assert "pack_md" not in got[("document", doc.id)]["data"]
    assert got[("job", job.id)]["data"]["segment_count"] == 0
    assert "segments" not in got[("job", job.id)]["data"]
    assert out["more"] is False and out["cursor"] > 0
    db.delete(job.id)
    out2 = c.get(f"/sync/v1/changes?since={out['cursor']}").json()
    assert [(i["entity"], i["op"], i["data"]) for i in out2["items"]] == [("job", "delete", None)]
    # collapse: whole history from 0 shows job as a single delete
    all_ = c.get("/sync/v1/changes?since=0").json()["items"]
    assert [i["op"] for i in all_ if i["entity"] == "job"] == ["delete"]


def test_pagination(env):
    c, db, cat, *_ = env
    for n in range(5):
        cat.create_course(f"C{n}")
    a = c.get("/sync/v1/changes?since=0&limit=2").json()
    assert a["more"] is True and len(a["items"]) == 2
    seen = list(a["items"])
    while a["more"]:
        a = c.get(f"/sync/v1/changes?since={a['cursor']}&limit=2").json()
        seen += a["items"]
    ids = [(i["entity"], i["id"]) for i in seen]
    assert len(ids) == len(set(ids))
    full = c.get("/sync/v1/changes?since=0&limit=1000").json()["items"]
    assert set(ids) == {(i["entity"], i["id"]) for i in full}


def test_longpoll_wakes_early(env):
    c, db, cat, *_ = env
    since = c.get("/sync/v1/changes?since=0&limit=1000").json()["cursor"]

    def later():
        time.sleep(0.3)
        cat.create_course("Late")
        events.bump()
    threading.Thread(target=later).start()
    t = time.monotonic()
    out = c.get(f"/sync/v1/changes?since={since}&wait=10").json()
    assert time.monotonic() - t < 5 and out["items"][0]["data"]["name"] == "Late"
    t = time.monotonic()
    assert c.get(f"/sync/v1/changes?since={out['cursor']}&wait=0.5").json()["items"] == []
    assert time.monotonic() - t >= 0.4


def test_details_and_range(env):
    c, db, cat, _, tmp = env
    course = cat.create_course("M")
    doc = _doc(cat, tmp, course)
    assert "pack_md" in c.get(f"/sync/v1/documents/{doc.id}").json()
    assert c.get("/sync/v1/documents/zzz").status_code == 404
    r = c.get(f"/sync/v1/documents/{doc.id}/file", headers={"Range": "bytes=0-9"})
    assert r.status_code == 206 and r.content == PDF[:10]
    job = db.create_job(title="L", type="lecture", course="M", lang="en", audio_path=None)
    j = c.get(f"/sync/v1/jobs/{job.id}").json()
    assert "segments" in j and "pins" in j and "summary_md" in j
    assert c.get(f"/sync/v1/jobs/{job.id}/audio").status_code == 404
    assert any(x["id"] == course.id for x in c.get("/sync/v1/courses").json())


def test_longpoll_wakes_without_bump(env):
    c, db, cat, *_ = env
    since = c.get("/sync/v1/changes?since=0&limit=1000").json()["cursor"]
    threading.Timer(0.3, lambda: cat.create_course("NoBump")).start()
    t = time.monotonic()
    out = c.get(f"/sync/v1/changes?since={since}&wait=10").json()
    assert time.monotonic() - t < 5 and out["items"][0]["data"]["name"] == "NoBump"


def test_no_server_paths(env):
    c, db, cat, _, tmp = env
    course = cat.create_course("P")
    doc = _doc(cat, tmp, course)
    job = db.create_job(title="L", type="lecture", course="P", lang="en", audio_path=str(tmp / "a.m4a"))
    bad = ("path", "note_path", "audio_path", "transcript_note_path")
    blobs = c.get("/sync/v1/changes?since=0").json()["items"]
    blobs = [i["data"] for i in blobs] + [c.get(f"/sync/v1/documents/{doc.id}").json(),
                                          c.get(f"/sync/v1/jobs/{job.id}").json()]
    for b in blobs:
        assert not set(bad) & set(b)


def test_every_route_requires_auth(env):
    c, *_ = env
    anon = TestClient(c.app)
    n = 0
    def walk(routes):
        for rt in routes:
            if hasattr(rt, "original_router"):
                yield from walk(rt.original_router.routes)
            else:
                yield rt

    for rt in walk(c.app.routes):
        p = getattr(rt, "path", "")
        if hasattr(rt, "original_router") or not p.startswith("/sync/v1/"):
            continue
        if not p.startswith("/sync/v1/") or p.endswith(("/hello", "/pair")):
            continue
        for m in rt.methods - {"HEAD", "OPTIONS"}:
            r = anon.request(m, re.sub(r"\{page\}", "1", re.sub(r"\{\w+\}", "x", p)))
            assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer", p
            n += 1
    assert n >= 6
