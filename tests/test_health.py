import subprocess
import threading
import time
from lecturesum import health

def _reset():
    health.wait_for_check()
    health._claude_cache = None
    health._checking = False

def test_claude_not_installed(monkeypatch):
    _reset(); monkeypatch.setattr(health.shutil, "which", lambda n: None)
    assert health.claude_status(refresh=True)["state"] == "checking"
    health.wait_for_check()
    r = health.claude_status()
    assert r["installed"] is False and r["ok"] is False

def test_claude_ok_and_cached(monkeypatch):
    _reset(); monkeypatch.setattr(health.shutil, "which", lambda n: "/bin/claude")
    n = []
    def run(*a, **k):
        n.append(1); return subprocess.CompletedProcess(a, 0, stdout="ok\n", stderr="")
    monkeypatch.setattr(health.subprocess, "run", run)
    first = health.claude_status(refresh=True)
    assert first["ok"] is None and first["state"] == "checking"
    health.wait_for_check()
    assert health.claude_status()["ok"] is True
    health.claude_status()
    assert len(n) == 1

def test_claude_single_flight(monkeypatch):
    _reset(); monkeypatch.setattr(health.shutil, "which", lambda n: "/bin/claude")
    gate = threading.Event(); n = []
    def run(*a, **k):
        n.append(1); gate.wait(2); return subprocess.CompletedProcess(a, 0, stdout="ok", stderr="")
    monkeypatch.setattr(health.subprocess, "run", run)
    health.claude_status(refresh=True); health.claude_status(refresh=True)
    gate.set(); health.wait_for_check()
    assert len(n) == 1

def test_claude_timeout_never_raises(monkeypatch):
    _reset(); monkeypatch.setattr(health.shutil, "which", lambda n: "/bin/claude")
    def run(*a, **k): raise subprocess.TimeoutExpired("claude", 90)
    monkeypatch.setattr(health.subprocess, "run", run)
    health.claude_status(refresh=True); health.wait_for_check()
    r = health.claude_status()
    assert r["installed"] is True and r["ok"] is False

def test_model_download(monkeypatch):
    class B:
        ready = False
        def model_ready(self, m): return self.ready
        def download(self, m): self.ready = True
    b = B(); monkeypatch.setattr(health, "get_backend", lambda: b)
    assert health.model_status("m")["ready"] is False
    health.start_model_download("m")
    for _ in range(50):
        s = health.model_status("m")
        if not s["downloading"]: break
        time.sleep(0.05)
    assert s["ready"] is True and s["error"] is None

def test_model_download_error(monkeypatch):
    class B:
        def model_ready(self, m): return False
        def download(self, m): raise RuntimeError("net")
    monkeypatch.setattr(health, "get_backend", lambda: B())
    health.start_model_download("m2")
    for _ in range(50):
        s = health.model_status("m2")
        if not s["downloading"]: break
        time.sleep(0.05)
    assert s["error"] and "net" in s["error"]
