#!/usr/bin/env python3
"""Draw the app icons of the offline add-on (letters AMS on the ERP's blue) with the standard library only.

    python tools/make_pwa_icons.py

Writes four PNG files into blueprints/offline_sync/static/icons/:

    icon-192.png            192 x 192  rounded square, transparent corners  (Android / desktop "any")
    icon-512.png            512 x 512  the same, larger
    icon-maskable-512.png   512 x 512  full square, letters well inside the safe zone (Android "maskable")
    apple-touch-icon.png    180 x 180  full square and fully opaque (iPhone / iPad "Add to Home Screen")

To change the look, edit the three constants below and run it again.  The pictures are committed, so
this script is only needed when the icon changes.
"""
from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

BACKGROUND = (0x1F, 0x4E, 0x78)  # the ERP's blue (also the manifest's theme_color)
LETTERS = (0xFF, 0xFF, 0xFF)
TEXT = "AMS"

# A 5 x 7 pixel picture of each letter.
GLYPHS = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
}

OUT = Path(__file__).resolve().parent.parent / "blueprints" / "offline_sync" / "static" / "icons"


def _letter_cells():
    """(column, row) of every lit square of the word, on a grid 17 wide and 7 high."""
    cells = set()
    for index, char in enumerate(TEXT):
        for row, line in enumerate(GLYPHS[char]):
            for col, bit in enumerate(line):
                if bit == "1":
                    cells.add((index * 6 + col, row))
    return cells


def _coverage_of_rounded_square(x, y, size, radius):
    """How much of the pixel (x, y) lies inside a square with rounded corners (0.0 to 1.0), by 4 x 4 sampling."""
    inside = 0
    for sy in range(4):
        for sx in range(4):
            px, py = x + (sx + 0.5) / 4, y + (sy + 0.5) / 4
            cx = min(max(px, radius), size - radius)
            cy = min(max(py, radius), size - radius)
            if (px - cx) ** 2 + (py - cy) ** 2 <= radius ** 2:
                inside += 1
    return inside / 16


def render(size: int, *, rounded: bool, letter_width: float) -> bytes:
    """One icon as PNG bytes.  letter_width = how much of the width the word takes (0.0 to 1.0)."""
    cells = _letter_cells()
    unit = max(1, int(size * letter_width / 17))  # pixels per little square
    left = (size - unit * 17) // 2
    top = (size - unit * 7) // 2
    radius = size * 0.18
    rows = []
    for y in range(size):
        row = bytearray([0])  # PNG "no filter" marker
        for x in range(size):
            col, line = (x - left) // unit, (y - top) // unit
            lit = 0 <= x - left and 0 <= y - top and (col, line) in cells
            red, green, blue = LETTERS if lit else BACKGROUND
            alpha = 255
            if rounded:
                near_corner = (x < radius or x >= size - radius) and (y < radius or y >= size - radius)
                if near_corner:
                    alpha = round(255 * _coverage_of_rounded_square(x, y, size, radius))
            row += bytes((red, green, blue, alpha))
        rows.append(bytes(row))
    return _png(size, size, b"".join(rows))


def _png(width: int, height: int, raw_rows: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)  # 8 bits, RGBA
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw_rows, 9)) + chunk(b"IEND", b"")


ICONS = {
    "icon-192.png": dict(size=192, rounded=True, letter_width=0.64),
    "icon-512.png": dict(size=512, rounded=True, letter_width=0.64),
    "icon-maskable-512.png": dict(size=512, rounded=False, letter_width=0.55),
    "apple-touch-icon.png": dict(size=180, rounded=False, letter_width=0.64),
}


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, options in ICONS.items():
        data = render(**options)
        (OUT / name).write_bytes(data)
        print(f"wrote {name:24s} {options['size']}x{options['size']}  {len(data):6d} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
