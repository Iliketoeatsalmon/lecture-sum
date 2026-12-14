import io
import os

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from lecturesum import api_docs, config
from lecturesum.catalog import Catalog
from lecturesum.db import DB
from lecturesum.server import create_app
from lecturesum.worker import Worker


def pdf_bytes(n=3):
    w = PdfWriter()
    for _ in range(n):
        w.add_blank_page(72, 72)
    b = io.BytesIO()
    w.write(b)
    return b.getvalue()


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path / "home"))
    config.save({"audio_dir": str(tmp_path / "audio")})
    db = DB(tmp_path / "t.db")
    c = TestClient(create_app(db, Worker(db, backend=None)), base_url="http://127.0.0.1")
    cid = c.post("/api/courses", json={"name": "EE"}).json()["id"]
    return c, cid, db


def up(c, cid, data=None, name="My Slides.pdf", **form):
    return c.post(f"/api/courses/{cid}/documents", files={"file": (name, data or pdf_bytes(), "application/pdf")}, data=form)


def test_import_and_serve(ctx):
    c, cid, _ = ctx
    r = up(c, cid)
    assert r.status_code == 200
    d = r.json()
    assert d["pages"] == 3 and d["title"] == "My Slides" and d["course_name"] == "EE"
    assert os.path.isfile(d["path"]) and f"documents/{cid}/" in d["path"]
    f = c.get(f"/api/documents/{d['id']}/file")
    assert f.headers["content-type"] == "application/pdf"
    assert "content-security-policy" not in f.headers and f.headers["x-content-type-options"] == "nosniff"
    assert c.get("/api/documents").json()[0]["pack_md"] is None
    assert c.get(f"/api/documents/{d['id']}").json()["id"] == d["id"]
    assert c.patch(f"/api/documents/{d['id']}", json={"title": "New"}).json()["title"] == "New"


def test_errors_and_duplicate(ctx):
    c, cid, _ = ctx
    assert up(c, cid, b"hello not a pdf").status_code == 422
    assert up(c, "nope").status_code == 404
    first = up(c, cid).json()
    second = up(c, cid)
    assert second.json()["duplicate"] is True and second.json()["id"] == first["id"]
    assert len(c.get(f"/api/documents?course_id={cid}").json()) == 1


def test_too_large(ctx, monkeypatch):
    c, cid, _ = ctx
    monkeypatch.setattr(api_docs, "MAX_BYTES", 100)
    r = up(c, cid)
    assert r.status_code == 413 and "200 MB" in r.json()["detail"]
    assert c.get("/api/documents").json() == []


def test_delete(ctx):
    c, cid, db = ctx
    d = up(c, cid).json()
    cat = Catalog(db)
    cat.update_document(d["id"], pack_status="queued")
    assert c.delete(f"/api/documents/{d['id']}").status_code == 409
    cat.update_document(d["id"], pack_status="done")
    assert c.delete(f"/api/documents/{d['id']}").status_code == 200
    assert not os.path.exists(d["path"]) and c.get(f"/api/documents/{d['id']}").status_code == 404


def test_copy_failure_leaves_nothing(ctx, monkeypatch):
    c, cid, db = ctx
    import shutil

    def boom(src, dst):
        open(dst, "wb").write(b"x")
        raise OSError("disk")
    monkeypatch.setattr(shutil, "copyfile", boom)
    cl = TestClient(c.app, base_url="http://127.0.0.1", raise_server_exceptions=False)
    assert up(cl, cid).status_code == 500
    assert Catalog(db).documents() == []
    from lecturesum import paths
    assert list((paths.home() / "documents").rglob("*.*")) == []


def test_sweep_orphans(ctx):
    c, cid, db = ctx
    from lecturesum import paths
    cat = Catalog(db)
    kw = dict(course_id=cid, title="t", filename="f", pages=1, size=1)
    cat.create_document(path="", sha256="a", **kw)
    keep = cat.create_document(path="/x/y.pdf", sha256="b", **kw)
    cat.update_document(keep.id, pack_status="done")
    part = paths.home() / "documents" / cid / "z.pdf.part"
    part.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(b"x")
    cat.sweep_orphans(paths.home() / "documents")
    assert [d.id for d in cat.documents()] == [keep.id] and not part.exists()


def test_sweep_keeps_rows_with_path_and_cleans_old_pdfs(ctx):
    import time
    from lecturesum import paths
    c, cid, db = ctx
    cat = Catalog(db)
    kw = dict(course_id=cid, title="t", filename="f", pages=1, size=1)
    keep = cat.create_document(path="/nonexistent/x.pdf", sha256="a", **kw)
    cat.create_document(path="", sha256="b", **kw)
    d = paths.home() / "documents" / cid
    d.mkdir(parents=True, exist_ok=True)
    old, fresh = d / "old.pdf", d / "fresh.pdf"
    old.write_bytes(b"x"); fresh.write_bytes(b"x")
    t = time.time() - 3600
    os.utime(old, (t, t))
    cat.sweep_orphans(paths.home() / "documents")
    assert [x.id for x in cat.documents()] == [keep.id]
    assert not old.exists() and fresh.exists()


def test_pack_endpoint_409_while_working(ctx):
    c, cid, _ = ctx
    did = up(c, cid).json()["id"]
    r = c.post(f"/api/documents/{did}/pack")
    assert r.status_code == 200 and r.json()["pack_status"] in ("queued", "working", "error", "done")
    cat = c.app.router  # noqa: F841
    from lecturesum.catalog import Catalog
    ctx[2].conn.execute("UPDATE documents SET pack_status='working' WHERE id=?", (did,))
    ctx[2].conn.commit()
    assert c.post(f"/api/documents/{did}/pack").status_code == 409
    assert c.post("/api/documents/nope/pack").status_code == 404


def test_import_title_normalised(ctx):
    c, cid, _ = ctx
    d = up(c, cid, title="  A\n  B   C ").json()
    assert d["title"] == "A B C"
