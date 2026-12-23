"""Pure-Python generator for 7 percent PNG icon set and multi-size Windows ICO.

Uses only the Python standard library (math, struct, zlib) so icons can be
regenerated deterministically without Pillow or ImageMagick.
"""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

ASSETS_DIR = Path(__file__).resolve().parent


def _inside_rounded_rect(px: float, py: float, x: float, y: float, w: float, h: float, r: float) -> bool:
    cx = max(x + r, min(px, x + w - r))
    cy = max(y + r, min(py, y + h - r))
    dx = px - cx
    dy = py - cy
    return (dx * dx + dy * dy) <= (r * r) and (x <= px <= x + w) and (y <= py <= y + h)


def _inside_polygon(px: float, py: float, pts: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(pts)
    j = n - 1
    for i in range(n):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-9) + xi):
            inside = not inside
        j = i
    return inside


def _render_rgba(size: int) -> bytes:
    """Render supersampled RGBA pixels normalized to a 512x512 virtual canvas."""
    bolt = [(248, 194), (186, 270), (238, 270), (222, 318), (290, 242), (238, 242)]
    buf = bytearray(size * size * 4)
    samples = 2 if size <= 128 else 1

    for y in range(size):
        for x in range(size):
            ar = ag = ab = aa = 0.0
            for sy in range(samples):
                for sx in range(samples):
                    px = ((x + (sx + 0.5) / samples) / size) * 512.0
                    py = ((y + (sy + 0.5) / samples) / size) * 512.0

                    if not _inside_rounded_rect(px, py, 24, 24, 464, 464, 108):
                        continue

                    t = max(0.0, min(1.0, (px + py - 48.0) / 928.0))
                    r = 52.0 + (48.0 - 52.0) * t
                    g = 199.0 + (209.0 - 199.0) * t
                    b = 89.0 + (88.0 - 89.0) * t

                    # Subtle top glass highlight
                    if py < 245.0:
                        sheen = (1.0 - (py / 245.0)) * 0.16
                        r = r + (255.0 - r) * sheen
                        g = g + (255.0 - g) * sheen
                        b = b + (255.0 - b) * sheen

                    outer_bat = _inside_rounded_rect(px, py, 97, 155, 282, 202, 52)
                    inner_bat = _inside_rounded_rect(px, py, 123, 181, 230, 150, 28)
                    bat_ring = outer_bat and not inner_bat
                    bat_cap = _inside_rounded_rect(px, py, 382, 216, 32, 80, 14)
                    in_bolt = _inside_polygon(px, py, bolt)

                    if bat_ring or bat_cap or in_bolt:
                        r, g, b = 255.0, 255.0, 255.0

                    ar += r
                    ag += g
                    ab += b
                    aa += 255.0

            denom = float(samples * samples)
            idx = (y * size + x) * 4
            alpha = aa / denom
            if alpha > 0:
                scale = 1.0 / (alpha / 255.0) if aa > 0 else 0.0
                buf[idx] = int(max(0, min(255, round((ar / denom) * scale))))
                buf[idx + 1] = int(max(0, min(255, round((ag / denom) * scale))))
                buf[idx + 2] = int(max(0, min(255, round((ab / denom) * scale))))
                buf[idx + 3] = int(max(0, min(255, round(alpha))))
    return bytes(buf)


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def encode_png(size: int, rgba: bytes) -> bytes:
    raw_rows = bytearray()
    stride = size * 4
    for y in range(size):
        raw_rows.append(0)  # Filter type 0 (None)
        raw_rows.extend(rgba[y * stride : (y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=9)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def write_ico(png_entries: list[tuple[int, bytes]], output_path: Path) -> None:
    """Write modern PNG-compressed multi-resolution Windows .ico file."""
    count = len(png_entries)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    dir_entries = bytearray()
    payload = bytearray()
    for sz, png_bytes in png_entries:
        w = 0 if sz >= 256 else sz
        h = 0 if sz >= 256 else sz
        dir_entries.extend(struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(png_bytes), offset))
        payload.extend(png_bytes)
        offset += len(png_bytes)
    output_path.write_bytes(header + bytes(dir_entries) + bytes(payload))


def main() -> None:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    sizes = [16, 32, 48, 64, 128, 256, 512]
    ico_entries: list[tuple[int, bytes]] = []
    for sz in sizes:
        rgba = _render_rgba(sz)
        png = encode_png(sz, rgba)
        (ASSETS_DIR / f"icon_{sz}.png").write_bytes(png)
        if sz <= 256:
            ico_entries.append((sz, png))
        print(f"Generated icon_{sz}.png ({len(png)} bytes)")

    ico_path = ASSETS_DIR / "sevenpercent.ico"
    write_ico(ico_entries, ico_path)
    print(f"Generated sevenpercent.ico ({ico_path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
