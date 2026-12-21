#!/usr/bin/env python3
"""Draw store/icon128.png: the extension's cursor mark (content.js) on a soft
circle. Plain Python, no image library."""
import os, struct, zlib

N, SS = 128, 4                                   # size, supersampling per axis
POLY = [(8, 4), (8, 26), (13.6, 20.4), (17.6, 29), (21.4, 27.3), (17.5, 18.8), (25.2, 18.8)]   # 32-unit art


def inside(x, y, poly):
    c, j = False, len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]; xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            c = not c
        j = i
    return c


def dist_to_edges(x, y, poly):
    best = 1e9
    for i in range(len(poly)):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % len(poly)]
        dx, dy = x2 - x1, y2 - y1
        t = max(0, min(1, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
        best = min(best, ((x - x1 - t * dx) ** 2 + (y - y1 - t * dy) ** 2) ** 0.5)
    return best


def mix(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(4))


rows = []
for py in range(N):
    row = bytearray([0])
    for px in range(N):
        acc = [0.0] * 4
        for sy in range(SS):
            for sx in range(SS):
                x = (px + (sx + .5) / SS) * 32 / N
                y = (py + (sy + .5) / SS) * 32 / N
                col = (0, 0, 0, 0)
                if (x - 16) ** 2 + (y - 16) ** 2 <= 15 ** 2:
                    col = (109, 139, 255, 70)
                d = dist_to_edges(x, y, POLY)
                if inside(x, y, POLY):
                    t = (x + y - 12) / 30
                    fill = mix((91, 140, 255, 255), (139, 92, 246, 255), max(0, min(1, t)))
                    col = (255, 255, 255, 255) if d < 1 else fill
                elif d < 1:
                    col = (255, 255, 255, 255)
                a = col[3] / 255
                for k in range(3):
                    acc[k] += col[k] * a
                acc[3] += a
        n = SS * SS
        alpha = acc[3] / n
        rgb = [int(acc[k] / acc[3]) if acc[3] else 0 for k in range(3)]
        row += bytes(rgb + [int(alpha * 255)])
    rows.append(bytes(row))


def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)


png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", N, N, 8, 6, 0, 0, 0)) \
    + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b"")
out = os.path.join(os.path.dirname(os.path.realpath(__file__)), "icon128.png")
open(out, "wb").write(png)
print(out)
