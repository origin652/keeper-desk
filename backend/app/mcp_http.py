"""In-process Streamable HTTP MCP JSON-RPC 2.0 handler for Keeper & Core NPC servers.

Mounted directly inside the already-running FastAPI `keeper-backend` process at:
  - POST /mcp/keeper/{campaign_id}
  - POST /mcp/npc/{campaign_id}/{npc_id}

Eliminates spawning 26MB PyInstaller `--onefile` subprocesses per ACP session,
cutting MCP preload latency from ~6.5s (cold unpack timeout!) down to ~3ms while
preserving 100% tool schema & execution parity with `coc7-keeper-mcp` and `coc7-npc-memory`.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from mcp_server import npc_memory_server as npc_mcp
from mcp_server import server as keeper_mcp
from mcp_server.db import CampaignDB

# Lightweight observability: track last successful tools/list per (kind, campaign_id)
_LAST_TOOLS_LIST_AT: dict[tuple[str, str], float] = {}


def get_last_tools_list_at(kind: str, campaign_id: str) -> float:
    return _LAST_TOOLS_LIST_AT.get((kind, campaign_id), 0.0)


def _jsonrpc_ok(req_id: Any, result: dict[str, Any]) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": req_id, "result": result})


def _jsonrpc_err(req_id: Any, code: int, message: str) -> JSONResponse:
    return JSONResponse(
        {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}},
        status_code=200,
    )


def _run_tool_in_thread(
    mcp_obj: Any,
    tool_name: str,
    arguments: dict[str, Any],
    context_cm: Any,
) -> dict[str, Any]:
    """Execute an MCPServer tool inside a dedicated thread with ContextVar propagation."""
    with context_cm:
        res = asyncio.run(mcp_obj.call_tool(tool_name, arguments))
    if hasattr(res, "model_dump"):
        return res.model_dump(by_alias=True, exclude_none=True)
    if isinstance(res, dict):
        return res
    return {
        "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
        "isError": False,
    }


async def _dispatch_mcp_rpc(
    request: Request,
    *,
    kind: str,
    campaign_id: str,
    server_name: str,
    mcp_obj: Any,
    context_factory: Any,
) -> Response:
    try:
        raw = await request.body()
        if not raw.strip():
            return Response(status_code=202)
        msg = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        return _jsonrpc_err(None, -32700, f"Parse error: {exc}")

    if not isinstance(msg, dict):
        return _jsonrpc_err(None, -32600, "Invalid JSON-RPC request")

    method = str(msg.get("method") or "")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    # JSON-RPC notifications (no `id`) receive HTTP 202 Accepted per Streamable HTTP MCP spec
    if req_id is None and method.startswith("notifications/"):
        return Response(status_code=202)

    if method == "server/discover":
        return _jsonrpc_ok(
            req_id,
            {
                "serverInfo": {"name": server_name, "version": "1.0.0"},
                "capabilities": {"tools": {"listChanged": False}},
            },
        )

    if method == "initialize":
        proto = str(params.get("protocolVersion") or "2024-11-05")
        return _jsonrpc_ok(
            req_id,
            {
                "protocolVersion": proto,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"listChanged": False, "subscribe": False},
                    "prompts": {"listChanged": False},
                },
                "serverInfo": {"name": server_name, "version": "1.0.0"},
            },
        )

    if method == "ping":
        return _jsonrpc_ok(req_id, {})

    if method == "tools/list":
        tools = await mcp_obj.list_tools()
        serialized = [
            t.model_dump(by_alias=True, exclude_none=True)
            if hasattr(t, "model_dump")
            else dict(t)
            for t in tools
        ]
        _LAST_TOOLS_LIST_AT[(kind, campaign_id)] = time.time()
        return _jsonrpc_ok(req_id, {"tools": serialized})

    if method == "resources/list":
        return _jsonrpc_ok(req_id, {"resources": []})

    if method == "prompts/list":
        return _jsonrpc_ok(req_id, {"prompts": []})

    if method == "tools/call":
        tool_name = str(params.get("name") or "").strip()
        arguments = params.get("arguments") or {}
        if not tool_name:
            return _jsonrpc_err(req_id, -32602, "Missing tool name")
        try:
            result = await asyncio.to_thread(
                _run_tool_in_thread,
                mcp_obj,
                tool_name,
                arguments if isinstance(arguments, dict) else {},
                context_factory(),
            )
            return _jsonrpc_ok(req_id, result)
        except Exception as exc:
            return _jsonrpc_ok(
                req_id,
                {
                    "content": [{"type": "text", "text": f"Tool execution error ({tool_name}): {exc}"}],
                    "isError": True,
                },
            )

    return _jsonrpc_err(req_id, -32601, f"Method not found: {method}")


async def handle_keeper_mcp_request(
    request: Request,
    *,
    campaign_id: str,
    db: CampaignDB,
    campaign_dir: Path,
    history_file: Path,
    bridge_url: str,
    ruleset_mgr: Any = None,
) -> Response:
    return await _dispatch_mcp_rpc(
        request,
        kind="keeper",
        campaign_id=campaign_id,
        server_name="coc7-keeper-mcp",
        mcp_obj=keeper_mcp.mcp,
        context_factory=lambda: keeper_mcp.use_campaign_context(
            db=db,
            campaign_dir=campaign_dir,
            history_file=history_file,
            bridge_url=bridge_url,
            ruleset_mgr=ruleset_mgr,
        ),
    )


async def handle_npc_mcp_request(
    request: Request,
    *,
    campaign_id: str,
    npc_id: str,
    db: CampaignDB,
) -> Response:
    return await _dispatch_mcp_rpc(
        request,
        kind="npc",
        campaign_id=f"{campaign_id}:{npc_id}",
        server_name="coc7-npc-memory",
        mcp_obj=npc_mcp.mcp,
        context_factory=lambda: npc_mcp.use_npc_context(db=db, npc_id=npc_id),
    )
