"""Unified PyInstaller entry point for Keeper Desk Desktop Sidecar & Headless Linux Server.

Modes:
1. Desktop sidecar (`keeper-backend`): starts local FastAPI + WebSocket server on 127.0.0.1:8765.
2. Linux headless server (`keeper-server` or `--relay-only`): by default opens ZERO external ports
   and occupies NO fixed port (binds only an ephemeral `127.0.0.1` loopback port for in-process
   `agy` HTTP MCP callbacks, disables static Web UI, and serves remote clients strictly over
   outbound Cloudflare E2EE Relay). Pass `--host 0.0.0.0 --port 8765` or `--web` to opt into LAN Web UI.
3. `--run-mcp-keeper ...`: delegates stdio directly to `mcp_server/server.py` (zero external Python needed).
4. `--run-mcp-npc ...`: delegates stdio directly to `mcp_server/npc_memory_server.py`.
5. `--check-acp`: prints detected official `agy` CLI path and exits.
6. `--login-acp`: delegates interactively to `agy acp --login` on the current TTY.
"""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _is_headless_server_binary(argv0: str = "") -> bool:
    """Detect whether we are invoked as the standalone `keeper-server` headless binary."""
    names = {Path(sys.executable).stem.lower()}
    if argv0:
        names.add(Path(argv0).stem.lower())
    return any(n.startswith("keeper-server") for n in names)


def _pick_ephemeral_loopback_port() -> int:
    """Reserve a free OS-assigned ephemeral TCP port on 127.0.0.1 for internal `agy` MCP callbacks."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _resolve_server_bind(
    *,
    cli_host: str | None,
    cli_port: int | None,
    cli_relay_only: bool,
    cli_web: bool,
    is_headless_binary: bool,
) -> dict[str, object]:
    """Resolve final bind host/port and whether static Web UI & relay-only mode are active."""
    env_host = os.environ.get("KEEPER_DESK_HOST", "").strip()
    env_port_raw = os.environ.get("KEEPER_DESK_PORT", "").strip()
    env_port = int(env_port_raw) if env_port_raw.isdigit() else None
    env_relay_only = _env_truthy("KEEPER_DESK_RELAY_ONLY")

    explicit_host = cli_host if cli_host is not None else (env_host or None)
    explicit_port = cli_port if cli_port is not None else env_port

    if cli_relay_only:
        relay_only = True
    elif cli_web or explicit_host is not None or (explicit_port is not None and explicit_port > 0):
        relay_only = False
    elif env_relay_only or is_headless_binary:
        relay_only = True
    else:
        relay_only = False

    if relay_only:
        host = "127.0.0.1"
        port = _pick_ephemeral_loopback_port()
        expose_web = False
    else:
        host = explicit_host or "127.0.0.1"
        port = explicit_port if (explicit_port is not None and explicit_port > 0) else 8765
        if explicit_port == 0:
            port = _pick_ephemeral_loopback_port()
        expose_web = True

    return {
        "relayOnly": relay_only,
        "host": host,
        "port": port,
        "exposeWeb": expose_web,
    }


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
        app_main.acp_mgr.openai_engine.proxy_url = runtime_cfg["proxyUrl"]
        runtime_dirty = True

    env_engine = os.environ.get("KEEPER_DESK_ENGINE_MODE", "").strip().lower()
    env_api_url = os.environ.get("KEEPER_DESK_API_BASE_URL", "").strip()
    env_api_key = os.environ.get("KEEPER_DESK_API_KEY", "").strip()
    env_api_model = os.environ.get("KEEPER_DESK_API_MODEL", "").strip()
    env_api_ctx = os.environ.get("KEEPER_DESK_API_MAX_CONTEXT", "").strip()
    env_api_out = os.environ.get("KEEPER_DESK_API_MAX_OUTPUT", "").strip()
    if any((env_engine, env_api_url, env_api_key, env_api_model, env_api_ctx, env_api_out)):
        if env_engine in ("acp", "openai_api"):
            runtime_cfg["engineMode"] = env_engine
        elif env_api_url and env_api_key and env_api_model:
            runtime_cfg["engineMode"] = "openai_api"
        if env_api_url:
            runtime_cfg["apiBaseUrl"] = env_api_url
        if env_api_key:
            runtime_cfg["apiKey"] = env_api_key
        if env_api_model:
            runtime_cfg["apiModel"] = env_api_model
        if env_api_ctx.isdigit():
            runtime_cfg["apiMaxContext"] = max(4096, int(env_api_ctx))
        if env_api_out.isdigit():
            runtime_cfg["apiMaxOutput"] = max(256, int(env_api_out))
        app_main.acp_mgr.engine_mode = str(runtime_cfg.get("engineMode") or "acp")
        app_main.acp_mgr.openai_engine.configure(
            base_url=str(runtime_cfg.get("apiBaseUrl") or ""),
            api_key=str(runtime_cfg.get("apiKey") or ""),
            model=str(runtime_cfg.get("apiModel") or ""),
            max_context_tokens=int(runtime_cfg.get("apiMaxContext") or 128000),
            max_output_tokens=int(runtime_cfg.get("apiMaxOutput") or 8192),
            proxy_url=str(runtime_cfg.get("proxyUrl") or ""),
        )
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
    is_headless_linux = not sys.platform.startswith("win") and not os.environ.get("DISPLAY")
    cmd = [agy, "login", "--no-browser"] if is_headless_linux else [agy, "login"]
    print(f"[Keeper Desk] Launching official login: {' '.join(cmd)}")
    proc = subprocess.run(cmd, env=env)
    return int(proc.returncode)


def _run_init_pairing(
    *,
    worker_url: str,
    sync_key: str = "",
    device_name: str = "",
    proxy_url: str | None = None,
) -> int:
    """Initialize E2EE sync & relay directly on a Linux headless server and print KDSYNC1:... pairing code."""
    import asyncio
    from app import main as app_main
    from app.sync_crypto import encode_pairing_code, generate_sync_key

    clean_url = worker_url.strip().rstrip("/") or app_main.sync_mgr.config.worker_url.strip().rstrip("/")
    if not clean_url:
        print(
            "[Keeper Desk] ERROR: 请传入 --worker-url https://keeper-desk-sync.<your-sub>.workers.dev",
            file=sys.stderr,
        )
        return 1

    runtime_cfg = app_main._load_runtime_config()
    if proxy_url is not None:
        runtime_cfg["proxyUrl"] = proxy_url.strip()
        app_main.acp_mgr.proxy_url = runtime_cfg["proxyUrl"]
        app_main.acp_mgr.openai_engine.proxy_url = runtime_cfg["proxyUrl"]

    clean_key = (
        sync_key.strip()
        or app_main.sync_mgr.config.sync_key.strip()
        or generate_sync_key()
    )
    app_main.sync_mgr.update_config(
        worker_url=clean_url,
        sync_key=clean_key,
        enabled=True,
        auto_sync=True,
        device_name=device_name.strip() or None,
    )
    runtime_cfg["remoteRelayEnabled"] = "true"
    app_main._save_runtime_config(runtime_cfg)

    try:
        res = asyncio.run(app_main.sync_mgr.test_and_init_vault())
    except Exception as exc:
        print(f"[Keeper Desk] ERROR: 连接或初始化 Cloudflare Worker 失败：{exc}", file=sys.stderr)
        return 1

    pairing_code = encode_pairing_code(clean_url, clean_key)
    print("============================================================")
    print("  Keeper Desk E2EE 配对凭证已就绪（请妥善保管，勿公开分享）")
    print(f"  Worker URL : {clean_url}")
    print(f"  Vault 状态 : {'已初始化/连接正常' if res.get('ok', True) else res}")
    print(f"  数据目录   : {app_main.DATA_DIR}")
    print("------------------------------------------------------------")
    print(f"  一键配对码（复制到电脑桌面端或手机 App）：")
    print(f"  {pairing_code}")
    print("============================================================")
    return 0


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
    parser.add_argument(
        "--host",
        default=None,
        help="HTTP listen host (omit on keeper-server for zero external ports / relay-only mode)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="HTTP listen port (omit on keeper-server to use an internal ephemeral loopback port; 0 = ephemeral)",
    )
    parser.add_argument(
        "--web",
        action="store_true",
        help="Enable local Web UI on 127.0.0.1:8765 (or specified --host/--port) on keeper-server",
    )
    parser.add_argument(
        "--relay-only",
        action="store_true",
        help="Force zero external ports & no fixed port (internal loopback MCP only + outbound Cloudflare E2EE relay)",
    )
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
        "--init-pairing",
        action="store_true",
        help="Generate/reuse E2EE sync key, initialize Cloudflare Worker vault, enable relay, and print KDSYNC1:... pairing code",
    )
    parser.add_argument(
        "--worker-url",
        default=os.environ.get("KEEPER_DESK_WORKER_URL", ""),
        help="Cloudflare Worker URL used with --init-pairing (e.g. https://keeper-desk-sync.xxx.workers.dev)",
    )
    parser.add_argument(
        "--sync-key",
        default=os.environ.get("KEEPER_DESK_SYNC_KEY", ""),
        help="Optional custom E2EE sync key for --init-pairing (auto-generates a random KD1-... key when omitted)",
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
    parser.add_argument("--login-acp", action="store_true", help="Run official `agy login` interactively and exit")
    args = parser.parse_args()

    if args.data_dir:
        os.environ["KEEPER_DESK_DATA_DIR"] = args.data_dir
    if args.proxy is not None:
        os.environ["KEEPER_DESK_PROXY"] = args.proxy

    if args.check_acp:
        raise SystemExit(_run_check_acp())
    if args.login_acp:
        raise SystemExit(_run_login_acp(args.proxy))
    if args.init_pairing:
        raise SystemExit(
            _run_init_pairing(
                worker_url=args.worker_url,
                sync_key=args.sync_key,
                device_name=args.device_name,
                proxy_url=args.proxy,
            )
        )

    is_headless = _is_headless_server_binary(sys.argv[0] if sys.argv else "")
    bind = _resolve_server_bind(
        cli_host=args.host,
        cli_port=args.port,
        cli_relay_only=args.relay_only,
        cli_web=args.web,
        is_headless_binary=is_headless,
    )
    host = str(bind["host"])
    port = int(bind["port"])
    relay_only = bool(bind["relayOnly"])
    expose_web = bool(bind["exposeWeb"])

    os.environ["KEEPER_DESK_PORT"] = str(port)
    if not expose_web:
        os.environ["KEEPER_DESK_DISABLE_STATIC_UI"] = "1"
    else:
        os.environ.pop("KEEPER_DESK_DISABLE_STATIC_UI", None)

    info = _apply_headless_bootstrap(
        pairing_code=args.pairing_code,
        enable_relay=bool(args.relay or relay_only),
        device_name=args.device_name,
        proxy_url=args.proxy,
    )

    from app.acp_client import find_agy_binary
    from app.main import app
    import uvicorn

    agy_path = find_agy_binary()
    print("============================================================")
    print("  Keeper Desk Core Server")
    if relay_only:
        print(f"  Network    : ZERO EXTERNAL PORTS (relay-only; internal MCP loopback 127.0.0.1:{port})")
    else:
        print(f"  Listen URL : http://{host}:{port}")
    print(f"  Data Dir   : {info['dataDir']}")
    print(f"  Device Name: {info['deviceName']}")
    print(f"  Official agy: {agy_path or 'NOT FOUND (install agy CLI or set AGY_BINARY)'}")
    if info["relayEnabled"]:
        print(f"  E2EE Relay : ENABLED -> {info['workerUrl'] or '(not paired yet! pass --pairing-code KDSYNC1:...)'}")
    else:
        print("  E2EE Relay : disabled (pass --pairing-code KDSYNC1:... or --relay to enable)")
    print("============================================================")

    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
