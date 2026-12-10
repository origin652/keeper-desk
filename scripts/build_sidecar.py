"""Cross-platform helper:
1. Generates crisp Keeper Desk app icons (PNG + Windows ICO) using pure Python (stdlib zlib/struct).
2. Builds the standalone PyInstaller Python sidecar into `desktop/src-tauri/binaries/keeper-backend-<triple>[.exe]`.
"""

from __future__ import annotations

import os
import platform
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
DESKTOP_TAURI = ROOT / "desktop" / "src-tauri"
BINARIES_DIR = DESKTOP_TAURI / "binaries"
ICONS_DIR = DESKTOP_TAURI / "icons"


def _make_png(width: int, height: int, rgba_bytes: bytes) -> bytes:
    def chunk(ctype: bytes, data: bytes) -> bytes:
        c = ctype + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)

    rows = []
    stride = width * 4
    for y in range(height):
        rows.append(b"\x00" + rgba_bytes[y * stride : (y + 1) * stride])
    raw = b"".join(rows)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def _render_icon_rgba(size: int) -> bytes:
    """Render a refined matte dark slate icon with a crisp warm archival brass 'K' emblem."""
    buf = bytearray(size * size * 4)
    radius = size * 0.20
    cx = (size - 1) / 2.0
    cy = (size - 1) / 2.0

    for y in range(size):
        for x in range(size):
            # Rounded square SDF
            dx = max(abs(x - cx) - (size / 2.0 - radius), 0.0)
            dy = max(abs(y - cy) - (size / 2.0 - radius), 0.0)
            dist = (dx * dx + dy * dy) ** 0.5
            idx = (y * size + x) * 4
            if dist > radius:
                buf[idx : idx + 4] = b"\x00\x00\x00\x00"
                continue

            # Subtle matte charcoal surface (#1b1d21) with delicate inner border
            r, g, b, a = 27, 29, 33, 255
            if dist > radius - max(1.5, size * 0.025):
                r, g, b = 56, 60, 68

            # Normalized coordinates [-1, 1]
            nx = (x - cx) / (size * 0.36)
            ny = (y - cy) / (size * 0.36)

            # Geometric archival monogram 'K' in warm parchment gold (#d8c39e)
            stroke = 0.22
            in_stem = -0.78 <= nx <= -0.78 + stroke and -0.82 <= ny <= 0.82
            in_upper = (
                nx >= -0.78 + stroke * 0.5
                and ny <= 0.10
                and ny >= -0.82
                and abs((nx + 0.56) + (ny - 0.04) * 1.05) <= stroke * 0.72
                and nx <= 0.78
            )
            in_lower = (
                nx >= -0.52
                and ny >= -0.10
                and ny <= 0.82
                and abs((nx + 0.42) - (ny + 0.04) * 1.05) <= stroke * 0.72
                and nx <= 0.82
            )
            if in_stem or in_upper or in_lower:
                r, g, b = 216, 195, 158

            buf[idx : idx + 4] = bytes((r, g, b, a))
    return bytes(buf)


def _make_ico_dib_frame(size: int, rgba_bytes: bytes) -> bytes:
    """Build a standard Win32 32-bit BGRA bottom-up BMP/DIB frame + AND mask for ICO."""
    # BITMAPINFOHEADER (40 bytes): height is 2*size (XOR + AND masks)
    bih = struct.pack("<IIIHHIIIIII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    xor_rows = bytearray()
    stride = size * 4
    for y in range(size - 1, -1, -1):
        row = rgba_bytes[y * stride : (y + 1) * stride]
        for x in range(0, stride, 4):
            r, g, b, a = row[x], row[x + 1], row[x + 2], row[x + 3]
            xor_rows.extend((b, g, r, a))
    # 1-bit AND mask rows padded to 4-byte boundaries (0 = opaque/use alpha, 1 = transparent)
    and_row_bytes = ((size + 31) // 32) * 4
    and_mask = bytearray()
    for y in range(size - 1, -1, -1):
        row_bits = bytearray(and_row_bytes)
        for x in range(size):
            a = rgba_bytes[(y * size + x) * 4 + 3]
            if a == 0:
                row_bits[x // 8] |= 1 << (7 - (x % 8))
        and_mask.extend(row_bits)
    return bih + bytes(xor_rows) + bytes(and_mask)


def generate_icons() -> None:
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    png_sizes = {
        "32x32.png": 32,
        "128x128.png": 128,
        "128x128@2x.png": 256,
        "icon.png": 256,
    }
    rgba_cache: dict[int, bytes] = {}
    png_cache: dict[int, bytes] = {}
    for fname, sz in png_sizes.items():
        if sz not in rgba_cache:
            rgba_cache[sz] = _render_icon_rgba(sz)
            png_cache[sz] = _make_png(sz, sz, rgba_cache[sz])
        (ICONS_DIR / fname).write_bytes(png_cache[sz])

    # Standard Windows ICO: 16/32/48/64/128 as uncompressed 32-bit BGRA DIB + 256 as PNG
    ico_sizes = [16, 32, 48, 64, 128, 256]
    header = struct.pack("<HHH", 0, 1, len(ico_sizes))
    offset = 6 + 16 * len(ico_sizes)
    entries = []
    payloads = []
    for sz in ico_sizes:
        if sz not in rgba_cache:
            rgba_cache[sz] = _render_icon_rgba(sz)
        if sz == 256:
            p = png_cache.get(256) or _make_png(256, 256, rgba_cache[256])
        else:
            p = _make_ico_dib_frame(sz, rgba_cache[sz])
        w_byte = 0 if sz >= 256 else sz
        entries.append(struct.pack("<BBBBHHII", w_byte, w_byte, 0, 0, 1, 32, len(p), offset))
        payloads.append(p)
        offset += len(p)
    (ICONS_DIR / "icon.ico").write_bytes(header + b"".join(entries) + b"".join(payloads))
    print(f"[icons] Generated standard Win32 multi-size ICO + PNGs in {ICONS_DIR}")


def detect_rust_triple() -> str:
    out = subprocess.check_output(["rustc", "-vV"], text=True)
    for line in out.splitlines():
        if line.startswith("host:"):
            return line.split(":", 1)[1].strip()
    raise RuntimeError("Could not detect rustc host triple")


def build_sidecar(
    target_triple: str | None = None,
    *,
    headless_server: bool = False,
    output_dir: Path | None = None,
) -> Path:
    if headless_server:
        triple = target_triple or f"{platform.system().lower()}-{platform.machine().lower()}"
        ext = ".exe" if os.name == "nt" else ""
        exe_name = "keeper-server"
    else:
        triple = target_triple or detect_rust_triple()
        ext = ".exe" if "windows" in triple else ""
        exe_name = "keeper-backend"

    sep = ";" if os.name == "nt" else ":"
    templates_dir = BACKEND / "templates"
    rules_tables = BACKEND / "mcp_server" / "rules" / "coc7_tables.json"
    frontend_dist = ROOT / "frontend" / "dist"
    dist_dir = BACKEND / "build_sidecar_dist"
    work_dir = BACKEND / "build_sidecar_work"

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--name",
        exe_name,
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
        "--specpath",
        str(work_dir),
        "--paths",
        str(BACKEND),
        "--add-data",
        f"{templates_dir}{sep}templates",
        "--add-data",
        f"{rules_tables}{sep}mcp_server/rules",
    ]
    if headless_server:
        if not frontend_dist.is_dir():
            raise FileNotFoundError(
                f"Expected built frontend at {frontend_dist}; run `npm run build` in frontend/ first."
            )
        cmd.extend(["--add-data", f"{frontend_dist}{sep}frontend_dist"])

    cmd.extend(
        [
            "--hidden-import",
            "uvicorn.logging",
            "--hidden-import",
            "uvicorn.loops.auto",
            "--hidden-import",
            "uvicorn.protocols.http.auto",
            "--hidden-import",
            "uvicorn.protocols.websockets.auto",
            "--hidden-import",
            "uvicorn.lifespan.on",
            "--hidden-import",
            "mcp_server.server",
            "--hidden-import",
            "mcp_server.npc_memory_server",
            "--hidden-import",
            "mcp_server.archives",
            "--hidden-import",
            "app.relay_client",
            "--hidden-import",
            "app.openai_engine",
            "--hidden-import",
            "websockets",
            "--hidden-import",
            "pypdf",
            str(BACKEND / "sidecar_entry.py"),
        ]
    )
    print("[sidecar] Running PyInstaller:", " ".join(cmd))
    subprocess.check_call(cmd, cwd=str(BACKEND))

    built_bin = dist_dir / f"{exe_name}{ext}"
    if not built_bin.exists():
        raise FileNotFoundError(f"Expected sidecar binary not found: {built_bin}")

    if headless_server:
        dest_dir = Path(output_dir).resolve() if output_dir else (ROOT / "dist-linux-server")
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_bin = dest_dir / f"{exe_name}{ext}"
    else:
        BINARIES_DIR.mkdir(parents=True, exist_ok=True)
        dest_bin = BINARIES_DIR / f"keeper-backend-{triple}{ext}"

    shutil.copy2(built_bin, dest_bin)
    print(f"[sidecar] Copied binary -> {dest_bin} ({dest_bin.stat().st_size / (1024 * 1024):.1f} MB)")
    return dest_bin


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Build Keeper Desk sidecar or standalone headless server binary")
    parser.add_argument("triple", nargs="?", default=None, help="Rust target triple for Tauri desktop sidecar")
    parser.add_argument(
        "--headless-server",
        action="store_true",
        help="Build standalone headless server (`keeper-server`) with bundled frontend dist",
    )
    parser.add_argument("--output-dir", default="", help="Output directory for --headless-server")
    cli_args = parser.parse_args()

    if not cli_args.headless_server:
        generate_icons()
    build_sidecar(
        cli_args.triple,
        headless_server=cli_args.headless_server,
        output_dir=Path(cli_args.output_dir) if cli_args.output_dir else None,
    )
