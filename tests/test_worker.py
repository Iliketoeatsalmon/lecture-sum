import pytest
from lecturesum.db import DB
from lecturesum.worker import Worker
from lecturesum import core, config, events

class FakeBackend:
    def __init__(self): self.calls = 0
    def transcribe(self, path, model, lang):
        self.calls += 1
        return {"language": "en", "segments": [{"start": 0, "end": 2, "text": "hello"}, {"start": 2, "end": 3, "text": "."}]}

@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(core, "probe_audio", lambda p: ("2026-01-05", 60.0))
    audio = tmp_path / "a.m4a"; audio.write_bytes(b"x")
    return DB(tmp_path / "t.db"), audio, tmp_path

def test_happy_path_writes_notes(env):
    db, audio, tmp = env
    vault = tmp / "vault"; vault.mkdir(); config.save({"vault_path": str(vault)})
    j = db.create_job(title="L1", type="lecture", course=None, lang="auto", audio_path=str(audio))
    w = Worker(db, backend=FakeBackend(), summarize=lambda **k: "# L1\nbody")
    v0 = events.version()
    w.process(db.get(j.id))
    g = db.get(j.id)
    assert g.status == "done" and g.summary_md.startswith("# L1") and g.language == "en"
    assert [s["text"] for s in g.segments] == ["hello"]
    assert g.note_path and g.transcript_note_path and events.version() > v0

def test_no_vault_still_done(env):
    db, audio, _ = env
    j = db.create_job(title="L1", type="memo", course=None, lang="auto", audio_path=str(audio))
    Worker(db, backend=FakeBackend(), summarize=lambda **k: "# x").process(db.get(j.id))
    g = db.get(j.id); assert g.status == "done" and g.note_path is None

def test_summary_error_then_retry_skips_transcribe(env):
    db, audio, _ = env
    j = db.create_job(title="L1", type="lecture", course=None, lang="auto", audio_path=str(audio))
    be = FakeBackend()
    def boom(**k): raise core.SummaryError("claude failed")
    w = Worker(db, backend=be, summarize=boom); w.process(db.get(j.id))
    assert db.get(j.id).status == "error" and "claude failed" in db.get(j.id).error
    w2 = Worker(db, backend=be, summarize=lambda **k: "# ok")
    w2.retry(j.id); w2.process(db.get(j.id))
    assert db.get(j.id).status == "done" and be.calls == 1

def test_missing_audio_errors(env):
    db, _, tmp = env
    j = db.create_job(title="L1", type="lecture", course=None, lang="auto", audio_path=str(tmp / "gone.m4a"))
    Worker(db, backend=FakeBackend(), summarize=lambda **k: "#").process(db.get(j.id))
    assert db.get(j.id).status == "error" and "SSD" in db.get(j.id).error

def test_whisper_rate_updated(env):
    db, audio, _ = env
    j = db.create_job(title="L1", type="lecture", course=None, lang="auto", audio_path=str(audio))
    Worker(db, backend=FakeBackend(), summarize=lambda **k: "#").process(db.get(j.id))
    assert config.load()["whisper_rate"] != 0.03

def test_unexpected_exception_becomes_error(env):
    db, audio, _ = env
    j = db.create_job(title="L1", type="lecture", course=None, lang="auto", audio_path=str(audio))
    def boom(**k): raise RuntimeError("kaboom")
    Worker(db, backend=FakeBackend(), summarize=boom).process(db.get(j.id))
    g = db.get(j.id); assert g.status == "error" and "kaboom" in g.error

def test_start_processes_queue(env):
    import time
    db, audio, _ = env
    j = db.create_job(title="L1", type="memo", course=None, lang="auto", audio_path=str(audio))
    w = Worker(db, backend=FakeBackend(), summarize=lambda **k: "#", poll=0.05); w.start()
    for _ in range(100):
        if db.get(j.id).status == "done": break
        time.sleep(0.05)
    w.stop()
    assert db.get(j.id).status == "done"


def test_retry_after_note_write_failure_reuses_summary(env):
    db, audio, tmp = env
    vault = tmp / "vault"; vault.mkdir(); config.save({"vault_path": str(vault)})
    j = db.create_job(title="L1", type="lecture", course=None, lang="auto", audio_path=str(audio))
    calls = []
    def summ(**k): calls.append(1); return "# s"
    def bad_notes(**k): raise OSError("disk")
    Worker(db, backend=FakeBackend(), summarize=summ, write_notes=bad_notes).process(db.get(j.id))
    assert db.get(j.id).status == "error" and db.get(j.id).summary_md == "# s"
    w = Worker(db, backend=FakeBackend(), summarize=summ)
    w.retry(j.id); w.process(db.get(j.id))
    assert db.get(j.id).status == "done" and len(calls) == 1
    w.retry(j.id)  # retry from done re-summarizes
    assert db.get(j.id).summary_md is None


def test_whisper_rate_save_failure_keeps_segments(env, monkeypatch):
    db, audio, _ = env
    j = db.create_job(title="L1", type="lecture", course=None, lang="auto", audio_path=str(audio))
    def boom(patch): raise OSError("ro")
    monkeypatch.setattr(config, "save", boom)
    Worker(db, backend=FakeBackend(), summarize=lambda **k: "#").process(db.get(j.id))
    g = db.get(j.id); assert g.status == "done" and g.segments
