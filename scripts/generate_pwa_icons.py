"""Generate the PWA PNG icons without third-party dependencies."""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

OUTPUT_DIR = Path(__file__).parents[1] / "chat_bot" / "web" / "icons"
BACKGROUND = (33, 33, 33)
GRADIENT_TOP = (219, 210, 255)
GRADIENT_BOTTOM = (181, 161, 255)
SUPERSAMPLING = 4


def _chunk(kind: bytes, data: bytes) -> bytes:
    checksum = zlib.crc32(kind + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", checksum)


def _write_icon(path: Path, size: int, radius: float) -> None:
    scale = SUPERSAMPLING
    high_size = size * scale
    center = high_size / 2
    points = []
    for index in range(16):
        angle = -math.pi / 2 + index * math.pi / 8
        point_radius = high_size * radius * (1 if index % 2 == 0 else 0.31)
        points.append(
            (
                center + math.cos(angle) * point_radius,
                center + math.sin(angle) * point_radius,
            )
        )

    high_pixels = bytearray(high_size * high_size * 3)
    background_row = bytes(BACKGROUND) * high_size
    for y in range(high_size):
        row_start = y * high_size * 3
        high_pixels[row_start : row_start + high_size * 3] = background_row
        scan_y = y + 0.5
        intersections = []
        for index, (x1, y1) in enumerate(points):
            x2, y2 = points[(index + 1) % len(points)]
            if (y1 <= scan_y < y2) or (y2 <= scan_y < y1):
                intersections.append(x1 + (scan_y - y1) * (x2 - x1) / (y2 - y1))
        intersections.sort()
        blend = min(1.0, max(0.0, y / max(1, high_size - 1)))
        color = tuple(
            round(top + (bottom - top) * blend)
            for top, bottom in zip(GRADIENT_TOP, GRADIENT_BOTTOM, strict=True)
        )
        for left, right in zip(intersections[::2], intersections[1::2], strict=True):
            start = max(0, math.ceil(left - 0.5))
            end = min(high_size, math.ceil(right - 0.5))
            fill = bytes(color) * (end - start)
            row_pixels_start = row_start + start * 3
            high_pixels[row_pixels_start : row_pixels_start + len(fill)] = fill

    pixels = bytearray(size * size * 3)
    for y in range(size):
        for x in range(size):
            totals = [0, 0, 0]
            for sub_y in range(scale):
                for sub_x in range(scale):
                    offset = ((y * scale + sub_y) * high_size + x * scale + sub_x) * 3
                    for channel in range(3):
                        totals[channel] += high_pixels[offset + channel]
            output = (y * size + x) * 3
            pixels[output : output + 3] = bytes(
                (total + scale * scale // 2) // (scale * scale) for total in totals
            )

    raw = b"".join(
        b"\0" + pixels[y * size * 3 : (y + 1) * size * 3] for y in range(size)
    )
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(raw, level=9))
        + _chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for filename, size, radius in (
        ("icon-192.png", 192, 0.34),
        ("icon-512.png", 512, 0.34),
        ("icon-maskable-512.png", 512, 0.30),
        ("apple-touch-icon-180.png", 180, 0.34),
    ):
        _write_icon(OUTPUT_DIR / filename, size, radius)


if __name__ == "__main__":
    main()
