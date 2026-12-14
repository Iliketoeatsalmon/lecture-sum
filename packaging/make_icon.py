"""Generate the Lecture Sum app icon (pure Python: zlib + struct)."""
import struct
import sys
import zlib

C1 = (0x8B, 0x5C, 0xF6)
C2 = (0x3B, 0x82, 0xF6)
SS = 2


def rr_cov(x, y, x0, y0, x1, y1, r):
    """1 if point inside rounded rect else 0."""
    if x < x0 or x > x1 or y < y0 or y > y1:
        return 0
    cx = min(max(x, x0 + r), x1 - r)
    cy = min(max(y, y0 + r), y1 - r)
    return 1 if (x - cx) ** 2 + (y - cy) ** 2 <= r * r else 0


def render(size):
    radius = size * 0.225
    box_h = size * 0.60
    cy0 = size / 2
    bw = size * 0.07
    gap = size * 0.05
    total = 5 * bw + 4 * gap
    left = (size - total) / 2
    bars = []
    for i, p in enumerate((0.30, 0.55, 0.80, 0.55, 0.30)):
        h = box_h * p
        x0 = left + i * (bw + gap)
        bars.append((x0, cy0 - h / 2, x0 + bw, cy0 + h / 2))
    n = SS * SS
    rows = []
    for py in range(size):
        row = bytearray([0])
        for px in range(size):
            cov = 0
            white = 0
            for sy in range(SS):
                for sx in range(SS):
                    x = px + (sx + 0.5) / SS
                    y = py + (sy + 0.5) / SS
                    if rr_cov(x, y, 0, 0, size, size, radius):
                        cov += 1
                        for b in bars:
                            if rr_cov(x, y, *b, bw / 2):
                                white += 1
                                break
            t = (px + py) / (2 * (size - 1)) if size > 1 else 0
            base = [C1[k] + (C2[k] - C1[k]) * t for k in range(3)]
            if cov:
                w = white / cov
                rgb = [round(base[k] * (1 - w) + 255 * w) for k in range(3)]
            else:
                rgb = [0, 0, 0]
            row += bytes(rgb) + bytes([round(255 * cov / n)])
        rows.append(bytes(row))
    return b"".join(rows)


def png(size):
    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(render(size), 9))
        + chunk(b"IEND", b"")
    )


if __name__ == "__main__":
    out = sys.argv[1]
    size = int(sys.argv[2]) if len(sys.argv) > 2 else 1024
    with open(out, "wb") as f:
        f.write(png(size))
