import hashlib
import json
import socket
import ssl
import urllib.request

import pytest
from fastapi.testclient import TestClient

from lecturesum import config, server as srv
from lecturesum.catalog import Catalog
from lecturesum.db import DB
from lecturesum.sync import hosts, schema
from lecturesum.sync.auth import Auth
from lecturesum.sync.server import SyncServer
from lecturesum.worker import Worker


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setattr("lecturesum.sync.bonjour.Bonjour.register", lambda *a, **k: None)
    monkeypatch.setattr("lecturesum.sync.bonjour.Bonjour.unregister", lambda *a, **k: None)


class Fake:
    def __init__(self, auth):
        self.auth, self.running, self.calls = auth, False, []

    def start(self):
        self.running = True
        self.calls.append("start")

    def stop(self):
        self.running = False
        self.calls.append("stop")

    def status(self):
        return {"enabled": config.load()["sync_enabled"], "running": self.running, "port": 47820,
                "fp": "ab" * 32, "hosts": [{"kind": "tailscale-ip", "host": "100.1.2.3"},
                                           {"kind": "lan", "host": "192.168.1.5"}], "error": None}


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setattr(srv, "SyncServer", lambda db, cat, w, auth, get: Fake(auth))
    db = DB(tmp_path / "t.db")
    app = srv.create_app(db, Worker(db))
    return TestClient(app, base_url="http://127.0.0.1"), app.state.sync


def test_status_shape(ctx):
    c, _ = ctx
    d = c.get("/api/sync/status").json()
    assert set(d) == {"enabled", "running", "port", "fp", "hosts", "error"}


def test_enable_disable_persists(ctx):
    c, f = ctx
    assert c.put("/api/sync/enabled", json={"enabled": True}).json()["enabled"] is True
    assert config.load()["sync_enabled"] is True and f.calls == ["start"]
    c.put("/api/sync/enabled", json={"enabled": False})
    assert config.load()["sync_enabled"] is False and f.calls == ["start", "stop"]
    assert c.put("/api/sync/enabled", json={"enabled": "x"}).status_code == 422


def test_pair_code_409_then_payload(ctx):
    c, f = ctx
    assert c.post("/api/sync/pair-code").status_code == 409
    f.start()
    d = c.post("/api/sync/pair-code").json()
    p = json.loads(d["payload"])
    assert p["fp"] == "ab" * 32 and p["code"] == d["code"] and p["port"] == 47820 and p["v"] == 1
    assert p["hosts"] == ["192.168.1.5", "100.1.2.3"]
    assert d["qr_svg"].startswith("<svg") and d["expires_at"] > 0
    assert 'xmlns="http://www.w3.org/2000/svg"' in d["qr_svg"] and "viewBox" in d["qr_svg"]


def test_devices_list_revoke(ctx):
    c, f = ctx
    code, _ = f.auth.new_pair_code()
    did, _tok = f.auth.pair(code, "iPad A", None)
    assert [x["id"] for x in c.get("/api/sync/devices").json()] == [did]
    assert c.delete(f"/api/sync/devices/{did}").json() == {"ok": True}
    assert c.get("/api/sync/devices").json() == []


def test_create_app_exposes_real_sync_not_started(tmp_path):
    db = DB(tmp_path / "t.db")
    app = srv.create_app(db, Worker(db))
    assert isinstance(app.state.sync, SyncServer) and not app.state.sync.running


def test_parse_tailscale():
    raw = json.dumps({"Self": {"DNSName": "mac.tail1234.ts.net.",
                               "TailscaleIPs": ["fd7a::1", "100.64.0.9"]}})
    assert hosts.parse_tailscale(raw) == [{"kind": "tailscale-dns", "host": "mac.tail1234.ts.net"},
                                          {"kind": "tailscale-ip", "host": "100.64.0.9"}]
    assert hosts.parse_tailscale("garbage") == []


def test_parse_ifconfig():
    txt = ("lo0: flags=8049\n\tinet 127.0.0.1 netmask 0xff000000\n"
           "en0: flags=8863\n\tinet 192.168.1.20 netmask 0xffffff00\n"
           "en1: flags=1\n\tinet 169.254.3.3 netmask 0xffff0000\n"
           "utun4: flags=1\n\tinet 100.64.0.9 --> 100.64.0.9 netmask 0xffffffff\n"
           "utun5: flags=1\n\tinet 10.9.9.9 netmask 0xff\n")
    assert hosts.parse_ifconfig(txt) == ["192.168.1.20"]


def test_real_tls_start_stop(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    db = DB(tmp_path / "t.db")
    cat = Catalog(db)
    schema.install(db)
    sync = SyncServer(db, cat, None, Auth(db), config.load, port=port)
    sync.start()
    try:
        assert sync.running, sync.status()["error"]
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with socket.create_connection(("127.0.0.1", port), timeout=5) as raw, \
                ctx.wrap_socket(raw, server_hostname="127.0.0.1") as tls:
            der = tls.getpeercert(binary_form=True)
        fp = hashlib.sha256(der).hexdigest()
        assert fp == sync.status()["fp"]
        # plaintext must not be served
        with pytest.raises(Exception):
            urllib.request.urlopen(f"http://127.0.0.1:{port}/sync/v1/hello", timeout=3)
        body = urllib.request.urlopen(f"https://127.0.0.1:{port}/sync/v1/hello", timeout=5, context=ctx).read()
        assert json.loads(body)["fp"] == fp
    finally:
        sync.stop()
    assert not sync.running
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=2)


def test_port_in_use_sets_error(tmp_path):
    with socket.socket() as s:
        s.bind(("0.0.0.0", 0))
        s.listen()
        port = s.getsockname()[1]
        db = DB(tmp_path / "t.db")
        sync = SyncServer(db, Catalog(db), None, Auth(db), config.load, port=port)
        sync.start()
        assert not sync.running and sync.status()["error"]
        sync.stop()
