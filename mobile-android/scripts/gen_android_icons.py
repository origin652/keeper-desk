"""Generate crisp Keeper Desk Android mipmap launcher icons (pure Python stdlib)."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

POLY_K = [
    (72.0, 58.0),
    (96.0, 58.0),
    (96.0, 121.0),
    (156.0, 58.0),
    (186.0, 58.0),
    (122.0, 125.0),
    (190.0, 198.0),
    (158.0, 198.0),
    (96.0, 131.0),
    (96.0, 198.0),
    (72.0, 198.0),
]


def _point_in_k(px: float, py: float) -> bool:
    inside = False
    j = len(POLY_K) - 1
    for i in range(len(POLY_K)):
        xi, yi = POLY_K[i]
        xj, yj = POLY_K[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / (yj - yi) + xi):
            inside = not inside
        j = i
    return inside


def _make_png(width: int, height: int, rgba: bytes) -> bytes:
    def chunk(ctype: bytes, data: bytes) -> bytes:
        c = ctype + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)

    stride = width * 4
    raw = b"".join(b"\x00" + rgba[y * stride : (y + 1) * stride] for y in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def _render_icon(size: int, round_mask: bool = False, foreground_only: bool = False) -> bytes:
    buf = bytearray(size * size * 4)
    scale = 256.0 / float(size)
    half_inner = 122.0
    rx = 52.0
    for y in range(size):
        for x in range(size):
            px = (x + 0.5) * scale
            py = (y + 0.5) * scale
            idx = (y * size + x) * 4
            if foreground_only:
                # Adaptive icon foreground uses safe central 66% zone
                fx = (px - 128.0) / 0.72 + 128.0
                fy = (py - 128.0) / 0.72 + 128.0
                if _point_in_k(fx, fy):
                    buf[idx : idx + 4] = bytes((216, 195, 158, 255))
                continue
            if round_mask:
                dist = ((px - 128.0) ** 2 + (py - 128.0) ** 2) ** 0.5
                if dist > 125.0:
                    continue
                if dist > 119.0:
                    buf[idx : idx + 4] = bytes((56, 60, 68, 255))
                    continue
            else:
                qx = abs(px - 128.0) - (half_inner - rx)
                qy = abs(py - 128.0) - (half_inner - rx)
                sdf = ((max(qx, 0.0) ** 2 + max(qy, 0.0) ** 2) ** 0.5) + min(max(qx, qy), 0.0) - rx
                if sdf > 3.0:
                    continue
                if sdf > -3.0:
                    buf[idx : idx + 4] = bytes((56, 60, 68, 255))
                    continue
            if _point_in_k(px, py):
                buf[idx : idx + 4] = bytes((216, 195, 158, 255))
            else:
                buf[idx : idx + 4] = bytes((27, 29, 33, 255))
    return bytes(buf)


def main() -> None:
    res_dir = Path(__file__).resolve().parent.parent / "android" / "app" / "src" / "main" / "res"
    if not res_dir.is_dir():
        print(f"[android-icons] Skip: {res_dir} not found yet (run `npx cap add android` first)")
        return

    densities = {
        "mipmap-mdpi": (48, 108),
        "mipmap-hdpi": (72, 162),
        "mipmap-xhdpi": (96, 216),
        "mipmap-xxhdpi": (144, 324),
        "mipmap-xxxhdpi": (192, 432),
    }
    for folder, (launcher_sz, fg_sz) in densities.items():
        d = res_dir / folder
        d.mkdir(parents=True, exist_ok=True)
        (d / "ic_launcher.png").write_bytes(_make_png(launcher_sz, launcher_sz, _render_icon(launcher_sz, False)))
        (d / "ic_launcher_round.png").write_bytes(_make_png(launcher_sz, launcher_sz, _render_icon(launcher_sz, True)))
        (d / "ic_launcher_foreground.png").write_bytes(
            _make_png(fg_sz, fg_sz, _render_icon(fg_sz, foreground_only=True))
        )

    values_dir = res_dir / "values"
    values_dir.mkdir(parents=True, exist_ok=True)
    bg_xml = values_dir / "ic_launcher_background.xml"
    bg_xml.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<resources>\n"
        '    <color name="ic_launcher_background">#1B1D21</color>\n'
        "</resources>\n",
        encoding="utf-8",
    )
    print(f"[android-icons] Generated Android launcher icons in {res_dir}")


if __name__ == "__main__":
    main()
