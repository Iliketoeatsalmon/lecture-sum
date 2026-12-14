from pathlib import Path
import pytest
from lecturesum import storage

def test_status_local_dir(tmp_path):
    d = tmp_path / "audio"
    s = storage.status(str(d))
    assert s.available and s.free_bytes > 0

def test_status_missing_volume():
    s = storage.status("/Volumes/__definitely_not_here__/LectureSum")
    assert not s.available and s.volume_name == "__definitely_not_here__"

def test_allocate_layout(tmp_path):
    p = storage.allocate(str(tmp_path), "abc", "m4a")
    assert p.parent.parent == tmp_path and p.name == "abc.m4a" and p.parent.exists()

def test_import_copies(tmp_path):
    src = tmp_path / "in.m4a"; src.write_bytes(b"123")
    dst = storage.import_file(src, str(tmp_path / "a"), "j1")
    assert dst.read_bytes() == b"123" and src.exists()

def test_import_unavailable_raises(tmp_path):
    src = tmp_path / "in.m4a"; src.write_bytes(b"1")
    with pytest.raises(storage.StorageUnavailable):
        storage.import_file(src, "/Volumes/__nope__/x", "j1")

def test_move_all(tmp_path):
    a = storage.allocate(str(tmp_path / "old"), "j1", "m4a"); a.write_bytes(b"x")
    seen = []
    m = storage.move_all([str(a)], str(tmp_path / "new"), seen.append)
    new = Path(m[str(a)])
    assert new.read_bytes() == b"x" and not a.exists() and new.parent.name == a.parent.name and seen


def test_is_reachable_empty_and_none(tmp_path):
    assert storage.is_reachable(None) is False
    assert storage.is_reachable("") is False
    assert storage.is_reachable(str(tmp_path)) is True
