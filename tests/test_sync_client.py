import json
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import _sync_http as H  # noqa: E402
import sync_client as C  # noqa: E402

from lecturesum import config, core, pdfinfo  # noqa: E402
from lecturesum.catalog import Catalog  # noqa: E402
from lecturesum.db import DB  # noqa: E402
from lecturesum.sync import schema  # noqa: E402
from lecturesum.sync.auth import Auth  # noqa: E402
from lecturesum.sync.server import SyncServer  # noqa: E402


class W:
    def wake(self):
        pass


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setattr("lecturesum.sync.bonjour.Bonjour.register", lambda *a, **k: None)
    monkeypatch.setattr("lecturesum.sync.bonjour.Bonjour.unregister", lambda *a, **k: None)
    monkeypatch.setattr(core, "probe_audio", lambda p: ("2026-01-05", 30.0))
    monkeypatch.setattr(pdfinfo, "inspect", lambda p: {"pages": 3})
    cfg = {**config.load(), "audio_dir": str(tmp_path / "audio"), "default_lang": "en"}
    monkeypatch.setattr(config, "load", lambda: cfg)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    db = DB(tmp_path / "t.db")
    cat = Catalog(db)
    schema.install(db)
    auth = Auth(db)
    srv = SyncServer(db, cat, W(), auth, config.load, port=port)
    srv.start()
    assert srv.running, srv.status()["error"]
    code, _ = auth.new_pair_code()
    payload = json.dumps({"v": 1, "hosts": ["127.0.0.1"], "port": port, "fp": srv.fingerprint, "code": code})
    sp = tmp_path / "state.json"
    yield sp, payload, srv, db, auth
    srv.stop()


def paired(env):
    sp, payload, *_ = env
    C.pair(sp, payload)
    return H.load_state(sp)


def test_pair_saves_0600_state(env):
    sp = env[0]
    st = paired(env)
    assert st["token"] and st["host"] == "127.0.0.1" and oct(sp.stat().st_mode & 0o777) == "0o600"
    assert C.hello(st)["fp"] == st["fp"]


def test_fingerprint_mismatch_aborts_before_token(env, monkeypatch):
    st = paired(env)
    st["fp"] = "00" * 32
    seen = []
    orig = H.http.client.HTTPSConnection.request
    monkeypatch.setattr(H.http.client.HTTPSConnection, "request",
                        lambda self, *a, **k: (seen.append(1), orig(self, *a, **k))[1])
    with pytest.raises(H.FpMismatch):
        C.jreq(st, "GET", "/courses")
    assert seen == []  # nothing (hence no Authorization header) was ever sent


def test_host_failover(env):
    st = paired(env)
    st["hosts"] = ["203.0.113.1", "127.0.0.1"]
    st["host"] = "203.0.113.1"
    orig = H.connect
    H.connect = lambda h, *a, **k: orig(h, *a, **{**k, "timeout": 0.3}) if h != "203.0.113.1" else (_ for _ in ()).throw(OSError("down"))
    try:
        assert C.jreq(st, "GET", "/courses") == []
    finally:
        H.connect = orig
    assert st["host"] == "127.0.0.1"


def test_mkcourse_and_changes(env):
    st = paired(env)
    c = C.mkcourse(st, "Math")
    items, cur = C.changes_all(st, 0)
    assert any(i["entity"] == "course" and i["id"] == c["id"] for i in items) and cur > 0


def test_resumable_audio_upload(env, tmp_path):
    st = paired(env)
    course = C.mkcourse(st, "Bio")["id"]
    f = tmp_path / "rec.m4a"
    f.write_bytes(bytes(range(256)) * 20)  # 5120 bytes
    part = C.upload_audio(st, f, course, chunk=1024, upload_id="abcdef012345", stop_after=2)
    assert part["offset"] == 2048
    job = C.upload_audio(st, f, course, title="T", chunk=1024, upload_id="abcdef012345")
    assert job["title"] == "T" and job["course_id"] == course
    from lecturesum.sync import uploads
    assert not uploads.part_path("abcdef012345").exists()
    items, _ = C.changes_all(st, 0)
    assert any(i["entity"] == "job" and i["id"] == job["id"] for i in items)


def test_pdf_roundtrip(env, tmp_path):
    st = paired(env)
    course = C.mkcourse(st, "Phys")["id"]
    src = tmp_path / "s.pdf"
    src.write_bytes(b"%PDF-1.4 hello world")
    doc = C.pdf_upload(st, src, course)
    out = tmp_path / "o.pdf"
    C.download(st, f"/documents/{doc['id']}/file", out)
    assert out.read_bytes() == src.read_bytes()


def test_ink_roundtrip_and_stale(env, tmp_path):
    st = paired(env)
    course = C.mkcourse(st, "Chem")["id"]
    src = tmp_path / "s.pdf"
    src.write_bytes(b"%PDF-1.4 ink")
    doc = C.pdf_upload(st, src, course)["id"]
    ink = tmp_path / "ink.bin"
    ink.write_bytes(b"strokes")
    C.ink_put(st, doc, 1, ink, "2026-02-01T10:00:00+00:00")
    out = tmp_path / "ink.out"
    assert C.ink_get(st, doc, 1, out) == "2026-02-01T10:00:00+00:00"
    assert out.read_bytes() == b"strokes"
    assert jl(st, doc)[0]["page"] == 1
    with pytest.raises(H.HttpError) as e:
        C.ink_put(st, doc, 1, ink, "2026-01-01T10:00:00+00:00")
    assert e.value.status == 409


def jl(st, doc):
    return C.jreq(st, "GET", f"/documents/{doc}/ink")


def test_cli_exit_code_on_error(env, capsys):
    sp = env[0]
    paired(env)
    assert C.main(["--state", str(sp), "pdf", "ffffffffffff", str(sp) + ".x"]) == 1
    assert "404" in capsys.readouterr().err


def test_whole_file_audio_upload_default(env, tmp_path):
    st = paired(env)
    course = C.mkcourse(st, "Geo")["id"]
    f = tmp_path / "rec.m4a"
    f.write_bytes(b"q" * 5000)
    job = C.upload_audio(st, f, course, upload_id="abcdef012346")
    assert job["course_id"] == course


def test_resumable_pdf_upload(env, tmp_path):
    st = paired(env)
    course = C.mkcourse(st, "Art")["id"]
    src = tmp_path / "s.pdf"
    src.write_bytes(b"%PDF-1.4 resumable" * 50)
    doc = C.pdf_upload(st, src, course, resumable=True, chunk=100)
    out = tmp_path / "o.pdf"
    C.download(st, f"/documents/{doc['id']}/file", out)
    assert out.read_bytes() == src.read_bytes()


def test_changes_all_restarts_on_epoch_change_and_reset(env):
    st = paired(env)
    C.mkcourse(st, "One")
    items, cur = C.changes_all(st, 0)
    assert st["epoch"] and cur > 0
    # server reset: client cursor beyond latest -> refetch from 0
    items2, cur2 = C.changes_all(st, cur + 1000)
    assert cur2 == cur and any(i["entity"] == "course" for i in items2)
    # epoch changed -> restart from 0 even with a valid cursor
    st["epoch"] = "deadbeef"
    items3, cur3 = C.changes_all(st, cur)
    assert any(i["entity"] == "course" for i in items3) and st["epoch"] != "deadbeef"
