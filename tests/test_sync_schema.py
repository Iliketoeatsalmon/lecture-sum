import sqlite3

from lecturesum.catalog import Catalog
from lecturesum.db import DB
from lecturesum.sync import schema


def _setup(tmp_path):
    db = DB(tmp_path / "t.db")
    cat = Catalog(db)
    schema.install(db)
    return db, cat


def _changes(db):
    return [(r["entity"], r["entity_id"], r["op"]) for r in db.conn.execute("SELECT * FROM changes ORDER BY seq")]


def test_install_idempotent(tmp_path):
    db, _ = _setup(tmp_path)
    schema.install(db)
    assert schema.latest_seq(db) == 0


def test_job_changes_and_updated_at(tmp_path):
    db, _ = _setup(tmp_path)
    j = db.create_job(title="a", type="lecture", course=None, lang="en", audio_path=None)
    assert j.updated_at == j.created_at
    j2 = db.update(j.id, progress=0.5)
    assert j2.updated_at > j.updated_at
    db.delete(j.id)
    assert _changes(db) == [("job", j.id, "upsert")] * 2 + [("job", j.id, "delete")]
    assert schema.latest_seq(db) == 3


def test_pin_logs_job_upsert(tmp_path):
    db, _ = _setup(tmp_path)
    j = db.create_job(title="a", type="lecture", course=None, lang="en", audio_path=None)
    db.add_pin(j.id, 1.0)
    assert _changes(db) == [("job", j.id, "upsert")] * 2


def test_course_and_document(tmp_path):
    db, cat = _setup(tmp_path)
    db.conn.execute("INSERT INTO courses VALUES ('c1','n','red','x','x',0)")
    db.conn.execute("UPDATE courses SET name='m' WHERE id='c1'")
    db.conn.execute("INSERT INTO documents (id,course_id,title,filename,path,sha256,created_at,updated_at)"
                    " VALUES ('d1','c1','t','f','p','s','x','x')")
    db.conn.execute("DELETE FROM documents WHERE id='d1'")
    assert _changes(db) == [("course", "c1", "upsert"), ("course", "c1", "upsert"),
                            ("document", "d1", "upsert"), ("document", "d1", "delete")]


def test_ink(tmp_path):
    db, _ = _setup(tmp_path)
    db.conn.execute("INSERT INTO ink VALUES ('d1', 3, x'00', 't', NULL)")
    db.conn.execute("DELETE FROM ink WHERE doc_id='d1'")
    assert _changes(db) == [("ink", "d1:3", "upsert"), ("ink", "d1:3", "delete")]


def test_old_db_migrates(tmp_path):
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.executescript("""CREATE TABLE jobs (id TEXT PRIMARY KEY, title TEXT NOT NULL, type TEXT NOT NULL, course TEXT,
    lang TEXT NOT NULL, status TEXT NOT NULL, progress REAL NOT NULL DEFAULT 0.0, error TEXT, audio_path TEXT,
    duration REAL NOT NULL DEFAULT 0.0, created_at TEXT NOT NULL, language TEXT, segments TEXT, summary_md TEXT,
    note_path TEXT, transcript_note_path TEXT, mime TEXT);
    INSERT INTO jobs (id,title,type,lang,status,created_at) VALUES ('o','t','lecture','en','done','2020-01-01T00:00:00');""")
    c.commit(); c.close()
    db = DB(p)
    Catalog(db); schema.install(db)
    assert db.get("o").updated_at == "2020-01-01T00:00:00"


def test_delete_job_with_pin_no_trailing_upsert(tmp_path):
    db, _ = _setup(tmp_path)
    j = db.create_job(title="a", type="lecture", course=None, lang="en", audio_path=None)
    db.add_pin(j.id, 1.0)
    db.delete(j.id)
    assert _changes(db)[-1] == ("job", j.id, "delete")


def test_recover_bumps_updated_at(tmp_path):
    db, _ = _setup(tmp_path)
    j = db.create_job(title="a", type="lecture", course=None, lang="en", audio_path=None, status="recording")
    db.recover()
    assert db.get(j.id).updated_at > j.updated_at


def test_install_on_old_db_with_catalog_tables(tmp_path):
    p = tmp_path / "o.db"
    db = DB(p); Catalog(db)
    db.conn.execute("INSERT INTO courses VALUES ('c1','n','red','x','x',0)"); db.conn.commit()
    db2 = DB(p); Catalog(db2)
    schema.install(db2); schema.install(db2)
    db2.conn.execute("UPDATE courses SET name='z'")
    assert _changes(db2) == [("course", "c1", "upsert")] * 2  # backfill + trigger


def _old_style(tmp_path):
    db = DB(tmp_path / "old.db")
    cat = Catalog(db)
    c = cat.create_course("Math")
    d = cat.create_document(course_id=c.id, title="T", filename="t.pdf", path="/x/t.pdf", pages=2, size=1, sha256="s")
    j = db.create_job(title="a", type="lecture", course=None, lang="en", audio_path=None)
    with db.lock:
        db.conn.executescript(schema.TABLES)  # tables only, no triggers: pre-sync data
        db.conn.execute("INSERT INTO ink(doc_id, page, data, updated_at) VALUES (?,?,?,?)", (d.id, 1, b"x", "2026-01-01"))
        db.conn.commit()
    return db, cat, c, d, j


def test_backfill_existing_data(tmp_path):
    from lecturesum.sync import feed
    db, cat, c, d, j = _old_style(tmp_path)
    assert schema.latest_seq(db) == 0
    schema.install(db)
    rows = _changes(db)
    assert rows == [("course", c.id, "upsert"), ("document", d.id, "upsert"),
                    ("job", j.id, "upsert"), ("ink", f"{d.id}:1", "upsert")]
    items = feed.changes(db, cat, 0)
    assert len(items["items"] if isinstance(items, dict) else items) == 4
    schema.install(db)
    assert len(_changes(db)) == 4


def test_backfill_fresh_db_adds_nothing(tmp_path):
    db, cat = _setup(tmp_path)
    assert schema.latest_seq(db) == 0
    c = cat.create_course("X")
    schema.install(db)
    assert _changes(db) == [("course", c.id, "upsert")]
