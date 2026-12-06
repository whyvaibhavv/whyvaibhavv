#!/usr/bin/env python3
"""Turn a photo into the halftone source grid used by the poster.

Runs locally on macOS only (uses the built-in `sips`), once per new photo.
Only the brightness grid lands in the repo. The photo itself never does.

    python3 scripts/portrait.py <photo> <crop-x> <crop-y> <crop-size>
"""
import os
import shutil
import struct
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GRID = 100


def read_bmp(path):
    d = open(path, "rb").read()
    off = struct.unpack_from("<I", d, 10)[0]
    w, h = struct.unpack_from("<ii", d, 18)
    bpp = struct.unpack_from("<H", d, 28)[0]
    bottom_up = h > 0
    h = abs(h)
    step = bpp // 8
    row = ((w * bpp + 31) // 32) * 4
    rows = []
    for y in range(h):
        ry = (h - 1 - y) if bottom_up else y
        line = []
        for x in range(w):
            i = off + ry * row + x * step
            b, g, r = d[i], d[i + 1], d[i + 2]
            line.append(round(0.2126 * r + 0.7152 * g + 0.0722 * b))
        rows.append(line)
    return rows


def main():
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    src, x, y, size = sys.argv[1], *sys.argv[2:]
    tmp = os.path.join(ROOT, ".portrait-tmp")
    os.makedirs(tmp, exist_ok=True)
    try:
        png, crop, small, bmp = (os.path.join(tmp, n) for n in ("a.png", "b.png", "c.png", "d.bmp"))
        run = lambda *a: subprocess.run(["sips", *a], check=True, capture_output=True)
        run("-s", "format", "png", src, "--out", png)
        run("-c", size, size, "--cropOffset", y, x, png, "--out", crop)
        run("-z", str(GRID), str(GRID), crop, "--out", small)
        run("-s", "format", "bmp", small, "--out", bmp)
        rows = read_bmp(bmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    out = os.path.join(ROOT, "assets", "portrait.txt")
    with open(out, "w") as f:
        f.write("\n".join("".join(f"{v:02x}" for v in r) for r in rows) + "\n")
    print(f"wrote {out} ({len(rows)}x{len(rows[0])})")


if __name__ == "__main__":
    main()
