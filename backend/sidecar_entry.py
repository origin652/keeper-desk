"""Unified PyInstaller entry point for Keeper Desk Desktop Sidecar & Headless Linux Server.

Modes:
1. Default: starts the FastAPI + WebSocket + In-Process HTTP MCP server on `<host>:<port>`
   using the OS standard application data directory (unless `--data-dir` / `KEEPER_DESK_DATA_DIR` is given).
2. `--run-mcp-keeper ...`: delegates stdio directly to `mcp_server/server.py` (zero external Python needed).
3. `--run-mcp-npc ...`: delegates stdio directly to `mcp_server/npc_memory_server.py`.
4. `--check-acp`: prints detected official `agy` CLI path and exits (useful on headless Linux servers).
5. `--login-acp`: delegates interactively to `agy acp --login` on the current TTY (never reads or stores credentials).
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _apply_headless_bootstrap(
    *,
    pairing_code: str = "",
    enable_relay: bool = False,
    device_name: str = "",
    proxy_url: str | None = None,
) -> dict[str, str | bool]:
    """Apply optional headless CLI/env configuration before starting uvicorn."""
    from app import main as app_main
    from app.sync_crypto import decode_pairing_code

    runtime_cfg = app_main._load_runtime_config()
    runtime_dirty = False

    if proxy_url is not None:
        runtime_cfg["proxyUrl"] = proxy_url.strip()
        app_main.acp_mgr.proxy_url = runtime_cfg["proxyUrl"]
        runtime_dirty = True

    paired_worker = ""
    cleaned_pairing = pairing_code.strip()
    if cleaned_pairing:
        worker_url, sync_key = decode_pairing_code(cleaned_pairing)
        app_main.sync_mgr.update_config(
            worker_url=worker_url,
            sync_key=sync_key,
            enabled=True,
            auto_sync=True,
            device_name=device_name.strip() or None,
        )
        paired_worker = worker_url
        runtime_cfg["remoteRelayEnabled"] = "true"
        runtime_dirty = True
    elif device_name.strip():
        app_main.sync_mgr.update_config(device_name=device_name.strip())

    if enable_relay:
        runtime_cfg["remoteRelayEnabled"] = "true"
        runtime_dirty = True

    if runtime_dirty:
        app_main._save_runtime_config(runtime_cfg)

    return {
        "dataDir": str(app_main.DATA_DIR),
        "relayEnabled": runtime_cfg.get("remoteRelayEnabled") == "true",
        "workerUrl": paired_worker or app_main.sync_mgr.config.worker_url,
        "deviceName": app_main.sync_mgr.config.device_name,
        "proxyUrl": runtime_cfg.get("proxyUrl", ""),
    }


def _run_check_acp() -> int:
    from app.acp_client import detect_default_proxy, find_agy_binary

    agy = find_agy_binary()
    proxy = detect_default_proxy()
    if not agy:
        print("[Keeper Desk] ERROR: Official `agy` CLI not found in PATH or standard locations.", file=sys.stderr)
        print("  Install the official Antigravity CLI first, or set AGY_BINARY=/path/to/agy.", file=sys.stderr)
        return 1
    print(f"[Keeper Desk] agy binary : {agy}")
    print(f"[Keeper Desk] proxy      : {proxy or '(direct)'}")
    try:
        out = subprocess.check_output([agy, "--version"], text=True, stderr=subprocess.STDOUT, timeout=10).strip()
        print(f"[Keeper Desk] agy version: {out}")
    except Exception as exc:
        print(f"[Keeper Desk] agy --version warning: {exc}")
    return 0


def _run_login_acp(proxy_url: str | None) -> int:
    from app.acp_client import detect_default_proxy, find_agy_binary

    agy = find_agy_binary()
    if not agy:
        print("[Keeper Desk] ERROR: Official `agy` CLI not found. Install it first or set AGY_BINARY.", file=sys.stderr)
        return 1
    env = os.environ.copy()
    effective_proxy = proxy_url.strip() if proxy_url is not None else detect_default_proxy()
    if effective_proxy:
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            env[k] = effective_proxy
    print(f"[Keeper Desk] Launching official login: {agy} acp --login")
    proc = subprocess.run([agy, "acp", "--login"], env=env)
    return int(proc.returncode)


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "--run-mcp-keeper":
        sys.argv = [sys.argv[0], *sys.argv[2:]]
        from mcp_server import server as keeper_mcp

        keeper_mcp.mcp.run(transport="stdio")
        return

    if len(sys.argv) >= 2 and sys.argv[1] == "--run-mcp-npc":
        sys.argv = [sys.argv[0], *sys.argv[2:]]
        from mcp_server import npc_memory_server as npc_mcp

        npc_mcp.mcp.run(transport="stdio")
        return

    parser = argparse.ArgumentParser(description="Keeper Desk Local Sidecar & Headless Core Server")
    parser.add_argument("--host", default=os.environ.get("KEEPER_DESK_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("KEEPER_DESK_PORT", "8765")))
    parser.add_argument("--data-dir", default=os.environ.get("KEEPER_DESK_DATA_DIR", ""))
    parser.add_argument(
        "--proxy",
        default=None,
        help="Optional HTTP/SOCKS proxy URL for agy & Cloudflare relay (pass empty string '' for direct)",
    )
    parser.add_argument(
        "--pairing-code",
        default=os.environ.get("KEEPER_DESK_PAIRING_CODE", ""),
        help="Import KDSYNC1:... pairing bundle and auto-enable Cloudflare E2EE remote relay",
    )
    parser.add_argument(
        "--relay",
        action="store_true",
        default=_env_truthy("KEEPER_DESK_RELAY"),
        help="Auto-connect outbound to Cloudflare E2EE remote relay on startup",
    )
    parser.add_argument(
        "--device-name",
        default=os.environ.get("KEEPER_DESK_DEVICE_NAME", ""),
        help="Host display name shown on remote mobile/web clients",
    )
    parser.add_argument("--check-acp", action="store_true", help="Check official `agy` CLI availability and exit")
    parser.add_argument("--login-acp", action="store_true", help="Run official `agy acp --login` interactively and exit")
    args = parser.parse_args()

    os.environ["KEEPER_DESK_PORT"] = str(args.port)
    if args.data_dir:
        os.environ["KEEPER_DESK_DATA_DIR"] = args.data_dir
    if args.proxy is not None:
        os.environ["KEEPER_DESK_PROXY"] = args.proxy

    if args.check_acp:
        raise SystemExit(_run_check_acp())
    if args.login_acp:
        raise SystemExit(_run_login_acp(args.proxy))

    info = _apply_headless_bootstrap(
        pairing_code=args.pairing_code,
        enable_relay=args.relay,
        device_name=args.device_name,
        proxy_url=args.proxy,
    )

    from app.acp_client import find_agy_binary
    from app.main import app
    import uvicorn

    agy_path = find_agy_binary()
    print("============================================================")
    print(f"  Keeper Desk Core Server")
    print(f"  Listen URL : http://{args.host}:{args.port}")
    print(f"  Data Dir   : {info['dataDir']}")
    print(f"  Device Name: {info['deviceName']}")
    print(f"  Official agy: {agy_path or 'NOT FOUND (install agy CLI or set AGY_BINARY)'}")
    if info["relayEnabled"]:
        print(f"  E2EE Relay : ENABLED -> {info['workerUrl'] or '(missing Worker URL!)'}")
    else:
        print("  E2EE Relay : disabled (pass --pairing-code KDSYNC1:... or --relay to enable)")
    print("============================================================")

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
