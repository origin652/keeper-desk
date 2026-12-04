"""Unified PyInstaller entry point for Keeper Desk Tauri v2 desktop sidecar.

Modes:
1. Default: starts the local FastAPI + WebSocket server on 127.0.0.1:<port>
   using the OS standard application data directory (unless `--data-dir` is given).
2. `--run-mcp-keeper ...`: delegates stdio directly to `mcp_server/server.py` (zero external Python needed).
3. `--run-mcp-npc ...`: delegates stdio directly to `mcp_server/npc_memory_server.py`.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))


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

    parser = argparse.ArgumentParser(description="Keeper Desk Local Sidecar Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("KEEPER_DESK_PORT", "8765")))
    parser.add_argument("--data-dir", default=os.environ.get("KEEPER_DESK_DATA_DIR", ""))
    args = parser.parse_args()

    os.environ["KEEPER_DESK_PORT"] = str(args.port)
    if args.data_dir:
        os.environ["KEEPER_DESK_DATA_DIR"] = args.data_dir

    import uvicorn
    from app.main import app

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
