import threading
import time

import pytest

from lecturesum.sync import server as srv


class FakeUvicorn:
    """Stands in for uvicorn.Server; behaviour set per-test via class attrs."""
    bind_ok = True
    exit_delay = 0.0

    def __init__(self, config):
        self.started = False
        self.should_exit = False

    def run(self):
        if not self.bind_ok:
            return
        self.started = True
        while not self.should_exit:
            time.sleep(0.01)
        time.sleep(self.exit_delay)


@pytest.fixture
def ss(monkeypatch):
    FakeUvicorn.bind_ok, FakeUvicorn.exit_delay = True, 0.0
    monkeypatch.setattr(srv.uvicorn, "Server", FakeUvicorn)
    monkeypatch.setattr(srv.uvicorn, "Config", lambda *a, **k: None)
    monkeypatch.setattr(srv, "ensure_cert", lambda: ("c", "k", "fp"))
    monkeypatch.setattr(srv, "create_sync_app", lambda *a: None)
    monkeypatch.setattr(srv.hosts_mod, "discover", lambda **k: [])
    s = srv.SyncServer(None, None, None, None, lambda: {}, port=1)
    monkeypatch.setattr(s._bonjour, "register", lambda *a: None)
    monkeypatch.setattr(s._bonjour, "unregister", lambda: None)
    yield s
    s.stop()


def test_failed_start_clears_state_and_allows_retry(ss):
    FakeUvicorn.bind_ok = False
    ss.start()
    assert ss._server is None and ss._thread is None and ss._error
    FakeUvicorn.bind_ok = True
    ss.start()
    assert ss.running and ss._error is None


def test_stop_clears_state(ss):
    ss.start()
    ss.stop()
    assert ss._server is None and ss._thread is None and not ss.running


def test_stop_timeout_keeps_thread_and_start_waits(ss, monkeypatch):
    ss.start()
    old = ss._thread
    real_join = old.join
    calls = []
    # stop(): join "times out" even though the thread is still alive
    monkeypatch.setattr(old, "join", lambda t=None: calls.append(t))
    ss.stop()
    assert ss._thread is old and old.is_alive() and ss._server is None
    # start(): must wait for old thread (real join) before binding anew
    monkeypatch.setattr(old, "join", real_join)
    ss.start()
    assert not old.is_alive()
    assert ss.running and ss._thread is not old


def test_start_with_stuck_old_thread_reports_error(ss, monkeypatch):
    ss.start()
    old = ss._thread
    monkeypatch.setattr(old, "join", lambda t=None: None)
    ss.stop()
    ss.start()  # old still alive, join is a no-op
    assert ss._error and ss._server is None and ss._thread is old
