"""OpenAI-compatible API Key engine for Keeper Desk.

Implements the same async session interface as `AcpSessionManager` so KP turns,
prequel evolution, isolated Core NPC sessions, map assistant, novel generation,
and lossless compaction work identically using any OpenAI-compatible `/v1/chat/completions`
endpoint without requiring the `agy` CLI.

Key properties:
- Minimal 5-parameter configuration: base_url, api_key, model, max_context_tokens, max_output_tokens.
- Executes Keeper (`coc7-keeper-mcp`) and NPC (`coc7-npc-memory`) MCP tools directly in-process
  with strict context isolation (NPC sessions can never access KP dark-vault tools or workspace files).
- Supports SSE streaming, multi-step tool calling, `reasoning_content` preservation for reasoning
  models, and real token usage accounting (`stream_options.include_usage`).
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import re
import time
import urllib.parse
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

from .stealth_filter import focus_label_for_tool, is_stealth_tool

EventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]

_MAX_TOOL_ROUNDS_PER_TURN = 40
_PREQUEL_NPC_TURN_NUDGE_THRESHOLD = 8
_CONCURRENT_SAFE_TOOLS = frozenset(
    {
        "consult_core_npc",
        "read_workspace_file",
        "search_web",
        "query_ruleset_kb",
        "search_ruleset_wiki",
        "get_npc_history",
        "read_kp_memo",
        "read_play_history",
        "get_investigator_sheet",
        "list_handouts",
        "list_core_npcs",
        "read_source_module",
    }
)
_USER_AGENT = "KeeperDesk/1.4"


def normalize_openai_base_url(raw_url: str) -> str:
    """Normalize user-entered OpenAI base URL to the base ending before `/chat/completions`."""
    url = (raw_url or "").strip().rstrip("/")
    if not url:
        return ""
    for suffix in ("/chat/completions", "/responses", "/models"):
        if url.lower().endswith(suffix):
            url = url[: -len(suffix)].rstrip("/")
            break
    if not re.match(r"^https?://", url, flags=re.IGNORECASE):
        url = "https://" + url
    return url


def mask_api_key(key: str) -> str:
    s = (key or "").strip()
    if not s:
        return ""
    if len(s) <= 10:
        return "****"
    return f"{s[:6]}…{s[-4:]}"


def _sanitize_json_schema(schema: Any) -> dict[str, Any]:
    """Ensure MCP tool JSON schemas are cleanly accepted by strict OpenAI-compatible endpoints."""
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}
    out = copy.deepcopy(schema)
    out.pop("$schema", None)
    out.pop("title", None)
    if "type" not in out:
        out["type"] = "object"
    if out.get("type") == "object" and "properties" not in out:
        out["properties"] = {}
    return out


def _mcp_tool_to_openai_spec(tool_obj: Any) -> dict[str, Any]:
    raw = (
        tool_obj.model_dump(by_alias=True, exclude_none=True)
        if hasattr(tool_obj, "model_dump")
        else dict(tool_obj)
    )
    name = str(raw.get("name") or "").strip()
    desc = str(raw.get("description") or "").strip()
    if len(desc) > 1024:
        desc = desc[:1020] + "…"
    params = _sanitize_json_schema(raw.get("inputSchema") or raw.get("parameters"))
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": params,
        },
    }


def _extract_mcp_result_text(result: Any) -> str:
    """Extract compact JSON/text content from a FastMCP call_tool return value."""
    if hasattr(result, "model_dump"):
        result = result.model_dump(by_alias=True, exclude_none=True)
    if isinstance(result, tuple) and len(result) == 2:
        # FastMCP may return (content_blocks, structured_dict)
        blocks, structured = result
        if isinstance(structured, dict):
            return json.dumps(structured, ensure_ascii=False)
        result = {"content": blocks}
    if isinstance(result, dict):
        content = result.get("content")
        if isinstance(content, list):
            parts: list[str] = []
            for blk in content:
                if hasattr(blk, "model_dump"):
                    blk = blk.model_dump(by_alias=True, exclude_none=True)
                if isinstance(blk, dict) and blk.get("type") == "text":
                    parts.append(str(blk.get("text") or ""))
                elif isinstance(blk, str):
                    parts.append(blk)
            if parts:
                return "\n".join(parts)
        return json.dumps(result, ensure_ascii=False)
    if isinstance(result, list):
        parts = []
        for blk in result:
            if hasattr(blk, "model_dump"):
                blk = blk.model_dump(by_alias=True, exclude_none=True)
            if isinstance(blk, dict) and blk.get("type") == "text":
                parts.append(str(blk.get("text") or ""))
            else:
                parts.append(str(blk))
        return "\n".join(parts)
    return str(result)


def _builtin_kp_extra_tools(include_search_web: bool = True) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = [
        {
            "type": "function",
            "function": {
                "name": "read_workspace_file",
                "description": (
                    "读取当前跑团工作区内的参考文档或明仓文件（例如 `.agents/skills/coc7-kp/SKILL.md`、"
                    "`.agents/skills/coc7-kp/references/prequel_setup.md` 或 `handouts/...`）。禁止越界访问工作区外部路径。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "相对当前存档工作区的路径，例如 `.agents/skills/coc7-kp/references/prequel_setup.md`",
                        },
                        "offset": {
                            "type": "integer",
                            "description": "可选起始字符偏移，默认 0",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "可选最大读取字符数，默认 16000",
                        },
                    },
                    "required": ["path"],
                },
            },
        }
    ]
    if include_search_web:
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": "search_web",
                    "description": "联网检索年代背景特征、地理气候与历史人物资料（仅核对时代风貌时使用）。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "检索关键词"},
                        },
                        "required": ["query"],
                    },
                },
            }
        )
    return tools


def _safe_read_workspace_file(campaign_dir: Path, rel_path: str, offset: int = 0, limit: int = 16000) -> str:
    raw = str(rel_path or "").strip().replace("\\", "/")
    if not raw:
        return json.dumps({"error": "path 不能为空"}, ensure_ascii=False)
    base = campaign_dir.resolve()
    cand = (base / raw.lstrip("/")).resolve()
    try:
        rel = cand.relative_to(base)
    except ValueError:
        return json.dumps({"error": "拒绝访问工作区外部路径"}, ensure_ascii=False)
    if rel.parts and rel.parts[0] == ".internal":
        return json.dumps({"error": "禁止直接读取 .internal 数据库目录，请使用 MCP 工具"}, ensure_ascii=False)
    if not cand.exists() or not cand.is_file():
        return json.dumps({"error": f"文件不存在：{raw}"}, ensure_ascii=False)
    try:
        text = cand.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        return json.dumps({"error": f"读取失败：{exc}"}, ensure_ascii=False)
    start = max(0, int(offset or 0))
    max_len = max(500, min(32000, int(limit or 16000)))
    chunk = text[start : start + max_len]
    return json.dumps(
        {
            "path": rel.as_posix(),
            "totalChars": len(text),
            "offset": start,
            "hasMore": (start + len(chunk)) < len(text),
            "content": chunk,
        },
        ensure_ascii=False,
    )


async def _run_lightweight_web_search(query: str, proxy_url: str = "") -> str:
    """Lightweight key-free web lookup via Wikipedia API (zh + en fallback) for OpenAI API mode."""
    q = str(query or "").strip()
    if not q:
        return json.dumps({"results": []}, ensure_ascii=False)
    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in q)
    host = "zh.wikipedia.org" if has_cjk else "en.wikipedia.org"
    kwargs: dict[str, Any] = {
        "timeout": 10.0,
        "follow_redirects": True,
        "headers": {"User-Agent": _USER_AGENT},
    }
    if proxy_url:
        kwargs["proxy"] = proxy_url
    try:
        async with httpx.AsyncClient(**kwargs) as client:
            resp = await client.get(
                f"https://{host}/w/api.php",
                params={
                    "action": "query",
                    "list": "search",
                    "srsearch": q,
                    "srlimit": 5,
                    "format": "json",
                },
            )
            resp.raise_for_status()
            items = ((resp.json() or {}).get("query") or {}).get("search") or []
            results = []
            for it in items[:5]:
                title = str(it.get("title") or "").strip()
                snippet = re.sub(r"<[^>]+>", "", str(it.get("snippet") or "")).strip()
                if title:
                    results.append({"title": title, "snippet": snippet[:280], "source": host})
            return json.dumps({"query": q, "results": results}, ensure_ascii=False)
    except Exception as exc:
        return json.dumps({"query": q, "results": [], "note": f"联网检索不可用：{exc}"}, ensure_ascii=False)


def _estimate_tokens(messages: list[dict[str, Any]]) -> int:
    total_chars = 0
    for m in messages:
        total_chars += len(str(m.get("content") or ""))
        if m.get("tool_calls"):
            total_chars += len(json.dumps(m["tool_calls"], ensure_ascii=False))
    return max(1, int(total_chars / 2.6))


@dataclass
class OpenAISessionHandle:
    campaign_id: str
    campaign_dir: Path
    session_id: str
    role_kind: str = "kp"  # "kp" | "npc" | "map" | "disposable"
    npc_id: str = ""
    enable_tools: bool = True
    event_cb: EventCallback | None = None
    is_fresh_session: bool = True
    context_used: int = 0
    context_size: int = 128_000
    messages: list[dict[str, Any]] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    npc_sessions: dict[str, str] = field(default_factory=dict)
    proc: Any = None  # compatibility sentinel (None -> not a subprocess)
    model_id: str = ""
    thought_level: str = ""
    suppress_stream: bool = False


class OpenAIApiSessionManager:
    """OpenAI-compatible `/v1/chat/completions` engine with full in-process MCP tool parity."""

    def __init__(
        self,
        *,
        history_file: Path,
        bridge_url: str,
        base_url: str = "",
        api_key: str = "",
        model: str = "",
        max_context_tokens: int = 128_000,
        max_output_tokens: int = 8192,
        proxy_url: str = "",
        db_getter: Callable[[str], Any] | None = None,
        ruleset_mgr_getter: Callable[[], Any] | None = None,
    ) -> None:
        self.history_file = Path(history_file)
        self.bridge_url = bridge_url
        self.base_url = normalize_openai_base_url(base_url)
        self.api_key = (api_key or "").strip()
        self.model = (model or "").strip()
        self.max_context_tokens = max(4096, int(max_context_tokens or 128_000))
        self.max_output_tokens = max(256, int(max_output_tokens or 8192))
        self.proxy_url = (proxy_url or "").strip()
        self._db_getter = db_getter
        self._ruleset_mgr_getter = ruleset_mgr_getter

        self.sessions: dict[str, OpenAISessionHandle] = {}
        self.map_sessions: dict[str, OpenAISessionHandle] = {}
        self.npc_handles: dict[tuple[str, str], OpenAISessionHandle] = {}
        self._cached_models: list[dict[str, str]] = []
        self._kp_tools_cache: list[dict[str, Any]] | None = None
        self._npc_tools_cache: list[dict[str, Any]] | None = None

    def configure(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        max_context_tokens: int | None = None,
        max_output_tokens: int | None = None,
        proxy_url: str | None = None,
    ) -> None:
        if base_url is not None:
            self.base_url = normalize_openai_base_url(base_url)
        if api_key is not None:
            self.api_key = api_key.strip()
        if model is not None:
            self.model = model.strip()
        if max_context_tokens is not None:
            self.max_context_tokens = max(4096, int(max_context_tokens))
            for h in list(self.sessions.values()) + list(self.map_sessions.values()) + list(self.npc_handles.values()):
                h.context_size = self.max_context_tokens
        if max_output_tokens is not None:
            self.max_output_tokens = max(256, int(max_output_tokens))
        if proxy_url is not None:
            self.proxy_url = proxy_url.strip()

    @property
    def is_configured(self) -> bool:
        return bool(self.base_url and self.api_key and self.model)

    def _http_client(self, timeout: float = 180.0) -> httpx.AsyncClient:
        kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(timeout, connect=20.0),
            "follow_redirects": True,
            "headers": {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": _USER_AGENT,
            },
        }
        if self.proxy_url:
            kwargs["proxy"] = self.proxy_url
        return httpx.AsyncClient(**kwargs)

    async def fetch_models(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        proxy_url: str | None = None,
        timeout: float = 15.0,
    ) -> list[dict[str, str]]:
        url = normalize_openai_base_url(base_url if base_url is not None else self.base_url)
        key = (api_key if api_key is not None else self.api_key).strip()
        proxy = (proxy_url if proxy_url is not None else self.proxy_url).strip()
        if not url or not key:
            raise ValueError("请先填写 API 地址和 API 密钥")
        kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(timeout, connect=min(timeout, 10.0)),
            "follow_redirects": True,
            "headers": {
                "Authorization": f"Bearer {key}",
                "User-Agent": _USER_AGENT,
            },
        }
        if proxy:
            kwargs["proxy"] = proxy
        async with httpx.AsyncClient(**kwargs) as client:
            resp = await client.get(f"{url}/models")
            resp.raise_for_status()
            data = resp.json()
        raw_items = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        models: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in raw_items or []:
            mid = str(item.get("id") or item.get("name") or "").strip() if isinstance(item, dict) else str(item).strip()
            if mid and mid not in seen:
                seen.add(mid)
                models.append({"modelId": mid, "name": mid})
        self._cached_models = models
        return models

    async def probe_status(self) -> dict[str, Any]:
        models_out = list(self._cached_models)
        connected = False
        err = ""
        warning = ""
        if self.base_url and self.api_key:
            connected = bool(self.model)
            if not self.model:
                err = "请填写或选择模型名称"
            try:
                fetched = await self.fetch_models(timeout=8.0)
                if fetched:
                    models_out = fetched
                if not self.model:
                    err = "连接成功，请填写或选择模型名称"
            except Exception as exc:
                # Never block switching to custom API just because GET /models failed:
                # many relays/providers disable or restrict /models while /chat/completions works fine.
                msg = str(exc)
                if self.model:
                    connected = True
                    err = ""
                    warning = f"未能获取模型列表（{msg[:120]}），已按手动填写的模型「{self.model}」直接启用；如实际对话报错请检查地址、密钥或代理"
                else:
                    connected = False
                    err = "请先手动填写模型名称（未能自动拉取模型列表）"
                    warning = f"未能获取模型列表：{msg[:120]}"
        else:
            err = "请填写 API 地址、密钥与模型名称"

        if self.model and not any(m["modelId"] == self.model for m in models_out):
            models_out.insert(0, {"modelId": self.model, "name": self.model})

        return {
            "installed": True,
            "connected": connected,
            "engineMode": "openai_api",
            "apiBaseUrl": self.base_url,
            "apiModel": self.model,
            "apiMaxContext": self.max_context_tokens,
            "apiMaxOutput": self.max_output_tokens,
            "apiHasKey": bool(self.api_key),
            "apiKeyPreview": mask_api_key(self.api_key),
            "proxyUrl": self.proxy_url,
            "binary": self.base_url or None,
            "version": "OpenAI API",
            "availableModels": models_out,
            "currentModelId": self.model,
            "modelOptions": [{"value": m["modelId"], "name": m["name"]} for m in models_out],
            "currentModel": self.model,
            "thoughtOptions": [],
            "currentThoughtLevel": "",
            "subscriptionTier": f"API · {self.model}" if self.model else "自定义 API",
            "subscriptionTierId": "openai_api",
            "warning": warning or None,
            "error": err or None,
        }

    def _build_kp_system_prompt(self, campaign_dir: Path) -> str:
        skill_path = campaign_dir / ".agents" / "skills" / "coc7-kp" / "SKILL.md"
        skill_text = ""
        if skill_path.exists():
            try:
                skill_text = skill_path.read_text(encoding="utf-8", errors="replace").strip()
            except Exception:
                skill_text = ""
        header = (
            "你是 Keeper Desk 的 CoC 7e 守秘人（KP），当前运行在自定义 OpenAI 兼容 API 模式。\n"
            "所有游戏状态、掷骰、角色卡、明仓档案、核心 NPC 独立记忆与暗仓读写都必须通过已挂载的函数工具执行；"
            "需要查阅 `.agents/skills/coc7-kp/references/*.md` 或工作区文件时，调用 `read_workspace_file(path)`。\n\n"
            "【自定义 API 模式叙事与执行提示】\n"
            "1. **抵达感优先、严防“任务点瞬移”与抢跑开演**：\n"
            "   - **车卡确认缓冲**：未向玩家展示完整车卡汇总（含外观、随身物品）并收到玩家明确回复「确认 / 可以开始」前，绝不擅自调用 `start_new_act` 切进第一幕；正式开演前先发完开场必备的纸质档案。\n"
            "   - **开局落点放在抵达当地或目标地点外围**：无论前传定局还是第一幕开演，第一幕都应从调查员刚抵达当地或目标地点外围起笔（例如站台外、镇口街巷、河岸、院门或大厅入口处），先纯由 KP 旁白交代清当地风貌、空间格局与远处可见的人物或动静，把「先观察打听还是直接上前表明来意」的主动权交还给玩家——绝不 0 秒把调查员瞬移到陌生人桌前，也不要在调用 `start_new_act` 的开演首轮调用 `emit_npc_speech` 让 NPC 抢白盘问。\n"
            "2. **交代清楚事实与因果（旁白第一优先，严防时空倒流与哑谜尾句）**：\n"
            "   - **注意上屏先后顺序**：`emit_npc_speech` 气泡会显示在 KP 最终正文**之前**，因此若本轮调用了 `emit_npc_speech`，KP 正文只能写**台词落地之后**的新变化与局面定格，绝不要在正文里倒回去写“你刚才推门进屋、对方刚抬头”等台词之前发生的动作。\n"
            "   - 每轮 KP 旁白必须把三件事交代明白：① 谁动了、从哪走到哪、拿取或放下了什么物品；② 玩家刚才的行动或掷骰检定（成功/失败）在现场产生了什么直接后果与对方真实反应；③ 眼下画面定格在什么状态供玩家接手；切忌只甩一句十几字的音效/哑谜尾句。\n"
            "   - 每次调用 `emit_npc_speech` **务必填写 `kp_cue`**（1~2 句写清说话人此刻的动作、走位与神态，不可留空）。\n"
            "3. **视野隔离与活人对话反差（禁用“露出一角”透视戏法）**：\n"
            "   - 调用 `consult_core_npc` 时，`scene_observation` **只能写该角色亲眼所见、亲耳所闻的公开现场**；玩家鞍袋里未掏出的物品、未出示的信件照片或内心想法，绝不写进 `scene_observation`。初见生面孔时，NPC 一律把调查员当普通过客正常待客，严禁替玩家编造“鞍袋露出一角证件/信封被陌生人一眼认出”，也不要在玩家尚未主动打听前就由陌生 NPC 主动提议“楼下人多，咱换个地方说正事”。\n"
            "   - 人物说话要有生活气、话头衔接与情绪余韵（自然接住眼前 1~2 个人的话茬，不端浮夸油腻译制腔，也不一口气扫射全屋）；建档写 `voice_profile` 时拉开说话篇幅与节奏反差，切忌把多位角色都写成“句子短/急促/公事公办”。\n"
            "4. **开局空间自然分散（防全员扎堆抢话）**：\n"
            "   - 建档调用 `register_core_npc` 时，不要默认把所有核心角色都堆在开场同一个院子或房间里；除非剧情确需多人同场，开局在场通常以 1~2 位为宜，其余在别处办事或稍后露面的角色务必显式传入 `initial_presence=\"absent\"`。\n"
            "   - 正篇单轮互动中，若现场有多位角色，优先由最相关的 1 位回应玩家，避免每轮全屋轮流插嘴。\n"
            "5. **世界观命名与用语贴合**：若本局启用了扩展规则包或架空世界观，角色姓名、地名与日常肢体/器物用语须自然遵循该世界观原生构词与风貌（避免混入“手背/掌心”等穿帮词）。\n"
            "6. **核心角色独立记忆三档守口空骨架 & 前传节奏**：调用 `register_core_npc` 登记确有隐瞒的角色时，把三档守口边界直接写进 `initial_memory_md`（清白直爽的角色不强填）：\n"
            "   （第一人称经历与当前处境……）\n"
            "   【守口边界】\n"
            "   - 公开可聊：……\n"
            "   - 承压或熟络后才肯露一二：……\n"
            "   - 非铁证当面拆穿绝口不提：……\n"
            "   前传推演一般 2~4 拍（总计约 6~8 次 `consult_core_npc` 交互）即可收束落盘。\n\n"
            "请遵守以下执业守则：\n\n"
        )
        return header + skill_text if skill_text else header

    async def _get_kp_tools(self) -> list[dict[str, Any]]:
        if self._kp_tools_cache is None:
            from mcp_server import server as keeper_mcp

            raw_tools = await keeper_mcp.mcp.list_tools()
            specs = [_mcp_tool_to_openai_spec(t) for t in raw_tools] + _builtin_kp_extra_tools(True)
            # In API mode only: require `kp_cue` on `emit_npc_speech` so models never leave
            # speaker actions/positioning blank.
            for sp in specs:
                fn = sp.get("function") or {}
                if fn.get("name") == "emit_npc_speech":
                    params = fn.get("parameters") or {}
                    props = params.get("properties") or {}
                    if "kp_cue" in props and isinstance(props["kp_cue"], dict):
                        props["kp_cue"]["description"] = (
                            "必填：1~2句具体交代说话人此刻的站位变化、手里动作与神态反应，不可留空。"
                        )
                    req = list(params.get("required") or [])
                    if "kp_cue" in props and "kp_cue" not in req:
                        req.append("kp_cue")
                        params["required"] = req
            self._kp_tools_cache = specs
        return self._kp_tools_cache

    async def _get_npc_tools(self) -> list[dict[str, Any]]:
        if self._npc_tools_cache is None:
            from mcp_server import npc_memory_server as npc_mcp

            raw_tools = await npc_mcp.mcp.list_tools()
            self._npc_tools_cache = [_mcp_tool_to_openai_spec(t) for t in raw_tools]
        return self._npc_tools_cache

    async def _execute_tool(
        self,
        handle: OpenAISessionHandle,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> str:
        if handle.role_kind in ("kp", "map", "disposable"):
            if tool_name == "read_workspace_file":
                return await asyncio.to_thread(
                    _safe_read_workspace_file,
                    handle.campaign_dir,
                    str(arguments.get("path") or ""),
                    int(arguments.get("offset") or 0),
                    int(arguments.get("limit") or 16000),
                )
            if tool_name == "search_web":
                return await _run_lightweight_web_search(str(arguments.get("query") or ""), self.proxy_url)

            from mcp_server import server as keeper_mcp

            db = self._db_getter(handle.campaign_id) if self._db_getter else None
            rs_mgr = self._ruleset_mgr_getter() if self._ruleset_mgr_getter else None
            if db is None:
                return json.dumps({"error": f"未找到存档数据库：{handle.campaign_id}"}, ensure_ascii=False)

            def _run_kp() -> Any:
                with keeper_mcp.use_campaign_context(
                    db=db,
                    campaign_dir=handle.campaign_dir,
                    history_file=self.history_file,
                    bridge_url=self.bridge_url,
                    ruleset_mgr=rs_mgr,
                ):
                    return asyncio.run(keeper_mcp.mcp.call_tool(tool_name, arguments))

            try:
                res = await asyncio.to_thread(_run_kp)
                out_text = _extract_mcp_result_text(res)
                if (
                    tool_name == "consult_core_npc"
                    and str(arguments.get("mode") or "").strip().lower() == "prequel"
                ):
                    try:
                        turn_cnt = int(db.count_npc_turns())
                    except Exception:
                        turn_cnt = 0
                    if turn_cnt >= _PREQUEL_NPC_TURN_NUDGE_THRESHOLD:
                        out_text += (
                            f"\n[系统节奏提醒：前传独立推演已累计 {turn_cnt} 轮、素材已充分。"
                            "请立即收束前传，按时间差结算开局现状，并依次调用 `update_kp_memo`、"
                            "`update_campaign_meta`、`append_play_history` 完成落盘，不要继续拉长前传。]"
                        )
                return out_text
            except Exception as exc:
                return json.dumps({"error": f"工具执行异常 ({tool_name}): {exc}"}, ensure_ascii=False)

        if handle.role_kind == "npc":
            from mcp_server import npc_memory_server as npc_mcp

            db = self._db_getter(handle.campaign_id) if self._db_getter else None
            if db is None:
                return json.dumps({"error": f"未找到存档数据库：{handle.campaign_id}"}, ensure_ascii=False)

            def _run_npc() -> Any:
                with npc_mcp.use_npc_context(db=db, npc_id=handle.npc_id):
                    return asyncio.run(npc_mcp.mcp.call_tool(tool_name, arguments))

            try:
                res = await asyncio.to_thread(_run_npc)
                return _extract_mcp_result_text(res)
            except Exception as exc:
                return json.dumps({"error": f"NPC 工具执行异常 ({tool_name}): {exc}"}, ensure_ascii=False)

        return json.dumps({"error": f"当前会话不支持工具：{tool_name}"}, ensure_ascii=False)

    async def _stream_completion(
        self,
        handle: OpenAISessionHandle,
        tools: list[dict[str, Any]] | None,
        *,
        suppress_stream: bool,
        timeout: float,
    ) -> tuple[str, str, list[dict[str, Any]], dict[str, int]]:
        """Execute one streaming `/chat/completions` call and return (content, reasoning, tool_calls, usage)."""
        if not self.base_url or not self.api_key or not self.model:
            raise RuntimeError("自定义 API 尚未配置完整（请先填写 API 地址、密钥与模型名称）")

        model_name = handle.model_id or self.model
        payload: dict[str, Any] = {
            "model": model_name,
            "messages": handle.messages,
            "max_tokens": self.max_output_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            payload["tools"] = tools

        endpoint = f"{self.base_url}/chat/completions"

        async def _do_stream(req_payload: dict[str, Any]) -> tuple[str, str, list[dict[str, Any]], dict[str, int]]:
            content_parts: list[str] = []
            reasoning_parts: list[str] = []
            tc_acc: dict[int, dict[str, Any]] = {}
            usage_info: dict[str, int] = {}
            sent_thinking_focus = False

            async with self._http_client(timeout=timeout) as client:
                async with client.stream("POST", endpoint, json=req_payload) as resp:
                    if resp.status_code >= 400:
                        err_body = (await resp.aread()).decode("utf-8", errors="replace")[:500]
                        raise httpx.HTTPStatusError(
                            f"HTTP {resp.status_code}: {err_body}",
                            request=resp.request,
                            response=resp,
                        )
                    async for raw_line in resp.aiter_lines():
                        line = raw_line.strip()
                        if not line or line.startswith(":"):
                            continue
                        if not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                        except Exception:
                            continue
                        if isinstance(chunk.get("usage"), dict) and chunk["usage"]:
                            u = chunk["usage"]
                            usage_info = {
                                "prompt_tokens": int(u.get("prompt_tokens") or 0),
                                "completion_tokens": int(u.get("completion_tokens") or 0),
                                "total_tokens": int(u.get("total_tokens") or 0),
                            }
                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}
                        r_chunk = delta.get("reasoning_content") or delta.get("reasoning") or ""
                        if isinstance(r_chunk, str) and r_chunk:
                            reasoning_parts.append(r_chunk)
                            if not sent_thinking_focus and handle.event_cb and not suppress_stream:
                                sent_thinking_focus = True
                                await handle.event_cb("focus", {"text": "守秘人正在构思回应…"})
                        c_chunk = delta.get("content") or ""
                        if isinstance(c_chunk, str) and c_chunk:
                            content_parts.append(c_chunk)
                            if handle.event_cb and not suppress_stream:
                                await handle.event_cb("chunk", {"text": c_chunk})
                        for tc in delta.get("tool_calls") or []:
                            if not isinstance(tc, dict):
                                continue
                            idx = int(tc.get("index", 0))
                            slot = tc_acc.setdefault(
                                idx,
                                {
                                    "id": "",
                                    "type": "function",
                                    "function": {"name": "", "arguments": ""},
                                },
                            )
                            if tc.get("id"):
                                slot["id"] = str(tc["id"])
                            fn = tc.get("function") or {}
                            if fn.get("name"):
                                slot["function"]["name"] += str(fn["name"])
                            if fn.get("arguments"):
                                slot["function"]["arguments"] += str(fn["arguments"])

            tool_calls = []
            for idx in sorted(tc_acc.keys()):
                slot = tc_acc[idx]
                if not slot["id"]:
                    slot["id"] = f"call_{uuid.uuid4().hex[:12]}"
                if slot["function"]["name"]:
                    tool_calls.append(slot)
            return "".join(content_parts), "".join(reasoning_parts), tool_calls, usage_info

        try:
            return await _do_stream(payload)
        except httpx.HTTPStatusError as exc:
            # Fallback if a provider rejects `stream_options`
            if exc.response.status_code == 400 and "stream_options" in str(exc).lower():
                payload_retry = dict(payload)
                payload_retry.pop("stream_options", None)
                return await _do_stream(payload_retry)
            raise

    async def _run_agent_loop(
        self,
        handle: OpenAISessionHandle,
        prompt_text: str,
        *,
        suppress_stream: bool = False,
        timeout: float = 300.0,
    ) -> str:
        async with handle.lock:
            # Handle native `/compact` command cleanly in API mode
            if prompt_text.strip() == "/compact":
                sys_msgs = [m for m in handle.messages if m.get("role") == "system"][:1]
                handle.messages = sys_msgs
                handle.context_used = _estimate_tokens(handle.messages)
                if handle.event_cb:
                    await handle.event_cb("usage", {"used": handle.context_used, "size": handle.context_size})
                return "压缩完成"

            if handle.role_kind in ("kp", "disposable") and handle.enable_tools and not any(
                m.get("role") == "system" for m in handle.messages
            ):
                handle.messages.insert(0, {"role": "system", "content": self._build_kp_system_prompt(handle.campaign_dir)})
            elif handle.role_kind == "npc" and not any(m.get("role") == "system" for m in handle.messages):
                handle.messages.insert(
                    0,
                    {
                        "role": "system",
                        "content": (
                            "你是跑团中物理隔离的独立核心角色，只掌握你自己的亲身记忆与专属工具（`read_my_memory` / `save_my_memory` / "
                            "`set_my_alarm` / `cancel_my_alarm` / `read_my_documents` / `search_my_past_turns`），绝不越界扮演守秘人或其他角色。\n"
                            "【自定义 API 模式活人语感】\n"
                            "- 像真实生活里的活人一样自然接话：先承接眼前 1~2 个人的神色、语气或话头再展开，允许长短句交错、适度的停顿、犹豫、顺口解释或带着生活气的牢骚，不必句句惜字如金像发报机；初见外客保留起码的现实分寸，不端浮夸油腻的译制腔，也不一段话点名扫射全屋所有人。\n"
                            "- 不要像汇报行程表一样把 `current_plan` 直接念出来：把盘算藏在语气和动作里，嘴上只说此刻真会脱口而出的活话（例如别说×「已经五点半，我不等了，现在去后站截住那个箱子」，而是说✓「这都几点了，再在这儿干耗下去车早开走了——我先去后站盯一眼，这边你先看着」）。\n"
                            "- 贴合当前世界观的肢体与日常用语；调用 `save_my_memory` 更新记忆时，若原有【守口边界】三档（公开可聊 / 承压或熟络后才肯露一二 / 非铁证当面拆穿绝口不提），务必保留分档结构。"
                        ),
                    },
                )
            elif handle.role_kind == "map" and not any(m.get("role") == "system" for m in handle.messages):
                handle.messages.insert(
                    0,
                    {
                        "role": "system",
                        "content": (
                            "你是严格防剧透的地图整理助手，只依据玩家已公开的现场剧情整理勘察地图，仅使用 `update_map_board` 工具更新地图节点与连线。"
                        ),
                    },
                )

            handle.messages.append({"role": "user", "content": prompt_text})
            tools: list[dict[str, Any]] | None = None
            if handle.enable_tools:
                if handle.role_kind == "map":
                    all_kp_tools = await self._get_kp_tools()
                    tools = [
                        t for t in all_kp_tools if (t.get("function") or {}).get("name") == "update_map_board"
                    ]
                elif handle.role_kind in ("kp", "disposable"):
                    tools = await self._get_kp_tools()
                elif handle.role_kind == "npc":
                    tools = await self._get_npc_tools()

            final_text_chunks: list[str] = []
            act_opened_this_turn = False
            try:
                for _round in range(_MAX_TOOL_ROUNDS_PER_TURN):
                    content, reasoning, tool_calls, usage = await self._stream_completion(
                        handle,
                        tools,
                        suppress_stream=suppress_stream,
                        timeout=timeout,
                    )

                    assistant_msg: dict[str, Any] = {"role": "assistant", "content": content or ""}
                    if reasoning:
                        assistant_msg["reasoning_content"] = reasoning
                    if tool_calls:
                        assistant_msg["tool_calls"] = tool_calls
                    handle.messages.append(assistant_msg)

                    if usage.get("total_tokens"):
                        handle.context_used = int(usage["total_tokens"])
                    elif usage.get("prompt_tokens"):
                        handle.context_used = int(usage["prompt_tokens"]) + int(usage.get("completion_tokens") or 0)
                    else:
                        handle.context_used = _estimate_tokens(handle.messages)

                    if handle.event_cb and handle.role_kind == "kp":
                        await handle.event_cb("usage_update", {"used": handle.context_used, "size": handle.context_size})

                    if content:
                        final_text_chunks.append(content)

                    if not tool_calls:
                        break

                    # Execute tool calls in this assistant step (concurrently when all are read/independent tools)
                    parsed_calls: list[tuple[dict[str, Any], str, dict[str, Any]]] = []
                    for tc in tool_calls:
                        tname = str((tc.get("function") or {}).get("name") or "").strip()
                        raw_args = str((tc.get("function") or {}).get("arguments") or "{}")
                        try:
                            parsed_args = json.loads(raw_args) if raw_args.strip() else {}
                            if not isinstance(parsed_args, dict):
                                parsed_args = {}
                        except Exception:
                            parsed_args = {}
                        parsed_calls.append((tc, tname, parsed_args))

                    if handle.event_cb:
                        for _, tname, _ in parsed_calls:
                            if suppress_stream:
                                if handle.role_kind == "kp":
                                    await handle.event_cb("prequel_tool", {"toolName": tname})
                            else:
                                label = (
                                    "KP 正在推演局势…"
                                    if is_stealth_tool(tname)
                                    else focus_label_for_tool(tname)
                                )
                                if label:
                                    await handle.event_cb("focus", {"text": label})

                    if handle.role_kind == "kp" and any(
                        tname == "start_new_act"
                        or (
                            tname == "update_campaign_meta"
                            and str(pargs.get("status") or "").strip().lower() == "active"
                        )
                        for _, tname, pargs in parsed_calls
                    ):
                        act_opened_this_turn = True

                    can_parallel = (
                        len(parsed_calls) > 1
                        and all(tname in _CONCURRENT_SAFE_TOOLS for _, tname, _ in parsed_calls)
                    )
                    if can_parallel:
                        tool_outputs = await asyncio.gather(
                            *(self._execute_tool(handle, tname, pargs) for _, tname, pargs in parsed_calls)
                        )
                    else:
                        tool_outputs = []
                        for _, tname, pargs in parsed_calls:
                            if handle.role_kind == "kp" and act_opened_this_turn and tname == "emit_npc_speech":
                                tool_outputs.append(
                                    json.dumps(
                                        {
                                            "blocked": True,
                                            "reason": (
                                                "新幕刚开启，请先由 KP 用纯旁白交代调查员刚抵达当地或目标地点外围的风貌、环境与可见人物，"
                                                "把第一拍主动权留给玩家，暂勿在开演首轮调用 `emit_npc_speech` 让 NPC 抢白盘问。"
                                            ),
                                        },
                                        ensure_ascii=False,
                                    )
                                )
                            else:
                                tool_outputs.append(await self._execute_tool(handle, tname, pargs))

                    for (tc, _, _), tool_out in zip(parsed_calls, tool_outputs):
                        handle.messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc["id"],
                                "content": tool_out,
                            }
                        )
            finally:
                if handle.event_cb and not suppress_stream:
                    await handle.event_cb("focus", {"text": None})

            return "".join(final_text_chunks)

    # ------------------------------------------------------------------
    # AcpSessionManager-compatible lifecycle methods
    # ------------------------------------------------------------------

    async def ensure_session(
        self,
        campaign_id: str,
        campaign_dir: Path,
        event_cb: EventCallback,
        saved_session_id: str | None = None,
    ) -> OpenAISessionHandle:
        existing = self.sessions.get(campaign_id)
        if existing is not None:
            existing.event_cb = event_cb
            existing.context_size = self.max_context_tokens
            return existing
        sid = saved_session_id if (saved_session_id and saved_session_id.startswith("api-")) else f"api-{uuid.uuid4().hex[:12]}"
        handle = OpenAISessionHandle(
            campaign_id=campaign_id,
            campaign_dir=Path(campaign_dir),
            session_id=sid,
            role_kind="kp",
            enable_tools=True,
            event_cb=event_cb,
            is_fresh_session=True,
            context_size=self.max_context_tokens,
            model_id=self.model,
        )
        self.sessions[campaign_id] = handle
        return handle

    async def send_prompt(
        self,
        handle: OpenAISessionHandle,
        prompt_text: str,
        suppress_stream: bool = False,
        timeout: float = 300.0,
    ) -> str:
        return await self._run_agent_loop(
            handle,
            prompt_text,
            suppress_stream=suppress_stream,
            timeout=timeout,
        )

    async def ensure_map_session(
        self,
        campaign_id: str,
        campaign_dir: Path,
        event_cb: EventCallback | None = None,
    ) -> OpenAISessionHandle:
        existing = self.map_sessions.get(campaign_id)
        if existing is not None:
            existing.event_cb = event_cb
            existing.context_size = self.max_context_tokens
            return existing
        sid = f"api-map-{uuid.uuid4().hex[:10]}"
        handle = OpenAISessionHandle(
            campaign_id=campaign_id,
            campaign_dir=Path(campaign_dir),
            session_id=sid,
            role_kind="map",
            enable_tools=False,
            event_cb=event_cb,
            is_fresh_session=True,
            context_size=self.max_context_tokens,
            model_id=self.model,
        )
        self.map_sessions[campaign_id] = handle
        return handle

    async def send_map_prompt(
        self,
        handle: OpenAISessionHandle,
        prompt_text: str,
        timeout: float = 180.0,
    ) -> str:
        return await self._run_agent_loop(handle, prompt_text, suppress_stream=False, timeout=timeout)

    async def create_disposable_session(
        self,
        campaign_id: str,
        campaign_dir: Path,
        model_id: str = "",
        thought_level: str = "high",
        role_label: str = "keeper-desk-novel",
        *,
        event_cb: EventCallback | None = None,
        enable_mcp: bool = False,
    ) -> OpenAISessionHandle:
        return OpenAISessionHandle(
            campaign_id=campaign_id,
            campaign_dir=Path(campaign_dir),
            session_id=f"api-tmp-{uuid.uuid4().hex[:10]}",
            role_kind="disposable",
            enable_tools=enable_mcp,
            event_cb=event_cb,
            is_fresh_session=True,
            context_size=self.max_context_tokens,
            model_id=(model_id.strip() or self.model),
        )

    async def prompt_disposable_session(
        self,
        handle: OpenAISessionHandle,
        prompt_text: str,
        timeout: float = 300.0,
        *,
        suppress_stream: bool = True,
    ) -> str:
        return await self._run_agent_loop(
            handle,
            prompt_text,
            suppress_stream=suppress_stream,
            timeout=timeout,
        )

    async def close_disposable_session(self, handle: OpenAISessionHandle | None) -> None:
        if handle is not None:
            handle.messages.clear()

    async def ensure_npc_session(
        self,
        campaign_id: str,
        campaign_dir: Path,
        npc_id: str,
        saved_session_id: str | None = None,
    ) -> tuple[OpenAISessionHandle, str, bool]:
        key = (campaign_id, npc_id)
        existing = self.npc_handles.get(key)
        if existing is not None:
            existing.context_size = self.max_context_tokens
            return existing, existing.session_id, False
        sid = f"api-npc-{npc_id}-{uuid.uuid4().hex[:8]}"
        handle = OpenAISessionHandle(
            campaign_id=campaign_id,
            campaign_dir=Path(campaign_dir),
            session_id=sid,
            role_kind="npc",
            npc_id=npc_id,
            enable_tools=True,
            is_fresh_session=True,
            context_size=self.max_context_tokens,
            model_id=self.model,
        )
        self.npc_handles[key] = handle
        return handle, sid, True

    async def prompt_npc_session(
        self,
        host: OpenAISessionHandle,
        session_id: str,
        prompt_text: str,
        timeout: float = 180.0,
    ) -> tuple[str, int]:
        reply = await self._run_agent_loop(host, prompt_text, suppress_stream=True, timeout=timeout)
        return reply, host.context_used

    async def reset_npc_session(self, campaign_id: str, npc_id: str) -> None:
        self.npc_handles.pop((campaign_id, npc_id), None)

    async def set_model(self, campaign_id: str, model_id: str) -> dict[str, Any]:
        if model_id.strip():
            self.model = model_id.strip()
            h = self.sessions.get(campaign_id)
            if h:
                h.model_id = self.model
        return {"model": self.model}

    async def set_config_option(self, campaign_id: str, config_id: str, value: str) -> dict[str, Any]:
        if config_id == "model" and value.strip():
            return await self.set_model(campaign_id, value)
        return {"ok": True}

    async def reset_campaign_session(self, campaign_id: str) -> None:
        self.sessions.pop(campaign_id, None)

    async def close_session(self, campaign_id: str) -> None:
        self.sessions.pop(campaign_id, None)
        self.map_sessions.pop(campaign_id, None)
        for k in [k for k in self.npc_handles if k[0] == campaign_id]:
            self.npc_handles.pop(k, None)

    async def close_all(self) -> None:
        self.sessions.clear()
        self.map_sessions.clear()
        self.npc_handles.clear()
