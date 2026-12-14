import struct
import subprocess
import sys
import zlib


def _make(tmp_path, size):
    out = tmp_path / "i.png"
    subprocess.run([sys.executable, "packaging/make_icon.py", str(out), str(size)], check=True)
    return out.read_bytes()


def test_icon_png(tmp_path):
    data = _make(tmp_path, 64)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = struct.unpack(">II", data[16:24])
    assert (w, h) == (64, 64)


def test_icon_corner_transparent_center_opaque(tmp_path):
    data = _make(tmp_path, 64)
    pos, idat = 8, b""
    while pos < len(data):
        n = struct.unpack(">I", data[pos:pos + 4])[0]
        if data[pos + 4:pos + 8] == b"IDAT":
            idat += data[pos + 8:pos + 8 + n]
        pos += 12 + n
    raw = zlib.decompress(idat)
    stride = 1 + 64 * 4

    def px(x, y):
        o = y * stride + 1 + x * 4
        return raw[o:o + 4]

    assert px(0, 0)[3] == 0
    assert px(32, 32)[3] == 255
