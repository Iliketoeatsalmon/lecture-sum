import pytest
from lecturesum.db import DB
from lecturesum.catalog import Catalog

@pytest.fixture
def cat(tmp_path):
    db = DB(tmp_path / "t.db")
    return db, Catalog(db)

def test_migrate_seeds_from_settings_and_jobs(cat):
    db, c = cat
    db.create_job(title="L", type="lecture", course="EE101", lang="auto", audio_path=None)
    c.migrate([{"name": "CS210", "color": "#8b5cf6"}])
    names = [x.name for x in c.courses()]
    assert names == ["CS210", "EE101"]
    ee = c.course_by_name("EE101")
    assert db.list()[0].course_id == ee.id
    c.migrate([{"name": "CS210", "color": "#8b5cf6"}])  # idempotent
    assert len(c.courses()) == 2

def test_create_duplicate_and_rename_propagates(cat):
    db, c = cat
    a = c.create_course("EE101")
    with pytest.raises(ValueError):
        c.create_course("EE101")
    j = db.create_job(title="L", type="lecture", course="EE101", lang="auto", audio_path=None, course_id=a.id)
    c.update_course(a.id, name="EE101 Circuits")
    assert db.get(j.id).course == "EE101 Circuits"

def test_delete_nonempty_requires_archive(cat):
    db, c = cat
    a = c.create_course("EE101")
    c.create_document(course_id=a.id, title="CH1", filename="ch1.pdf", path="/x", pages=3, size=10, sha256="ab")
    with pytest.raises(ValueError):
        c.delete_course(a.id)
    c.delete_course(a.id, archive=True)
    assert c.courses() == [] and c.courses(include_archived=True)[0].archived

def test_documents_pack_queue_and_recover(cat):
    _, c = cat
    a = c.create_course("EE101")
    d1 = c.create_document(course_id=a.id, title="A", filename="a.pdf", path="/a", pages=1, size=1, sha256="1")
    d2 = c.create_document(course_id=a.id, title="B", filename="b.pdf", path="/b", pages=1, size=1, sha256="2")
    c.update_document(d1.id, pack_status="queued"); c.update_document(d2.id, pack_status="queued")
    assert c.next_pack().id == d1.id
    c.update_document(d1.id, pack_status="working"); c.recover_packs()
    assert c.document(d1.id).pack_status == "queued"
    assert c.documents(a.id)[0].pack_md is None
    assert c.find_document_by_sha(a.id, "2").id == d2.id
    with pytest.raises(ValueError):
        c.update_document(d1.id, pack_status="weird")
    assert c.counts()[a.id] == {"lectures": 0, "documents": 2}

def test_existing_db_migrates_in_place(tmp_path):
    import sqlite3
    p = tmp_path / "old.db"
    con = sqlite3.connect(p)
    con.executescript("CREATE TABLE jobs (id TEXT PRIMARY KEY, title TEXT NOT NULL, type TEXT NOT NULL, course TEXT,"
        " lang TEXT NOT NULL, status TEXT NOT NULL, progress REAL NOT NULL DEFAULT 0.0, error TEXT, audio_path TEXT,"
        " duration REAL NOT NULL DEFAULT 0.0, created_at TEXT NOT NULL, language TEXT, segments TEXT, summary_md TEXT,"
        " note_path TEXT, transcript_note_path TEXT, mime TEXT);"
        "INSERT INTO jobs (id,title,type,lang,status,created_at) VALUES ('a','t','lecture','auto','done','2024-01-01');")
    con.commit(); con.close()
    db = DB(p)
    assert db.get("a").course_id is None


def test_migrate_runs_once_rename_delete_not_reseeded(cat):
    db, c = cat
    seed = [{"name": "CS210"}, {"name": "EE101"}]
    c.migrate(seed)
    cs = c.course_by_name("CS210")
    c.update_course(cs.id, name="CS211")
    ee = c.course_by_name("EE101")
    c.delete_course(ee.id)
    c.migrate(seed)
    assert [x.name for x in c.courses()] == ["CS211"]
    Catalog(db).migrate(seed)  # fresh Catalog on the same DB (relaunch)
    assert [x.name for x in c.courses()] == ["CS211"]


def test_migrate_existing_courses_without_flag_not_seeded(cat):
    db, c = cat
    c.create_course("Mine")
    c._conn.execute("DELETE FROM meta"); c._conn.commit()
    c.migrate([{"name": "Ghost"}])
    assert [x.name for x in c.courses()] == ["Mine"]
    assert c._conn.execute("SELECT 1 FROM meta WHERE key='courses_migrated'").fetchone()


def test_ensure_course_unarchives(cat):
    _, c = cat
    a = c.create_course("EE")
    c.update_course(a.id, archived=True)
    assert c.ensure_course("ee").archived is False
    assert [x.name for x in c.courses()] == ["EE"]


def test_sweep_keeps_pdfs_when_no_rows(cat, tmp_path):
    import os, time
    _, c = cat
    d = tmp_path / "docs" / "c1"; d.mkdir(parents=True)
    f = d / "abc.pdf"; f.write_bytes(b"x")
    old = time.time() - 3600; os.utime(f, (old, old))
    c.sweep_orphans(tmp_path / "docs")
    assert f.exists()
