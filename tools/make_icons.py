#!/usr/bin/env python3
"""앱 아이콘을 만든다. 항 번호 동그라미와 들여 쓴 세 줄, 가운데 줄 하나는 가려져 있다.

SVG 와 PNG 를 같은 도형 목록에서 뽑는다(iOS 홈 화면은 PNG 만 받는다). 표준 라이브러리만 쓴다.
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"
BG, INK, GOLD, VEIL = (11, 13, 16), (230, 232, 236), (203, 174, 116), (58, 67, 82)
# 512 칸 기준: ('ring', cx, cy, 바깥 반지름, 안 반지름, 색) / ('bar', x, y, 너비, 높이, 둥글기, 색)
SHAPES = [("ring", 142, 158, 46, 34, GOLD), ("bar", 137, 136, 10, 44, 0, GOLD),
          ("bar", 220, 140, 180, 34, 6, INK), ("bar", 220, 239, 180, 34, 6, VEIL), ("bar", 220, 338, 112, 34, 6, INK)]


def inside(s, x, y) -> bool:
    if s[0] == "ring":
        d = ((x - s[1]) ** 2 + (y - s[2]) ** 2) ** .5
        return s[4] <= d <= s[3]
    _, bx, by, w, h, r, _ = s
    dx, dy = max(bx + r - x, x - (bx + w - r), 0), max(by + r - y, y - (by + h - r), 0)
    return bx <= x <= bx + w and by <= y <= by + h and dx * dx + dy * dy <= r * r + (1e-9 if r else 1)


def png(size: int, aa: int = 3) -> bytes:
    rows = []
    for py in range(size):
        row = bytearray([0])
        for px in range(size):
            acc = [0, 0, 0]
            for i in range(aa * aa):
                x, y = (px + (i % aa + .5) / aa) * 512 / size, (py + (i // aa + .5) / aa) * 512 / size
                c = next((s[-1] for s in SHAPES if inside(s, x, y)), BG)
                acc = [a + b for a, b in zip(acc, c)]
            row += bytes(round(a / (aa * aa)) for a in acc)
        rows.append(bytes(row))
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b""))


def svg(scale: float, radius: int) -> str:
    hexa = lambda c: "#%02X%02X%02X" % c
    out = []
    for s in SHAPES:
        if s[0] == "ring":
            out.append(f'<circle cx="{s[1]}" cy="{s[2]}" r="{(s[3]+s[4])/2:g}" fill="none" stroke="{hexa(s[5])}" stroke-width="{s[3]-s[4]}"/>')
        else:
            out.append(f'<rect x="{s[1]}" y="{s[2]}" width="{s[3]}" height="{s[4]}" rx="{s[5]}" fill="{hexa(s[6])}"/>')
    t = 256 * (1 - scale)
    body = "".join(out)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><rect width="512" height="512" rx="{radius}" fill="{hexa(BG)}"/>'
            f'<g transform="translate({t:g} {t:g}) scale({scale:g})">{body}</g></svg>\n')


if __name__ == "__main__":
    (WEB / "icon.svg").write_text(svg(1, 96))
    (WEB / "icon-maskable.svg").write_text(svg(.8, 0))
    for n in (180, 192, 512):
        (WEB / f"icon-{n}.png").write_bytes(png(n))
