"""Official Google Antigravity ACP (Agent Client Protocol) thin-client bridge.

Supports both:
- Windows native `agy.exe acp --stdio`
- WSL2 isolated `wsl.exe -d <distro> -- ... agy acp --stdio` (with local proxy env injection)

Strictly compliant with Antigravity Additional Terms of Service (Section 6):
- Launches the unmodified official `agy` binary via ACP stdio JSON-RPC.
- Never reads or extracts OAuth credentials; delegates login solely to `agy acp --login`.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from .mcp_http import get_last_tools_list_at
from .openai_engine import OpenAIApiSessionManager, OpenAISessionHandle, mask_api_key
from .stealth_filter import focus_label_for_tool, is_stealth_tool


EventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]

# Default asyncio StreamReader limit is only 64 KiB, which causes
# `ValueError: Separator is not found, and chunk exceed the limit` whenever
# `agy acp` emits a large JSON-RPC tool result or replay frame.
_ACP_STREAM_LIMIT = 16 * 1024 * 1024  # 16 MiB


async def _read_jsonrpc_line(stream: asyncio.StreamReader) -> bytes:
    """Read one newline-delimited JSON-RPC frame of arbitrary length without raising LimitOverrunError."""
    if not hasattr(stream, "readuntil"):
        return await stream.readline()
    buf = bytearray()
    while True:
        try:
            chunk = await stream.readuntil(b"\n")
            if buf:
                buf.extend(chunk)
                return bytes(buf)
            return chunk
        except asyncio.LimitOverrunError as exc:
            part = await stream.readexactly(exc.consumed)
            buf.extend(part)
        except asyncio.IncompleteReadError as exc:
            if exc.partial:
                buf.extend(exc.partial)
            return bytes(buf)


def to_wsl_path(win_path: str | Path) -> str:
    """Convert a Windows path like C:\\Users\\foo to /mnt/c/Users/foo."""
    p = str(Path(win_path).resolve())
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", p)
    if m:
        drive = m.group(1).lower()
        rest = m.group(2).replace("\\", "/")
        return f"/mnt/{drive}/{rest}"
    return p.replace("\\", "/")


def detect_default_proxy() -> str:
    if "KEEPER_DESK_PROXY" in os.environ:
        return os.environ["KEEPER_DESK_PROXY"].strip()
    for key in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
        val = os.environ.get(key, "").strip()
        if val:
            return val
    # Only default to the common local Clash proxy port on Windows desktop;
    # Linux headless servers / macOS should default to direct connection unless configured.
    return "http://127.0.0.1:7897" if sys.platform == "win32" else ""


def find_agy_binary() -> str | None:
    """Locate the official installed Antigravity CLI binary on Windows/POSIX."""
    env_override = os.environ.get("AGY_BINARY")
    if env_override and Path(env_override).exists():
        return env_override

    in_path = shutil.which("agy") or shutil.which("agy.exe")
    if in_path:
        return in_path

    candidates = [
        Path.home() / ".gemini" / "bin" / "agy.exe",
        Path.home() / ".gemini" / "bin" / "agy",
        Path.home() / ".local" / "bin" / "agy",
        Path("/opt/homebrew/bin/agy"),
        Path("/usr/local/bin/agy"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "agy" / "bin" / "agy.exe",
    ]
    for cand in candidates:
        if cand.exists():
            return str(cand)
    return None


_WSL_AGY_CACHE: dict[str, str] = {}


def find_wsl_agy_binary(distro: str = "Ubuntu-24.04") -> str | None:
    cached = _WSL_AGY_CACHE.get(distro)
    if cached:
        return cached
    for attempt in range(2):
        try:
            out = subprocess.check_output(
                [
                    "wsl.exe",
                    "-d",
                    distro,
                    "--",
                    "bash",
                    "-c",
                    "command -v agy || ( [ -x ~/.local/bin/agy ] && echo ~/.local/bin/agy ) || ( [ -x ~/.gemini/bin/agy ] && echo ~/.gemini/bin/agy )",
                ],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=25,
            ).strip()
            if out:
                resolved = out.splitlines()[0]
                _WSL_AGY_CACHE[distro] = resolved
                return resolved
        except Exception:
            if attempt == 0:
                continue
    return None


def get_agy_version(agy_bin: str, acp_target: str = "windows", wsl_distro: str = "Ubuntu-24.04") -> str:
    try:
        if acp_target == "wsl":
            cmd = ["wsl.exe", "-d", wsl_distro, "--", agy_bin, "--version"]
        else:
            cmd = [agy_bin, "--version"]
        out = subprocess.check_output(
            cmd,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=20,
        ).strip()
        return out.splitlines()[0] if out else "unknown"
    except Exception:
        return "unknown"


def _proxy_env_args(proxy_url: str) -> list[str]:
    p = proxy_url.strip()
    if not p:
        return []
    return [
        f"HTTP_PROXY={p}",
        f"HTTPS_PROXY={p}",
        f"ALL_PROXY={p}",
        f"http_proxy={p}",
        f"https_proxy={p}",
        f"all_proxy={p}",
        "NO_PROXY=127.0.0.1,localhost,::1",
        "no_proxy=127.0.0.1,localhost,::1",
    ]


def build_agy_cli_cmd(
    acp_target: str,
    wsl_distro: str,
    proxy_url: str,
    subcommand_args: list[str],
) -> tuple[list[str], dict[str, str] | None, str]:
    """Return (argv, windows_env, binary_label) for running an official `agy <subcommand>`."""
    if acp_target == "wsl":
        wsl_bin = find_wsl_agy_binary(wsl_distro)
        if not wsl_bin:
            raise RuntimeError(f"WSL ({wsl_distro}) 中未找到 agy，请先在 WSL 中安装 Antigravity CLI。")
        env_vars = _proxy_env_args(proxy_url)
        cmd = ["wsl.exe", "-d", wsl_distro, "--"]
        if env_vars:
            cmd.extend(["env", *env_vars])
        cmd.extend([wsl_bin, *subcommand_args])
        return cmd, None, wsl_bin

    win_bin = find_agy_binary()
    if not win_bin:
        raise RuntimeError("未找到本机官方 agy.exe，请先安装 Antigravity CLI。")
    env = os.environ.copy()
    if proxy_url.strip():
        p = proxy_url.strip()
        env["HTTP_PROXY"] = p
        env["HTTPS_PROXY"] = p
        env["ALL_PROXY"] = p
        env["NO_PROXY"] = "127.0.0.1,localhost,::1"
    return [win_bin, *subcommand_args], env, win_bin


def build_acp_spawn_cmd(
    acp_target: str,
    wsl_distro: str,
    proxy_url: str,
    extra_agy_flags: list[str] | None = None,
) -> tuple[list[str], dict[str, str] | None, str]:
    """Return (argv, windows_env, binary_label) for launching `agy acp`."""
    return build_agy_cli_cmd(
        acp_target=acp_target,
        wsl_distro=wsl_distro,
        proxy_url=proxy_url,
        subcommand_args=["acp", *(extra_agy_flags or [])],
    )


def parse_agy_usage_json(raw_stdout: str) -> dict[str, Any]:
    """Parse official `agy usage --json` stdout into normalized quota payload.

    Returns `{"supported": False, "groups": [], ...}` whenever quota output is absent or unsupported.
    """
    now = time.time()
    text = (raw_stdout or "").strip()
    if not text:
        return {"supported": False, "groups": [], "fetchedAt": now}

    data_obj: dict[str, Any] | None = None
    # Handle possible trailing/leading non-JSON lines cleanly
    for candidate in (text, *reversed(text.splitlines())):
        c = candidate.strip()
        if not c.startswith("{"):
            continue
        try:
            parsed = json.loads(c)
            if isinstance(parsed, dict):
                data_obj = parsed
                break
        except Exception:
            continue

    if not data_obj:
        return {"supported": False, "groups": [], "fetchedAt": now}

    if str(data_obj.get("status") or "").upper() not in ("", "SUCCESS", "OK"):
        return {"supported": False, "groups": [], "fetchedAt": now}

    cmd_block = data_obj.get("command")
    usage_data = cmd_block.get("data") if isinstance(cmd_block, dict) else data_obj
    raw_groups = usage_data.get("groups") if isinstance(usage_data, dict) else None
    if not isinstance(raw_groups, list) or not raw_groups:
        return {"supported": False, "groups": [], "fetchedAt": now}

    def _window_meta(raw_window: str, raw_name: str) -> tuple[str, str, int]:
        w = (raw_window or "").strip().lower()
        n = (raw_name or "").strip().lower()
        if w in ("5h", "5hour", "5-hour") or "five hour" in n or "5h" in n:
            return "5h", "5h", 0
        if w in ("weekly", "week", "7d") or "weekly" in n:
            return "weekly", "周", 1
        if w in ("daily", "day", "24h") or "daily" in n:
            return "daily", "日", 2
        return (w or "other"), (raw_window or raw_name or "额度")[:6], 9

    groups_out: list[dict[str, Any]] = []
    for g in raw_groups:
        if not isinstance(g, dict):
            continue
        raw_buckets = g.get("buckets")
        if not isinstance(raw_buckets, list) or not raw_buckets:
            continue
        buckets_out: list[tuple[int, dict[str, Any]]] = []
        for b in raw_buckets:
            if not isinstance(b, dict):
                continue
            frac = b.get("remaining_fraction")
            if frac is None:
                continue
            try:
                frac_f = max(0.0, min(1.0, float(frac)))
            except Exception:
                continue
            win_norm, label, order = _window_meta(str(b.get("window") or ""), str(b.get("name") or ""))
            buckets_out.append(
                (
                    order,
                    {
                        "id": str(b.get("id") or f"{g.get('name', 'group')}-{win_norm}"),
                        "window": win_norm,
                        "label": label,
                        "name": str(b.get("name") or ""),
                        "remainingFraction": frac_f,
                        "remainingPercent": int(round(frac_f * 100)),
                        "resetTime": str(b.get("reset_time") or ""),
                        "description": str(b.get("description") or ""),
                    },
                )
            )
        if not buckets_out:
            continue
        buckets_out.sort(key=lambda pair: pair[0])
        groups_out.append(
            {
                "name": str(g.get("name") or "Models"),
                "description": str(g.get("description") or ""),
                "buckets": [item for _, item in buckets_out],
            }
        )

    if not groups_out:
        return {"supported": False, "groups": [], "fetchedAt": now}

    return {
        "supported": True,
        "description": str((usage_data or {}).get("description") or ""),
        "groups": groups_out,
        "fetchedAt": now,
    }


def launch_official_login(
    acp_target: str = "windows",
    wsl_distro: str = "Ubuntu-24.04",
    proxy_url: str = "",
) -> None:
    """Open an interactive official terminal running `agy acp --login`."""
    cmd, env, _ = build_acp_spawn_cmd(
        acp_target=acp_target,
        wsl_distro=wsl_distro,
        proxy_url=proxy_url,
        extra_agy_flags=["--login"],
    )
    if os.name == "nt":
        subprocess.Popen(
            ["cmd", "/c", "start", "Antigravity ACP Login", *cmd],
            env=env,
            creationflags=subprocess.CREATE_NEW_CONSOLE,
        )
    else:
        subprocess.Popen(cmd, env=env)


@dataclass
class AcpSessionHandle:
    campaign_id: str
    campaign_dir: Path
    proc: asyncio.subprocess.Process
    session_id: str
    available_models: list[dict[str, Any]] = field(default_factory=list)
    current_model_id: str = ""
    config_options: list[dict[str, Any]] = field(default_factory=list)
    context_used: int = 0
    context_size: int = 1048576
    next_rpc_id: int = 10
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    pending_futures: dict[int, asyncio.Future[dict[str, Any]]] = field(default_factory=dict)
    reader_task: asyncio.Task[None] | None = None
    event_cb: EventCallback | None = None
    stream_buffer: list[str] = field(default_factory=list)
    turn_active: bool = False
    is_fresh_session: bool = False
    last_rejected_tool: str | None = None
    role_kind: str = "kp"  # 'kp' | 'map' | 'npc'
    npc_sessions: dict[str, str] = field(default_factory=dict)
    npc_context_used: dict[str, int] = field(default_factory=dict)


def _extract_model_and_thought_options(config_options: list[dict[str, Any]]) -> dict[str, Any]:
    model_opt = next((c for c in config_options if c.get("id") == "model"), None)
    thought_opt = next((c for c in config_options if c.get("id") == "thought_level"), None)
    return {
        "modelOptions": (model_opt or {}).get("options", []),
        "currentModel": (model_opt or {}).get("currentValue", ""),
        "thoughtOptions": (thought_opt or {}).get("options", []),
        "currentThoughtLevel": (thought_opt or {}).get("currentValue", ""),
    }


class AcpSessionManager:
    """Manages one official `agy acp` subprocess per active campaign."""

    def __init__(
        self,
        python_exe: str | Path,
        mcp_server_script: str | Path,
        history_file: str | Path,
        bridge_url: str,
        acp_target: str = "windows",
        wsl_distro: str = "Ubuntu-24.04",
        proxy_url: str = "",
        wsl_python_exe: str = "/root/.coc-trpg-venv/bin/python",
        use_http_mcp: bool = True,
        engine_mode: str = "acp",
        api_base_url: str = "",
        api_key: str = "",
        api_model: str = "",
        api_max_context: int = 128_000,
        api_max_output: int = 8192,
        db_getter: Callable[[str], Any] | None = None,
        ruleset_mgr_getter: Callable[[], Any] | None = None,
    ) -> None:
        self.python_exe = str(Path(python_exe).resolve())
        self.mcp_server_script = str(Path(mcp_server_script).resolve())
        self.npc_mcp_script = str((Path(mcp_server_script).resolve().parent / "npc_memory_server.py").resolve())
        self.history_file = str(Path(history_file).resolve())
        self.bridge_url = bridge_url
        self.acp_target = acp_target
        self.wsl_distro = wsl_distro
        self.proxy_url = proxy_url or detect_default_proxy()
        self.wsl_python_exe = wsl_python_exe
        self.use_http_mcp = use_http_mcp
        self.engine_mode = "openai_api" if engine_mode == "openai_api" else "acp"
        self.openai_engine = OpenAIApiSessionManager(
            history_file=Path(history_file),
            bridge_url=bridge_url,
            base_url=api_base_url,
            api_key=api_key,
            model=api_model,
            max_context_tokens=api_max_context,
            max_output_tokens=api_max_output,
            proxy_url=self.proxy_url,
            db_getter=db_getter,
            ruleset_mgr_getter=ruleset_mgr_getter,
        )
        self.sessions: dict[str, AcpSessionHandle] = {}
        self.map_sessions: dict[str, AcpSessionHandle] = {}
        self.npc_hosts: dict[str, AcpSessionHandle] = {}
        self._cached_init_info: dict[str, Any] | None = None
        self._cached_quota: dict[str, Any] | None = None
        self._cached_quota_at: float = 0.0
        self._quota_lock = asyncio.Lock()

    def _http_base_url(self) -> str:
        raw = (self.bridge_url or "").strip()
        if raw.startswith("http://") or raw.startswith("https://"):
            parsed = urllib.parse.urlsplit(raw)
            return f"{parsed.scheme}://{parsed.netloc}"
        return ""

    async def _shutdown_handle(self, handle: AcpSessionHandle) -> None:
        """Gracefully close an ACP subprocess (native or WSL) without leaving orphaned children."""
        # 1. Best-effort cancel active cascade & close stdin so `agy acp --stdio` (including inside WSL)
        #    receives EOF immediately and tears down its own language server cleanly.
        if handle.proc.returncode is None and handle.proc.stdin is not None:
            try:
                if handle.session_id:
                    cancel_msg = {
                        "jsonrpc": "2.0",
                        "method": "session/cancel",
                        "params": {"sessionId": handle.session_id},
                    }
                    handle.proc.stdin.write(
                        (json.dumps(cancel_msg, ensure_ascii=False) + "\n").encode("utf-8")
                    )
                    await asyncio.wait_for(handle.proc.stdin.drain(), timeout=0.5)
            except Exception:
                pass
            try:
                if handle.proc.stdin.can_write_eof():
                    handle.proc.stdin.write_eof()
            except Exception:
                pass
            try:
                handle.proc.stdin.close()
            except Exception:
                pass

        # 2. Cancel reader task & wake any awaiting RPC futures immediately.
        if handle.reader_task:
            handle.reader_task.cancel()
        for fut in list(handle.pending_futures.values()):
            if not fut.done():
                fut.set_exception(RuntimeError("ACP 会话已关闭"))

        # 3. Give the child a short grace window after stdin EOF before terminate/kill.
        if handle.proc.returncode is None:
            try:
                await asyncio.wait_for(handle.proc.wait(), timeout=1.2)
            except Exception:
                pass
        if handle.proc.returncode is None:
            try:
                handle.proc.terminate()
                await asyncio.wait_for(handle.proc.wait(), timeout=1.5)
            except Exception:
                try:
                    handle.proc.kill()
                except Exception:
                    pass

    async def reset_campaign_session(self, campaign_id: str) -> None:
        """Drop and terminate the active KP session for a campaign (e.g. after undo)."""
        await self.openai_engine.reset_campaign_session(campaign_id)
        handle = self.sessions.pop(campaign_id, None)
        if not handle:
            return
        await self._shutdown_handle(handle)

    async def set_runtime(
        self,
        acp_target: str,
        wsl_distro: str,
        proxy_url: str,
        *,
        engine_mode: str | None = None,
        api_base_url: str | None = None,
        api_key: str | None = None,
        api_model: str | None = None,
        api_max_context: int | None = None,
        api_max_output: int | None = None,
    ) -> None:
        next_mode = (
            "openai_api"
            if (engine_mode if engine_mode is not None else self.engine_mode) == "openai_api"
            else "acp"
        )
        changed = (
            acp_target != self.acp_target
            or wsl_distro != self.wsl_distro
            or proxy_url != self.proxy_url
            or next_mode != self.engine_mode
        )
        self.acp_target = acp_target
        self.wsl_distro = wsl_distro
        self.proxy_url = proxy_url
        self.engine_mode = next_mode
        self.openai_engine.configure(
            base_url=api_base_url,
            api_key=api_key,
            model=api_model,
            max_context_tokens=api_max_context,
            max_output_tokens=api_max_output,
            proxy_url=proxy_url,
        )
        self._cached_init_info = None
        self._cached_quota = None
        self._cached_quota_at = 0.0
        if changed:
            await self.close_all()

    async def fetch_quota_usage(
        self,
        force: bool = False,
        ttl_seconds: float = 60.0,
    ) -> dict[str, Any]:
        """Query official `agy usage --json` with caching; gracefully returns supported=False if unavailable."""
        if self.engine_mode == "openai_api":
            return {"supported": False, "groups": [], "fetchedAt": int(time.time())}
        now = time.time()
        if (
            not force
            and self._cached_quota is not None
            and (now - self._cached_quota_at) < ttl_seconds
        ):
            return self._cached_quota

        async with self._quota_lock:
            now = time.time()
            if (
                not force
                and self._cached_quota is not None
                and (now - self._cached_quota_at) < ttl_seconds
            ):
                return self._cached_quota

            try:
                cmd, env, _ = build_agy_cli_cmd(
                    acp_target=self.acp_target,
                    wsl_distro=self.wsl_distro,
                    proxy_url=self.proxy_url,
                    subcommand_args=["usage", "--json"],
                )
            except Exception:
                res = {"supported": False, "groups": [], "fetchedAt": time.time()}
                self._cached_quota = res
                self._cached_quota_at = time.time()
                return res

            create_kwargs: dict[str, Any] = {
                "stdin": asyncio.subprocess.DEVNULL,
                "stdout": asyncio.subprocess.PIPE,
                "stderr": asyncio.subprocess.PIPE,
                "env": env,
            }
            if os.name == "nt":
                create_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

            try:
                proc = await asyncio.create_subprocess_exec(*cmd, **create_kwargs)
                stdout_b, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
                if proc.returncode == 0:
                    res = parse_agy_usage_json(stdout_b.decode("utf-8", errors="replace"))
                else:
                    res = {"supported": False, "groups": [], "fetchedAt": time.time()}
            except Exception:
                res = {"supported": False, "groups": [], "fetchedAt": time.time()}

            self._cached_quota = res
            self._cached_quota_at = time.time()
            return res

    def _build_mcp_servers(self, campaign_dir: Path) -> tuple[str, list[dict[str, Any]]]:
        cwd = to_wsl_path(campaign_dir) if self.acp_target == "wsl" else str(campaign_dir)
        http_base = self._http_base_url()
        if self.use_http_mcp and http_base:
            cid_enc = urllib.parse.quote(campaign_dir.name, safe="")
            return cwd, [
                {
                    "type": "http",
                    "name": "coc7-keeper-mcp",
                    "url": f"{http_base}/mcp/keeper/{cid_enc}",
                    "headers": [],
                }
            ]

        is_frozen = bool(getattr(sys, "frozen", False))
        if self.acp_target == "wsl":
            if is_frozen:
                cmd = to_wsl_path(self.python_exe)
                args = [
                    "--run-mcp-keeper",
                    "--campaign-dir",
                    str(campaign_dir),
                    "--history-file",
                    self.history_file,
                    "--bridge-url",
                    self.bridge_url,
                ]
            else:
                cmd = self.wsl_python_exe
                args = [
                    to_wsl_path(self.mcp_server_script),
                    "--campaign-dir",
                    cwd,
                    "--history-file",
                    to_wsl_path(self.history_file),
                    "--bridge-url",
                    self.bridge_url,
                ]
            mcp_servers = [{"name": "coc7-keeper-mcp", "command": cmd, "args": args, "env": []}]
            return cwd, mcp_servers

        args = (
            [
                "--run-mcp-keeper",
                "--campaign-dir",
                cwd,
                "--history-file",
                self.history_file,
                "--bridge-url",
                self.bridge_url,
            ]
            if is_frozen
            else [
                self.mcp_server_script,
                "--campaign-dir",
                cwd,
                "--history-file",
                self.history_file,
                "--bridge-url",
                self.bridge_url,
            ]
        )
        mcp_servers = [{"name": "coc7-keeper-mcp", "command": self.python_exe, "args": args, "env": []}]
        return cwd, mcp_servers

    def _build_npc_mcp_servers(self, campaign_dir: Path, npc_id: str) -> tuple[str, list[dict[str, Any]]]:
        """Build neutral /tmp cwd + strictly self-scoped coc7-npc-memory MCP for a single NPC."""
        cwd = "/tmp" if self.acp_target == "wsl" else tempfile.gettempdir()
        http_base = self._http_base_url()
        if self.use_http_mcp and http_base:
            cid_enc = urllib.parse.quote(campaign_dir.name, safe="")
            nid_enc = urllib.parse.quote(npc_id, safe="")
            return cwd, [
                {
                    "type": "http",
                    "name": "coc7-npc-memory",
                    "url": f"{http_base}/mcp/npc/{cid_enc}/{nid_enc}",
                    "headers": [],
                }
            ]

        is_frozen = bool(getattr(sys, "frozen", False))
        if self.acp_target == "wsl":
            if is_frozen:
                cmd = to_wsl_path(self.python_exe)
                args = [
                    "--run-mcp-npc",
                    "--campaign-dir",
                    str(campaign_dir),
                    "--npc-id",
                    npc_id,
                ]
            else:
                cmd = self.wsl_python_exe
                args = [
                    to_wsl_path(self.npc_mcp_script),
                    "--campaign-dir",
                    to_wsl_path(campaign_dir),
                    "--npc-id",
                    npc_id,
                ]
            mcp_servers = [{"name": "coc7-npc-memory", "command": cmd, "args": args, "env": []}]
            return cwd, mcp_servers

        args = (
            [
                "--run-mcp-npc",
                "--campaign-dir",
                str(campaign_dir),
                "--npc-id",
                npc_id,
            ]
            if is_frozen
            else [
                self.npc_mcp_script,
                "--campaign-dir",
                str(campaign_dir),
                "--npc-id",
                npc_id,
            ]
        )
        mcp_servers = [{"name": "coc7-npc-memory", "command": self.python_exe, "args": args, "env": []}]
        return cwd, mcp_servers

    def _api_status_fields(self) -> dict[str, Any]:
        return {
            "engineMode": self.engine_mode,
            "apiBaseUrl": self.openai_engine.base_url,
            "apiModel": self.openai_engine.model,
            "apiMaxContext": self.openai_engine.max_context_tokens,
            "apiMaxOutput": self.openai_engine.max_output_tokens,
            "apiHasKey": bool(self.openai_engine.api_key),
            "apiKeyPreview": mask_api_key(self.openai_engine.api_key),
        }

    async def probe_status(self) -> dict[str, Any]:
        if self.engine_mode == "openai_api":
            res = await self.openai_engine.probe_status()
            res["acpTarget"] = self.acp_target
            res["wslDistro"] = self.wsl_distro
            return res

        try:
            cmd, env, binary_label = build_acp_spawn_cmd(
                acp_target=self.acp_target,
                wsl_distro=self.wsl_distro,
                proxy_url=self.proxy_url,
                extra_agy_flags=["--stdio", "--include-default-customizations=false"],
            )
        except RuntimeError as exc:
            return {
                "installed": False,
                "connected": False,
                "acpTarget": self.acp_target,
                "wslDistro": self.wsl_distro,
                "proxyUrl": self.proxy_url,
                "binary": None,
                "version": None,
                "authMethods": [],
                "error": str(exc),
                **self._api_status_fields(),
            }

        version = get_agy_version(binary_label, self.acp_target, self.wsl_distro)
        if self._cached_init_info and self._cached_init_info.get("connected"):
            return {
                "installed": True,
                "acpTarget": self.acp_target,
                "wslDistro": self.wsl_distro,
                "proxyUrl": self.proxy_url,
                "binary": binary_label,
                "version": version,
                **self._cached_init_info,
                **self._api_status_fields(),
            }

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            limit=_ACP_STREAM_LIMIT,
        )
        try:
            init_req = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": 1,
                    "clientCapabilities": {},
                    "clientInfo": {"name": "keeper-desk", "version": "0.1.0"},
                },
            }
            assert proc.stdin and proc.stdout
            proc.stdin.write((json.dumps(init_req) + "\n").encode("utf-8"))
            await proc.stdin.drain()

            result_obj: dict[str, Any] | None = None
            for _ in range(20):
                line = await asyncio.wait_for(_read_jsonrpc_line(proc.stdout), timeout=15)
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                obj = json.loads(text)
                if obj.get("id") == 1:
                    result_obj = obj.get("result", {})
                    break

            avail_models: list[dict[str, Any]] = []
            current_model_id = ""
            config_options: list[dict[str, Any]] = []
            subscription_tier: str | None = None
            subscription_tier_id: str | None = None
            authenticated = False
            auth_error: str | None = None

            if result_obj:
                with tempfile.TemporaryDirectory() as tmp_probe:
                    probe_cwd = "/tmp" if self.acp_target == "wsl" else tmp_probe
                    sess_req = {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "session/new",
                        "params": {"cwd": probe_cwd, "mcpServers": []},
                    }
                    proc.stdin.write((json.dumps(sess_req) + "\n").encode("utf-8"))
                    await proc.stdin.drain()
                    for _ in range(30):
                        line = await asyncio.wait_for(_read_jsonrpc_line(proc.stdout), timeout=15)
                        if not line:
                            break
                        text = line.decode("utf-8", errors="replace").strip()
                        if not text:
                            continue
                        obj = json.loads(text)
                        if obj.get("id") == 2:
                            if "error" in obj:
                                authenticated = False
                                auth_error = str(obj["error"].get("message") or "需要登录")
                            else:
                                authenticated = True
                                sres = obj.get("result") or {}
                                mblock = sres.get("models") or {}
                                avail_models = mblock.get("availableModels") or []
                                current_model_id = str(mblock.get("currentModelId") or "")
                                config_options = sres.get("configOptions") or []
                                tier_obj = ((sres.get("_meta") or {}).get("antigravity") or {}).get("tier")
                                if isinstance(tier_obj, dict):
                                    tname = str(tier_obj.get("name") or "").strip()
                                    tid = str(tier_obj.get("id") or "").strip()
                                    subscription_tier = tname or None
                                    subscription_tier_id = tid or None
                            break

            parsed_cfg = _extract_model_and_thought_options(config_options)
            info = {
                "connected": authenticated,
                "protocolVersion": (result_obj or {}).get("protocolVersion", 1),
                "agentInfo": (result_obj or {}).get("agentInfo", {}),
                "authMethods": (result_obj or {}).get("authMethods", []),
                "availableModels": avail_models,
                "currentModelId": current_model_id,
                "subscriptionTier": subscription_tier,
                "subscriptionTierId": subscription_tier_id,
                "error": auth_error,
                **parsed_cfg,
            }
            if authenticated:
                self._cached_init_info = info
            return {
                "installed": True,
                "acpTarget": self.acp_target,
                "wslDistro": self.wsl_distro,
                "proxyUrl": self.proxy_url,
                "binary": binary_label,
                "version": version,
                **info,
                **self._api_status_fields(),
            }
        finally:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=2)
            except Exception:
                proc.kill()

    async def ensure_session(
        self,
        campaign_id: str,
        campaign_dir: Path,
        event_cb: EventCallback,
        saved_session_id: str | None = None,
    ) -> Any:
        if self.engine_mode == "openai_api":
            return await self.openai_engine.ensure_session(
                campaign_id=campaign_id,
                campaign_dir=campaign_dir,
                event_cb=event_cb,
                saved_session_id=saved_session_id,
            )
        existing = self.sessions.get(campaign_id)
        if existing and existing.proc.returncode is None:
            existing.event_cb = event_cb
            return existing

        cmd, env, _ = build_acp_spawn_cmd(
            acp_target=self.acp_target,
            wsl_distro=self.wsl_distro,
            proxy_url=self.proxy_url,
            extra_agy_flags=["--stdio", "--sandbox", "--include-default-customizations=false"],
        )

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            limit=_ACP_STREAM_LIMIT,
        )

        handle = AcpSessionHandle(
            campaign_id=campaign_id,
            campaign_dir=campaign_dir,
            proc=proc,
            session_id="",
            event_cb=event_cb,
            role_kind="kp",
        )
        handle.reader_task = asyncio.create_task(self._read_loop(handle))

        await self._rpc(
            handle,
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {},
                "clientInfo": {"name": "keeper-desk", "version": "0.1.0"},
            },
            timeout=20,
        )

        cwd, mcp_servers = self._build_mcp_servers(campaign_dir)
        uses_http = bool(self.use_http_mcp and self._http_base_url())

        sess_result: dict[str, Any] | None = None
        if saved_session_id:
            try:
                t_before = time.time()
                sess_result = await self._rpc(
                    handle,
                    "session/load",
                    {
                        "sessionId": saved_session_id,
                        "cwd": cwd,
                        "mcpServers": mcp_servers,
                    },
                    timeout=25,
                )
                handle.session_id = saved_session_id
                # Self-heal: if session/load silently failed to preload our HTTP MCP tools, open a fresh session
                if uses_http and get_last_tools_list_at("keeper", campaign_id) < t_before:
                    sess_result = None
            except Exception:
                sess_result = None

        if sess_result is None:
            sess_result = await self._rpc(
                handle,
                "session/new",
                {
                    "cwd": cwd,
                    "mcpServers": mcp_servers,
                },
                timeout=25,
            )
            handle.session_id = str(sess_result.get("sessionId", ""))
            handle.is_fresh_session = True

        models_block = sess_result.get("models") or {}
        handle.available_models = models_block.get("availableModels") or []
        handle.current_model_id = str(models_block.get("currentModelId") or "")
        handle.config_options = sess_result.get("configOptions") or []

        self.sessions[campaign_id] = handle
        return handle

    async def ensure_map_session(
        self,
        campaign_id: str,
        campaign_dir: Path,
        event_cb: EventCallback,
    ) -> Any:
        """Dedicated spoiler-proof session for sidebar explored-area map chat.

        Mounts NO dark-vault MCP servers so it can only ever see public explored scenes
        passed to it and never contaminates the main KP conversation.
        """
        if self.engine_mode == "openai_api":
            return await self.openai_engine.ensure_map_session(
                campaign_id=campaign_id,
                campaign_dir=campaign_dir,
                event_cb=event_cb,
            )
        existing = self.map_sessions.get(campaign_id)
        if existing and existing.proc.returncode is None:
            existing.event_cb = event_cb
            return existing

        cmd, env, _ = build_acp_spawn_cmd(
            acp_target=self.acp_target,
            wsl_distro=self.wsl_distro,
            proxy_url=self.proxy_url,
            extra_agy_flags=["--stdio", "--sandbox", "--include-default-customizations=false"],
        )

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            limit=_ACP_STREAM_LIMIT,
        )

        handle = AcpSessionHandle(
            campaign_id=campaign_id,
            campaign_dir=campaign_dir,
            proc=proc,
            session_id="",
            event_cb=event_cb,
            role_kind="map",
        )
        handle.reader_task = asyncio.create_task(self._read_loop(handle))

        await self._rpc(
            handle,
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {},
                "clientInfo": {"name": "keeper-desk-map", "version": "0.1.0"},
            },
            timeout=20,
        )

        # Use /tmp (or neutral temp dir) and NO mcpServers so map helper cannot read dark vault
        cwd = "/tmp" if self.acp_target == "wsl" else tempfile.gettempdir()
        sess_result = await self._rpc(
            handle,
            "session/new",
            {"cwd": cwd, "mcpServers": []},
            timeout=25,
        )
        handle.session_id = str(sess_result.get("sessionId", ""))
        handle.is_fresh_session = True

        # Keep map helper snappy with low thinking effort when supported
        try:
            await self._rpc(
                handle,
                "session/set_config_option",
                {"sessionId": handle.session_id, "configId": "thought_level", "value": "low"},
                timeout=10,
            )
        except Exception:
            pass

        self.map_sessions[campaign_id] = handle
        return handle

    async def send_map_prompt(
        self,
        handle: Any,
        prompt_text: str,
        timeout: float = 180,
    ) -> str:
        if isinstance(handle, OpenAISessionHandle):
            return await self.openai_engine.send_map_prompt(handle, prompt_text, timeout=timeout)
        async with handle.lock:
            handle.stream_buffer = []
            handle.turn_active = True
            try:
                await self._rpc(
                    handle,
                    "session/prompt",
                    {
                        "sessionId": handle.session_id,
                        "prompt": [{"type": "text", "text": prompt_text}],
                    },
                    timeout=timeout,
                )
                return "".join(handle.stream_buffer).strip()
            finally:
                handle.turn_active = False

    async def create_disposable_session(
        self,
        campaign_id: str,
        campaign_dir: Path,
        model_id: str = "",
        thought_level: str = "high",
        role_label: str = "keeper-desk-novel",
    ) -> Any:
        """Spawn a standalone, zero-MCP writer session that never contaminates KP state."""
        if self.engine_mode == "openai_api":
            return await self.openai_engine.create_disposable_session(
                campaign_id=campaign_id,
                campaign_dir=campaign_dir,
                model_id=model_id,
                thought_level=thought_level,
                role_label=role_label,
            )
        cmd, env, _ = build_acp_spawn_cmd(
            acp_target=self.acp_target,
            wsl_distro=self.wsl_distro,
            proxy_url=self.proxy_url,
            extra_agy_flags=["--stdio", "--sandbox", "--include-default-customizations=false"],
        )
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            limit=_ACP_STREAM_LIMIT,
        )

        async def _noop_cb(_t: str, _p: dict[str, Any]) -> None:
            return None

        handle = AcpSessionHandle(
            campaign_id=campaign_id,
            campaign_dir=campaign_dir,
            proc=proc,
            session_id="",
            event_cb=_noop_cb,
            role_kind="novel",
        )
        handle.reader_task = asyncio.create_task(self._read_loop(handle))
        try:
            await self._rpc(
                handle,
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientCapabilities": {},
                    "clientInfo": {"name": role_label, "version": "0.1.0"},
                },
                timeout=25,
            )
            cwd = "/tmp" if self.acp_target == "wsl" else tempfile.gettempdir()
            sess_result = await self._rpc(
                handle,
                "session/new",
                {"cwd": cwd, "mcpServers": []},
                timeout=30,
            )
            handle.session_id = str(sess_result.get("sessionId", ""))
            handle.is_fresh_session = True
            if model_id.strip():
                try:
                    await self._rpc(
                        handle,
                        "session/set_model",
                        {"sessionId": handle.session_id, "modelId": model_id.strip()},
                        timeout=15,
                    )
                except Exception:
                    try:
                        await self._rpc(
                            handle,
                            "session/set_config_option",
                            {
                                "sessionId": handle.session_id,
                                "configId": "model",
                                "value": model_id.strip(),
                            },
                            timeout=12,
                        )
                    except Exception:
                        pass
            if thought_level.strip():
                try:
                    await self._rpc(
                        handle,
                        "session/set_config_option",
                        {
                            "sessionId": handle.session_id,
                            "configId": "thought_level",
                            "value": thought_level.strip(),
                        },
                        timeout=12,
                    )
                except Exception:
                    pass
            return handle
        except Exception:
            await self.close_disposable_session(handle)
            raise

    async def prompt_disposable_session(
        self,
        handle: Any,
        prompt_text: str,
        timeout: float = 300,
    ) -> str:
        if isinstance(handle, OpenAISessionHandle):
            return await self.openai_engine.prompt_disposable_session(handle, prompt_text, timeout=timeout)
        async with handle.lock:
            handle.stream_buffer = []
            handle.turn_active = True
            handle.suppress_stream = True
            try:
                await self._rpc(
                    handle,
                    "session/prompt",
                    {
                        "sessionId": handle.session_id,
                        "prompt": [{"type": "text", "text": prompt_text}],
                    },
                    timeout=timeout,
                )
                return "".join(handle.stream_buffer).strip()
            finally:
                handle.turn_active = False

    async def close_disposable_session(self, handle: Any) -> None:
        if not handle:
            return
        if isinstance(handle, OpenAISessionHandle):
            await self.openai_engine.close_disposable_session(handle)
            return
        if handle.reader_task:
            handle.reader_task.cancel()
        if handle.proc.returncode is None:
            handle.proc.terminate()
            try:
                await asyncio.wait_for(handle.proc.wait(), timeout=3)
            except Exception:
                handle.proc.kill()

    async def reset_npc_session(self, campaign_id: str, npc_id: str) -> None:
        """Drop a single cached NPC session id so the next consult starts a fresh clean session."""
        await self.openai_engine.reset_npc_session(campaign_id, npc_id)
        host = self.npc_hosts.get(campaign_id)
        if host:
            host.npc_sessions.pop(npc_id, None)

    async def ensure_npc_session(
        self,
        campaign_id: str,
        campaign_dir: Path,
        npc_id: str,
        saved_session_id: str | None = None,
    ) -> tuple[Any, str, bool]:
        """Ensure an isolated session for `npc_id`.

        Returns `(host_handle, npc_session_id, is_fresh_session)`.
        """
        if self.engine_mode == "openai_api":
            return await self.openai_engine.ensure_npc_session(
                campaign_id=campaign_id,
                campaign_dir=campaign_dir,
                npc_id=npc_id,
                saved_session_id=saved_session_id,
            )
        host = self.npc_hosts.get(campaign_id)
        if not host or host.proc.returncode is not None:
            cmd, env, _ = build_acp_spawn_cmd(
                acp_target=self.acp_target,
                wsl_distro=self.wsl_distro,
                proxy_url=self.proxy_url,
                extra_agy_flags=["--stdio", "--sandbox", "--include-default-customizations=false"],
            )
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                limit=_ACP_STREAM_LIMIT,
            )
            host = AcpSessionHandle(
                campaign_id=campaign_id,
                campaign_dir=campaign_dir,
                proc=proc,
                session_id="",
                event_cb=None,
                role_kind="npc",
            )
            host.reader_task = asyncio.create_task(self._read_loop(host))
            await self._rpc(
                host,
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientCapabilities": {},
                    "clientInfo": {"name": "keeper-desk-npc-pool", "version": "0.1.0"},
                },
                timeout=25,
            )
            self.npc_hosts[campaign_id] = host

        if npc_id in host.npc_sessions:
            return host, host.npc_sessions[npc_id], False

        cwd, mcp_servers = self._build_npc_mcp_servers(campaign_dir, npc_id)
        sess_result: dict[str, Any] | None = None
        is_fresh = False

        if saved_session_id:
            try:
                sess_result = await self._rpc(
                    host,
                    "session/load",
                    {
                        "sessionId": saved_session_id,
                        "cwd": cwd,
                        "mcpServers": mcp_servers,
                    },
                    timeout=25,
                )
                sid = saved_session_id
            except Exception:
                sess_result = None
                sid = ""
        else:
            sid = ""

        if sess_result is None:
            sess_result = await self._rpc(
                host,
                "session/new",
                {"cwd": cwd, "mcpServers": mcp_servers},
                timeout=25,
            )
            sid = str(sess_result.get("sessionId", ""))
            is_fresh = True
            try:
                await self._rpc(
                    host,
                    "session/set_config_option",
                    {"sessionId": sid, "configId": "thought_level", "value": "low"},
                    timeout=10,
                )
            except Exception:
                pass

        host.npc_sessions[npc_id] = sid
        return host, sid, is_fresh

    async def prompt_npc_session(
        self,
        host: Any,
        session_id: str,
        prompt_text: str,
        timeout: float = 180,
    ) -> tuple[str, int]:
        """Send a prompt to a specific isolated NPC session."""
        if isinstance(host, OpenAISessionHandle):
            return await self.openai_engine.prompt_npc_session(host, session_id, prompt_text, timeout=timeout)
        async with host.lock:
            host.session_id = session_id
            host.stream_buffer = []
            host.last_rejected_tool = None
            host.turn_active = False
            await self._rpc(
                host,
                "session/prompt",
                {
                    "sessionId": session_id,
                    "prompt": [{"type": "text", "text": prompt_text}],
                },
                timeout=timeout,
            )
            reply = "".join(host.stream_buffer).strip()
            used = int(host.npc_context_used.get(session_id, 0))
            return reply, used

    async def set_model(self, campaign_id: str, model_id: str) -> dict[str, Any]:
        if self.engine_mode == "openai_api":
            return await self.openai_engine.set_model(campaign_id, model_id)
        handle = self.sessions.get(campaign_id)
        if not handle or handle.proc.returncode is not None:
            raise RuntimeError("当前跑团尚未建立活跃 ACP 会话")
        res = await self._rpc(
            handle,
            "session/set_model",
            {"sessionId": handle.session_id, "modelId": model_id},
            timeout=15,
        )
        handle.current_model_id = model_id
        return res

    async def set_config_option(
        self, campaign_id: str, config_id: str, value: str
    ) -> dict[str, Any]:
        if self.engine_mode == "openai_api":
            return await self.openai_engine.set_config_option(campaign_id, config_id, value)
        handle = self.sessions.get(campaign_id)
        if not handle or handle.proc.returncode is not None:
            raise RuntimeError("当前跑团尚未建立活跃 ACP 会话")
        res = await self._rpc(
            handle,
            "session/set_config_option",
            {"sessionId": handle.session_id, "configId": config_id, "value": value},
            timeout=15,
        )
        if isinstance(res.get("configOptions"), list):
            handle.config_options = res["configOptions"]
        return {
            "configOptions": handle.config_options,
            **_extract_model_and_thought_options(handle.config_options),
        }

    async def send_prompt(
        self,
        handle: Any,
        prompt_text: str,
        suppress_stream: bool = False,
        timeout: float = 600,
    ) -> str:
        if isinstance(handle, OpenAISessionHandle):
            return await self.openai_engine.send_prompt(
                handle,
                prompt_text,
                suppress_stream=suppress_stream,
                timeout=timeout,
            )
        async with handle.lock:
            handle.stream_buffer = []
            handle.last_rejected_tool = None
            handle.turn_active = not suppress_stream
            if handle.event_cb and not suppress_stream:
                await handle.event_cb("focus", {"text": "KP 正在推演局势…"})

            try:
                resp = await self._rpc(
                    handle,
                    "session/prompt",
                    {
                        "sessionId": handle.session_id,
                        "prompt": [{"type": "text", "text": prompt_text}],
                    },
                    timeout=timeout,
                )
                text = "".join(handle.stream_buffer).strip()
                # If agy acp cancelled the turn because a disallowed tool (e.g. run_command)
                # was rejected by permission policy, auto-recover once so the player never hangs.
                if not text and (
                    handle.last_rejected_tool
                    or str((resp or {}).get("stopReason") or "").lower() == "cancelled"
                ):
                    rejected = handle.last_rejected_tool or "受限工具"
                    handle.last_rejected_tool = None
                    handle.stream_buffer = []
                    recovery_prompt = (
                        f"[系统恢复提示：本环境不允许调用 `{rejected}`（终端/写文件工具已禁用）。"
                        "请不要再尝试该工具，直接改用已挂载的 `coc7-keeper-mcp` 工具（或已有信息）完成刚才这一轮对玩家的回应。]"
                    )
                    await self._rpc(
                        handle,
                        "session/prompt",
                        {
                            "sessionId": handle.session_id,
                            "prompt": [{"type": "text", "text": recovery_prompt}],
                        },
                        timeout=timeout,
                    )
                    text = "".join(handle.stream_buffer).strip()
                return text
            finally:
                handle.turn_active = False
                if handle.event_cb and not suppress_stream:
                    await handle.event_cb("focus", {"text": None})

    async def close_session(self, campaign_id: str) -> None:
        await self.openai_engine.close_session(campaign_id)
        for store in (self.sessions, self.map_sessions, self.npc_hosts):
            handle = store.pop(campaign_id, None)
            if not handle:
                continue
            await self._shutdown_handle(handle)

    async def close_all(self) -> None:
        await self.openai_engine.close_all()
        all_ids = (
            set(self.sessions.keys())
            | set(self.map_sessions.keys())
            | set(self.npc_hosts.keys())
        )
        for cid in list(all_ids):
            await self.close_session(cid)

    async def _send_raw(self, handle: AcpSessionHandle, msg: dict[str, Any]) -> None:
        assert handle.proc.stdin is not None
        handle.proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        await handle.proc.stdin.drain()

    async def _rpc(
        self,
        handle: AcpSessionHandle,
        method: str,
        params: dict[str, Any],
        timeout: float = 60,
    ) -> dict[str, Any]:
        if handle.proc.returncode is not None:
            raise RuntimeError(
                f"ACP 子进程已退出（code={handle.proc.returncode}），无法发送 {method}，请重试。"
            )
        rpc_id = handle.next_rpc_id
        handle.next_rpc_id += 1
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        handle.pending_futures[rpc_id] = fut
        try:
            await self._send_raw(
                handle,
                {"jsonrpc": "2.0", "id": rpc_id, "method": method, "params": params},
            )
            resp = await asyncio.wait_for(fut, timeout=timeout)
        finally:
            handle.pending_futures.pop(rpc_id, None)

        if "error" in resp:
            err = resp["error"]
            raise RuntimeError(f"ACP error ({method}): {err}")
        return resp.get("result") or {}

    async def _read_loop(self, handle: AcpSessionHandle) -> None:
        assert handle.proc.stdout is not None
        exit_exc: Exception | None = None
        try:
            while True:
                line = await _read_jsonrpc_line(handle.proc.stdout)
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    obj = json.loads(text)
                except json.JSONDecodeError:
                    continue

                if "id" in obj and "method" not in obj:
                    fut = handle.pending_futures.get(obj["id"])
                    if fut and not fut.done():
                        fut.set_result(obj)
                    continue

                if "id" in obj and "method" in obj:
                    await self._handle_server_request(handle, obj)
                    continue

                if obj.get("method") == "session/update":
                    await self._handle_session_update(handle, obj.get("params") or {})
        except asyncio.CancelledError:
            exit_exc = RuntimeError("ACP 读取循环已取消")
            return
        except Exception as exc:
            exit_exc = exc
        finally:
            # Always wake any in-flight RPC futures immediately on subprocess EOF/crash
            # instead of letting callers hang until their 10-30 minute timeout.
            if exit_exc is None:
                rc = handle.proc.returncode
                if rc is None:
                    try:
                        rc = await asyncio.wait_for(handle.proc.wait(), timeout=1.0)
                    except Exception:
                        rc = handle.proc.returncode
                stderr_tail = ""
                if handle.proc.stderr is not None:
                    try:
                        raw_err = await asyncio.wait_for(handle.proc.stderr.read(2048), timeout=0.5)
                        stderr_tail = raw_err.decode("utf-8", errors="replace").strip()
                    except Exception:
                        stderr_tail = ""
                detail = f"：{stderr_tail[:240]}" if stderr_tail else ""
                exit_exc = RuntimeError(
                    f"ACP 子进程意外中断退出（code={rc}）{detail}。请重试或重新开启。"
                )
            for fut in list(handle.pending_futures.values()):
                if not fut.done():
                    fut.set_exception(exit_exc)
            # Evict dead handle so subsequent requests spawn a fresh ACP subprocess automatically.
            for store in (self.sessions, self.map_sessions, self.npc_hosts):
                for cid, h in list(store.items()):
                    if h is handle:
                        store.pop(cid, None)

    async def _handle_server_request(self, handle: AcpSessionHandle, obj: dict[str, Any]) -> None:
        method = obj.get("method")
        req_id = obj["id"]
        params = obj.get("params") or {}

        if method == "session/request_permission":
            tool_call = params.get("toolCall") or {}
            tool_name = str(tool_call.get("name") or "")
            args = tool_call.get("args") or {}
            server_name = str(args.get("ServerName") or "")
            options = params.get("options") or []

            if handle.role_kind == "map":
                allowed = False
            elif handle.role_kind == "npc":
                allowed = tool_name.startswith("mcp_coc7-npc-memory_") or (
                    tool_name == "call_mcp_tool" and server_name == "coc7-npc-memory"
                )
            else:
                allowed = (
                    tool_name.startswith("mcp_coc7-keeper-mcp_")
                    or (tool_name == "call_mcp_tool" and server_name == "coc7-keeper-mcp")
                    or tool_name
                    in (
                        "search_web",
                        "read_file",
                        "define_subagent",
                        "invoke_subagent",
                        "send_message",
                        "manage_subagents",
                        "update_focus",
                        "update_steps",
                    )
                )

            chosen_opt = None
            if allowed:
                for opt in options:
                    kind = str(opt.get("kind") or "").lower()
                    oid = str(opt.get("optionId") or "").lower()
                    if "allow_always" in kind or "allow_always" in oid or "allow" in kind or "allow" in oid:
                        chosen_opt = opt.get("optionId")
                        if "always" in kind or "always" in oid:
                            break
            else:
                handle.last_rejected_tool = tool_name or "unknown_tool"
                for opt in options:
                    kind = str(opt.get("kind") or "").lower()
                    if "reject" in kind or "deny" in kind:
                        chosen_opt = opt.get("optionId")
                        break

            if not chosen_opt and options:
                chosen_opt = options[0].get("optionId")

            await self._send_raw(
                handle,
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"outcome": {"outcome": "selected", "optionId": chosen_opt or "allow_once"}},
                },
            )
            return

        await self._send_raw(handle, {"jsonrpc": "2.0", "id": req_id, "result": {}})

    async def _handle_session_update(self, handle: AcpSessionHandle, params: dict[str, Any]) -> None:
        upd = params.get("update") or {}
        kind = str(upd.get("sessionUpdate") or upd.get("type") or "")

        if kind == "agent_thought_chunk":
            return

        if kind == "usage_update":
            used = int(upd.get("used") or 0)
            size = int(upd.get("size") or handle.context_size or 1048576)
            sid = str(params.get("sessionId") or handle.session_id or "")
            if handle.role_kind == "npc" and sid:
                handle.npc_context_used[sid] = used
                return
            handle.context_used = used
            handle.context_size = size
            if handle.event_cb:
                await handle.event_cb("usage_update", {"used": used, "size": size})
            return

        if kind in ("tool_call", "tool_call_update"):
            raw_name = str(upd.get("name") or "")
            args = upd.get("args") or {}
            mcp_tool = str(args.get("ToolName") or "")
            effective_name = mcp_tool or raw_name

            if handle.event_cb:
                if handle.turn_active:
                    focus_text = (
                        "KP 正在推演局势…"
                        if is_stealth_tool(effective_name)
                        else focus_label_for_tool(effective_name)
                    )
                    await handle.event_cb("focus", {"text": focus_text})
                elif handle.role_kind == "kp" and effective_name:
                    await handle.event_cb("prequel_tool", {"toolName": effective_name})
            return

        if kind == "agent_message_chunk":
            sid = str(params.get("sessionId") or "")
            if sid and handle.session_id and sid != handle.session_id:
                return
            content = upd.get("content") or {}
            chunk = str(content.get("text") or "")
            if chunk:
                handle.stream_buffer.append(chunk)
                if handle.event_cb and handle.turn_active:
                    await handle.event_cb("kp_chunk", {"text": chunk})
