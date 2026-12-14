from lecturesum import desktop


def test_free_port_is_int():
    p = desktop.free_port(); assert isinstance(p, int) and 1024 < p < 65536


def test_single_instance_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path))
    a = desktop.acquire_lock(); assert a is not None
    assert desktop.acquire_lock() is None
    desktop.release_lock(a)
    b = desktop.acquire_lock(); assert b is not None; desktop.release_lock(b)
