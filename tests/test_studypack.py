import hashlib
import subprocess

import pytest

from lecturesum import config, core, studypack, studypack_export
from lecturesum.catalog import Catalog
from lecturesum.db import DB
from lecturesum.worker import Worker

FOLDERS = {"lecture": "Lectures", "meeting": "Meetings", "memo": "Memos"}


def test_prompt_chunks():
    p = studypack.build_prompt(pdf_path="/a/b.pdf", pages=45, title="T", course="EE")
    assert '"1-20"' in p and '"21-40"' in p and '"41-45"' in p and "/a/b.pdf" in p and "45 หน้า" in p
    assert "{pdf_path}" not in p and "{chunks}" not in p


def test_run_argv(monkeypatch):
    seen = {}

    def fake(argv, **kw):
        seen["argv"], seen["kw"] = argv, kw
        return subprocess.CompletedProcess(argv, 0, "```md\n# X\nbody\n```", "")

    monkeypatch.setattr(subprocess, "run", fake)
    out = studypack.run(pdf_path="/d/x.pdf", pages=3, title="T", course="C", model="sonnet")
    a = seen["argv"]
    assert out == "# X\nbody"
    assert a[:3] == ["claude", "-p", "--model"] and a[a.index("--allowedTools") + 1] == "Read"
    assert a[a.index("--add-dir") + 1] == "/d" and "--bare" not in a and "--no-session-persistence" in a
    assert seen["kw"]["stdin"] == subprocess.DEVNULL


def test_run_errors(monkeypatch):
    with pytest.raises(core.SummaryError, match="ยาวเกินไป"):
        studypack.run(pdf_path="/d/x.pdf", pages=301, title="T", course="C", model="m")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "  ", ""))
    with pytest.raises(core.SummaryError):
        studypack.run(pdf_path="/d/x.pdf", pages=3, title="T", course="C", model="m")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "boom"))
    with pytest.raises(core.SummaryError, match="boom"):
        studypack.run(pdf_path="/d/x.pdf", pages=3, title="T", course="C", model="m")


def test_to_obsidian():
    md = "a [p.3] b [p.4–6] c [p.7-9]\n<details><summary>เฉลย</summary>\nline1\n\nline2\n</details>"
    o = studypack_export.to_obsidian_md(md, pdf_name="S.pdf")
    assert "[[S.pdf#page=3|p.3]]" in o and "[[S.pdf#page=4|p.4–6]]" in o and "[[S.pdf#page=7|p.7-9]]" in o
    assert "> [!example]- เฉลย\n> line1\n>\n> line2" in o and "<details>" not in o


def mkdoc(tmp_path, cat, note_path=None):
    pdf = tmp_path / "src.pdf"
    pdf.write_bytes(b"%PDF-x")
    c = cat.ensure_course("EE")
    d = cat.create_document(course_id=c.id, title="Ch1", filename="a.pdf", path=str(pdf), pages=2, size=6,
                            sha256=hashlib.sha256(b"%PDF-x").hexdigest())
    return c, d


def test_export_and_reexport(tmp_path):
    cat = Catalog(DB(tmp_path / "t.db"))
    _, d = mkdoc(tmp_path, cat)
    vault = tmp_path / "v"
    p1 = studypack_export.export(d, "EE", "# T\n[p.1]", vault=vault, folders=FOLDERS, date="2026-01-02")
    slides = vault / "Lectures" / "EE" / "Slides"
    assert (slides / "Ch1.pdf").read_bytes() == b"%PDF-x"
    assert p1.endswith("2026-01-02 Ch1 - ชุดทบทวน.md") and "[[Ch1.pdf#page=1|p.1]]" in open(p1).read()
    d2 = cat.update_document(d.id, note_path=p1)
    p2 = studypack_export.export(d2, "EE", "# New", vault=vault, folders=FOLDERS, date="2026-02-02")
    assert p2 == p1 and "# New" in open(p1).read()
    assert len(list(slides.glob("*.md"))) == 1 and len(list(slides.glob("*.pdf"))) == 1


class FakeBackend:
    def transcribe(self, *a):
        return {"segments": [{"start": 0, "end": 1, "text": "hi"}], "language": "en"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path / "home"))
    config.save({"audio_dir": str(tmp_path / "audio")})
    return tmp_path


def test_worker_audio_before_pack(env):
    db = DB(env / "t.db")
    cat = Catalog(db)
    _, d = mkdoc(env, cat)
    cat.update_document(d.id, pack_status="queued")
    j = db.create_job(type="lecture", title="L", course=None, lang="auto", audio_path=str(env / "a.wav"))
    order = []

    def summ(**k):
        order.append("audio")
        return "# s"

    def runp(**k):
        order.append("pack")
        return "# P"

    (env / "a.wav").write_bytes(b"x")
    w = Worker(db, catalog=cat, backend=FakeBackend(), summarize=summ, run_pack=runp)
    w.start()
    import time
    for _ in range(100):
        if cat.document(d.id).pack_status == "done":
            break
        time.sleep(0.05)
    w.stop()
    assert order == ["audio", "pack"]
    got = cat.document(d.id)
    assert got.pack_md == "# P" and got.pack_model and got.pack_updated_at


def test_pack_error_and_export_failure(env):
    db = DB(env / "t.db")
    cat = Catalog(db)
    _, d = mkdoc(env, cat)

    def bad(**k):
        raise core.SummaryError("nope")

    from lecturesum.pack_worker import process_pack
    process_pack(Worker(db, catalog=cat, run_pack=bad), d)
    g = cat.document(d.id)
    assert g.pack_status == "error" and g.pack_error == "nope"
    config.save({"vault_path": str(env / "v")})

    def bad_export(*a, **k):
        raise core.SummaryError("vault locked")

    process_pack(Worker(db, catalog=cat, run_pack=lambda **k: "# ok", export_pack=bad_export), d)
    g = cat.document(d.id)
    assert g.pack_status == "done" and g.pack_md == "# ok" and g.pack_error == "vault locked"
