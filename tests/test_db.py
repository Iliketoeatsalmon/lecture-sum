from lecturesum.db import DB

def mk(tmp_path):
    return DB(tmp_path / "t.db")

def test_create_get_list(tmp_path):
    db = mk(tmp_path)
    a = db.create_job(title="A", type="lecture", course="CS101", lang="auto", audio_path="/x/a.m4a")
    b = db.create_job(title="B", type="memo", course=None, lang="en", audio_path="/x/b.m4a")
    assert db.get(a.id).title == "A"
    assert [j.id for j in db.list()] == [b.id, a.id]
    assert [j.id for j in db.list(type="memo")] == [b.id]
    assert [j.id for j in db.list(course="CS101")] == [a.id]

def test_update_segments_roundtrip(tmp_path):
    db = mk(tmp_path)
    j = db.create_job(title="A", type="lecture", course=None, lang="auto", audio_path=None)
    db.update(j.id, segments=[{"start": 0, "end": 1, "text": "hi"}], status="done", progress=1.0)
    g = db.get(j.id)
    assert g.segments[0]["text"] == "hi" and g.status == "done"

def test_next_queued_is_oldest(tmp_path):
    db = mk(tmp_path)
    a = db.create_job(title="A", type="lecture", course=None, lang="auto", audio_path=None)
    db.create_job(title="B", type="lecture", course=None, lang="auto", audio_path=None)
    assert db.next_queued().id == a.id

def test_recover(tmp_path):
    db = mk(tmp_path)
    t = db.create_job(title="T", type="lecture", course=None, lang="auto", audio_path=None, status="transcribing")
    r = db.create_job(title="R", type="lecture", course=None, lang="auto", audio_path=None, status="recording")
    db.recover()
    assert db.get(t.id).status == "queued" and db.get(r.id).status == "interrupted"

def test_pins_and_peaks_and_delete(tmp_path):
    db = mk(tmp_path)
    j = db.create_job(title="A", type="lecture", course=None, lang="auto", audio_path=None)
    db.add_pin(j.id, 30.5, "สำคัญ"); db.add_pin(j.id, 10.0)
    assert [p["t"] for p in db.pins(j.id)] == [10.0, 30.5]
    db.set_peaks(j.id, [0.1, 0.9]); assert db.get_peaks(j.id) == [0.1, 0.9]
    db.delete(j.id)
    assert db.get(j.id) is None and db.pins(j.id) == []

def test_update_rejects_bad_status(tmp_path):
    import pytest
    db = mk(tmp_path)
    j = db.create_job(title="A", type="lecture", course=None, lang="auto", audio_path=None)
    with pytest.raises(ValueError):
        db.update(j.id, status="weird")
