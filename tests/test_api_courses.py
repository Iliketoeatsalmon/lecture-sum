import pytest
from fastapi.testclient import TestClient
from lecturesum import config
from lecturesum.catalog import Catalog
from lecturesum.db import DB
from lecturesum.server import create_app
from lecturesum.worker import Worker
from tests.test_server import wav_bytes


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path / "home"))
    config.save({"audio_dir": str(tmp_path / "audio")})
    db = DB(tmp_path / "t.db")
    return TestClient(create_app(db, Worker(db, backend=None)), base_url="http://127.0.0.1"), db


def imp(c, **data):
    return c.post("/api/jobs", files={"file": ("l.wav", wav_bytes(), "audio/wav")}, data={"type": "lecture", **data})


def test_crud_and_errors(client):
    c, _ = client
    r = c.post("/api/courses", json={"name": "  EE   101 "})
    assert r.status_code == 201 and r.json()["name"] == "EE 101"
    cid = r.json()["id"]
    assert c.post("/api/courses", json={"name": "ee 101"}).status_code == 409
    assert c.post("/api/courses", json={"name": "   "}).status_code == 422
    assert c.post("/api/courses", json={"name": "x" * 81}).status_code == 422
    assert c.post("/api/courses", json={"name": "A", "color": "red"}).status_code == 422
    c.post("/api/courses", json={"name": "B"})
    assert c.patch(f"/api/courses/{cid}", json={"name": "b"}).status_code == 409
    assert c.patch(f"/api/courses/{cid}", json={"name": " "}).status_code == 422
    assert c.patch(f"/api/courses/{cid}", json={"color": "#112233"}).json()["color"] == "#112233"
    lst = c.get("/api/courses").json()
    assert [x["name"] for x in lst] == ["B", "EE 101"] and lst[0]["lecture_count"] == 0
    assert c.get("/api/courses/suggest").json() == []  # not shadowed by /{id}
    assert c.get("/api/courses/nope").status_code == 404
    assert c.delete(f"/api/courses/{cid}").status_code == 200


def test_import_course_id_and_legacy_name(client):
    c, db = client
    a = c.post("/api/courses", json={"name": "EE101"}).json()
    j = imp(c, course_id=a["id"]).json()
    assert j["course_id"] == a["id"] and j["course"] == "EE101"
    j2 = imp(c, course="New  Course").json()
    assert j2["course"] == "New Course" and j2["course_id"]
    assert any(x["name"] == "New Course" for x in c.get("/api/courses").json())
    assert imp(c, course_id="bogus").status_code == 422


def test_detail_only_that_course_and_rename_and_delete(client):
    c, _ = client
    a = c.post("/api/courses", json={"name": "A"}).json()
    b = c.post("/api/courses", json={"name": "B"}).json()
    imp(c, course_id=a["id"]); imp(c, course_id=b["id"])
    d = c.get(f"/api/courses/{a['id']}").json()
    assert len(d["lectures"]) == 1 and d["lectures"][0]["course"] == "A" and d["documents"] == []
    assert "segments" not in d["lectures"][0] and d["lecture_count"] == 1
    c.patch(f"/api/courses/{a['id']}", json={"name": "A2"})
    assert c.get(f"/api/courses/{a['id']}").json()["lectures"][0]["course"] == "A2"
    assert c.delete(f"/api/courses/{a['id']}").status_code == 409
    assert c.delete(f"/api/courses/{a['id']}?archive=1").status_code == 200
    assert [x["name"] for x in c.get("/api/courses").json()] == ["B"]


def test_recording_and_native_course_id(client):
    c, _ = client
    a = c.post("/api/courses", json={"name": "A"}).json()
    r = c.post("/api/recordings", json={"type": "lecture", "course_id": a["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["course_id"] == a["id"] and r.json()["course"] == "A"
    assert c.post("/api/recordings", json={"type": "lecture", "course_id": "bogus"}).status_code == 422
    assert c.post("/api/native/start", json={"type": "lecture", "course_id": "bogus"}).status_code == 422


def test_catalog_normalise_rename_orphans_and_case(tmp_path):
    db = DB(tmp_path / "t.db"); cat = Catalog(db)
    a = cat.create_course(" X   Y ")
    assert a.name == "X Y"
    with pytest.raises(ValueError, match="duplicate"):
        cat.create_course("x y")
    with pytest.raises(ValueError, match="empty"):
        cat.create_course("  ")
    assert cat.ensure_course("x  y").id == a.id
    orphan = db.create_job(title="L", type="lecture", course="X Y", lang="auto", audio_path=None)
    cat.update_course(a.id, name="Z")
    j = db.get(orphan.id)
    assert j.course == "Z" and j.course_id == a.id
    cat.migrate([{"name": "  "}, {"name": "q   r"}])
    assert [x.name for x in cat.courses()] == ["Z", "q r"]


def test_include_archived_and_restore(client):
    c, _ = client
    a = c.post("/api/courses", json={"name": "A"}).json()
    imp(c, course_id=a["id"])
    assert c.delete(f"/api/courses/{a['id']}?archive=1").status_code == 200
    assert c.get("/api/courses").json() == []
    allc = c.get("/api/courses?include_archived=1").json()
    assert [x["name"] for x in allc] == ["A"] and allc[0]["archived"] is True
    assert c.patch(f"/api/courses/{a['id']}", json={"archived": "x"}).status_code == 422
    r = c.patch(f"/api/courses/{a['id']}", json={"archived": False})
    assert r.status_code == 200 and r.json()["archived"] is False
    assert [x["name"] for x in c.get("/api/courses").json()] == ["A"]


def test_documents_pack_status_filter(tmp_path):
    from lecturesum.catalog import Catalog
    cat = Catalog(DB(tmp_path / "f.db"))
    k = cat.create_course("K")
    for i, st in enumerate(["none", "queued", "working", "done"]):
        d = cat.create_document(course_id=k.id, title=str(i), filename="f.pdf", path="/x", pages=1, size=1, sha256=str(i))
        cat.update_document(d.id, pack_status=st)
    assert sorted(d.title for d in cat.documents(pack_status="queued,working")) == ["1", "2"]
