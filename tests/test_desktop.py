from lecturesum import desktop


def test_free_port_is_int():
    p = desktop.free_port(); assert isinstance(p, int) and 1024 < p < 65536


def test_single_instance_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path))
    a = desktop.acquire_lock(); assert a is not None
    assert desktop.acquire_lock() is None
    desktop.release_lock(a)
    b = desktop.acquire_lock(); assert b is not None; desktop.release_lock(b)


def test_open_in_browser_rejects_non_path():
    import pytest
    api = desktop.Api(1234)
    for bad in ("http://evil.com", "//evil.com", "x"):
        with pytest.raises(ValueError):
            api.open_in_browser(bad)


def test_cleanup_removes_port_before_unlock(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path))
    (tmp_path / "app.port").write_text("1")
    seen = []
    monkeypatch.setattr(desktop, "release_lock", lambda fd: seen.append((tmp_path / "app.port").exists()))
    desktop._cleanup(None, None, object())
    assert seen == [False]


def test_cleanup_sets_closing_and_kills_caffeinate(tmp_path, monkeypatch):
    from lecturesum import events, recording
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path))
    called = []
    monkeypatch.setattr(recording, "shutdown", lambda: called.append(1))
    monkeypatch.setattr(desktop, "release_lock", lambda fd: None)
    desktop._cleanup(None, None, object())
    assert events.closing.is_set() and called == [1]
