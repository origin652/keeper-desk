"""FastAPI local server bridging the Antigravity-style CoC 7e Web UI,
official `agy acp` sessions, and `coc7-keeper-mcp`.
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import platform
import re
import shutil
import sys
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

_BACKEND_ROOT = Path(__file__).resolve().parent.parent
_PROJECT_ROOT = _BACKEND_ROOT.parent
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.acp_client import AcpSessionManager, detect_default_proxy, launch_official_login
from app.campaign_manager import CampaignManager, get_standard_data_dir
from app.mcp_http import handle_keeper_mcp_request, handle_npc_mcp_request
from app.novel_generator import (
    _pov_instruction,
    build_chapter_outline_prompt,
    build_short_novel_prompt,
    build_single_chapter_prompt,
    compile_campaign_novel_dossier,
    delete_generated_novel,
    extract_markdown_title,
    list_generated_novels,
    parse_outline_json,
    read_generated_novel,
    save_generated_novel,
)
from app.stealth_filter import prequel_activity_label_for_tool, sanitize_leaked_thought_text
from app.ruleset_manager import (
    BUILTIN_COC7E_ID,
    RulesetManager,
    resolve_tutorial_track,
    apply_ruleset_sheet_overrides,
    safe_eval_condition,
)
from app.relay_client import RelayHostClient
from app.sync_crypto import decode_pairing_code, encode_pairing_code, generate_sync_key
from app.sync_engine import SyncManager
from mcp_server.archives import (
    SUPPORTED_MODULE_EXTENSIONS,
    extract_module_file_text,
    pick_random_region_avoiding_recent,
    read_structured_history,
    resolve_archive_proxy,
    sample_cnmods_coc_module_live,
    sample_free_coc_module_live,
    sample_causal_depth,
    sample_prequel_time_gap,
    sample_random_entropy_seeds,
    sample_scifi_sparks_live,
    search_cnmods_coc_modules,
)
from app.teammate_helper import (
    append_teammate_memory,
    apply_teammate_patch,
    build_five_layer_teammate_prompt,
    build_ic_wake_teammate_prompt,
    build_teammate_from_sheet,
    format_teammates_for_kp_prompt,
    generate_complementary_teammate,
    lookup_teammate_skill_value,
    normalize_relationship,
    normalize_teammate,
    parse_ic_wake_teammate_reply,
    parse_ooc_teammate_replies,
)
from mcp_server.excel_sheet import read_standard_excel_to_state, sync_state_to_excel
from mcp_server.rules.coc7_dice import (
    calculate_luck_cost,
    evaluate_roll,
    get_threshold,
    is_fumble,
    raw_success_level,
    roll_d100,
    roll_formula,
)
from mcp_server.rules.coc7_sanity import (
    resolve_madness_choice_slip,
    roll_include_near_normal,
)

BRIDGE_PORT = int(os.environ.get("KEEPER_DESK_PORT", "8765"))
BRIDGE_EVENT_URL = f"http://127.0.0.1:{BRIDGE_PORT}/internal/mcp-event"


def _resolve_data_dir() -> Path:
    env_dir = os.environ.get("KEEPER_DESK_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return get_standard_data_dir()
    return _PROJECT_ROOT


DATA_DIR = _resolve_data_dir()
campaign_mgr = CampaignManager(_PROJECT_ROOT, data_dir=DATA_DIR)
ruleset_mgr = RulesetManager(
    builtin_root=campaign_mgr.backend_root / "templates" / "rulesets",
    data_dir=DATA_DIR,
)
RUNTIME_CONFIG_PATH = campaign_mgr.campaigns_root / "runtime_config.json"


def _load_runtime_config() -> dict[str, Any]:
    default_target = "windows" if platform.system() == "Windows" else "native"
    defaults: dict[str, Any] = {
        "acpTarget": default_target,
        "wslDistro": "Ubuntu-24.04",
        "proxyUrl": detect_default_proxy(),
        "remoteRelayEnabled": "false",
        "engineMode": "acp",
        "apiBaseUrl": "",
        "apiKey": "",
        "apiModel": "",
        "apiMaxContext": 128000,
        "apiMaxOutput": 8192,
    }
    if RUNTIME_CONFIG_PATH.exists():
        try:
            saved = json.loads(RUNTIME_CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                for k in ("acpTarget", "wslDistro", "proxyUrl", "remoteRelayEnabled", "engineMode", "apiBaseUrl", "apiKey", "apiModel"):
                    if isinstance(saved.get(k), str):
                        defaults[k] = saved[k]
                for k in ("apiMaxContext", "apiMaxOutput"):
                    if saved.get(k) is not None:
                        try:
                            defaults[k] = int(saved[k])
                        except Exception:
                            pass
        except Exception:
            pass
    return defaults


def _save_runtime_config(cfg: dict[str, Any]) -> dict[str, Any]:
    RUNTIME_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    RUNTIME_CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        if os.name != "nt":
            os.chmod(RUNTIME_CONFIG_PATH, 0o600)
    except Exception:
        pass
    return cfg


_runtime_cfg = _load_runtime_config()
acp_mgr = AcpSessionManager(
    python_exe=sys.executable,
    mcp_server_script=_BACKEND_ROOT / "mcp_server" / "server.py",
    history_file=campaign_mgr.history_file,
    bridge_url=BRIDGE_EVENT_URL,
    acp_target=str(_runtime_cfg["acpTarget"]),
    wsl_distro=str(_runtime_cfg["wslDistro"]),
    proxy_url=str(_runtime_cfg["proxyUrl"]),
    engine_mode=str(_runtime_cfg.get("engineMode") or "acp"),
    api_base_url=str(_runtime_cfg.get("apiBaseUrl") or ""),
    api_key=str(_runtime_cfg.get("apiKey") or ""),
    api_model=str(_runtime_cfg.get("apiModel") or ""),
    api_max_context=int(_runtime_cfg.get("apiMaxContext") or 128000),
    api_max_output=int(_runtime_cfg.get("apiMaxOutput") or 8192),
    db_getter=lambda cid: campaign_mgr.get_db(cid),
    ruleset_mgr_getter=lambda: ruleset_mgr,
)


class ConnectionHub:
    """Broadcasts live WebSocket events per campaign_id (local WS + remote relayed virtual clients)."""

    def __init__(self) -> None:
        self._clients: dict[str, set[Any]] = {}

    async def connect(self, campaign_id: str, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.setdefault(campaign_id, set()).add(ws)

    def attach_virtual(self, campaign_id: str, client: Any) -> None:
        self._clients.setdefault(campaign_id, set()).add(client)

    def disconnect(self, campaign_id: str, ws: Any) -> None:
        conns = self._clients.get(campaign_id)
        if conns:
            conns.discard(ws)

    async def broadcast(self, campaign_id: str, event_type: str, payload: dict[str, Any]) -> None:
        conns = list(self._clients.get(campaign_id, set()))
        if not conns:
            return
        msg = {"type": event_type, "payload": payload}
        dead: list[Any] = []
        for ws in conns:
            try:
                await ws.send_json(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(campaign_id, ws)


hub = ConnectionHub()
_prequel_inflight: set[str] = set()
_prequel_live_status: dict[str, dict[str, Any]] = {}
_prequel_tasks: dict[str, asyncio.Task[Any]] = {}
_briefing_inflight: set[str] = set()
_compact_inflight: set[str] = set()
_npc_compact_inflight: set[tuple[str, str]] = set()
_novel_inflight: set[str] = set()
_novel_progress: dict[str, dict[str, Any]] = {}
_staged_modules: dict[str, dict[str, Any]] = {}
_pending_module_downloads: dict[str, dict[str, Any]] = {}
_char_refresh_inflight: set[str] = set()
_handout_refresh_inflight: set[str] = set()
_map_supplement_inflight: set[str] = set()
_active_kp_turns: set[str] = set()
_active_kp_tasks: dict[str, asyncio.Task[Any]] = {}
_reaction_beats_inflight: set[str] = set()
_undo_inflight: set[str] = set()
_active_kp_stream_ids: dict[str, str] = {}
_cancelled_turn_ids: set[str] = set()
_deferred_turn_entries: dict[str, list[dict[str, Any]]] = {}
_deferred_madness_bout: dict[str, dict[str, Any]] = {}
_pending_enter_checks: dict[str, list[dict[str, str]]] = {}
_turn_preconsulted_npc: dict[str, dict[str, Any]] = {}

# Scheme C (Proactive On-Scene NPC Bidding) constants (no artificial silence threshold; guarded by PASS + cooldown)
PROACTIVE_COOLDOWN_TURNS = 2
PROACTIVE_MAX_CANDIDATES = 3
PROACTIVE_BEAT2_MIN_URGENCY = 4

# Soft token threshold for lossless CoC compaction (well before 1M hard cap, preserves reasoning quality)
SOFT_COMPACT_THRESHOLD_TOKENS = 200_000
SOFT_NPC_COMPACT_TOKENS = 160_000


async def _on_sync_campaign_updated(campaign_id: str, info: dict[str, Any]) -> None:
    action = info.get("action", "")
    if action in ("pulled", "auto_merged", "resolved_use_remote", "restored"):
        # Drop live ACP handles for this campaign so next turn re-anchors onto pulled timeline cleanly
        for store in (acp_mgr.sessions, acp_mgr.map_sessions, acp_mgr.npc_hosts):
            h = store.pop(campaign_id, None)
            if h:
                if h.reader_task:
                    h.reader_task.cancel()
                if h.proc.returncode is None:
                    h.proc.terminate()
        try:
            snap = campaign_mgr.get_campaign_snapshot(campaign_id)
            await hub.broadcast(campaign_id, "sync_pulled", {"info": info, "snapshot": snap})
        except Exception:
            await hub.broadcast(campaign_id, "sync_pulled", {"info": info})
    elif action == "conflict":
        await hub.broadcast(campaign_id, "sync_conflict", {"conflict": info.get("conflict")})


sync_mgr = SyncManager(
    data_dir=DATA_DIR,
    campaign_mgr=campaign_mgr,
    on_campaign_updated=_on_sync_campaign_updated,
)

relay_client = RelayHostClient(
    app_getter=lambda: app,
    hub=hub,
    sync_config_getter=lambda: (
        sync_mgr.config.worker_url,
        sync_mgr.config.sync_key,
        sync_mgr.config.device_name,
    ),
    proxy_getter=lambda: _load_runtime_config().get("proxyUrl", ""),
)


async def _background_sync_poller() -> None:
    """Periodically poll remote campaign heads (every 60s) to notify UI of updates from other devices."""
    while True:
        await asyncio.sleep(60)
        try:
            if sync_mgr.is_ready and sync_mgr.config.auto_sync:
                res = await sync_mgr.check_remote_updates()
                updates = res.get("updates") or {}
                for cid, upd in updates.items():
                    await hub.broadcast(cid, "sync_remote_available", {"campaignId": cid, "update": upd})
        except asyncio.CancelledError:
            return
        except Exception:
            continue


@asynccontextmanager
async def lifespan(_: FastAPI):
    poller = asyncio.create_task(_background_sync_poller())
    if _load_runtime_config().get("remoteRelayEnabled") == "true":
        await relay_client.start()
    yield
    poller.cancel()
    await relay_client.stop()
    await sync_mgr.flush_pending(timeout_seconds=4.0)
    await acp_mgr.close_all()


app = FastAPI(title="Keeper Desk · CoC 7e ACP Bridge", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _current_time_str(campaign_id: str) -> str:
    meta = campaign_mgr.get_db(campaign_id).get_meta()
    t = str(meta.get("inGameTime", "当前"))
    return t.split("·")[-1].strip() if "·" in t else t


def _get_campaign_busy_state(campaign_id: str) -> dict[str, Any]:
    """Single source of truth for whether a campaign is currently executing an async turn/pipeline."""
    meta: dict[str, Any] = {}
    try:
        meta = campaign_mgr.get_db(campaign_id).get_meta()
    except Exception:
        pass
    if campaign_id in _prequel_inflight:
        if meta.get("tutorialMode"):
            return {"busy": True, "reason": "教学守秘人正在准备引导开场白…"}
        return {"busy": True, "reason": "正在生成世界背景与前传脉络…"}
    if campaign_id in _briefing_inflight:
        return {"busy": True, "reason": "守秘人正在准备开局简报…"}
    if campaign_id in _undo_inflight:
        return {"busy": True, "reason": "正在撤回上一轮并恢复存档…"}
    if campaign_id in _compact_inflight:
        return {"busy": True, "reason": "正在整理归档上下文记忆…"}
    if campaign_id in _active_kp_turns:
        return {"busy": True, "reason": "守秘人正在推演并回应本轮…"}
    if campaign_id in _reaction_beats_inflight:
        return {"busy": True, "reason": "在场角色正在举手反应…"}
    if (
        campaign_id in _char_refresh_inflight
        or campaign_id in _handout_refresh_inflight
        or campaign_id in _map_supplement_inflight
    ):
        return {"busy": True, "reason": "后台正在整理面板资料，请稍候…"}
    return {"busy": False, "reason": ""}


async def _broadcast_busy_state(campaign_id: str) -> None:
    await hub.broadcast(campaign_id, "busy_state_changed", _get_campaign_busy_state(campaign_id))


def _build_prequel_status(campaign_id: str, db: CampaignDB) -> dict[str, Any]:
    """Return spoiler-free live/paused prequel progress snapshot for the frontend loader."""
    meta = db.get_meta()
    if meta.get("status") != "prequel":
        return {"status": "idle"}

    try:
        npc_count = len(db.list_core_npcs())
    except Exception:
        npc_count = 0
    try:
        npc_turn_count = int(db.count_npc_turns())
    except Exception:
        npc_turn_count = 0
    has_memo = bool(str(db.get_kv("kp_memo", "") or "").strip())
    has_truth = bool(str(db.get_kv("truth_archive", "") or "").strip())

    live = _prequel_live_status.get(campaign_id) or {}
    recent_steps = list(live.get("recentSteps") or [])
    started_at = float(live.get("startedAt") or 0.0)

    if campaign_id in _prequel_inflight:
        return {
            "status": "running",
            "currentAction": str(live.get("currentAction") or "守秘人正在启动前传推演环境…"),
            "recentSteps": recent_steps,
            "startedAt": started_at,
            "npcCount": npc_count,
            "npcTurnCount": npc_turn_count,
            "hasMemo": has_memo,
            "hasTruth": has_truth,
            "error": "",
        }

    saved_err = db.get_kv("prequel_error", None)
    err_msg = ""
    failed_at = ""
    if isinstance(saved_err, dict):
        err_msg = str(saved_err.get("message") or "").strip()
        failed_at = str(saved_err.get("failedAt") or "").strip()
    elif isinstance(saved_err, str):
        err_msg = saved_err.strip()
    if not err_msg:
        err_msg = "前传演化此前意外中断，已自动暂停并保留已完成进度。"

    return {
        "status": "paused",
        "currentAction": "演化已暂停",
        "recentSteps": recent_steps,
        "startedAt": started_at,
        "failedAt": failed_at,
        "npcCount": npc_count,
        "npcTurnCount": npc_turn_count,
        "hasMemo": has_memo,
        "hasTruth": has_truth,
        "error": err_msg,
    }


async def _record_prequel_activity(campaign_id: str, label: str) -> None:
    """Update and broadcast spoiler-free real-time prequel activity."""
    clean = str(label or "").strip()
    if not clean:
        return
    st = _prequel_live_status.setdefault(
        campaign_id,
        {"startedAt": time.time(), "currentAction": clean, "recentSteps": []},
    )
    st["currentAction"] = clean
    now_hhmmss = time.strftime("%H:%M:%S")
    steps: list[dict[str, str]] = st.setdefault("recentSteps", [])
    # Deduplicate consecutive identical prefix updates (e.g., updating counter in-place)
    base_prefix = clean.split("（")[0]
    if steps and steps[-1].get("text", "").split("（")[0] == base_prefix:
        steps[-1] = {"time": now_hhmmss, "text": clean}
    else:
        steps.append({"time": now_hhmmss, "text": clean})
        if len(steps) > 8:
            del steps[:-8]
    try:
        db = campaign_mgr.get_db(campaign_id)
        payload = _build_prequel_status(campaign_id, db)
    except Exception:
        payload = {
            "status": "running",
            "currentAction": clean,
            "recentSteps": list(steps),
            "startedAt": st.get("startedAt", time.time()),
            "npcCount": 0,
            "npcTurnCount": 0,
            "hasMemo": False,
            "hasTruth": False,
            "error": "",
        }
    await hub.broadcast(campaign_id, "prequel_activity", payload)


async def _make_event_cb(campaign_id: str):
    async def _cb(event_type: str, payload: dict[str, Any]) -> None:
        if event_type == "prequel_tool":
            if campaign_id in _prequel_inflight:
                tool_name = str(payload.get("toolName") or "")
                npc_count = 0
                turn_count = 0
                try:
                    db = campaign_mgr.get_db(campaign_id)
                    npc_count = len(db.list_core_npcs())
                    turn_count = int(db.count_npc_turns())
                except Exception:
                    pass
                label = prequel_activity_label_for_tool(
                    tool_name,
                    npc_count=npc_count,
                    npc_turn_count=turn_count,
                )
                await _record_prequel_activity(campaign_id, label)
            return
        await hub.broadcast(campaign_id, event_type, payload)

    return _cb


async def _ensure_campaign_session(campaign_id: str):
    campaign_mgr.sync_workspace_skill(campaign_id)
    db = campaign_mgr.get_db(campaign_id)
    meta = db.get_meta()
    saved_sid = meta.get("acpSessionId")
    cb = await _make_event_cb(campaign_id)
    handle = await acp_mgr.ensure_session(
        campaign_id=campaign_id,
        campaign_dir=campaign_mgr.campaign_dir(campaign_id),
        event_cb=cb,
        saved_session_id=saved_sid,
    )
    if handle.session_id and handle.session_id != saved_sid:
        db.update_meta({"acpSessionId": handle.session_id})

    # Re-apply saved KP model / thought level when session starts or resumes after restart
    if getattr(acp_mgr, "engine_mode", "acp") != "openai_api":
        saved_kp_model = str(meta.get("kpModel") or "").strip()
        saved_kp_thought = str(meta.get("kpThoughtLevel") or "").strip()
        cur_opts = {
            c.get("id"): str(c.get("currentValue") or "").strip()
            for c in (getattr(handle, "config_options", None) or [])
            if isinstance(c, dict)
        }
        if saved_kp_model and cur_opts.get("model") != saved_kp_model:
            try:
                await acp_mgr.set_config_option(campaign_id, "model", saved_kp_model)
            except Exception:
                pass
        if saved_kp_thought and cur_opts.get("thought_level") != saved_kp_thought:
            try:
                await acp_mgr.set_config_option(campaign_id, "thought_level", saved_kp_thought)
            except Exception:
                pass

    return handle


_LEGACY_PINK_ELEPHANT_RE = re.compile(
    r"[，,；;。]?\s*(?:绝不|严禁|避开|切忌)[^，,；;。]*(?:评书腔|茶馆|说书腔|戏腔|古语|油滑客套)[^，,；;。]*",
)


def _sanitize_legacy_voice_text(text: str) -> str:
    """Strip legacy negative pink-elephant phrases from older saves' dialogueStyle / voice_profile."""
    cleaned = _LEGACY_PINK_ELEPHANT_RE.sub("", str(text or "")).strip(" ，,；;。")
    return cleaned or str(text or "").strip()


def _build_style_anchor(
    meta: dict[str, Any],
    player_turns: int = 0,
    act_note: str = "",
    presence_note: str = "",
) -> str:
    """Build a lightweight per-turn anti-drift speech reminder anchored to this campaign's stage."""
    era = str(meta.get("era") or "").strip()
    loc = str(meta.get("location") or "").strip()
    stage = " · ".join(p for p in (era, loc) if p) or "当前时代与地点"
    custom = _sanitize_legacy_voice_text(str(meta.get("dialogueStyle") or "").strip())
    if custom:
        tone_hint = f"本局语感基调：{custom}"
    else:
        tone_hint = f"本局舞台：{stage}，人物对白使用干净流畅、贴合该时代与身份的现代自然口语（如同自然地道的影视中文字幕口语；仅古典/古代舞台略带平实古雅但仍说自然活人话）"
    extra_clauses: list[str] = []
    if str(meta.get("campaignScope") or "standard") == "short" and player_turns >= 45:
        extra_clauses.append(
            "5) 紧凑短团软收束：当前已进入短团后程，如调查员已逼近核心真相，不再横生额外支线，顺势推动关键矛盾收束。"
        )
    kp_directive = str(meta.get("kpDirective") or "").strip()
    if kp_directive:
        extra_clauses.append(
            f"6) 玩家全局 KP 指令（本局全程严格持续贯彻，勿向玩家复述指令原文）：{kp_directive}"
        )
    if str(meta.get("moduleOrigin") or "original") != "original" and str(meta.get("moduleMode") or "") == "faithful":
        extra_clauses.append(
            "7) 原汁原味模组保真：本局按原模组忠实带团，涉及细节、房间描述或线索措辞拿不准时可随时调用 `read_source_module` 核对暗仓原稿。"
        )
    if str(meta.get("difficultyMode") or "classic") == "beginner":
        extra_clauses.append(
            "8) 新手友好模式（张力不减 · 宽容容错）：保持完整的克苏鲁悬疑、立场冲突与时间压迫，绝不削弱故事矛盾；但在规则上提供缓冲：① 关闭无预警一击即死，致命重击优先转为重伤濒死/昏迷被俘/同行抢救（付出丢装备、留伤疤或局势恶化的真实代价换一线生机）；② 高致命风险动作前把环境危险征兆写得更清晰一分，失败推演优先添麻烦/耗时/轻伤而非卡死主线；③ 掉 SAN 取刻度温和端；④ 玩家一时卡壳时，允许在场友方 NPC 更自然地用符合人设的口吻顺嘴提醒关键疑点（绝不列 1/2/3 菜单或替玩家做决定）。"
        )
    if str(meta.get("rulesetId") or BUILTIN_COC7E_ID) != BUILTIN_COC7E_ID:
        extra_clauses.append(
            f"9) 扩展规则包生效（{meta.get('rulesetName') or meta.get('rulesetId')}）：严格遵守本规则包的世界观、种族/特质、技能与法术规则，不确定数值时先调 `query_ruleset_kb` 核实；更新扩展角色卡字段用 `update_investigator_ruleset_data`。"
        )
    if meta.get("tutorialMode"):
        extra_clauses.append(
            "10) 教学引导短团纪律：每个规则概念只详细解释一次（不重复唠叨）；在场有具名 NPC 开口说话时务必用 `register_core_npc` 登记并调用 `emit_npc_speech` 发送独立头像对话气泡（不要把大段 NPC 台词混写在 KP 旁白里）；凡需要玩家掷骰时必须真实调用 `request_player_roll` 发出卡片（严禁只在正文写“请点击下方掷骰卡片”却不调工具）；结团前确保覆盖本次教学剧本清单中的全部目标知识点。"
        )
    if presence_note:
        extra_clauses.append(presence_note)
    if act_note:
        extra_clauses.append(act_note)
    extra_str = (" " + " ".join(extra_clauses)) if extra_clauses else ""
    return (
        f"[隐性执业锚点 · 勿向玩家提及：{tone_hint}。"
        "1) 旁白白描 vs 人物直声鲜活：KP 旁白保持平实冷静的自然段落白描（禁用 `- ` 项目符号清单与满屏 `**加粗**`，避开“并不是 A，而是 B”与“摘眼镜揉眉心/嘴角扯动苦笑/低声叹气”等套牌）；"
        "但**人物性格与台词切忌全员压成统一的“冷静克制腔”**——调用 `consult_core_npc` 拿到角色用自己原声说出的台词后，调用 `emit_npc_speech` 时须**尽量原样保留其真实语气、脾气、停顿与口语习惯**（仅在出现世界观穿帮词或越界剧透时做极轻微调），严禁把角色原话改写成 KP 统一的书面腔或塞进全局情报播报；除古典/古代舞台外，人物一律说干净自然的现代日常口语，避免陈旧白话腔；"
        "2) 严禁复读与凑字尾段，同时赋予在场角色真实能动性：未变化的静态姿态或环境道具说过一次即可，严禁借同行配角把已说过的旧判断换词复读当每轮总结；严禁替未咨询的在场核心角色代写“某某没有先搭腔/安静坐在身侧把说话工夫留给你”这类被动闭嘴旁白——在场核心角色要不要开口由其自身意志与尾拍决定；遇方案受挫、新状况落地、转场空档或事务落入其专业/职权范围时，即使玩家未点名，也应主动唤醒最相关的 1 位在场角色（或让专业配角按常识自治），自然开口给出本行判断、推进分内杂务、提议下一步，或在真正触及其性格底线、紧迫私事或利益分歧时直言反对、提出分头甚至先行去办（分寸须严格贴合该角色真实立场与信任度，严禁为制造冲突而让所有人动辄硬唱反调或赌气单飞，且绝不替玩家做决定或列选项菜单）；纯面对面交谈回合若 `emit_npc_speech`（含 `kp_cue`）已完整演完，KP 正文可直接留空或只写极简 1 句，严禁每轮末尾硬接“窗外雨声+对方静静等你回话”的模板收尾；"
        "3) 积极交骰与规则准确：每轮判断玩家行动是否涉及观察细查、有防备/利益牵扯的社交交涉、体能潜行、专业分析或格斗风险——有不确定性就先停在结果前调 request_player_roll（好扮演给奖励骰而非免检定；常规主动技能保持 allow_push=True，仅战斗/幸运/SC/纯瞬时回忆才关；宣布孤注一掷必传 kind='push_confirm'）；"
        "4) 严守真相底座：严格忠于 `truth_archive`，未细写处按底层法则合理外推并立刻 `update_kp_memo` 锁定，前后绝不吃书。"
        f"{extra_str}]"
    )


def _is_quota_or_auth_error_text(text: str) -> bool:
    """Detect upstream ACP quota/auth error notices returned inline as message text."""
    s = (text or "").strip()
    if not s or len(s) > 420:
        return False
    low = s.lower()
    if any(
        needle in low
        for needle in (
            "individual quota reached",
            "quota reached",
            "quota exceeded",
            "please upgrade your subscription to increase your limits",
            "rate limit exceeded",
            "too many requests",
            "unauthenticated",
            "authentication required",
            "invalid credentials",
        )
    ):
        return True
    if s.startswith("⚠") and ("quota" in low or "limit" in low or "login" in low or "auth" in low):
        return True
    return False


def _is_poisoned_session_error_text(text: str) -> bool:
    """Detect upstream ACP/Gemini HTTP 400 INVALID_ARGUMENT or corrupted-session errors.

    When an upstream streaming step aborts mid-turn with INVALID_ARGUMENT (code 400),
    reusing the same `acpSessionId` replays the corrupted history and fails repeatedly.
    """
    s = (text or "").strip()
    if not s or len(s) > 600:
        return False
    low = s.lower()
    if any(
        needle in low
        for needle in (
            "invalid_argument",
            "request contains an invalid argument",
            "thought_signature",
            "thought signature",
            "malformed_function_call",
            "malformed function call",
        )
    ):
        return True
    if ("code 400" in low or "http 400" in low) and any(
        w in low for w in ("invalid", "bad request", "malformed", "argument", "corrupt")
    ):
        return True
    return False


def _build_fresh_kp_reanchor_prompt(
    campaign_id: str,
    db: Any,
    meta: dict[str, Any],
    prompt: str,
) -> str:
    """Build a lossless dark-vault + recent-turns re-anchor wrapper for a fresh KP ACP session."""
    existing_entries = db.list_stream_entries()
    if len(existing_entries) <= 1:
        return prompt
    recent = existing_entries[-6:]
    recap_lines = []
    for e in recent:
        t = e.get("type")
        if t == "kp_narration":
            content_str = str(e.get("content", ""))
            if content_str.lstrip().startswith("⚠"):
                continue
            recap_lines.append(f"[KP {e.get('timestamp','')}] {content_str[:400]}")
        elif t == "player_action":
            recap_lines.append(f"[调查员 {e.get('timestamp','')}] {str(e.get('content',''))[:240]}")
        elif t == "npc_speech":
            recap_lines.append(f"[{e.get('npcName','NPC')} {e.get('timestamp','')}] {str(e.get('dialogue',''))[:260]}")
    recap_text = "\n".join(recap_lines)
    encounters_block = db.format_key_character_encounters_md(max_per_npc=8, max_total_chars=3600)
    encounters_section = f"\n\n{encounters_block}" if encounters_block else ""
    rs_id = str(meta.get("rulesetId") or BUILTIN_COC7E_ID)
    rs_snap = db.get_kv("ruleset_snapshot", None)
    rs_phase = "chargen" if meta.get("status") == "chargen" else "play"
    rs_overlay = ruleset_mgr.compile_prompt_overlay(
        rs_id,
        snapshot=rs_snap,
        era_id=str(meta.get("rulesetEraId") or ""),
        tutorial_mode=bool(meta.get("tutorialMode")),
        tutorial_track_id=str(meta.get("tutorialTrackId") or ""),
        phase=rs_phase,
    )
    rs_section = f"\n\n{rs_overlay}" if rs_overlay else ""
    return (
        "[系统读档续接：这是一个新启动的会话。请先阅读最新的 `.agents/skills/coc7-kp/SKILL.md`，"
        "并调用 `read_kp_memo`（含瘦名册与已见面关键人物交谈脉络）、`get_investigator_sheet` 与 `list_handouts` 恢复暗仓真值与角色状态；切勿调用 `run_command` 等终端命令；"
        "核心角色由独立会话自管记忆，互动或暗部同步时直接调用 `consult_core_npc(npc_id, ...)` 即可——但给已见过调查员的核心角色写 `scene_observation` 时，严禁把调查员误写成陌生人。]"
        f"{rs_section}{encounters_section}\n\n"
        f"最近现场记录（供无缝衔接）：\n{recap_text}\n\n"
        f"{prompt}"
    )


def _quota_has_available_capacity(quota: dict[str, Any] | None) -> bool:
    """Return True when fresh `agy usage --json` indicates the current account has non-zero remaining quota."""
    if not isinstance(quota, dict) or not quota.get("supported"):
        return False
    for grp in quota.get("groups") or []:
        buckets = grp.get("buckets") or []
        if not buckets:
            continue
        if all(float(b.get("remaining_fraction", 0) or 0) > 0.01 for b in buckets):
            return True
    return False


def _parse_npc_bid(raw_text: str) -> dict[str, Any]:
    """Parse a Core NPC's micro-bid reply (`PASS` or orthogonal `speak` / `act` + `urgency` 1..5)."""
    cleaned = (raw_text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()
    if not cleaned or _is_quota_or_auth_error_text(cleaned):
        return {"is_pass": True, "urgency": 0, "speak": "", "act": "", "has_speak": False, "has_act": False, "is_error": _is_quota_or_auth_error_text(cleaned)}

    upper_head = re.sub(r"^[\(\（\[【\s]+", "", cleaned).upper()
    if upper_head == "PASS" or re.match(r"^PASS(?:[\s。\.!！,，:：\)\）\]】]|$)", upper_head):
        return {"is_pass": True, "urgency": 0, "speak": "", "act": "", "has_speak": False, "has_act": False}

    m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if m:
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict):
                if obj.get("pass") is True or str(obj.get("action") or "").strip().upper() == "PASS":
                    return {"is_pass": True, "urgency": 0, "speak": "", "act": "", "has_speak": False, "has_act": False}
                speak = str(obj.get("speak") or "").strip()
                act = str(obj.get("act") or "").strip()
                if not speak and not act:
                    return {"is_pass": True, "urgency": 0, "speak": "", "act": "", "has_speak": False, "has_act": False}
                try:
                    urgency = max(1, min(5, int(obj.get("urgency", 3))))
                except Exception:
                    urgency = 3
                return {
                    "is_pass": False,
                    "urgency": urgency,
                    "speak": speak[:320],
                    "act": act[:320],
                    "has_speak": bool(speak),
                    "has_act": bool(act),
                }
        except Exception:
            pass

    if len(cleaned) <= 16 and "pass" in cleaned.lower():
        return {"is_pass": True, "urgency": 0, "speak": "", "act": "", "has_speak": False, "has_act": False}
    return {
        "is_pass": False,
        "urgency": 2,
        "speak": cleaned[:260],
        "act": "",
        "has_speak": True,
        "has_act": False,
    }


def _npc_name_tokens(name: str) -> list[str]:
    clean = (name or "").strip()
    if not clean:
        return []
    tokens = [clean]
    for sep in ("·", " ", "・", "."):
        if sep in clean:
            parts = [p.strip() for p in clean.split(sep) if len(p.strip()) >= 2]
            tokens.extend(parts)
    # Deduplicate preserving order
    seen: set[str] = set()
    out: list[str] = []
    for t in tokens:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _detect_absent_npc_mentions(db: Any, narration_text: str) -> list[dict[str, str]]:
    """Scan newly written KP narration for mentions of currently-absent Core NPCs (soft check ONLY, never auto-enter!)."""
    text = (narration_text or "").strip()
    if not text:
        return []
    hits: list[dict[str, str]] = []
    for npc in db.list_absent_core_npcs():
        tokens = _npc_name_tokens(str(npc.get("name") or ""))
        if any(tok in text for tok in tokens):
            hits.append({"npc_id": str(npc["npc_id"]), "name": str(npc["name"])})
    return hits


def _build_presence_anchor_note(campaign_id: str, db: Any) -> str:
    unconfirmed = db.list_unconfirmed_presence_npcs()
    if unconfirmed:
        names = "、".join(f"{n['name']}({n['npc_id']})" for n in unconfirmed)
        return (
            f"8) ⚠️ 在场状态待确认：地点已变更，以下核心角色去留尚未确认：{names}。"
            "请先调用 `set_scene_presence(present_npc_ids=[...], companion_npc_ids=[...])` 明确此刻谁在场、谁离场（未确认前自动举手保持暂停）。"
        )
    pending_enter = _pending_enter_checks.pop(campaign_id, None)
    if pending_enter:
        names = "、".join(f"{n['name']}({n['npc_id']})" for n in pending_enter[:4])
        return (
            f"8) [在场软核对] 上轮正文提到了当前登记为离场的核心角色：{names}。"
            "若其已实际进入当前现场（即使尚未开口），请顺手调用 `set_scene_presence` 登记在场；若仅为口头谈及则忽略。"
        )
    return ""


def _select_bid_candidates(
    npcs: list[dict[str, Any]],
    current_turn: int,
    reference_text: str = "",
    exclude_ids: set[str] | None = None,
    max_count: int = PROACTIVE_MAX_CANDIDATES,
    respect_cooldown: bool = True,
) -> list[dict[str, Any]]:
    excl = exclude_ids or set()
    eligible: list[dict[str, Any]] = []
    for n in npcs:
        nid = str(n.get("npc_id") or "")
        if not nid or nid in excl:
            continue
        if respect_cooldown and int(n.get("proactive_cooldown_until") or 0) > current_turn:
            continue
        eligible.append(n)
    if len(eligible) <= max_count:
        return sorted(
            eligible,
            key=lambda x: (current_turn - int(x.get("last_active_turn") or 0)),
            reverse=True,
        )

    ref = (reference_text or "").lower()

    def _score(n: dict[str, Any]) -> tuple[int, int]:
        rel = 0
        for tok in _npc_name_tokens(str(n.get("name") or "")):
            if tok.lower() in ref:
                rel += 3
        role_words = [w for w in re.split(r"[\s·/、，,]+", str(n.get("role") or "")) if len(w) >= 2]
        for w in role_words:
            if w.lower() in ref:
                rel += 2
        silence = max(0, current_turn - int(n.get("last_active_turn") or 0))
        return (rel, silence)

    eligible.sort(key=_score, reverse=True)
    return eligible[:max_count]


def _format_public_slice_for_npc(db: Any, npc: dict[str, Any], extra_note: str = "") -> str:
    """Build a strictly isolated public scene slice starting AFTER `npc.entered_scene_seq`."""
    min_seq = int(npc.get("entered_scene_seq") or 0)
    entries = db.list_public_stream_since(min_seq=min_seq, limit=6)
    lines: list[str] = []
    for e in entries:
        et = e.get("type")
        ts = e.get("timestamp", "")
        if et == "player_action":
            lines.append(f"[调查员 {ts}] {str(e.get('content') or '')[:260]}")
        elif et == "npc_speech":
            cue = f"（{e.get('kpCue')}）" if e.get("kpCue") else ""
            lines.append(f"[{e.get('npcName', '人物')} {ts}] 「{str(e.get('dialogue') or '')[:240]}」{cue}")
        elif et == "kp_narration":
            lines.append(f"[现场所见 {ts}] {str(e.get('content') or '')[:320]}")
        elif et == "dice_card" and e.get("status") == "resolved":
            rec = e.get("record") or {}
            lines.append(
                f"[现场结果 {ts}] {rec.get('skillName', '行动')} -> {rec.get('outcome', '')} {rec.get('summary', '')}".strip()
            )
    if extra_note.strip():
        lines.append(f"[刚刚发生] {extra_note.strip()[:300]}")
    return "\n".join(lines) if lines else "（你刚在现场站定，周围暂无更多新动静。）"


def _format_bid_as_raw_thought(bid: dict[str, Any]) -> str:
    parts: list[str] = []
    if bid.get("speak"):
        parts.append(f"想主动开口说：{bid['speak']}")
    if bid.get("act"):
        parts.append(f"准备亲自执行的动作：{bid['act']}")
    return "；".join(parts) if parts else "（保持观察）"


def _format_reaction_beat_prompt(winner: dict[str, Any], beat_index: int = 1, pre_roll: bool = False) -> str:
    nid = winner["npc_id"]
    name = winner["name"]
    role = winner["role"]
    voice = winner.get("voice_profile") or ""
    speak = winner.get("speak") or ""
    act = winner.get("act") or ""
    urgency = winner.get("urgency", 3)

    intent_lines: list[str] = []
    if speak:
        intent_lines.append(f"- 角色原声台词：{speak}")
    if act:
        intent_lines.append(f"- 自主行动意图：{act}")
    voice_hint = f"（声线特征：{_sanitize_legacy_voice_text(voice)}）" if voice else ""

    if pre_roll:
        return (
            f"\n\n[在场核心角色即时反应 · 系统已完成独立咨询，本轮请勿重复对 `{nid}` 调用 `consult_core_npc`]\n"
            f"刚才检定结果刚落地，在场的【{name}（{nid}，{role}）】{voice_hint} 按自身意志决定即时介入（紧急度 {urgency}/5）：\n"
            + "\n".join(intent_lines)
            + "\n请在本轮结算叙述中顺势把他的反应演出来：若有角色原声台词，调用 `emit_npc_speech` 时**尽量直接保留其原话语气与措辞**（仅在有世界观穿帮词或越界剧透时做极轻微调，切勿洗成 KP 书面腔或塞进额外情报）；"
            "若有自主行动意图，客观结算后果（若其决定离场/分头则顺手调 `set_scene_presence`），绝不替玩家做决定。"
        )

    beat_tag = "高张力短交锋 · 第 2 拍（本轮封顶，落完即收）" if beat_index >= 2 else "在场角色自发接话/行动 · 尾拍"
    return (
        f"[系统内部指令 · {beat_tag} · 系统已完成独立咨询，严禁重复对 `{nid}` 调用 `consult_core_npc`]\n"
        f"上一幕刚落，在场的【{name}（{nid}，{role}）】{voice_hint} 按自身真实立场与意志主动介入（紧急度 {urgency}/5）：\n"
        + "\n".join(intent_lines)
        + "\n演出要求：\n"
        "1. 若有角色原声台词，调用 `emit_npc_speech` 时**尽量直接保留该角色的原话与性格棱角**（仅修正世界观穿帮词或越界信息，严禁重写成 KP 统一腔调或替他补写情报播报）；\n"
        "2. 若有自主行动意图（可与开口并行），用极简客观白描结算其动作后果（如涉及对抗按 CoC 7e 规则裁定；若其离开现场/分头行动，务必同步调用 `set_scene_presence`）；\n"
        "3. 严禁复述上一拍刚写过的环境或对话，把最终应对权 100% 留给玩家。"
    )


async def _query_single_npc_bid(
    campaign_id: str,
    npc: dict[str, Any],
    public_slice: str,
    beat_index: int = 1,
    prev_speaker_name: str = "",
) -> dict[str, Any]:
    """Run a lightweight isolated micro-bid against a single Core NPC session. Never writes PASS to npc_turns."""
    db = campaign_mgr.get_db(campaign_id)
    cdir = campaign_mgr.campaign_dir(campaign_id)
    nid = str(npc["npc_id"])
    saved_sid = db.get_kv(f"npc_acp_sid:{nid}", None)
    host, sid, is_fresh = await acp_mgr.ensure_npc_session(
        campaign_id, cdir, nid, saved_session_id=saved_sid
    )
    if sid != saved_sid:
        db.set_kv(f"npc_acp_sid:{nid}", sid)

    meta = db.get_meta()
    time_label = str(meta.get("inGameTime", "当前"))
    custom_style = _sanitize_legacy_voice_text(str(meta.get("dialogueStyle") or "").strip())
    style_line = (
        f"本局语感基调：{custom_style}"
        if custom_style
        else f"本局舞台：{meta.get('era', '')} · {meta.get('location', '')}（使用干净自然的现代日常口语，仅古典/古代舞台略带平实古雅但仍说活人话）"
    )
    voice_profile = _sanitize_legacy_voice_text(str(npc.get("voice_profile") or "").strip())
    voice_line = f"你的个人性格与表达特征：{voice_profile}" if voice_profile else ""
    prompt_parts: list[str] = []

    if is_fresh:
        db.pop_unsynced_polished_lines(nid)
        recent_turns = db.list_npc_turns(nid, limit=8)
        dual_block = _format_npc_dual_turns_block(recent_turns)
        my_docs = db.list_npc_handouts(nid)
        doc_titles = "、".join(f"《{d['title']}》" for d in my_docs) if my_docs else "（暂无单独归档原件）"
        prompt_parts.append(
            f"你是独立核心角色【{npc['name']}】（身份：{npc['role']}）。{style_line}。"
            + (f"\n{voice_line}" if voice_line else "")
            + "\n"
            "你拥有完全独立的个人视野与专属工具（`read_my_memory` / `save_my_memory` / `set_my_alarm` / `cancel_my_alarm` / `read_my_documents` / `search_my_past_turns`），不知道自己未亲历的事情。\n"
            f"【你已有的第一人称记忆】\n{npc.get('memory_md') or '（初始状态）'}\n"
            f"【你当前的打算】\n{npc.get('current_plan') or '（按日常行事）'}\n"
            f"【你手头持有或过目过的文件原件】\n{doc_titles}"
            + (f"\n\n{dual_block}" if dual_block else "")
        )
    else:
        unsynced = db.pop_unsynced_polished_lines(nid)
        if unsynced:
            echo_lines = [
                f"- [{u['in_game_time']}] 「{u['polished_dialogue']}」"
                + (f"（{u['kp_cue']}）" if u.get("kp_cue") else "")
                for u in unsynced
            ]
            prompt_parts.append(
                "【上轮你实际对调查员说出口的话（请纳入你自己的对话记忆）】\n" + "\n".join(echo_lines)
            )

    high_bar_note = ""
    if beat_index >= 2:
        who = prev_speaker_name or "另一位在场者"
        high_bar_note = (
            f"\n（高门槛短交锋：刚才在场的【{who}】刚说完/做出了上述举动。"
            "只有当它直接戳中你的立场冲突、专业分歧、切身急务或需要你立刻表态/阻拦时（urgency ≥ 4 或必须采取 act 动作），才输出 JSON 接茬；普通附和或礼貌客套请直接回复 `PASS`。）"
        )

    prompt_parts.append(
        f"【在场即时反应微询 · 仅基于你亲眼所见/亲耳所闻的公开现场 · {time_label}】\n"
        f"{public_slice}\n\n"
        "你正与调查员同在一室/同行办事，不是局外花瓶。请严格按你的真实性格、立场、记忆与当前盘算判断此刻要不要主动介入（严禁为制造冲突而刻意叛逆，也严禁复读你先前说过的旧话）：\n"
        "- 当眼前对话或事态涉及你的职权、专业、疑点、切身盘算，或你听出了值得追问/补充/提醒/反驳/顺手推进之处时，请自然地输出单行 JSON 介入（开口与行动互不互斥，可只说、可只做、也可边说边做）：\n"
        '  {"urgency": 1~5, "speak": "你此时直接对在场人说出口的第一人称原声台词（带着你的真实脾气、情绪与自然现代口语，KP 将尽量原样呈现；不开口则留空字符串）", "act": "你打算亲自执行的动作/推进分内杂务/分头离场/出手干预（无动作则留空字符串）"}\n'
        "  （urgency 标尺：1~2=自然接话/顺口追问/小动作，3=明确建言/专业排查/直指疑点，4=强烈反对/急务分头/立刻动手，5=触及核心底线或紧急危局必须当场打断）\n"
        "- 仅当眼前纯属琐碎寒暄、确实没什么可补充、或按你的性格此刻刻意保持沉默观察更合适时，回复 `PASS`。"
        f"{high_bar_note}"
    )

    raw_reply, npc_used = await acp_mgr.prompt_npc_session(
        host, sid, "\n\n".join(prompt_parts), timeout=60
    )
    if npc_used >= SOFT_NPC_COMPACT_TOKENS and (campaign_id, nid) not in _npc_compact_inflight:
        asyncio.create_task(_run_npc_compaction(campaign_id, nid))

    parsed = _parse_npc_bid(raw_reply)
    return {
        **parsed,
        "npc_id": nid,
        "name": str(npc["name"]),
        "role": str(npc["role"]),
        "voice_profile": voice_profile,
        "public_slice": public_slice,
        "raw_reply": raw_reply,
    }


def _record_bid_trace(db: Any, entry: dict[str, Any]) -> None:
    """Append a compact internal-only bid trace record (max 30 kept, never exposed to UI)."""
    try:
        hist = db.get_kv("npc_bid_trace", [])
        if not isinstance(hist, list):
            hist = []
        hist.append(entry)
        db.set_kv("npc_bid_trace", hist[-30:])
    except Exception:
        pass


async def _run_scene_npc_bid(
    campaign_id: str,
    candidates: list[dict[str, Any]],
    current_turn: int,
    extra_note: str = "",
    beat_index: int = 1,
    min_urgency: int = 1,
    prev_speaker_name: str = "",
) -> dict[str, Any] | None:
    """Query eligible on-scene Core NPCs and pick the single highest-priority genuine impulse (never random)."""
    if not candidates:
        return None
    db = campaign_mgr.get_db(campaign_id)
    winners: list[tuple[tuple[int, int, int], dict[str, Any]]] = []
    for npc in candidates[:PROACTIVE_MAX_CANDIDATES]:
        nid = str(npc.get("npc_id") or "")
        try:
            public_slice = _format_public_slice_for_npc(db, npc, extra_note=extra_note)
            res = await _query_single_npc_bid(
                campaign_id,
                npc,
                public_slice=public_slice,
                beat_index=beat_index,
                prev_speaker_name=prev_speaker_name,
            )
        except Exception as exc:
            _record_bid_trace(
                db,
                {
                    "ts": round(time.time(), 2),
                    "turn": current_turn,
                    "beat": beat_index,
                    "npc_id": nid,
                    "result": "ERROR",
                    "error": f"{type(exc).__name__}: {str(exc)[:160]}",
                },
            )
            continue
        if res.get("is_pass"):
            _record_bid_trace(
                db,
                {
                    "ts": round(time.time(), 2),
                    "turn": current_turn,
                    "beat": beat_index,
                    "npc_id": nid,
                    "result": "PASS",
                    "urgency": 0,
                },
            )
            continue
        accepted = not (
            (beat_index >= 2 and not (res.get("urgency", 0) >= min_urgency or res.get("has_act")))
            or (beat_index == 1 and res.get("urgency", 0) < min_urgency)
        )
        _record_bid_trace(
            db,
            {
                "ts": round(time.time(), 2),
                "turn": current_turn,
                "beat": beat_index,
                "npc_id": nid,
                "result": "BID" if accepted else "FILTERED",
                "urgency": int(res.get("urgency") or 0),
                "has_speak": bool(res.get("has_speak")),
                "has_act": bool(res.get("has_act")),
            },
        )
        if not accepted:
            continue
        silence = max(0, current_turn - int(npc.get("last_active_turn") or 0))
        rank = (1 if res.get("has_act") else 0, int(res.get("urgency") or 0), silence)
        winners.append((rank, res))
    if not winners:
        return None
    winners.sort(key=lambda pair: pair[0], reverse=True)
    return winners[0][1]


def _commit_bid_winner_state(campaign_id: str, db: Any, winner: dict[str, Any], current_turn: int) -> None:
    """Persist winning bid into `npc_turns`, set cooldown, and populate one-shot preconsult cache."""
    nid = winner["npc_id"]
    time_label = str(db.get_meta().get("inGameTime", "当前"))
    raw_thought = _format_bid_as_raw_thought(winner)
    db.append_npc_turn(
        npc_id=nid,
        in_game_time=time_label,
        mode="dialogue",
        scene_input=winner.get("public_slice") or "",
        raw_response=raw_thought,
    )
    db.touch_npc_present(nid, player_turn=current_turn, mark_present=True)
    db.set_npc_proactive_cooldown(nid, until_turn=current_turn + PROACTIVE_COOLDOWN_TURNS)
    _turn_preconsulted_npc[campaign_id] = {
        "npc_id": nid,
        "payload": {
            "npc_id": nid,
            "name": winner["name"],
            "role": winner["role"],
            "voice_profile": winner.get("voice_profile") or "",
            "raw_response": raw_thought,
            "preconsulted_by_scene_bid": True,
        },
    }


def _is_ooc_player_message(text: str) -> bool:
    """Detect parenthesized/bracketed OOC notes (e.g. `（kp先别继续…）`, `(OOC: ...)`)."""
    s = (text or "").strip()
    if not s:
        return False
    if (s.startswith("（") and s.endswith("）")) or (s.startswith("(") and s.endswith(")")):
        return True
    low = s.lower()
    return any(low.startswith(p) for p in ("ooc", "（ooc", "(ooc", "[ooc", "【ooc"))


async def _run_post_kp_reaction_beats(
    campaign_id: str,
    main_text: str,
    player_turns: int,
) -> None:
    """Post-KP bounded reaction beats (max 2 beats in ACP; max 1 beat in API mode).
    Skipped on OOC player notes or right after Act 1 opens before the player acts."""
    db = campaign_mgr.get_db(campaign_id)
    if db.get_meta().get("status") != "active":
        return
    bout_now = db.get_kv("madness_bout", None)
    if bout_now and bout_now.get("active"):
        return
    stream_entries = db.list_stream_entries()
    if any(e.get("type") == "dice_card" and e.get("status") == "pending" for e in stream_entries):
        return

    # Guard 1: never auto-advance the scene with proactive NPC beats right after an OOC pause/correction
    last_player_idx = -1
    last_player_text = ""
    last_act_idx = -1
    for idx, ent in enumerate(stream_entries):
        et = ent.get("type")
        if et == "player_action":
            last_player_idx = idx
            last_player_text = str(ent.get("content") or "")
        elif et == "act_divider":
            last_act_idx = idx
    if last_player_idx >= 0 and _is_ooc_player_message(last_player_text):
        return
    # Guard 2: right after opening an Act (before player has acted in that Act), give the player breathing room
    if last_act_idx >= 0 and last_player_idx < last_act_idx:
        return

    confirmed = db.list_confirmed_in_scene_npcs()
    if not confirmed:
        return

    # Beat 1: eligible confirmed in-scene NPCs who did NOT already speak/consult during Step 1
    active_in_step1 = {
        str(n["npc_id"]) for n in confirmed if int(n.get("last_active_turn") or 0) >= player_turns
    }
    beat1_candidates = _select_bid_candidates(
        confirmed,
        current_turn=player_turns,
        reference_text=main_text,
        exclude_ids=active_in_step1,
        max_count=PROACTIVE_MAX_CANDIDATES,
        respect_cooldown=True,
    )
    if not beat1_candidates:
        return

    await hub.broadcast(campaign_id, "focus", {"text": "在场角色正在举手反应…"})
    winner1 = await _run_scene_npc_bid(
        campaign_id,
        beat1_candidates,
        current_turn=player_turns,
        extra_note="",
        beat_index=1,
        min_urgency=1,
    )
    if not winner1:
        return
    # Race guard: if the player already sent a new turn while NPCs were bidding, yield floor immediately!
    if db.count_player_turns() != player_turns or campaign_id in _active_kp_turns:
        return

    _commit_bid_winner_state(campaign_id, db, winner1, current_turn=player_turns)
    beat1_prompt = _format_reaction_beat_prompt(winner1, beat_index=1, pre_roll=False)
    res1 = await _run_kp_turn(
        campaign_id,
        beat1_prompt,
        enable_post_reactions=False,
        is_reaction_beat=True,
    )
    if res1.get("cancelled"):
        return

    # Beat 2 (Hard Cap = 2 in ACP; capped at 1 beat in custom OpenAI API mode to avoid rapid NPC piling)
    if getattr(acp_mgr, "engine_mode", "acp") == "openai_api":
        return
    if db.get_meta().get("status") != "active":
        return
    bout_after = db.get_kv("madness_bout", None)
    if bout_after and bout_after.get("active"):
        return
    if any(e.get("type") == "dice_card" and e.get("status") == "pending" for e in db.list_stream_entries()):
        return

    confirmed_after = db.list_confirmed_in_scene_npcs()
    beat2_candidates = _select_bid_candidates(
        confirmed_after,
        current_turn=player_turns,
        reference_text=(winner1.get("speak") or "") + " " + (winner1.get("act") or ""),
        exclude_ids={winner1["npc_id"]},
        max_count=PROACTIVE_MAX_CANDIDATES,
        respect_cooldown=True,
    )
    if not beat2_candidates:
        return

    winner2 = await _run_scene_npc_bid(
        campaign_id,
        beat2_candidates,
        current_turn=player_turns,
        extra_note="",
        beat_index=2,
        min_urgency=PROACTIVE_BEAT2_MIN_URGENCY,
        prev_speaker_name=winner1["name"],
    )
    if not winner2:
        return
    if db.count_player_turns() != player_turns or campaign_id in _active_kp_turns:
        return

    _commit_bid_winner_state(campaign_id, db, winner2, current_turn=player_turns)
    beat2_prompt = _format_reaction_beat_prompt(winner2, beat_index=2, pre_roll=False)
    await _run_kp_turn(
        campaign_id,
        beat2_prompt,
        enable_post_reactions=False,
        is_reaction_beat=True,
    )


async def _run_roll_commit_turn(
    campaign_id: str,
    kp_report: str,
    kind: str,
    outcome: str,
) -> dict[str, Any]:
    """Settle a committed dice roll with KP first, then let Post-KP reaction beats run on the visible aftermath."""
    return await _run_kp_turn(campaign_id, kp_report, enable_post_reactions=True)


async def _run_kp_turn(
    campaign_id: str,
    prompt: str,
    scene_tag: str | None = None,
    enable_post_reactions: bool = True,
    is_reaction_beat: bool = False,
) -> dict[str, Any]:
    """Run a visible KP turn via official `agy acp`, stream chunks, and persist final entry."""
    db = campaign_mgr.get_db(campaign_id)
    meta = db.get_meta()
    stream_id = f"kp-{uuid.uuid4().hex[:8]}"
    _active_kp_turns.add(campaign_id)
    _active_kp_stream_ids[campaign_id] = stream_id
    await _broadcast_busy_state(campaign_id)
    cur_task = asyncio.current_task()
    if cur_task is not None:
        _active_kp_tasks[campaign_id] = cur_task
    _deferred_turn_entries.setdefault(campaign_id, [])

    def _cleanup_turn_slot() -> None:
        if _active_kp_stream_ids.get(campaign_id) == stream_id:
            _active_kp_turns.discard(campaign_id)
            _active_kp_stream_ids.pop(campaign_id, None)
            _active_kp_tasks.pop(campaign_id, None)
            _deferred_turn_entries.pop(campaign_id, None)
            _deferred_madness_bout.pop(campaign_id, None)
            _turn_preconsulted_npc.pop(campaign_id, None)

    try:
        handle = await _ensure_campaign_session(campaign_id)

        # If this is a fresh ACP session resuming an existing campaign (e.g. after restart/rollback),
        # automatically instruct KP to load the latest SKILL.md + dark-vault memo + recent visible turns.
        def _compose_kp_prompt(is_fresh: bool) -> str:
            text_out = _build_fresh_kp_reanchor_prompt(campaign_id, db, meta, prompt) if is_fresh else prompt
            if meta.get("status") == "active" and not prompt.startswith("[系统内部指令"):
                player_turns = sum(
                    1 for e in db.list_stream_entries() if e.get("type") == "player_action"
                )
                act_note = db.build_act_reminder_note(current_turns=player_turns)
                presence_note = _build_presence_anchor_note(campaign_id, db)
                tm_list = [normalize_teammate(t) for t in (db.get_kv("teammates", []) or []) if isinstance(t, dict)]
                tm_block = (
                    format_teammates_for_kp_prompt(
                        tm_list,
                        is_chargen=False,
                        current_day=int(meta.get("day", 1) or 1),
                        current_clock_minutes=int(meta.get("clockMinutes", 540) or 540),
                    )
                    if tm_list
                    else ""
                )
                if any(t.get("pendingDirective") for t in tm_list):
                    for t in tm_list:
                        t["pendingDirective"] = None
                    db.set_kv("teammates", tm_list)
                text_out = (
                    f"{text_out}\n\n"
                    f"{_build_style_anchor(meta, player_turns=player_turns, act_note=act_note, presence_note=presence_note)}"
                    + (f"\n\n{tm_block}" if tm_block else "")
                )
            elif meta.get("status") == "chargen" and not prompt.startswith("[系统内部指令"):
                tm_enabled = bool(meta.get("allowTeammates") or int(meta.get("teammateSlots") or 0) > 0)
                tm_list = [normalize_teammate(t) for t in (db.get_kv("teammates", []) or []) if isinstance(t, dict)]
                if tm_list:
                    text_out = f"{text_out}\n\n{format_teammates_for_kp_prompt(tm_list, is_chargen=True)}"
                elif tm_enabled:
                    text_out = (
                        f"{text_out}\n\n"
                        "[提示：本局已开启虚拟队友功能，玩家可在右侧「队友」页签按剧本规模添加 0～2 位互补或陌生人搭档，也可在车卡对话中与你协商修改搭档的世界观身份、性格、关系或守恒换技能（调用 `customize_teammate`）。]"
                    )
            return text_out

        was_fresh_initially = bool(handle.is_fresh_session)
        if handle.is_fresh_session:
            handle.is_fresh_session = False
        effective_prompt = _compose_kp_prompt(was_fresh_initially)

        if stream_id in _cancelled_turn_ids:
            _cleanup_turn_slot()
            return {"entry": None, "cancelled": True}

        await hub.broadcast(campaign_id, "kp_stream_start", {"id": stream_id, "timestamp": _current_time_str(campaign_id)})
        poisoned_err: str | None = None
        full_text = ""
        try:
            full_text = await acp_mgr.send_prompt(handle, effective_prompt, suppress_stream=False)
            if _is_poisoned_session_error_text(full_text):
                poisoned_err = full_text.strip()
        except Exception as send_exc:
            if _is_poisoned_session_error_text(str(send_exc)):
                poisoned_err = str(send_exc).strip()
            else:
                raise

        # Self-heal when an existing ACP session is poisoned by upstream HTTP 400 INVALID_ARGUMENT:
        # discard the broken acpSessionId, open a fresh clean session with automatic lossless re-anchor,
        # and retry once transparently so the user never gets stuck in a 400 loop.
        if poisoned_err is not None:
            await hub.broadcast(
                campaign_id,
                "focus",
                {"text": "检测到上游会话异常（HTTP 400），正在自动切换全新干净会话并无损回捞记忆重试…"},
            )
            await acp_mgr.reset_campaign_session(campaign_id)
            db.update_meta({"acpSessionId": ""})
            handle = await _ensure_campaign_session(campaign_id)
            if handle.is_fresh_session:
                handle.is_fresh_session = False
            retry_prompt = _compose_kp_prompt(True)
            await hub.broadcast(
                campaign_id,
                "kp_stream_start",
                {"id": stream_id, "timestamp": _current_time_str(campaign_id)},
            )
            full_text = await acp_mgr.send_prompt(handle, retry_prompt, suppress_stream=False)
            if _is_poisoned_session_error_text(full_text):
                raise RuntimeError(full_text.strip())

        # Self-heal if a long-lived `agy acp` subprocess was still holding an old exhausted account's token
        # while the user already switched to a fresh account on disk (`agy login`).
        if _is_quota_or_auth_error_text(full_text):
            await acp_mgr.close_session(campaign_id)
            fresh_quota = await acp_mgr.fetch_quota_usage(force=True)
            if _quota_has_available_capacity(fresh_quota):
                handle = await _ensure_campaign_session(campaign_id)
                retry_prompt = _compose_kp_prompt(bool(handle.is_fresh_session))
                if handle.is_fresh_session:
                    handle.is_fresh_session = False
                full_text = await acp_mgr.send_prompt(handle, retry_prompt, suppress_stream=False)
            if _is_quota_or_auth_error_text(full_text):
                raise RuntimeError(full_text.strip())
    except asyncio.CancelledError:
        _cleanup_turn_slot()
        await _broadcast_busy_state(campaign_id)
        return {"entry": None, "cancelled": True}
    except Exception as exc:
        if stream_id in _cancelled_turn_ids:
            _cleanup_turn_slot()
            await _broadcast_busy_state(campaign_id)
            return {"entry": None, "cancelled": True}
        err_msg = str(exc) or f"{type(exc).__name__}"
        if _is_quota_or_auth_error_text(err_msg):
            try:
                await acp_mgr.close_session(campaign_id)
            except Exception:
                pass
        _cleanup_turn_slot()
        await hub.broadcast(campaign_id, "kp_stream_end", {"id": stream_id, "entry": None})
        await hub.broadcast(campaign_id, "focus", {"text": None})
        await _broadcast_busy_state(campaign_id)
        await hub.broadcast(
            campaign_id,
            "undo_status_updated",
            {"undoStatus": _public_undo_status(campaign_id, db)},
        )
        await hub.broadcast(campaign_id, "error", {"message": err_msg})
        raise HTTPException(status_code=500, detail=err_msg)

    if stream_id in _cancelled_turn_ids:
        _cleanup_turn_slot()
        await _broadcast_busy_state(campaign_id)
        return {"entry": None, "cancelled": True}

    entry = None
    cleaned_full = sanitize_leaked_thought_text(full_text)
    if cleaned_full and cleaned_full not in ("。", "…", "...", "（无）", "无"):
        entry = {
            "id": stream_id,
            "type": "kp_narration",
            "timestamp": _current_time_str(campaign_id),
            "sceneTag": scene_tag,
            "content": cleaned_full,
        }
        db.append_stream_entry(entry)
    await hub.broadcast(campaign_id, "kp_stream_end", {"id": stream_id, "entry": entry})

    # Flush deferred dice cards right AFTER KP's narration so order is always:
    # Player Action -> KP Narration -> Inline Dice Card.
    deferred = _deferred_turn_entries.pop(campaign_id, [])
    deferred_bout = _deferred_madness_bout.pop(campaign_id, None)

    # Pre-check if post-KP reaction beats will run so we hand off busy state with ZERO idle blink!
    will_check_reactions = bool(
        enable_post_reactions
        and not is_reaction_beat
        and not prompt.startswith("[系统内部指令")
        and meta.get("status") == "active"
        and not any(
            e.get("type") == "dice_card" and e.get("status") == "pending"
            for e in deferred
        )
        and not (deferred_bout and deferred_bout.get("active"))
    )
    if will_check_reactions:
        _reaction_beats_inflight.add(campaign_id)

    _cleanup_turn_slot()
    await _broadcast_busy_state(campaign_id)
    for card_entry in deferred:
        db.append_stream_entry(card_entry)
        await hub.broadcast(campaign_id, "stream_entry", {"entry": card_entry})

    # Flush deferred madness choice lock panel right after narration
    if deferred_bout is not None:
        await hub.broadcast(campaign_id, "madness_bout_updated", {"madnessBout": deferred_bout})

    # Anti-deadlock safety net: if investigator is in an active madness bout with NO choices yet
    # AND no pending dice card awaiting player roll, prompt KP silently once to issue 3 choices.
    bout_now = db.get_kv("madness_bout", None)
    has_pending_dice = any(
        e.get("type") == "dice_card" and e.get("status") == "pending"
        for e in db.list_stream_entries()
    )
    if (
        bout_now
        and bout_now.get("active")
        and not bout_now.get("choices")
        and not has_pending_dice
        and not prompt.startswith("[系统内部指令")
    ):
        mix_note = (
            "本轮 60% 判定命中【包含 1 条接近正常但略带仓皇的选项 + 2 条疯狂冲动选项】（顺序打乱、勿标注）"
            if bout_now.get("includeNearNormal")
            else "本轮 60% 判定未命中【全部 3 条均为疯狂冲动选项】"
        )
        recover_prompt = (
            f"[系统内部指令 · 补发疯狂冲动选项，切勿输出多余剧情]\n"
            f"调查员正处于【{bout_now.get('madnessType', '临时疯狂')} · 第 {bout_now.get('roundIndex', 1)}/{bout_now.get('totalRounds', 1)} 轮】，"
            f"症状：{bout_now.get('symptomName', '')}。{mix_note}。\n"
            "请立刻调用 `present_madness_choices(choices=[...])` 提供恰好 3 个简洁具体的冲动行动选项。"
        )
        try:
            await acp_mgr.send_prompt(handle, recover_prompt, suppress_stream=True, timeout=120)
        except Exception:
            pass
        refreshed_bout = db.get_kv("madness_bout", None)
        if refreshed_bout and refreshed_bout.get("active") and not refreshed_bout.get("choices"):
            # Hard fallback so player can NEVER be deadlocked with locked composer + empty options
            refreshed_bout["choiceSetId"] = f"mad-{uuid.uuid4().hex[:8]}"
            refreshed_bout["choices"] = [
                {"id": "opt-0", "text": "死死捂住耳朵退向墙角，试图把刚才看到的画面从脑子里赶出去"},
                {"id": "opt-1", "text": "一把抓起手边最近的重物紧紧攥在胸前，警惕地盯着周围每一寸阴影"},
                {"id": "opt-2", "text": "呼吸急促地转身冲向最近的出口，头也不回地想先逃离这里"},
            ]
            db.set_kv("madness_bout", refreshed_bout)
        if refreshed_bout:
            await hub.broadcast(campaign_id, "madness_bout_updated", {"madnessBout": refreshed_bout})

    # Anti-ghost-roll safety net: if KP narration explicitly asked player to click a dice card
    # (or approved a pending modular composition check) yet NO pending dice card was created, auto-recover!
    if (
        cleaned_full
        and not has_pending_dice
        and not is_reaction_beat
        and not prompt.startswith("[系统内部指令")
        and meta.get("status") != "chargen"
        and not re.search(r"免检定|无需检定|不需要.{0,6}检定|不用.{0,6}检定", cleaned_full)
        and re.search(r"点击下方|掷骰卡|检定卡|投掷.*卡片|下方.*检定", cleaned_full)
    ):
        draft_now = db.get_kv("pending_ability_draft", None)
        recovered_direct = False
        if (
            isinstance(draft_now, dict)
            and isinstance(draft_now.get("item"), dict)
            and draft_now.get("checkSkill")
            and (
                str(draft_now["item"].get("name") or "") in cleaned_full
                or str(draft_now.get("checkSkill") or "") in cleaned_full
                or "构筑" in cleaned_full
            )
        ):
            # Deterministic server-side emission of the exact composition check card!
            try:
                from mcp_server import server as _kmcp

                with _kmcp.use_campaign_context(
                    db=db,
                    campaign_dir=campaign_mgr.campaign_dir(campaign_id),
                    history_file=campaign_mgr.history_file,
                    bridge_url="",
                    ruleset_mgr=ruleset_mgr,
                ):
                    _kmcp.request_player_roll(
                        skill_name=str(draft_now["checkSkill"]),
                        reason=f"现场构筑「{draft_now['item'].get('name', '新法术')}」",
                        difficulty=str(draft_now.get("difficulty") or "regular"),
                        allow_luck=True,
                        allow_push=True,
                    )
                latest_entries = db.list_stream_entries()
                if latest_entries and latest_entries[-1].get("type") == "dice_card":
                    await hub.broadcast(campaign_id, "stream_entry", {"entry": latest_entries[-1]})
                    has_pending_dice = True
                    recovered_direct = True
            except Exception:
                pass
        if not recovered_direct:
            ghost_recover_prompt = (
                "[系统内部指令 · 漏发检定卡片自动补发，切勿输出任何剧情文字]\n"
                "你刚才的正文已经明确请玩家点击掷骰卡片，但并未成功调用 `request_player_roll` 工具（玩家界面上目前没有出现卡片）。\n"
                "请立刻补调一次 `request_player_roll(skill_name=..., reason=..., difficulty='regular'|'hard'|'extreme')`，调用完毕即停止，不要输出任何额外文字。"
            )
            try:
                await acp_mgr.send_prompt(handle, ghost_recover_prompt, suppress_stream=True, timeout=60)
                extra_cards = _deferred_turn_entries.pop(campaign_id, [])
                for c_ent in extra_cards:
                    db.append_stream_entry(c_ent)
                    await hub.broadcast(campaign_id, "stream_entry", {"entry": c_ent})
                has_pending_dice = any(
                    e.get("type") == "dice_card" and e.get("status") == "pending"
                    for e in db.list_stream_entries()
                )
            except Exception:
                pass

    # Auto-trigger lossless CoC compaction in background if soft threshold reached
    effective_soft_compact = min(
        SOFT_COMPACT_THRESHOLD_TOKENS,
        max(16_000, int((getattr(handle, "context_size", 1_048_576) or 128_000) * 0.72)),
    )
    if (
        handle.context_used >= effective_soft_compact
        and campaign_id not in _compact_inflight
    ):
        asyncio.create_task(_run_lossless_compaction(campaign_id, reason="auto"))

    # Tier-B automatic incremental sync right after KP turn persists
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=0.0)
    asyncio.create_task(_refresh_quota_background(campaign_id))
    await hub.broadcast(
        campaign_id,
        "undo_status_updated",
        {"undoStatus": _public_undo_status(campaign_id, db)},
    )

    # Soft enter-check: detect any currently-absent Core NPC names mentioned in KP narration (never auto-enter!)
    if cleaned_full and not is_reaction_beat and meta.get("status") == "active":
        mentioned_absent = _detect_absent_npc_mentions(db, cleaned_full)
        if mentioned_absent:
            _pending_enter_checks[campaign_id] = mentioned_absent

    # Post-KP bounded reaction beats (max 2 beats: applies to both normal turns and settled roll-commit aftermath!)
    try:
        if (
            will_check_reactions
            and not has_pending_dice
            and not (bout_now and bout_now.get("active"))
        ):
            cur_turns = db.count_player_turns()
            await _run_post_kp_reaction_beats(campaign_id, cleaned_full, player_turns=cur_turns)
    finally:
        if will_check_reactions:
            _reaction_beats_inflight.discard(campaign_id)
            await hub.broadcast(campaign_id, "focus", {"text": None})
            await _broadcast_busy_state(campaign_id)

    return {"entry": entry}


async def _refresh_quota_background(campaign_id: str) -> None:
    """Silently refresh official `agy usage` (60s cached) and push to UI when supported."""
    try:
        quota = await acp_mgr.fetch_quota_usage(force=False, ttl_seconds=60.0)
        if quota.get("supported"):
            await hub.broadcast(campaign_id, "quota_updated", {"quota": quota})
    except Exception:
        pass


async def _run_lossless_compaction(campaign_id: str, reason: str = "manual") -> dict[str, Any]:
    """3-step lossless CoC compaction:
    1. Checkpoint KP memo & active core NPC memories into `.internal/state.db`
    2. Invoke native `agy acp` `/compact`
    3. Re-anchor exact truth, investigator sheet, delayed intel & handouts back into KP context
    """
    if campaign_id in _compact_inflight:
        return {"compacted": False, "reason": "already_running"}
    _compact_inflight.add(campaign_id)
    await _broadcast_busy_state(campaign_id)
    try:
        handle = await _ensure_campaign_session(campaign_id)
        before_used = handle.context_used
        await hub.broadcast(
            campaign_id,
            "focus",
            {"text": "正在无损整理长局记忆（归档暗仓 → 压缩上下文 → 回捞真值）…"},
        )

        # Step 1 & 2: Checkpoint KP memo and run native `/compact`.
        # If the existing session is already poisoned (HTTP 400 INVALID_ARGUMENT), drop it cleanly
        # and spin up a brand-new session so Step 3 re-anchors exact dark-vault state reliably.
        db = campaign_mgr.get_db(campaign_id)
        session_replaced = False
        checkpoint_prompt = (
            "[系统内部指令 · 即将进行上下文压缩，切勿向玩家输出剧情]\n"
            "请在压缩前立刻调用 `update_kp_memo` 更新完整精炼的《KP 活备忘录》（精确时间线、当前场景现状、已揭露与未揭露伏笔、各 NPC 外显动向概要；核心角色详细记忆由他们各自独立维护，你无需代存）。\n"
            "完成后只回复“归档完成”。"
        )
        try:
            cp_out = await acp_mgr.send_prompt(handle, checkpoint_prompt, suppress_stream=True, timeout=180)
            if _is_poisoned_session_error_text(cp_out):
                raise RuntimeError(cp_out)
            compact_out = await acp_mgr.send_prompt(handle, "/compact", suppress_stream=True, timeout=180)
            if _is_poisoned_session_error_text(compact_out):
                raise RuntimeError(compact_out)
        except Exception as compact_exc:
            if not _is_poisoned_session_error_text(str(compact_exc)):
                raise
            await hub.broadcast(
                campaign_id,
                "focus",
                {"text": "检测到旧会话异常（HTTP 400），正在重建全新干净会话并无损回捞真值…"},
            )
            await acp_mgr.reset_campaign_session(campaign_id)
            db.update_meta({"acpSessionId": ""})
            handle = await _ensure_campaign_session(campaign_id)
            if handle.is_fresh_session:
                handle.is_fresh_session = False
            session_replaced = True

        # Step 3: Re-anchor exact dark-vault state + verbatim recent turns right at the top of the fresh context
        recent_entries = db.list_stream_entries()[-8:]
        verbatim_lines: list[str] = []
        for e in recent_entries:
            t = e.get("type")
            ts = e.get("timestamp", "")
            if t == "kp_narration":
                verbatim_lines.append(f"[KP {ts}] {str(e.get('content', ''))}")
            elif t == "player_action":
                verbatim_lines.append(f"[调查员 {ts}] {str(e.get('content', ''))}")
            elif t == "npc_speech":
                verbatim_lines.append(
                    f"[{e.get('npcName', 'NPC')} {ts}] {str(e.get('dialogue', ''))}"
                )
            elif t == "dice_card" and e.get("record"):
                rec = e["record"]
                verbatim_lines.append(
                    f"[检定结果 {ts}] {rec.get('skillName', '')}: {rec.get('summary', '')}"
                )
            elif t == "handout_delivered":
                verbatim_lines.append(
                    f"[下发资料 {ts}] {e.get('title', '')}（{e.get('fileName', '')}）"
                )
            elif t == "act_divider":
                verbatim_lines.append(
                    f"[切幕横幅 {ts}] {e.get('label', '')} · {e.get('title', '')}"
                )
        recent_block = (
            "\n\n【压缩前最近几轮完整原文（供无缝衔接现场语气、站位与未说完的话头）】\n"
            + "\n".join(verbatim_lines)
            if verbatim_lines
            else ""
        )
        meta_now = db.ensure_legacy_act_backfilled()
        acts_list = meta_now.get("acts") if isinstance(meta_now.get("acts"), list) else []
        act_summary_block = ""
        if acts_list:
            cur_act = meta_now.get("currentAct") or acts_list[-1]
            chain = " → ".join(
                f"{a.get('label', '')}《{a.get('title', '')}》" for a in acts_list if isinstance(a, dict)
            )
            act_summary_block = (
                f"\n\n【当前幕次进度】当前处于 {cur_act.get('label', '')}《{cur_act.get('title', '')}》"
                f"（过往幕次：{chain}）。后续遇到自然叙事大转折或终局尾声时可调用 `start_new_act`；"
                "若提醒触发但当前阶段平稳无转折，可调用 `reset_act_reminder`。"
            )
        kp_dir_now = str(meta_now.get("kpDirective") or "").strip()
        directive_block = (
            f"\n\n【本局玩家全局 KP 指令（压缩后继续严格贯彻）】\n{kp_dir_now}"
            if kp_dir_now
            else ""
        )
        source_mod_hint = (
            "\n（本局基于暗仓参考模组运行，需要核对原模组细节时可随时调用 `read_source_module`。）"
            if str(meta_now.get("moduleOrigin") or "original") != "original"
            else ""
        )
        encounters_md = db.format_key_character_encounters_md(max_per_npc=8, max_total_chars=3600)
        encounters_block = f"\n\n{encounters_md}" if encounters_md else ""
        reanchor_prompt = (
            "[系统内部指令 · 上下文压缩已完成，切勿向玩家输出剧情]\n"
            "请立刻阅读 `.agents/skills/coc7-kp/SKILL.md`，并调用 `read_kp_memo`、`get_investigator_sheet` 与 `list_handouts`，"
            "将精确的真相档案、延迟情报队列、角色卡、明仓纸质资料以及已见面关键人物交谈脉络重新载入当前视野。"
            f"{source_mod_hint}{directive_block}{act_summary_block}{encounters_block}{recent_block}\n\n完成后只回复“真值已回捞”。"
        )
        await acp_mgr.send_prompt(handle, reanchor_prompt, suppress_stream=True, timeout=180)

        after_used = handle.context_used
        await hub.broadcast(
            campaign_id,
            "usage_update",
            {"used": after_used, "size": handle.context_size},
        )
        await hub.broadcast(
            campaign_id,
            "compaction_done",
            {
                "reason": reason,
                "beforeUsed": before_used,
                "afterUsed": after_used,
                "size": handle.context_size,
            },
        )
        return {"compacted": True, "beforeUsed": before_used, "afterUsed": after_used}
    finally:
        _compact_inflight.discard(campaign_id)
        await hub.broadcast(campaign_id, "focus", {"text": None})
        await _broadcast_busy_state(campaign_id)


# =========================================================================
# Auth & Health Routes
# =========================================================================

@app.get("/api/health")
async def health():
    return {
        "ok": True,
        "dataDir": str(DATA_DIR),
        "campaignsDir": str(campaign_mgr.campaigns_root),
        "port": BRIDGE_PORT,
        "platform": platform.system(),
    }


@app.get("/api/auth/status")
async def auth_status():
    status = await acp_mgr.probe_status()
    return status


@app.get("/api/auth/quota")
async def auth_quota(force: bool = False):
    """Query official `agy usage --json`; returns supported=False cleanly if unavailable.

    When `force=True` (explicit user refresh after switching accounts) and no turn is active,
    close idle `agy acp` subprocesses so subsequent turns immediately pick up the new account credentials.
    """
    if force and not _active_kp_turns:
        await acp_mgr.close_all()
        acp_mgr._cached_init_info = None
    return await acp_mgr.fetch_quota_usage(force=force)


@app.post("/api/auth/login")
async def trigger_login():
    try:
        launch_official_login(
            acp_target=acp_mgr.acp_target,
            wsl_distro=acp_mgr.wsl_distro,
            proxy_url=acp_mgr.proxy_url,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    # Immediately drop all long-lived `agy acp` subprocesses so old account credentials are never reused
    await acp_mgr.close_all()
    acp_mgr._cached_init_info = None
    acp_mgr._cached_quota = None
    acp_mgr._cached_quota_at = 0.0
    target_label = f"WSL ({acp_mgr.wsl_distro})" if acp_mgr.acp_target == "wsl" else "本机 Windows"
    return {
        "launched": True,
        "message": f"已在 {target_label} 拉起官方 agy acp --login 窗口，并已释放旧账号会话；请在弹出终端中完成登录，然后点击「刷新」。",
    }


class RuntimeConfigReq(BaseModel):
    acpTarget: str = "windows"  # 'windows' | 'wsl' | 'native'
    wslDistro: str = "Ubuntu-24.04"
    proxyUrl: str = ""
    engineMode: str | None = None  # 'acp' | 'openai_api'
    apiBaseUrl: str | None = None
    apiKey: str | None = None  # None or empty keeps existing key unless clearApiKey=True
    clearApiKey: bool = False
    apiModel: str | None = None
    apiMaxContext: int | None = None
    apiMaxOutput: int | None = None


class ApiModelsProbeReq(BaseModel):
    apiBaseUrl: str = ""
    apiKey: str = ""
    proxyUrl: str | None = None


@app.post("/api/auth/runtime")
async def update_runtime_config(req: RuntimeConfigReq):
    existing = _load_runtime_config()
    target = req.acpTarget if req.acpTarget in ("wsl", "windows", "native") else str(existing.get("acpTarget") or "windows")
    distro = req.wslDistro.strip() or str(existing.get("wslDistro") or "Ubuntu-24.04")
    proxy = req.proxyUrl.strip()
    engine_mode = (
        "openai_api"
        if (req.engineMode if req.engineMode is not None else str(existing.get("engineMode") or "acp")) == "openai_api"
        else "acp"
    )
    api_base_url = (
        req.apiBaseUrl.strip()
        if req.apiBaseUrl is not None
        else str(existing.get("apiBaseUrl") or "")
    )
    if req.clearApiKey:
        api_key = ""
    elif req.apiKey is not None and req.apiKey.strip():
        api_key = req.apiKey.strip()
    else:
        api_key = str(existing.get("apiKey") or "")
    api_model = (
        req.apiModel.strip()
        if req.apiModel is not None
        else str(existing.get("apiModel") or "")
    )
    api_max_context = max(
        4096,
        int(req.apiMaxContext if req.apiMaxContext is not None else (existing.get("apiMaxContext") or 128000)),
    )
    api_max_output = max(
        256,
        int(req.apiMaxOutput if req.apiMaxOutput is not None else (existing.get("apiMaxOutput") or 8192)),
    )

    merged = dict(existing)
    merged.update(
        {
            "acpTarget": target,
            "wslDistro": distro,
            "proxyUrl": proxy,
            "engineMode": engine_mode,
            "apiBaseUrl": api_base_url,
            "apiKey": api_key,
            "apiModel": api_model,
            "apiMaxContext": api_max_context,
            "apiMaxOutput": api_max_output,
        }
    )
    _save_runtime_config(merged)
    await acp_mgr.set_runtime(
        target,
        distro,
        proxy,
        engine_mode=engine_mode,
        api_base_url=api_base_url,
        api_key=api_key,
        api_model=api_model,
        api_max_context=api_max_context,
        api_max_output=api_max_output,
    )
    status = await acp_mgr.probe_status()
    return status


@app.post("/api/auth/api-models")
async def probe_openai_api_models(req: ApiModelsProbeReq):
    existing = _load_runtime_config()
    base_url = req.apiBaseUrl.strip() or str(existing.get("apiBaseUrl") or "")
    api_key = req.apiKey.strip() or str(existing.get("apiKey") or "")
    proxy = req.proxyUrl.strip() if req.proxyUrl is not None else str(existing.get("proxyUrl") or "")
    try:
        models = await acp_mgr.openai_engine.fetch_models(
            base_url=base_url,
            api_key=api_key,
            proxy_url=proxy,
        )
        return {"ok": True, "models": models}
    except Exception as exc:
        # Non-blocking warning: many relays don't expose /models while /chat/completions works fine.
        return {
            "ok": False,
            "models": [],
            "warning": f"未能获取模型列表（{exc}）——不影响切换使用，请直接手动填写模型名并点击下方保存切换。",
        }


# =========================================================================
# Campaign Lifecycle & Prequel Evolution
# =========================================================================

class CreateCampaignReq(BaseModel):
    preference: str = ""
    useRealEventSearch: bool = True
    useScifiSparks: bool = False
    campaignScope: str = "standard"  # 'short' | 'standard' | 'long'
    difficultyMode: str = "classic"  # 'classic' | 'beginner'
    archiveRegion: str = "any"       # 'any' | 'random' | 'us' | 'eu' | 'cn'
    kpDirective: str = ""            # Optional freeform global KP directive (persists entire campaign)
    moduleOrigin: str = "original"   # 'original' | 'upload' | 'online_free' | 'cnmods' | 'ruleset_bundled' | 'ruleset_remote' | 'tutorial'
    moduleMode: str = "reskin"       # 'faithful' | 'reskin' | 'evolve'
    stagedModuleToken: str = ""      # Server-side token returned by /api/modules/extract
    cnmodsKeyId: int | None = None   # Optional specific CoC module keyId chosen from CNMods search
    rulesetId: str = BUILTIN_COC7E_ID
    rulesetEraId: str = ""
    tutorialMode: bool = False
    tutorialTrackId: str = ""
    rulesetScenarioFile: str = ""
    rulesetRemoteModuleUrl: str = ""
    rulesetRemoteModuleTitle: str = ""
    kpModel: str = ""
    kpThoughtLevel: str = ""
    npcModelTier: str = "inherit"
    allowTeammates: bool = False     # Single toggle at creation; chargen recommends 0..2 by scenario scale
    teammateSlots: int = 0           # Legacy backward-compatible field (0 | 1 | 2)


class UpdateDirectiveReq(BaseModel):
    kpDirective: str = ""


class UpdateDifficultyReq(BaseModel):
    difficultyMode: str = "classic"  # 'classic' | 'beginner'


@app.post("/api/modules/extract")
async def stage_uploaded_module(file: UploadFile = File(...)):
    """Extract text from a user-uploaded module archive/document into a spoiler-free server-side staging token."""
    raw_name = Path(file.filename or "module.txt").name
    ext = Path(raw_name).suffix.lower()
    if ext not in SUPPORTED_MODULE_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="仅支持 .zip / .rar / .7z / .pdf / .docx / .doc / .xlsx / .pptx / .md / .txt / .html / .rtf 格式的模组文件",
        )
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="上传的文件为空")
    if len(data) > 50 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="模组文件不能超过 50 MB")
    try:
        text = await asyncio.to_thread(extract_module_file_text, data, raw_name, 80000)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"解析模组文件失败：{exc}")
    if len(text.strip()) < 80:
        raise HTTPException(status_code=400, detail="未能从该文件中提取出足够的有效正文（若为纯扫描图片 PDF 或加密压缩包请先处理）")
    token = f"mod-{uuid.uuid4().hex[:10]}"
    title = Path(raw_name).stem
    # Keep staged cache bounded
    if len(_staged_modules) > 12:
        oldest = next(iter(_staged_modules))
        _staged_modules.pop(oldest, None)
    _staged_modules[token] = {"fileName": raw_name, "title": title, "text": text}
    # Never echo module text back to browser to avoid spoiling the player!
    return {"ok": True, "token": token, "fileName": raw_name, "title": title, "charCount": len(text)}


@app.get("/api/modules/cnmods/search")
async def search_cnmods_coc(
    q: str = "",
    page: int = 1,
    pageSize: int = 15,
    version: str = "",
    age: str = "",
    place: str = "",
    commandOnly: bool = False,
):
    """Search CNMods (魔都 TRPG) strictly filtered to CoC modules only."""
    proxy = resolve_archive_proxy(campaign_mgr.history_file)
    try:
        res = await asyncio.to_thread(
            search_cnmods_coc_modules,
            query=q,
            page=page,
            page_size=pageSize,
            module_version=version,
            module_age=age,
            occurrence_place=place,
            command_only=commandOnly,
            proxy_url=proxy,
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


class ModuleDownloadActionReq(BaseModel):
    action: str  # 'reroll' | 'cancel'


class PrequelCancelledError(Exception):
    """Raised when the user cancels a pending CNMods download before prequel evolution starts."""


@app.post("/api/campaigns/{campaign_id}/module-download/action")
async def module_download_action(campaign_id: str, req: ModuleDownloadActionReq):
    act = (req.action or "").strip().lower()
    if act not in ("reroll", "cancel"):
        raise HTTPException(status_code=400, detail="仅支持 reroll 或 cancel")
    slot = _pending_module_downloads.get(campaign_id)
    if not slot:
        if act == "cancel":
            # Graceful fallback: if the campaign is an empty unfinished prequel, clean it up anyway
            try:
                db = campaign_mgr.get_db(campaign_id)
                if db.get_meta().get("status") == "prequel" and not db.list_stream_entries():
                    await acp_mgr.close_session(campaign_id)
                    campaign_mgr.delete_campaign(campaign_id)
                    await hub.broadcast(campaign_id, "prequel_cancelled", {"campaignId": campaign_id})
                    return {"ok": True, "action": "cancel", "deleted": True}
            except FileNotFoundError:
                return {"ok": True, "action": "cancel", "deleted": True}
        raise HTTPException(status_code=404, detail="当前没有等待中的模组下载任务")
    slot["action"] = act
    slot["event"].set()
    return {"ok": True, "action": act}


class ModuleDownloadTextReq(BaseModel):
    fileName: str = "module.txt"
    text: str


@app.post("/api/modules/extract-text")
async def extract_module_text_local(file: UploadFile = File(...)):
    """Extract plain module text locally (used by Desktop Remote Client to avoid uploading giant image-heavy zips)."""
    raw_name = Path(file.filename or "module.bin").name
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="上传的文件为空")
    if len(data) > 50 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="模组文件不能超过 50 MB")
    try:
        text = await asyncio.to_thread(extract_module_file_text, data, raw_name, 80000)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"解析模组文件失败：{exc}")
    if len(text.strip()) < 80:
        raise HTTPException(status_code=400, detail="未能从该文件中提取出足够的有效正文（若为纯图片或加密压缩包请先解压/处理）")
    return {"ok": True, "fileName": raw_name, "text": text, "charCount": len(text)}


@app.post("/api/campaigns/{campaign_id}/module-download/text")
async def module_download_submit_text(campaign_id: str, req: ModuleDownloadTextReq):
    """Accept already-extracted module text from a remote desktop client over E2EE Relay."""
    slot = _pending_module_downloads.get(campaign_id)
    if not slot:
        raise HTTPException(status_code=404, detail="当前没有等待中的模组下载任务")
    text = str(req.text or "")[:80000]
    if len(text.strip()) < 80:
        raise HTTPException(status_code=400, detail="提取出的模组正文不足，请重新下载或手动上传文档")
    raw_name = Path(req.fileName or "module.txt").name
    slot["manual_text"] = text
    slot["manual_file_name"] = raw_name
    slot["action"] = "manual_upload"
    slot["event"].set()
    return {"ok": True, "fileName": raw_name, "charCount": len(text)}


@app.post("/api/campaigns/{campaign_id}/module-download/upload")
async def module_download_manual_upload(campaign_id: str, file: UploadFile = File(...)):
    slot = _pending_module_downloads.get(campaign_id)
    if not slot:
        raise HTTPException(status_code=404, detail="当前没有等待中的模组下载任务")
    raw_name = Path(file.filename or "module.bin").name
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="上传的文件为空")
    if len(data) > 50 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="模组文件不能超过 50 MB")
    try:
        text = await asyncio.to_thread(extract_module_file_text, data, raw_name, 80000)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"解析模组文件失败：{exc}")
    if len(text.strip()) < 80:
        raise HTTPException(status_code=400, detail="未能从该文件中提取出足够的有效正文（若为纯图片或加密压缩包请先解压/处理）")
    slot["manual_text"] = text
    slot["manual_file_name"] = raw_name
    slot["action"] = "manual_upload"
    slot["event"].set()
    return {"ok": True, "fileName": raw_name, "charCount": len(text)}


@app.put("/api/campaigns/{campaign_id}/directive")
async def update_campaign_directive(campaign_id: str, req: UpdateDirectiveReq):
    """Update this campaign's optional global KP directive at any time."""
    db = campaign_mgr.get_db(campaign_id)
    cur_meta = db.get_meta()
    if cur_meta.get("tutorialMode"):
        raise HTTPException(status_code=400, detail="新手引导模式不可设置或修改全局 KP 指令")
    cleaned = req.kpDirective.strip()[:800]
    meta = db.update_meta({"kpDirective": cleaned})
    await hub.broadcast(campaign_id, "campaign_meta_updated", {"meta": meta})
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=1.5)
    return {"saved": True, "kpDirective": cleaned, "meta": meta}


@app.put("/api/campaigns/{campaign_id}/difficulty")
async def update_campaign_difficulty(campaign_id: str, req: UpdateDifficultyReq):
    """Switch this campaign between 'classic' (Classic CoC 7e) and 'beginner' (Beginner-friendly tension) at any time."""
    db = campaign_mgr.get_db(campaign_id)
    cur_meta = db.get_meta()
    mode = "beginner" if req.difficultyMode == "beginner" else "classic"
    if cur_meta.get("tutorialMode") and mode != "beginner":
        raise HTTPException(status_code=400, detail="新手引导模式已锁定为「新手友好」难度，无法切换")
    meta = db.update_meta({"difficultyMode": mode})
    await hub.broadcast(campaign_id, "campaign_meta_updated", {"meta": meta})
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=1.5)
    return {"saved": True, "difficultyMode": mode, "meta": meta}


class ShelveCampaignReq(BaseModel):
    shelved: bool = True


@app.put("/api/campaigns/{campaign_id}/shelve")
async def shelve_campaign(campaign_id: str, req: ShelveCampaignReq):
    """Shelve or restore a campaign without deleting it; shelved campaigns are hidden from the main list and excluded from anti-repeat deduplication."""
    db = campaign_mgr.get_db(campaign_id)
    meta = db.update_meta({"shelved": bool(req.shelved)})
    await hub.broadcast(campaign_id, "campaign_meta_updated", {"meta": meta})
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=1.5)
    return {"shelved": bool(req.shelved), "meta": meta}


class ArchiveLockReq(BaseModel):
    locked: bool


@app.put("/api/campaigns/{campaign_id}/archive-lock")
async def set_campaign_archive_lock(campaign_id: str, req: ArchiveLockReq):
    """Allow the player (not KP) to lock or reopen post-epilogue chat after a campaign is archived."""
    db = campaign_mgr.get_db(campaign_id)
    meta = db.update_meta({"chatLocked": bool(req.locked)})
    await hub.broadcast(campaign_id, "campaign_meta_updated", {"meta": meta})
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=1.5)
    return {"locked": bool(req.locked), "meta": meta}


@app.get("/api/campaigns")
async def list_campaigns():
    return {"campaigns": campaign_mgr.list_campaigns()}


async def _ensure_opening_briefing(campaign_id: str) -> None:
    if campaign_id in _prequel_inflight or campaign_id in _briefing_inflight:
        return
    _briefing_inflight.add(campaign_id)
    await _broadcast_busy_state(campaign_id)
    try:
        db = campaign_mgr.get_db(campaign_id)
        if db.list_stream_entries():
            return
        meta = db.get_meta()
        divider = {
            "id": f"div-start-{uuid.uuid4().hex[:6]}",
            "type": "system_divider",
            "label": "前传演化已完成 · 守秘人开局简报与车卡引导",
        }
        db.append_stream_entry(divider)
        await hub.broadcast(campaign_id, "stream_entry", {"entry": divider})

        prompt = (
            "请先阅读工作区 `.agents/skills/coc7-kp/SKILL.md` 并调用 `read_kp_memo` 确认本局已归档的前传背景与现状。\n"
            "注意：不要重新演化，也绝对不要剧透暗仓里的任何真相或幕后人物阴谋。\n"
            "现在请直接向刚入局的玩家输出：\n"
            "1. 一段克制平实、有真实年代质感的开局背景简报（时代、地点、气候与把调查员卷入其中的自然契机）；\n"
            "2. 结合本局表层舞台与开局处境，给出简短无剧透的【车卡参考与入局边界】：若本局开局处境对调查员的在场身份前提、随身携带范围或外部联络存在客观限制，务必在车卡前如实说清（导入老卡时说明暂不便随身的大件可先归入「存放他处」），无特殊限制则简略带过；顺带提供若干贴合表层舞台的职业方向软建议（不锁死，亦完全欢迎自由车卡或导入已有 `.xlsx` 车卡）；\n"
            "3. 清晰温和地开始指导玩家车卡（提示可以直接聊想法或让你调用工具掷几组 CoC 7e 属性挑选，系统已备好标准公式表 `investigator.xlsx`）。"
        )
        await _run_kp_turn(campaign_id, prompt, scene_tag=meta.get("title", "开局简报"))
    finally:
        _briefing_inflight.discard(campaign_id)
        await _broadcast_busy_state(campaign_id)


@app.get("/api/campaigns/{campaign_id}")
async def get_campaign(campaign_id: str):
    try:
        snap = campaign_mgr.get_campaign_snapshot(campaign_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到该跑团存档")
    is_api_mode = getattr(acp_mgr, "engine_mode", "acp") == "openai_api"
    handle = (
        acp_mgr.openai_engine.sessions.get(campaign_id)
        if is_api_mode
        else acp_mgr.sessions.get(campaign_id)
    )
    default_ctx_size = acp_mgr.openai_engine.max_context_tokens if is_api_mode else 1048576
    snap["models"] = {
        "availableModels": getattr(handle, "available_models", []) if handle else [],
        "currentModelId": (
            getattr(handle, "current_model_id", "") or getattr(handle, "model_id", "")
            if handle
            else (acp_mgr.openai_engine.model if is_api_mode else "")
        ),
    }
    snap["usage"] = {
        "used": handle.context_used if handle else 0,
        "size": handle.context_size if handle else default_ctx_size,
    }
    snap["undoStatus"] = _public_undo_status(campaign_id, campaign_mgr.get_db(campaign_id))
    meta_obj = snap.get("meta") or {}
    rid = str(meta_obj.get("rulesetId") or BUILTIN_COC7E_ID)
    rs_manifest = ruleset_mgr.get_manifest(rid, snapshot=snap.get("rulesetSnapshot"))
    if rs_manifest:
        snap["rulesetManifest"] = rs_manifest
    pending_dl = _pending_module_downloads.get(campaign_id)
    if pending_dl and pending_dl.get("prompt"):
        snap["pendingDownload"] = pending_dl["prompt"]
    if snap["meta"].get("status") == "chargen" and not snap["entries"]:
        asyncio.create_task(_ensure_opening_briefing(campaign_id))
    snap["busyState"] = _get_campaign_busy_state(campaign_id)
    snap["prequelStatus"] = _build_prequel_status(campaign_id, campaign_mgr.get_db(campaign_id))
    return snap


@app.post("/api/campaigns/{campaign_id}/ensure-briefing")
async def trigger_opening_briefing(campaign_id: str):
    await _ensure_opening_briefing(campaign_id)
    return {"ok": True}


@app.post("/api/campaigns/{campaign_id}/compact")
async def compact_campaign_context(campaign_id: str):
    """Manually trigger 3-step lossless CoC context compaction."""
    return await _run_lossless_compaction(campaign_id, reason="manual")


_TEMP_DOWNLOAD_EXTS = {".crdownload", ".part", ".tmp", ".download", ".opdownload"}


def _detect_user_downloads_dir() -> Path | None:
    """Locate the user's Downloads folder as a secondary fallback when running outside Tauri desktop."""
    candidates: list[Path] = []
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")
                if val:
                    candidates.append(Path(str(val)))
        except Exception:
            pass
    candidates.append(Path.home() / "Downloads")
    for p in candidates:
        if p.is_dir():
            return p
    return None


def _snapshot_downloads(dl_dir: Path | None) -> dict[str, tuple[float, int]]:
    snap: dict[str, tuple[float, int]] = {}
    if not dl_dir or not dl_dir.is_dir():
        return snap
    try:
        for p in dl_dir.iterdir():
            if p.is_file():
                st = p.stat()
                snap[p.name] = (st.st_mtime, st.st_size)
    except Exception:
        pass
    return snap


async def _acquire_cnmods_module_with_browser_wait(
    campaign_id: str,
    cdir: Path,
    exclude_titles: set[str],
    proxy_url: str | None,
    specific_key_id: int | None,
    preference_hint: str,
) -> dict[str, Any]:
    """Fetch a CNMods CoC module; if the host requires browser download (e.g. Lanzou), pop up download window and wait."""
    excl = set(exclude_titles)
    dl_staging = cdir / ".internal" / "dl_staging"
    done_marker = dl_staging / "_download_done.json"
    user_dl_dir = _detect_user_downloads_dir()

    while True:
        fetched = await asyncio.to_thread(
            sample_cnmods_coc_module_live,
            exclude_titles=excl,
            proxy_url=proxy_url,
            specific_key_id=specific_key_id,
            preference_hint=preference_hint,
        )
        if not fetched.get("ok"):
            raise RuntimeError(str(fetched.get("error") or "未能从魔都 TRPG 获取 CoC 模组。"))

        if fetched.get("status") == "ready" and fetched.get("module"):
            return fetched["module"]

        mod_meta = fetched.get("module_meta") or {}
        if mod_meta.get("internalKey"):
            excl.add(str(mod_meta["internalKey"]))
        if mod_meta.get("title"):
            excl.add(str(mod_meta["title"]))

        # Reset dedicated staging folder for Tauri on_download
        if dl_staging.exists():
            shutil.rmtree(dl_staging, ignore_errors=True)
        dl_staging.mkdir(parents=True, exist_ok=True)
        baseline_dl = _snapshot_downloads(user_dl_dir)
        stable_candidate: dict[str, int] = {}

        prompt_payload = {
            "campaignId": campaign_id,
            "keyId": mod_meta.get("keyId"),
            "title": mod_meta.get("title") or "魔都 CoC 模组",
            "article": mod_meta.get("article") or "",
            "url": mod_meta.get("url") or "",
            "hostKind": mod_meta.get("hostKind") or "other",
            "targetDir": str(dl_staging),
            "allowReroll": specific_key_id is None,
        }
        ev = asyncio.Event()
        slot: dict[str, Any] = {
            "event": ev,
            "action": None,
            "manual_text": None,
            "manual_file_name": None,
            "module_meta": mod_meta,
            "prompt": prompt_payload,
        }
        _pending_module_downloads[campaign_id] = slot

        await hub.broadcast(campaign_id, "prequel_download_needed", prompt_payload)

        deadline = time.time() + 600.0  # up to 10 minutes
        try:
            while time.time() < deadline:
                # 1. Check explicit UI action (manual upload / reroll / cancel)
                if ev.is_set():
                    ev.clear()
                    act = slot.get("action")
                    if act == "cancel":
                        raise PrequelCancelledError("已取消本次魔都模组下载开团。")
                    if act == "reroll" and specific_key_id is None:
                        break  # outer loop draws another unplayed CNMods CoC module
                    if act == "manual_upload" and slot.get("manual_text"):
                        text = str(slot["manual_text"])
                        fname = str(slot.get("manual_file_name") or "module")
                        await hub.broadcast(
                            campaign_id,
                            "prequel_download_resolved",
                            {"title": mod_meta.get("title") or fname, "fileName": fname, "charCount": len(text)},
                        )
                        return {
                            "title": mod_meta.get("title") or Path(fname).stem,
                            "internalKey": mod_meta.get("internalKey") or f"mod:cnmods:{mod_meta.get('keyId')}",
                            "source": mod_meta.get("source") or "魔都 TRPG (cnmods.net)",
                            "url": mod_meta.get("url") or "",
                            "text": text,
                            "charCount": len(text),
                            "fileName": fname,
                        }

                # 2. Check Tauri popup on_download completion marker (primary path!)
                captured_path: Path | None = None
                if done_marker.is_file():
                    try:
                        marker_data = json.loads(done_marker.read_text(encoding="utf-8"))
                        p = Path(str(marker_data.get("path") or ""))
                        if p.is_file() and p.stat().st_size > 0:
                            captured_path = p
                        done_marker.unlink(missing_ok=True)
                    except Exception:
                        pass

                # 3. Fallback: scan OS Downloads dir for newly completed file (web mode or external browser)
                if captured_path is None and user_dl_dir and user_dl_dir.is_dir():
                    try:
                        for p in user_dl_dir.iterdir():
                            if not p.is_file():
                                continue
                            ext = p.suffix.lower()
                            if ext in _TEMP_DOWNLOAD_EXTS:
                                continue
                            if ext not in SUPPORTED_MODULE_EXTENSIONS:
                                continue
                            st = p.stat()
                            if st.st_size <= 0 or st.st_size > 50 * 1024 * 1024:
                                continue
                            prev = baseline_dl.get(p.name)
                            if prev is not None and st.st_mtime <= prev[0] and st.st_size == prev[1]:
                                continue
                            # Wait for file size to stabilize across 2 consecutive ticks
                            if stable_candidate.get(p.name) == st.st_size:
                                captured_path = p
                                baseline_dl[p.name] = (st.st_mtime, st.st_size)
                                break
                            stable_candidate[p.name] = st.st_size
                    except Exception:
                        pass

                if captured_path is not None:
                    fname = captured_path.name
                    try:
                        raw_bytes = captured_path.read_bytes()
                        text = await asyncio.to_thread(extract_module_file_text, raw_bytes, fname, 80000)
                        if len(text.strip()) < 80:
                            raise RuntimeError("未能从下载的文件中提取出足够正文（可能为纯图片扫描件），请解压或手动选择文档文件。")
                        await hub.broadcast(
                            campaign_id,
                            "prequel_download_resolved",
                            {"title": mod_meta.get("title") or Path(fname).stem, "fileName": fname, "charCount": len(text)},
                        )
                        return {
                            "title": mod_meta.get("title") or Path(fname).stem,
                            "internalKey": mod_meta.get("internalKey") or f"mod:cnmods:{mod_meta.get('keyId')}",
                            "source": mod_meta.get("source") or "魔都 TRPG (cnmods.net)",
                            "url": mod_meta.get("url") or "",
                            "text": text,
                            "charCount": len(text),
                            "fileName": fname,
                        }
                    except Exception as exc:
                        await hub.broadcast(
                            campaign_id,
                            "prequel_download_error",
                            {"message": f"已捕获文件「{fname}」，但解析失败：{exc}"},
                        )

                try:
                    await asyncio.wait_for(ev.wait(), timeout=0.8)
                except asyncio.TimeoutError:
                    pass
            else:
                raise RuntimeError("等待浏览器下载模组超时（超过 10 分钟），请重试。")
        finally:
            _pending_module_downloads.pop(campaign_id, None)
            if dl_staging.exists():
                shutil.rmtree(dl_staging, ignore_errors=True)


async def _run_prequel_background(
    campaign_id: str,
    preference: str,
    use_real_event_search: bool,
    kp_model: str = "",
    kp_thought_level: str = "",
    npc_model_tier: str = "inherit",
    campaign_scope: str = "standard",
    archive_region: str = "any",
    use_scifi_sparks: bool = False,
    kp_directive: str = "",
    module_origin: str = "original",
    module_mode: str = "reskin",
    cnmods_key_id: int | None = None,
    resume: bool = False,
) -> None:
    _prequel_inflight.add(campaign_id)
    cur_task = asyncio.current_task()
    if cur_task is not None:
        _prequel_tasks[campaign_id] = cur_task
    _prequel_live_status[campaign_id] = {
        "startedAt": time.time(),
        "currentAction": "正在恢复前传演化，检查已保存进度…" if resume else "正在启动前传推演环境…",
        "recentSteps": [],
    }
    try:
        campaign_mgr.get_db(campaign_id).set_kv("prequel_error", None)
    except Exception:
        pass
    await _broadcast_busy_state(campaign_id)
    await _record_prequel_activity(
        campaign_id,
        "正在恢复前传演化，检查已保存进度…" if resume else "正在启动前传推演环境…",
    )
    try:
        db = campaign_mgr.get_db(campaign_id)
        cdir = campaign_mgr.campaign_dir(campaign_id)
        meta = db.get_meta()
        rs_id = str(meta.get("rulesetId") or BUILTIN_COC7E_ID)
        rs_era_id = str(meta.get("rulesetEraId") or "")
        rs_snap = db.get_kv("ruleset_snapshot", None)
        tutorial_mode = bool(meta.get("tutorialMode"))
        origin = (
            module_origin
            if module_origin in {"original", "upload", "online_free", "cnmods", "ruleset_bundled", "ruleset_remote", "tutorial"}
            else "original"
        )
        rs_manifest_active = ruleset_mgr.get_manifest(rs_id, snapshot=rs_snap)
        ms_cfg = rs_manifest_active.get("moduleSources") or {}
        force_world_adapt_core = bool(ms_cfg.get("forceWorldAdaptCoreSources")) and origin in {
            "cnmods",
            "online_free",
        }
        m_mode = (
            "reskin"
            if force_world_adapt_core
            else (module_mode if module_mode in {"faithful", "reskin", "evolve"} else "reskin")
        )

        # FAST TUTORIAL MODE BOOT: skip random prequel evolution & full-screen worldgen loader — stream opening directly into chat!
        if tutorial_mode:
            track_id = str(meta.get("tutorialTrackId") or "")
            rs_manifest = ruleset_mgr.get_manifest(rs_id, snapshot=rs_snap)
            chosen_track = resolve_tutorial_track(rs_manifest, track_id) or {}
            is_preset_track = str(chosen_track.get("chargenMode") or "guided") == "preset"

            if is_preset_track:
                meta = db.update_meta(
                    {
                        "status": "active",
                        "difficultyMode": "beginner",
                        "inGameTime": "专项演练进行中",
                    }
                )
            else:
                meta = db.update_meta({"status": "chargen", "difficultyMode": "beginner"})

            await hub.broadcast(
                campaign_id,
                "focus",
                {
                    "text": (
                        "教学守秘人正在布置专项演练舞台…"
                        if is_preset_track
                        else "教学守秘人正在准备引导开场白…"
                    )
                },
            )
            fresh_handle = await _ensure_campaign_session(campaign_id)
            if kp_model:
                try:
                    await acp_mgr.set_config_option(campaign_id, "model", kp_model)
                except Exception:
                    pass
            if kp_thought_level:
                try:
                    await acp_mgr.set_config_option(campaign_id, "thought_level", kp_thought_level)
                except Exception:
                    pass
            fresh_handle.is_fresh_session = False

            tut_overlay = ruleset_mgr.compile_prompt_overlay(
                rs_id,
                snapshot=rs_snap,
                era_id=rs_era_id,
                tutorial_mode=True,
                tutorial_track_id=track_id,
                phase="play" if is_preset_track else "chargen",
            )
            if is_preset_track:
                briefing_prompt = (
                    "请先阅读工作区 `.agents/skills/coc7-kp/SKILL.md`，并调用 `get_investigator_sheet` 查看系统已为玩家落盘好的预设教学角色卡。\n\n"
                    f"{tut_overlay}\n\n"
                    "现在请作为友善耐心的教学守秘人，直接发出**专项演练开场白 + 第 1 关演练引导**：\n"
                    "1. 先调用 `register_core_npc` 登记本演练的核心指导 NPC（含清晰 `voice_profile` 与初始第一人称记忆）、调用 `set_scene_presence` 将其设为在场，并同步 `update_character_board` 与 `update_map_board`；\n"
                    "2. **凡该 NPC 开口说话，务必调用 `emit_npc_speech` 发送独立头像气泡**（不要把 NPC 对白混在 KP 旁白里）；\n"
                    "3. 简明介绍系统已自动备好的预设角色卡（无需重复车卡，告知玩家随时可在右侧面板查看属性与工具），生动铺开演练舞台并直接进入第 1 个实操环节（每个规则概念只精讲一次）；\n"
                    "4. 严禁剧透暗仓后续关卡。"
                )
            else:
                briefing_prompt = (
                    "请先阅读工作区 `.agents/skills/coc7-kp/SKILL.md`。\n\n"
                    f"{tut_overlay}\n\n"
                    "现在请作为友善耐心的教学守秘人，向首次体验本规则的新手玩家发出**引导开场白 + 分步车卡第 1 步**：\n"
                    "1. 用简洁温暖的语气介绍本教学短团的舞台与目标（告知本局已锁定为教学新手模式、禁止导入外部表格、每个规则概念出现时只会精讲一次）；\n"
                    "2. 不要一次性把所有属性和技能全甩出来，只推进**车卡第 1 步**（例如请玩家挑选身份/职业，扩展规则包先介绍可选种族与职业特色），并给出清晰易选的推荐选项；\n"
                    "3. 进入正式第一幕后，务必为剧本中的具名 NPC 调用 `register_core_npc` + `set_scene_presence`，并用 `emit_npc_speech` 让他们拥有独立头像对话气泡；\n"
                    "4. 严禁剧透暗仓真相。"
                )

            stream_id = f"kp-tut-brief-{uuid.uuid4().hex[:8]}"
            ts_label = "专项演练" if is_preset_track else "新手引导"
            await hub.broadcast(campaign_id, "kp_stream_start", {"id": stream_id, "timestamp": ts_label})
            briefing_text = await acp_mgr.send_prompt(
                fresh_handle, briefing_prompt, suppress_stream=False, timeout=300
            )
            cleaned_brief = sanitize_leaked_thought_text(briefing_text or "").strip()
            meta = db.get_meta()
            brief_entry = {
                "id": stream_id,
                "type": "kp_narration",
                "timestamp": ts_label,
                "sceneTag": meta.get("title", "新手引导"),
                "content": cleaned_brief
                or (
                    "欢迎进入专项教学演练！预设角色卡已为你准备就绪，我们直接进入第一关实操。"
                    if is_preset_track
                    else "欢迎进入新手引导模式！接下来我会一步步带你完成车卡，并在实战中逐项讲解核心规则。我们先从你的角色身份开始吧！"
                ),
            }
            db.append_stream_entry(brief_entry)
            await hub.broadcast(campaign_id, "kp_stream_end", {"id": stream_id, "entry": brief_entry})
            await hub.broadcast(campaign_id, "focus", {"text": None})
            await hub.broadcast(campaign_id, "campaign_meta_updated", {"meta": meta})
            inv_now = db.get_kv("investigator_sheet", None)
            if inv_now:
                await hub.broadcast(campaign_id, "sheet_updated", {"investigator": inv_now})
            await hub.broadcast(
                campaign_id,
                "prequel_complete",
                {
                    "meta": meta,
                    "entries": [brief_entry],
                    "investigator": inv_now,
                    "silentToast": True,
                    "models": {
                        "availableModels": fresh_handle.available_models,
                        "currentModelId": fresh_handle.current_model_id,
                    },
                },
            )
            sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=0.0)
            return

        # If drawing from CNMods (魔都 TRPG, CoC-only) or zero-key overseas free CoC pool
        src_mod_path = cdir / ".internal" / "source_module.md"
        if origin == "cnmods" and not (resume and src_mod_path.exists()):
            await _record_prequel_activity(campaign_id, "正在获取参考模组文件…")
            hist = read_structured_history(campaign_mgr.history_file, exclude_campaign_id=campaign_id)
            excl = set(hist.get("avoid_dimensions", {}).get("used_spark_titles") or [])
            proxy = resolve_archive_proxy(campaign_mgr.history_file)
            mod = await _acquire_cnmods_module_with_browser_wait(
                campaign_id=campaign_id,
                cdir=cdir,
                exclude_titles=excl,
                proxy_url=proxy,
                specific_key_id=cnmods_key_id,
                preference_hint=preference,
            )
            header = f"# {mod['title']}\n\n- 来源：{mod.get('source', '')}\n\n---\n\n"
            src_mod_path.write_text(
                header + str(mod.get("text") or "").strip() + "\n",
                encoding="utf-8",
            )
            db.update_meta(
                {
                    "sourceModuleTitle": str(mod.get("title") or ""),
                    "sourceModuleKey": str(mod.get("internalKey") or mod.get("title") or ""),
                }
            )
        elif origin == "online_free" and not (resume and src_mod_path.exists()):
            await _record_prequel_activity(campaign_id, "正在从在线免费模组池抽取参考模组…")
            hist = read_structured_history(campaign_mgr.history_file, exclude_campaign_id=campaign_id)
            excl = set(hist.get("avoid_dimensions", {}).get("used_spark_titles") or [])
            proxy = resolve_archive_proxy(campaign_mgr.history_file)
            fetched = await asyncio.to_thread(
                sample_free_coc_module_live,
                mode=m_mode,
                exclude_titles=excl,
                proxy_url=proxy,
            )
            if not fetched.get("ok") or not fetched.get("module"):
                raise RuntimeError(str(fetched.get("error") or "无法从在线免费模组库抽取模组，请检查网络或改用本地导入。"))
            mod = fetched["module"]
            header = f"# {mod['title']}\n\n- 来源：{mod.get('source', '')}\n\n---\n\n"
            src_mod_path.write_text(
                header + str(mod.get("text") or "").strip() + "\n",
                encoding="utf-8",
            )
            db.update_meta(
                {
                    "sourceModuleTitle": str(mod.get("title") or ""),
                    "sourceModuleKey": str(mod.get("internalKey") or mod.get("title") or ""),
                }
            )

        existing_has_memo = bool(str(db.get_kv("kp_memo", "") or "").strip())
        existing_has_truth = bool(str(db.get_kv("truth_archive", "") or "").strip())
        existing_npcs = len(db.list_core_npcs())
        existing_npc_turns = int(db.count_npc_turns())
        skip_session1 = bool(resume and existing_has_memo and existing_has_truth)
        has_saved_prequel_progress = (
            existing_npcs > 0 or existing_npc_turns > 0 or existing_has_memo or existing_has_truth
        )

        clean_directive = (kp_directive or "").strip()
        handle = None
        if not skip_session1:
            await _record_prequel_activity(
                campaign_id,
                "正在连接守秘人引擎并准备静默推演…"
                if not resume
                else "正在重新连接守秘人引擎，续接未完成的前传推演…",
            )
            handle = await _ensure_campaign_session(campaign_id)
            # Apply user's selected KP model and thinking level BEFORE prequel evolution starts!
            if kp_model:
                try:
                    await acp_mgr.set_config_option(campaign_id, "model", kp_model)
                except Exception:
                    pass
            if kp_thought_level:
                try:
                    await acp_mgr.set_config_option(campaign_id, "thought_level", kp_thought_level)
                except Exception:
                    pass

        scope = campaign_scope if campaign_scope in {"short", "standard", "long"} else "standard"
        scope_map = {
            "short": (
                "【战役体量：紧凑短团（目标约 30~60 轮 / 1~2 小时一次跑完）】"
                "构筑 1 处相对封闭的核心舞台（如单栋老宅、夜班列车、孤岛灯塔或单一小站点）、"
                "登记 **2~3 名** 核心角色、1 层清晰的核心真相、线索链紧凑（不超过 2 跳即可触及核心），"
                "并设定一个自然的现实时间窗（如次日拂晓首班船/封路解除）以自然聚拢节奏。"
            ),
            "standard": (
                "【战役体量：标准中团（目标约 80~150 轮）】"
                "构筑 3~4 处互相关联的地点、登记 **3~4 名** 各有隐衷、关系交错且难以单靠说教化解分歧的核心角色，"
                "铺设 1~2 天的自然演化窗口，兼顾实地调查、多方交涉与暗线摩擦。"
            ),
            "long": (
                "【战役体量：长篇沙盒（目标 200+ 轮多日调查）】"
                "构筑 5 处以上互相关联的地点与外围据点、登记 **5~6 名** 分属不同阵营与隐衷的核心角色，"
                "支持多日跨天时钟推进、多波次延迟失真情报与更深层的势力暗线交织。"
            ),
        }
        scope_clause = scope_map[scope]

        effective_region = archive_region if archive_region in {"any", "random", "us", "eu", "cn"} else "any"
        if use_real_event_search and effective_region == "random":
            effective_region = pick_random_region_avoiding_recent(campaign_mgr.history_file)
            db.update_meta({"archiveRegion": effective_region})

        region_labels = {
            "us": "美国（请直接使用原生 `search_web` 检索对应年代的美国地方风貌、行业制度与生活细节）",
            "eu": "欧洲（请直接使用原生 `search_web` 检索对应年代的欧洲地方风貌、行业制度与生活细节）",
            "cn": "中国（请直接使用原生 `search_web` 检索对应年代的中国地方风貌、行业制度与生活细节）",
            "any": "不限地域（请按本局构思的年代地域直接使用原生 `search_web` 补齐风貌与生活细节）",
        }

        if use_real_event_search:
            real_clause = (
                f"玩家已开启【联网时代核对】 · 地域倾向：{region_labels[effective_region]}。\n"
                "  - **先立核心构思，再用 `search_web` 核对时代背景**：请先确定本局核心反常与人间处境（若开启盲盒，先抽盲盒定核），再自由拟定检索词直接调用原生 `search_web`，保持克制（约 2~4 次检索即收手）；\n"
                "  - **不套用真实事件脉络，仅供核对时代特征与可能出现的人物所用**：联网资料仅用于核实该年代地域的制度风物、地貌气候、交通通讯与可能出现的职业/人物身份，底层必须独立构筑**不可归约的克苏鲁超自然核心**（剥除全部凡人作为后依然客观运作，通过日常常识无法自洽的微弱裂缝逐步显影，触及核心必伴随真实理智冲击 SC）。"
            )
        else:
            real_clause = (
                "本次不强求真实历史档案，请完全原创一个具体、有颗粒感的时代与生活切面，"
                "同样严格遵循双层咬合真相：第一层是合乎时代处境的人间张力与现实逻辑，第二层藏着不可归约的克苏鲁超自然核心与理智代价。"
            )

        pref_clause = f"玩家给出的方向偏好：「{preference}」" if preference else "玩家未指定偏好，请自由构思。"
        clean_directive = str(kp_directive or "").strip()
        directive_clause = (
            f"【玩家本局全局 KP 指令（创世与后续全团均须严格贯彻，勿向玩家复述原文）】：{clean_directive}"
            if clean_directive
            else ""
        )
        directive_line = f"- {directive_clause}\n" if directive_clause else ""

        random_seed_line = ""
        pre_drawn_sparks: list[dict[str, Any]] = []
        if use_scifi_sparks and not (origin != "original" and m_mode == "faithful"):
            spark_merge_rule = (
                "本局为长篇沙盒：默认择定 1 枚核心种子，仅当其中 2 枚底层逻辑天然互补、兼容性极高时才可审慎融合（没有合适组合绝不硬缝）"
                if scope == "long"
                else "本局最多只择定 1 枚最凝练的核心种子（绝不硬凑多枚不搭的异常机制）"
            )
            if not skip_session1 and not has_saved_prequel_progress:
                existing_sparks_kv = db.get_kv("scifi_sparks_used")
                if (
                    isinstance(existing_sparks_kv, dict)
                    and existing_sparks_kv.get("called")
                    and (existing_sparks_kv.get("sparks") or [])
                ):
                    pre_drawn_sparks = list(existing_sparks_kv.get("sparks") or [])
                else:
                    await _record_prequel_activity(campaign_id, "正在预抽奇思灵感盲盒，提炼核心机制种子…")
                    try:
                        hist_for_sparks = read_structured_history(
                            campaign_mgr.history_file,
                            exclude_campaign_id=campaign_id,
                        )
                        exclude_spark_titles = set(
                            hist_for_sparks.get("avoid_dimensions", {}).get("used_spark_titles") or []
                        )
                        recent_recs = hist_for_sparks.get("structured_records") or []
                        last_spark_titles = (
                            list(recent_recs[-1].get("sparkTitles") or []) if recent_recs else []
                        )
                        proxy_seed = resolve_archive_proxy(campaign_mgr.history_file)
                        pre_res = await asyncio.to_thread(
                            sample_scifi_sparks_live,
                            count=6,
                            topic_hint="",
                            exclude_titles=exclude_spark_titles,
                            proxy_url=proxy_seed,
                            recent_spark_titles=last_spark_titles,
                        )
                        drawn_list = list((pre_res or {}).get("sparks") or [])
                        if drawn_list:
                            pre_drawn_sparks = drawn_list
                            db.set_kv(
                                "scifi_sparks_used",
                                {
                                    "called": True,
                                    "requestedCount": pre_res.get("requestedCount"),
                                    "splitSummary": pre_res.get("splitSummary"),
                                    "sparks": pre_drawn_sparks,
                                },
                            )
                    except Exception:
                        pre_drawn_sparks = []

            if pre_drawn_sparks:
                formatted_sparks = "\n\n".join(
                    f"【{s.get('title') or f'灵感种子 #{idx}'}】\n{str(s.get('plot') or '').strip()}"
                    for idx, s in enumerate(pre_drawn_sparks, 1)
                    if str(s.get("plot") or "").strip()
                )
                spark_clause = (
                    "玩家已开启【奇思脑洞盲盒】，系统已为你预先抽好本次 6 枚灵感种子并自动落盘（**无需再调用 `sample_scifi_sparks`**）。\n"
                    f"  - **先定核、再反推全局**：请将下方盲盒作为本局构思的**第一起点**，{spark_merge_rule}（多抽仅用于扩大挑选面，严禁硬塞多篇）；\n"
                    "  - **严守「剥壳不剥核」原则**：\n"
                    "    * **剥壳**：彻底剥去原故事的地球人名、现代收容/机构组织、未来科技或太空皮肤，绝不照搬表层外壳；\n"
                    "    * **不剥核**：**必须深度保留并完整转译所选种子最核心的反直觉法则、关键反转、因果/认知悖论或两难困境结构**，让它真正成为本局不可归约的超自然骨架与破案关键机制，再围绕该核心机制逆向搭建最贴合所选世界观的舞台、人物关系与人间张力（绝不沦为无关紧要的背景点缀；仅当全部种子均实在不契合时才可全部舍弃、独立构思）；\n"
                    "    * **去说明书化与二阶真相**：严禁让任何单个 NPC 或单份笔记直接掌握这套法则的全貌；局中各方各自只握有残缺经验或偏差归因，把种子最核心的深层反转或隐藏代价留作须经实测/交锋方能撞破的「二阶真相」。\n"
                    f"【本次预抽奇思盲盒种子】\n{formatted_sparks}"
                )
            else:
                spark_clause = (
                    f"玩家已开启【奇思脑洞盲盒】：请优先调用 `sample_scifi_sparks(count=6, topic_hint=...)`（`count` 1~6 由你决定，后端已按局单池抽取并统一去壳整理，**本局仅可调用 1 次**）。"
                    f"多抽仅用于扩大挑选面，严禁把多篇强行全塞进同一局；{spark_merge_rule}，严守「剥壳不剥核」——彻底剥去原故事外壳、组织名称与人名，同时深度保留并完整转译所选种子最核心的反直觉法则、关键反转或困境结构，再围绕它逆向搭建舞台与人间张力（且严守去说明书化：无任何单个角色或残本握有机制全貌，核心反转留作玩家实测/交锋撞破的二阶真相；若均不契合可直接全部舍弃）。"
                )
        elif origin == "original" and not skip_session1:
            proxy_seed = resolve_archive_proxy(campaign_mgr.history_file)
            seed_res = await asyncio.to_thread(
                sample_random_entropy_seeds,
                count=3,
                proxy_url=proxy_seed,
            )
            seeds = seed_res.get("seeds") or []
            if seeds:
                seed_str = "、".join(f"「{s}」" for s in seeds)
                random_seed_line = f"- 随机意象词条：{seed_str}（请从中任选 1~2 枚触发联想）\n"
                pref_prio = "（以玩家偏好为最高优先，随机词条仅作微调启发）" if preference else ""
                spark_clause = (
                    f"本局未开启脑洞盲盒，请勿调用 `sample_scifi_sparks`。为打破构思惯性，系统已为你随机抽取 3 枚无关现实词条作为起跳意象：{seed_str}。"
                    f"请从中任选 1~2 枚触发意料之外的联想切入点，自然编织进本局的舞台、物什或核心反常之中{pref_prio}。"
                )
            else:
                spark_clause = "本局未开启奇思脑洞盲盒，请勿调用 `sample_scifi_sparks`。"
        else:
            spark_clause = "本局未开启奇思脑洞盲盒，请勿调用 `sample_scifi_sparks`。"

        # Session #1 (disposable prequel session) — branches cleanly for Original vs 3 Module Modes
        if origin != "original" and m_mode == "faithful":
            prequel_prompt = (
                "请先阅读工作区 `.agents/skills/coc7-kp/SKILL.md`。\n\n"
                "现在开始【已有模组 · 原汁原味模式建档】（本次前传会话用完即抛弃，所有成果必须完整落盘至工具数据库，**无需输出面向玩家的开局简报正文**）：\n"
                f"- {pref_clause}\n"
                f"{directive_line}"
                "- **严格遵守「原汁原味」原则**：\n"
                "  1. 先调用 `read_source_module(offset=0, limit=8000)` 通读本局暗仓参考模组全文（若 `hasMore=True`，请按 `nextOffset` 分段读完）；\n"
                "  2. 除了自然翻译/本地化为地道中文、并将数值/技能检定无缝适配为 CoC 7e 规则外，**严禁改动原模组的时代、地点、人名、核心真相、事件链与人物立场**；\n"
                "  3. **无需跑蝴蝶效应式前传改写**（不要调用 `consult_core_npc(..., mode='prequel')` 篡改原剧本开局状态），直接调用 `register_core_npc` 忠实登记原模组中的核心人物档案、贴合其身份年代的 `voice_profile` 与开局初始第一人称记忆/计划；\n"
                "  4. 若原模组带有开局即应交给玩家的公开背景文档/信件，可在正式开演后再发，或先将原模组完整脉络、关键场景细节、全部线索与双层真相写入 `update_kp_memo(memo_markdown=..., truth_archive_markdown=...)`（正篇带团时若需核对细枝末节，可随时再调用 `read_source_module` 回查原稿）；\n"
                "  5. 调用 `update_campaign_meta(...)` 填好中文译名标题、原模组时代、地点、起始游戏时间、天气、贴合原模组时代地域的 `dialogue_style`，并将 `status` 设为 `'chargen'`；调用 `append_play_history(...)` 记录本局摘要以防未来重复抽取。\n"
                "全部落盘完成后，只回复“前传归档完成”即可。"
            )
        elif origin != "original" and m_mode == "reskin":
            use_cross_world_reskin = (rs_id != BUILTIN_COC7E_ID) and (
                force_world_adapt_core or origin in {"cnmods", "online_free"}
            )
            if use_cross_world_reskin:
                rs_display_name = str(rs_manifest_active.get("name") or rs_id)
                custom_adapt_prompt = str(ms_cfg.get("worldAdaptPrompt") or "").strip()
                custom_adapt_line = f"   - **本规则包专属转译守则**：{custom_adapt_prompt}\n" if custom_adapt_prompt else ""
                prequel_prompt = (
                    "请先阅读工作区 `.agents/skills/coc7-kp/SKILL.md`。\n\n"
                    f"现在开始【已有模组 · 强制跨世界观重铸模式建档（目标规则包：{rs_display_name}）】（本次前传会话用完即抛弃，所有成果必须完整落盘至工具数据库，**无需输出面向玩家的开局简报正文**）：\n"
                    f"- {pref_clause}\n"
                    f"{directive_line}"
                    f"- {real_clause}\n"
                    f"- {spark_clause}\n"
                    "请按以下流程保留原模组核心诡计骨架，并彻底重铸为当前规则包世界观：\n"
                    "1. 调用 `read_play_history()` 检查避重记录，并调用 `read_source_module(offset=0, limit=8000)`（若 `hasMore=True` 分段读完）吃透参考模组的核心谜题骨架、线索链、时间压力、人物张力与异常机制。\n"
                    f"2. **强制跨世界观彻底重铸（严禁残留原地球/人类设定）**：\n"
                    "   - **保诡计骨架，彻底换骨**：完整保留原模组的核心推理诡计、真相因果链与线索闭环，但必须将原模组中的一切**人类身份、地球国家与地名、现实年代、地球宗教、热兵器枪械、现代电子通讯、地球货币与现实专有名词**彻底剥离，全部重铸为当前规则包及所选时代背景下天然自洽的本土种族、地理、组织、行业、工艺/魔法与社会肌理；\n"
                    "   - **功能等价抽象转译（严禁生硬贴皮）**：切忌仅把人类姓名机械改成奇幻名。若原模组核心机制依赖现代手机、监控录像、热兵器或现实教派等载体，请抽离其底层信息传递/物理约束功能，改写为当前规则包世界观下顺理成章的等价造物、法术/机关或生态机制；\n"
                    "   - **规则与数值全面对齐**：所有核心角色、生物/异象、法术、道具、技能检定与理智威胁必须对齐当前规则包的知识库与规则（不确定时主动调用 `query_ruleset_kb` 或 `search_ruleset_wiki` 核实，禁止凭记忆瞎编）；\n"
                    f"{custom_adapt_line}"
                    "3. **按原剧本实际的重要 NPC 建档（不固定人数，无需前传碰撞）**：**不要调用 `consult_core_npc(..., mode='prequel')`** 篡改原模组开局与诡计链，也**不要为了凑固定人数强行增删角色**；请严格依据原模组实际的重要/核心 NPC 数量（多则多建、少则少建），逐一调用 `register_core_npc` 登记重铸后的核心角色档案、贴合本世界观的专属 `voice_profile` 与初始第一人称记忆（次要路人不必登记为独立核心角色，保持原模组核心冲突清晰、不破坏原谜题结构）。\n"
                    "4. 调用 `update_kp_memo(memo_markdown=..., truth_archive_markdown=...)` 完整落盘重铸后的双层真相、线索链与开局现状（**严禁在备忘录、真相档案或人物记忆中残留原地球模组的原人名、原地名或“改编自某模组”字样**）；调用 `update_campaign_meta(...)` 填好全新标题、本规则包时代、地点、起始游戏时间、天气、贴合本世界观的 `dialogue_style`，并将 `status` 设为 `'chargen'`；调用 `append_play_history(...)` 记录避重标签。\n"
                    "全部落盘完成后，只回复“前传归档完成”即可。"
                )
            else:
                prequel_prompt = (
                    "请先阅读工作区 `.agents/skills/coc7-kp/SKILL.md`。\n\n"
                    "现在开始【已有模组 · 换貌微调模式建档】（本次前传会话用完即抛弃，所有成果必须完整落盘至工具数据库，**无需输出面向玩家的开局简报正文**）：\n"
                    f"- {pref_clause}\n"
                    f"{directive_line}"
                    f"- {real_clause}\n"
                    f"- {spark_clause}\n"
                    "请按以下流程完成换貌重构并落盘：\n"
                    "1. 调用 `read_play_history()` 检查避重记录，并调用 `read_source_module(offset=0, limit=8000)`（若 `hasMore=True` 分段读完）吃透参考模组的核心谜题骨架、线索链、人物张力与超自然核心。\n"
                    "2. **保留原模组的核心诡计骨架与真相机制，彻底更换时代、地点、人名与外壳面貌**，并按需联网核对新年代的时代特征与人物身份：\n"
                    "   - **硬性文化肌理对齐原则（严禁生搬硬套）**：新选的时代、地域、宗教信仰、行业制度与社会肌理必须与原模组骨架**天然严丝合缝**；若原模组具有强烈欧美宗教/殖民/特定机构底色，应在同文化圈内更换恰当的时代与地域，**绝不强行嫁接到文化肌理对不上的地区（例如硬把欧美教区模组生搬到中国民国）**；仅当底层机制具有普适性且能自然严丝合缝落地时，才可跨文化移栽。\n"
                    "3. **按原剧本实际的重要 NPC 建档（不固定人数，无需前传碰撞）**：**不要调用 `consult_core_npc(..., mode='prequel')`** 篡改原模组开局与诡计链，也**不要为了凑固定人数强行增删角色**；请严格依据原模组实际的重要/核心 NPC 数量（多则多建、少则少建），逐一调用 `register_core_npc` 登记换貌后的核心角色档案、专属 `voice_profile` 与初始第一人称记忆（次要路人不必登记为独立核心角色，保持原模组核心冲突清晰、不破坏原谜题结构）。\n"
                    "4. 调用 `update_kp_memo(memo_markdown=..., truth_archive_markdown=...)` 完整落盘换貌后的双层真相与开局现状；调用 `update_campaign_meta(...)` 填好全新标题、时代、地点、起始游戏时间、天气、贴合新舞台的 `dialogue_style`，并将 `status` 设为 `'chargen'`；调用 `append_play_history(...)` 记录四维避重标签。\n"
                    "全部落盘完成后，只回复“前传归档完成”即可。"
                )
        elif origin != "original" and m_mode == "evolve":
            prequel_prompt = (
                "请先阅读工作区 `.agents/skills/coc7-kp/SKILL.md` 及 `.agents/skills/coc7-kp/references/prequel_setup.md`。\n\n"
                "现在开始【已有模组 · 自由推演演化模式】（本次前传会话用完即抛弃，所有成果必须完整落盘至工具数据库，**无需输出面向玩家的开局简报正文**）：\n"
                f"- {pref_clause}\n"
                f"{directive_line}"
                f"- {scope_clause}\n"
                f"- {real_clause}\n"
                f"- {spark_clause}\n"
                "请按以下流程以参考模组为初始种子开展自由前传演化并落盘：\n"
                "1. 调用 `read_play_history()` 检查避重记录，并调用 `read_source_module(offset=0, limit=8000)`（若 `hasMore=True` 分段读完）吸收参考模组的设定、角色关系与暗流。\n"
                "2. **最高自由度改编（允许但不强制）**：你可以把原模组剧本和角色直接作为前传起点，也可以按需更换地名、人名、时代，甚至在结合真实史料或脑洞盲盒时调整、替换原模组的部分点子（前提是舞台文化肌理自然自洽；原设定若已足够精彩则无需硬改）。\n"
                "3. **启动真正的多智能体前传自治演化**：调用 `register_core_npc` 登记各位核心角色与初始第一人称记忆后，必须调用 `consult_core_npc(npc_id, scene_observation, mode='prequel')` 让角色们在物理隔离通道里按各自本性与有限视野自由推演 2~4 拍碰撞，由你客观结算意料之外的蝴蝶效应、现实痕迹与自然浮现的调查员切入裂口。\n"
                "4. 调用 `update_kp_memo(memo_markdown=..., truth_archive_markdown=...)` 完整落盘演化定稿后的前传脉络、双层真相档案与开局现场现状；调用 `update_campaign_meta(...)` 填好标题、时代、地点、起始游戏时间、天气、贴合舞台的 `dialogue_style`，并将 `status` 设为 `'chargen'`；调用 `append_play_history(...)` 写入四维避重标签。\n"
                "全部落盘完成后，只回复“前传归档完成”即可。"
            )
        else:
            time_gap_line = ""
            causal_depth_line = ""
            if not skip_session1:
                saved_gap = db.get_kv("prequel_time_gap")
                if isinstance(saved_gap, dict) and saved_gap.get("instruction"):
                    time_gap_info = saved_gap
                else:
                    time_gap_info = sample_prequel_time_gap(
                        campaign_mgr.history_file,
                        exclude_campaign_id=campaign_id,
                    )
                    db.set_kv("prequel_time_gap", time_gap_info)
                time_gap_line = f"- {time_gap_info['instruction']}\n"

                saved_depth = db.get_kv("prequel_causal_depth")
                if isinstance(saved_depth, dict) and saved_depth.get("instruction"):
                    causal_depth_info = saved_depth
                else:
                    causal_depth_info = sample_causal_depth(
                        campaign_mgr.history_file,
                        campaign_scope=scope,
                        exclude_campaign_id=campaign_id,
                    )
                    db.set_kv("prequel_causal_depth", causal_depth_info)
                causal_depth_line = f"- {causal_depth_info['instruction']}\n"

            step2_core_line = (
                "2. **先定核、再反推全局**：请先从上方系统预抽的奇思盲盒种子中择定最具独特机制与反转的 1 枚（长团仅天然互补时可合 2），"
                "严守「剥壳不剥核」深度保留并完整转译其核心反直觉法则、关键反转或困境结构，再围绕它逆向搭建最贴合所选世界观的舞台与人间处境；"
                "构思请尽可能发散开阔，同时务必严格贴合所选世界观肌理并保证每一环因果逻辑严密自洽；再按需用 `search_web`（若开启）核对年代风貌与人物身份，"
                "最终定稿严格咬合的双层真相（`truth_archive` 必须显式写清【第一层：人间张力与现实处境】与【第二层：不可归约的超自然核心】）。\n"
                if pre_drawn_sparks
                else "2. 先确立本局的核心反常机制与人间处境（若开启盲盒，优先调用 `sample_scifi_sparks` 抽取灵感并严守「剥壳不剥核」定核）："
                "构思请尽可能发散开阔，同时务必严格贴合所选世界观肌理并保证每一环因果逻辑严密自洽；再按需用 `search_web`（若开启）核对年代风貌与人物身份，"
                "最终定稿严格咬合的双层真相（`truth_archive` 必须显式写清【第一层：人间张力与现实处境】与【第二层：不可归约的超自然核心】）。\n"
            )
            prequel_prompt = (
                "请先阅读工作区 `.agents/skills/coc7-kp/SKILL.md` 及 `.agents/skills/coc7-kp/references/prequel_setup.md`。\n\n"
                "现在开始【静默创世与前传演化】（本次前传会话用完即抛弃，所有成果必须完整落盘至工具数据库，**无需输出面向玩家的开局简报正文**）：\n"
                f"- {pref_clause}\n"
                f"{directive_line}"
                f"- {scope_clause}\n"
                f"{time_gap_line}"
                f"{causal_depth_line}"
                f"- {real_clause}\n"
                f"- {spark_clause}\n"
                "请按以下流程静默完成前传准备并落盘：\n"
                "1. 调用 `read_play_history()` 检查过往避重记录，不仅避开近期用过的时空与行业，更要主动避开与近期对局同构的异常形态、人际关系格局、开局切入方式与善恶/黑手结构。\n"
                f"{step2_core_line}"
                "3. 按本局体量预算，调用 `register_core_npc` 登记各位核心角色的基础档案、专属 `voice_profile` 声线语态与初始第一人称记忆；再调用 `consult_core_npc(npc_id, scene_observation, mode='prequel')` 在物理隔离通道中推演 2~4 拍前传事件（既可正面交锋，也可各自暗中行动），并严格按上方指定的前传至开局时间差结算最终落定的现场状态。\n"
                "4. 调用 `update_kp_memo(memo_markdown=..., truth_archive_markdown=...)` 完整存下前传脉络、双层真相档案与开局现场现状；调用 `update_campaign_meta(...)` 填好标题、时代、地点、起始游戏时间、天气、适合本局时代地域的 `dialogue_style`，并将 `status` 设为 `'chargen'`；调用 `append_play_history(summary_line=..., region=..., decade=..., setting_type=..., anomaly_type=..., conflict_structure=..., opening_hook=..., antagonist_pattern=...)` 写入摘要与避重标签。\n"
                "全部落盘完成后，只回复“前传归档完成”即可。"
            )

        # Inject ruleset overlay (extension rules, era profile, realEvent adapt instructions, KB/Wiki hints)
        prequel_rs_overlay = ruleset_mgr.compile_prompt_overlay(
            rs_id,
            snapshot=rs_snap,
            era_id=rs_era_id,
            tutorial_mode=False,
            phase="prequel",
        )
        if prequel_rs_overlay:
            prequel_prompt = f"{prequel_prompt}\n\n---\n{prequel_rs_overlay}"

        if resume and has_saved_prequel_progress:
            prequel_prompt += (
                "\n\n【重要 · 断点续接演化】本次前传此前在中途意外中断，但数据库中已完整保留部分已完成进度"
                f"（已登记核心角色 {existing_npcs} 位，已推演前传互动 {existing_npc_turns} 轮，"
                f"KP备忘录={'已落盘' if existing_has_memo else '未落盘'}，"
                f"真相档案={'已落盘' if existing_has_truth else '未落盘'}）。"
                "请先调用 `list_core_npcs()`、`get_npc_history()` 与 `read_kp_memo()` 查看已有进展，"
                "**严禁推倒重来或重复登记已存在角色**，请直接顺着已有舞台、人物与互动补齐剩余缺失的推演与落盘步骤"
                "（`update_kp_memo`、`update_campaign_meta`、`append_play_history`），全部完成后回复“前传归档完成”即可。"
            )

        if not skip_session1:
            # Fast two-step contrastive anti-cliche pivot for fresh original campaigns
            # (also runs on resume when zero DB progress was saved yet):
            # 1) Blindly capture the model's highest-probability default idea (medium thought, zero tools).
            # 2) Discard that decoy + recent conflict patterns and ask KP to diverge into 2 genuinely different concepts.
            if origin == "original" and not has_saved_prequel_progress and handle is not None:
                await _record_prequel_activity(campaign_id, "正在做快速反套路发散，跳过默认常规构思…")
                bait_draft = ""
                try:
                    try:
                        await acp_mgr.set_config_option(campaign_id, "thought_level", "medium")
                    except Exception:
                        pass
                    rs_label = str(meta.get("rulesetName") or rs_id)
                    era_part = f" · {rs_era_id}" if rs_era_id else ""
                    bait_prompt = (
                        "请不要调用任何工具，也不要解释，用 300 字以内快速写出你针对本次跑团脑中第一个浮现的故事雏形：\n"
                        "1. 简述舞台、核心反常与主要人物矛盾；\n"
                        "2. 用一两句明确写清你默认想到的【调查切入方式】（主角进场面对何种局面、主要人物是否在场）；\n"
                        "3. 用一两句明确写清你默认想到的【是否存在蓄意黑手/幕后反派】。\n"
                        f"- 规则背景：{rs_label}{era_part}\n"
                        f"{random_seed_line}"
                        f"- {pref_clause}"
                    )
                    bait_raw = await acp_mgr.send_prompt(
                        handle, bait_prompt, suppress_stream=True, timeout=60
                    )
                    bait_draft = sanitize_leaked_thought_text(bait_raw or "").strip()
                except Exception:
                    bait_draft = ""
                finally:
                    if kp_thought_level:
                        try:
                            await acp_mgr.set_config_option(campaign_id, "thought_level", kp_thought_level)
                        except Exception:
                            pass
                recent_conflicts: list[str] = []
                recent_openings: list[str] = []
                recent_antagonists: list[str] = []
                try:
                    hist_snap = read_structured_history(
                        campaign_mgr.history_file,
                        max_recent=3,
                        exclude_campaign_id=campaign_id,
                        compact=True,
                    )
                    av = hist_snap.get("avoid_dimensions", {})
                    recent_conflicts = [str(c).strip() for c in (av.get("recent_conflicts") or []) if str(c).strip()][-3:]
                    recent_openings = [str(c).strip() for c in (av.get("recent_opening_hooks") or []) if str(c).strip()][-3:]
                    recent_antagonists = [
                        str(c).strip() for c in (av.get("recent_antagonist_patterns") or []) if str(c).strip()
                    ][-3:]
                except Exception:
                    recent_conflicts = []
                    recent_openings = []
                    recent_antagonists = []

                contrast_parts: list[str] = []
                if bait_draft:
                    clean_bait = re.sub(r"\s+", " ", bait_draft)[:420]
                    contrast_parts.append(f"刚才脱口而出的常规初稿：「{clean_bait}」")
                if recent_conflicts:
                    contrast_parts.append(
                        "近期已用过的矛盾骨架：" + "；".join(f"「{c}」" for c in recent_conflicts)
                    )
                if recent_openings:
                    contrast_parts.append(
                        "近期已用过的开局切入方式：" + "；".join(f"「{c}」" for c in recent_openings)
                    )
                if recent_antagonists:
                    contrast_parts.append(
                        "近期已用过的黑手/善恶格局：" + "；".join(f"「{c}」" for c in recent_antagonists)
                    )
                if contrast_parts:
                    contrast_block = "\n".join(f"- {p}" for p in contrast_parts)
                    pivot_break_rule = (
                        "并且务必**至少抛弃掉上述默认初稿里的「调查切入方式」或「是否存在蓄意黑手/反派」之一（亦可两者同时打破）**，"
                    )
                    if pre_drawn_sparks:
                        prequel_prompt += (
                            "\n\n【反套路发散指令】请将以下默认路径与近期结构整体作为反面参照并彻底弃用：\n"
                            f"{contrast_block}\n"
                            "请改以本次系统预抽的【奇思脑洞盲盒】种子为真正的第一起点，先挑定 1 枚核心机制与反转最惊艳的种子并严守「剥壳不剥核」深度保留其核心法则与反转结构，"
                            f"{pivot_break_rule}"
                            "再在脑中构思 2 种与上述反面参照截然不同、且严格贴合所选世界观与因果逻辑自洽的转译落地方式（无需为被淘汰方案调用工具），"
                            "择优其一作为本局真实方案正式推进后续检索、角色登记与前传推演。"
                        )
                    else:
                        prequel_prompt += (
                            "\n\n【反套路发散指令】请将以下默认路径与近期结构整体作为反面参照并彻底弃用：\n"
                            f"{contrast_block}\n"
                            f"请尽可能发散构思，大胆探索与上述参照截然不同的底层异常机制与人际关系格局，{pivot_break_rule}"
                            "同时务必确保每一个设定、角色动机与因果链条都严格贴合所选世界观并具备严密逻辑自洽。"
                            "先在脑中另拟 2 个全新雏形（无需为被淘汰方案调用工具），从中择优其一作为本局真实方案正式推进后续检索、角色登记与前传推演。"
                        )

            # Suppress streaming chunks during silent prequel evolution so user only sees clean loader.
            # Generous 30-minute timeout since deep multi-agent prequel evolution is not latency-constrained.
            await _record_prequel_activity(campaign_id, "守秘人正在构思世界骨架与多方动机…")
            await acp_mgr.send_prompt(
                handle, prequel_prompt, suppress_stream=True, timeout=1800
            )
        else:
            await _record_prequel_activity(
                campaign_id,
                "检测到前传暗仓档案已完整落盘，跳过重演，直接进入开局简报阶段…",
            )

        # Ensure campaign meta exited prequel state cleanly
        meta = db.get_meta()
        if meta.get("status") == "prequel":
            meta = db.update_meta({"status": "chargen"})

        # DISPOSABLE PREQUEL SESSION: discard prequel session (all search snippets, discarded drafts,
        # and prequel setup instructions) so the live gameplay KP session starts completely clean!
        await _record_prequel_activity(campaign_id, "前传推演与暗仓归档已完成，正在撰写无剧透开局简报与车卡引导…")
        db.set_acp_session_id(None)
        await acp_mgr.reset_campaign_session(campaign_id)

        # Session #2 (fresh clean KP gameplay session): load slim SKILL.md + read_kp_memo and deliver spoiler-free opening briefing
        fresh_handle = await _ensure_campaign_session(campaign_id)
        if kp_model:
            try:
                await acp_mgr.set_config_option(campaign_id, "model", kp_model)
            except Exception:
                pass
        if kp_thought_level:
            try:
                await acp_mgr.set_config_option(campaign_id, "thought_level", kp_thought_level)
            except Exception:
                pass
        fresh_handle.is_fresh_session = False

        brief_dir_note = (
            f"\n（本局玩家全局 KP 指令，请暗中记入执业准则并体现在车卡与后续带团中，勿向玩家复述原文：{clean_directive}）\n"
            if clean_directive
            else ""
        )
        beginner_brief_note = (
            "\n（本局为「新手友好」模式：车卡阶段请主动替玩家省去繁琐公式，给出 2~3 个贴合舞台且可一键微调的成型职业方向，轻松两三轮即可落地开演；同时简要告知起步幸运已保底 ≥ 55、跨幕可回补，无需担心复杂规则。）\n"
            if str(meta.get("difficultyMode") or "classic") == "beginner"
            else ""
        )
        chargen_rs_overlay = ruleset_mgr.compile_prompt_overlay(
            rs_id,
            snapshot=rs_snap,
            era_id=rs_era_id,
            tutorial_mode=False,
            phase="chargen",
        )
        chargen_rs_note = f"\n\n{chargen_rs_overlay}\n" if chargen_rs_overlay else ""
        briefing_prompt = (
            "请先阅读工作区 `.agents/skills/coc7-kp/SKILL.md` 并调用 `read_kp_memo` 恢复本局已落盘的前传真相、现场现状与核心角色名册。\n"
            "注意：不要重新演化，也绝对不要剧透暗仓里的任何真相或幕后人物阴谋。"
            f"{brief_dir_note}{beginner_brief_note}{chargen_rs_note}\n"
            "现在请直接向刚入局的玩家输出：\n"
            "1. 一段克制平实、有真实年代质感的无剧透开局背景简报（时代、地点、气候与把调查员卷入其中的自然契机）；\n"
            "2. 结合本局表层舞台与开局处境，给出简短无剧透的【车卡参考与入局边界】：若本局开局处境对调查员的在场身份前提、随身携带范围或外部联络存在客观限制，务必在车卡前如实说清（导入老卡时说明暂不便随身的大件可先归入「存放他处」），无特殊限制则简略带过；顺带提供若干贴合表层舞台的职业方向软建议（不锁死，亦完全欢迎自由车卡或导入已有 `.xlsx` 车卡）；\n"
            "3. 温和自然地引导玩家开始车卡（提示可以直接聊想法或让你调用工具掷几组 CoC 7e 属性挑选，系统已备好标准公式表 `investigator.xlsx`）。"
        )
        briefing_text = await acp_mgr.send_prompt(
            fresh_handle, briefing_prompt, suppress_stream=True, timeout=300
        )

        divider = {
            "id": f"div-start-{uuid.uuid4().hex[:6]}",
            "type": "system_divider",
            "label": "前传演化已完成 · 守秘人开局简报与车卡引导",
        }
        db.append_stream_entry(divider)

        meta = db.get_meta()
        brief_entry = {
            "id": f"kp-brief-{uuid.uuid4().hex[:8]}",
            "type": "kp_narration",
            "timestamp": "开局简报",
            "sceneTag": meta.get("title", "新调查团"),
            "content": briefing_text or "世界背景与前传暗流已准备就绪。你可以直接告诉我你想扮演什么样的调查员，或让我为你掷出 CoC 7e 初始属性开始车卡。",
        }
        db.append_stream_entry(brief_entry)

        db.set_kv("prequel_error", None)
        _prequel_live_status.pop(campaign_id, None)
        await hub.broadcast(
            campaign_id,
            "prequel_complete",
            {
                "meta": meta,
                "entries": [divider, brief_entry],
                "models": {
                    "availableModels": fresh_handle.available_models,
                    "currentModelId": fresh_handle.current_model_id,
                },
            },
        )
        sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=0.0)
    except PrequelCancelledError:
        _prequel_live_status.pop(campaign_id, None)
        try:
            await acp_mgr.close_session(campaign_id)
        except Exception:
            pass
        campaign_mgr.delete_campaign(campaign_id)
        await hub.broadcast(campaign_id, "prequel_cancelled", {"campaignId": campaign_id})
    except asyncio.CancelledError:
        _prequel_live_status.pop(campaign_id, None)
        return
    except Exception as exc:
        err_msg = str(exc) or f"{type(exc).__name__}"
        _prequel_inflight.discard(campaign_id)
        prequel_status_snap: dict[str, Any] = {"status": "paused", "error": err_msg}
        try:
            db_err = campaign_mgr.get_db(campaign_id)
            db_err.set_kv("prequel_error", {"message": err_msg, "failedAt": time.strftime("%H:%M:%S")})
            prequel_status_snap = _build_prequel_status(campaign_id, db_err)
        except Exception:
            pass
        await hub.broadcast(
            campaign_id,
            "prequel_error",
            {"message": err_msg, "prequelStatus": prequel_status_snap},
        )
    finally:
        _prequel_inflight.discard(campaign_id)
        _prequel_tasks.pop(campaign_id, None)
        await _broadcast_busy_state(campaign_id)


@app.post("/api/campaigns/{campaign_id}/prequel/resume")
async def resume_campaign_prequel(campaign_id: str):
    """Resume or retry a paused/interrupted prequel evolution preserving any saved DB progress."""
    try:
        db = campaign_mgr.get_db(campaign_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到该跑团存档")
    meta = db.get_meta()
    if meta.get("status") != "prequel":
        raise HTTPException(status_code=400, detail="当前跑团不在前传演化阶段")
    if campaign_id in _prequel_inflight:
        return {"ok": True, "alreadyRunning": True, "prequelStatus": _build_prequel_status(campaign_id, db)}

    db.set_kv("prequel_error", None)
    db.set_acp_session_id(None)
    try:
        await acp_mgr.reset_campaign_session(campaign_id)
    except Exception:
        pass

    asyncio.create_task(
        _run_prequel_background(
            campaign_id=campaign_id,
            preference=str(meta.get("preference") or ""),
            use_real_event_search=bool(meta.get("useRealEventSearch", True)),
            kp_model=str(meta.get("kpModel") or ""),
            kp_thought_level=str(meta.get("kpThoughtLevel") or ""),
            npc_model_tier=str(meta.get("npcModelTier") or "inherit"),
            campaign_scope=str(meta.get("campaignScope") or "standard"),
            archive_region=str(meta.get("archiveRegion") or "any"),
            use_scifi_sparks=bool(meta.get("useScifiSparks", False)),
            kp_directive=str(meta.get("kpDirective") or ""),
            module_origin=str(meta.get("moduleOrigin") or "original"),
            module_mode=str(meta.get("moduleMode") or "reskin"),
            resume=True,
        )
    )
    return {
        "ok": True,
        "prequelStatus": {
            **_build_prequel_status(campaign_id, db),
            "status": "running",
            "currentAction": "正在恢复前传演化，检查已保存进度…",
            "error": "",
        },
    }


@app.post("/api/campaigns/{campaign_id}/prequel/discard")
async def discard_campaign_prequel(campaign_id: str):
    """Cancel (if running) and permanently delete an incomplete prequel campaign."""
    task = _prequel_tasks.pop(campaign_id, None)
    _prequel_inflight.discard(campaign_id)
    _prequel_live_status.pop(campaign_id, None)
    _pending_module_downloads.pop(campaign_id, None)
    if task and not task.done():
        task.cancel()
        try:
            await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), timeout=1.5)
        except Exception:
            pass
    try:
        await acp_mgr.close_session(campaign_id)
    except Exception:
        pass
    try:
        campaign_mgr.delete_campaign(campaign_id)
    except FileNotFoundError:
        pass
    await hub.broadcast(campaign_id, "prequel_cancelled", {"campaignId": campaign_id})
    return {"ok": True, "deleted": True, "campaignId": campaign_id}


@app.post("/api/campaigns")
async def create_campaign(req: CreateCampaignReq):
    rs_id = str(req.rulesetId or BUILTIN_COC7E_ID).strip() or BUILTIN_COC7E_ID
    rs_manifest = ruleset_mgr.get_manifest(rs_id)
    if not rs_manifest:
        raise HTTPException(status_code=404, detail=f"未找到指定规则包：{rs_id}")
    rs_snapshot = ruleset_mgr.build_campaign_ruleset_snapshot(rs_id)

    tutorial_mode = bool(req.tutorialMode)
    if tutorial_mode and not (rs_manifest.get("tutorial") or {}).get("enabled"):
        raise HTTPException(status_code=400, detail=f"规则包「{rs_manifest.get('name')}」尚未配置新手引导短模组")

    origin = (
        "tutorial"
        if tutorial_mode
        else (
            req.moduleOrigin
            if req.moduleOrigin in {"original", "upload", "online_free", "cnmods", "ruleset_bundled", "ruleset_remote"}
            else "original"
        )
    )
    ms_cfg_create = rs_manifest.get("moduleSources") or {}
    force_world_adapt_create = bool(ms_cfg_create.get("forceWorldAdaptCoreSources")) and origin in {
        "cnmods",
        "online_free",
    }
    m_mode = (
        "reskin"
        if force_world_adapt_create
        else (req.moduleMode if req.moduleMode in {"faithful", "reskin", "evolve"} else "reskin")
    )
    src_title = ""
    src_text = ""
    src_key = ""
    if not tutorial_mode and origin == "upload":
        staged = _staged_modules.pop(req.stagedModuleToken.strip(), None)
        if not staged:
            raise HTTPException(status_code=400, detail="请先上传并解析本地模组文件（或重新上传后再建团）")
        src_title = str(staged.get("title") or "")
        src_text = str(staged.get("text") or "")
        src_key = f"upload:{staged.get('fileName') or src_title}"
    elif not tutorial_mode and origin == "ruleset_bundled":
        if not req.rulesetScenarioFile.strip():
            raise HTTPException(status_code=400, detail="请选择规则包内置剧本文件")
        try:
            fname, raw_bytes = ruleset_mgr.read_bundled_scenario(rs_id, req.rulesetScenarioFile.strip())
            src_text = await asyncio.to_thread(extract_module_file_text, raw_bytes, fname, 80000)
            src_title = Path(fname).stem
            src_key = f"ruleset_bundled:{rs_id}:{fname}"
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"读取规则包内置剧本失败：{exc}")
    elif not tutorial_mode and origin == "ruleset_remote":
        if not req.rulesetRemoteModuleUrl.strip():
            raise HTTPException(status_code=400, detail="请先选择远端模组")
        if not ruleset_mgr.has_external_consent(rs_id, rs_manifest):
            raise HTTPException(status_code=403, detail="请先同意该规则包访问外部来源域名")
        import httpx as _httpx
        from app.ruleset_manager import extract_public_https_domain

        try:
            extract_public_https_domain(req.rulesetRemoteModuleUrl.strip())
            proxy = resolve_archive_proxy(campaign_mgr.history_file)
            client_kw: dict[str, Any] = {"timeout": _httpx.Timeout(25.0, connect=10.0), "follow_redirects": True, "trust_env": False}
            if proxy:
                client_kw["proxy"] = proxy
            async with _httpx.AsyncClient(**client_kw) as client:
                dl_res = await client.get(req.rulesetRemoteModuleUrl.strip())
                dl_res.raise_for_status()
                dl_name = Path(req.rulesetRemoteModuleUrl.split("?")[0]).name or "remote_module.txt"
                src_text = await asyncio.to_thread(extract_module_file_text, dl_res.content, dl_name, 80000)
            src_title = req.rulesetRemoteModuleTitle.strip() or Path(dl_name).stem
            src_key = f"ruleset_remote:{rs_id}:{src_title}"
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"拉取远端规则包模组失败：{exc}")

    real_event_mode = str((rs_manifest.get("worldgen") or {}).get("realEventMode") or "direct")
    if tutorial_mode or real_event_mode == "disabled":
        effective_use_real = False
    else:
        effective_use_real = False if (origin != "original" and m_mode == "faithful") else req.useRealEventSearch
    effective_use_sparks = False if (tutorial_mode or (origin != "original" and m_mode == "faithful")) else req.useScifiSparks
    effective_diff = "beginner" if tutorial_mode else req.difficultyMode
    effective_directive = "" if tutorial_mode else req.kpDirective
    effective_era_id = "" if (tutorial_mode or (origin != "original" and m_mode == "faithful")) else req.rulesetEraId.strip()

    meta = campaign_mgr.create_campaign(
        preference=req.preference,
        use_real_event_search=effective_use_real,
        kp_model=req.kpModel,
        kp_thought_level=req.kpThoughtLevel,
        npc_model_tier=req.npcModelTier,
        campaign_scope="short" if tutorial_mode else req.campaignScope,
        archive_region=req.archiveRegion,
        use_scifi_sparks=effective_use_sparks,
        kp_directive=effective_directive,
        module_origin=origin,
        module_mode=m_mode if origin not in ("original", "tutorial") else "",
        source_module_title=src_title,
        source_module_text=src_text,
        source_module_key=src_key,
        difficulty_mode=effective_diff,
        ruleset_id=rs_id,
        ruleset_name=str(rs_manifest.get("name") or rs_id),
        ruleset_short_name=str(rs_manifest.get("shortName") or rs_manifest.get("name") or rs_id),
        ruleset_era_id=effective_era_id,
        tutorial_mode=tutorial_mode,
        tutorial_track_id=req.tutorialTrackId.strip() if tutorial_mode else "",
        ruleset_snapshot=rs_snapshot,
        allow_teammates=False if tutorial_mode else bool(req.allowTeammates or int(req.teammateSlots or 0) > 0),
        teammate_slots=0 if tutorial_mode else max(0, min(2, int(req.teammateSlots or 0))),
    )
    asyncio.create_task(
        _run_prequel_background(
            meta["id"],
            req.preference,
            effective_use_real,
            req.kpModel,
            req.kpThoughtLevel,
            req.npcModelTier,
            "short" if tutorial_mode else req.campaignScope,
            req.archiveRegion,
            effective_use_sparks,
            effective_directive,
            origin,
            m_mode,
            req.cnmodsKeyId,
        )
    )
    return {"campaign": meta}


# =========================================================================
# Player Roleplay Turn & Non-Blocking Inline Dice Resolution
# =========================================================================

class PlayerMessageReq(BaseModel):
    text: str = ""
    attachedNotes: list[dict[str, Any]] = []
    attachedHandoutIds: list[str] = []
    attachedCast: dict[str, Any] | None = None
    attachedCompose: dict[str, Any] | None = None


def _format_handout_excerpt_for_kp(h: dict[str, Any]) -> str:
    """Build a concise factual summary of a presented handout so KP and NPCs see its exact contents."""
    cat = str(h.get("category") or "")
    lines = [f"《{h.get('title', '未命名档案')}》（id:`{h.get('id', '')}` · 文件:`{h.get('fileName', '')}`）"]
    if h.get("summary"):
        lines.append(f"  摘要：{h['summary']}")
    if cat == "ledger" and isinstance(h.get("ledger"), dict):
        lg = h["ledger"]
        cols = lg.get("columns") or []
        rows = lg.get("rows") or []
        if cols:
            lines.append("  表头：" + " | ".join(str(c) for c in cols))
        for r in rows[:8]:
            cells = r.get("cells") if isinstance(r, dict) else r
            if isinstance(cells, list):
                lines.append("  · " + " | ".join(str(c) for c in cells))
        if len(rows) > 8:
            lines.append(f"  …（共 {len(rows)} 行，完整表格在明仓文件 {h.get('fileName', '')}）")
    elif cat == "sketch":
        lines.append("  （简图/草图原件）")
    else:
        paras = [str(p).strip() for p in (h.get("paragraphs") or []) if str(p).strip()]
        if paras:
            excerpt = "\n  ".join(paras)
            if len(excerpt) > 600:
                excerpt = excerpt[:597] + "…"
            lines.append(f"  正文：{excerpt}")
    return "\n".join(lines)


@app.post("/api/campaigns/{campaign_id}/message")
async def send_player_message(campaign_id: str, req: PlayerMessageReq):
    text = req.text.strip()
    attached_notes = [
        {
            "id": str(n.get("id") or ""),
            "quote": str(n.get("quote") or "").strip(),
            "comment": str(n.get("comment") or "").strip(),
            "source": str(n.get("source") or "随身手记").strip(),
            "createdAt": str(n.get("createdAt") or "").strip(),
        }
        for n in (req.attachedNotes or [])
        if isinstance(n, dict) and (str(n.get("quote") or "").strip() or str(n.get("comment") or "").strip())
    ]
    raw_handout_ids = [str(hid).strip() for hid in (req.attachedHandoutIds or []) if str(hid).strip()]

    db = campaign_mgr.get_db(campaign_id)
    meta_check = db.get_meta()
    is_archived_debrief = meta_check.get("status") == "archived"
    if is_archived_debrief and bool(meta_check.get("chatLocked")):
        raise HTTPException(
            status_code=400,
            detail="本局已由玩家封档锁定，如需继续与守秘人复盘请先解除封档。",
        )
    busy_now = _get_campaign_busy_state(campaign_id)
    if busy_now["busy"]:
        raise HTTPException(status_code=409, detail=busy_now["reason"] or "当前回合尚未结束，请稍候再发送。")
    attached_handout_objs: list[dict[str, Any]] = []
    if raw_handout_ids:
        handouts_by_id = {str(h.get("id")): h for h in db.list_handouts()}
        seen_hids: set[str] = set()
        for hid in raw_handout_ids:
            if hid in seen_hids:
                continue
            h = handouts_by_id.get(hid)
            if not h:
                raise HTTPException(status_code=404, detail=f"未找到指定档案：{hid}")
            if h.get("possession") == "returned":
                raise HTTPException(
                    status_code=400,
                    detail=f"《{h.get('title', hid)}》原件已收回且无副本，仅留记忆对照，无法当面出示给 NPC。",
                )
            seen_hids.add(hid)
            attached_handout_objs.append(h)

    attached_cast = req.attachedCast if isinstance(req.attachedCast, dict) and req.attachedCast.get("name") else None
    attached_compose = req.attachedCompose if isinstance(req.attachedCompose, dict) and req.attachedCompose.get("name") else None

    if not text and not attached_notes and not attached_handout_objs and not attached_cast and not attached_compose:
        raise HTTPException(status_code=400, detail="消息不能为空")
    if text:
        display_text = text
    elif attached_cast or attached_compose:
        parts_lbl: list[str] = []
        if attached_cast:
            parts_lbl.append(f"施放「{str(attached_cast.get('name')).strip()}」")
        if attached_compose:
            parts_lbl.append(f"尝试构筑「{str(attached_compose.get('name')).strip()}」")
        display_text = f"（{'、'.join(parts_lbl)}）"
    elif attached_handout_objs and attached_notes:
        display_text = "（向对方出示以下随身档案与手记记录）"
    elif attached_handout_objs:
        display_text = "（向对方出示以下随身档案）"
    else:
        display_text = "（向对方出示以下随身手记记录）"

    bout = db.get_kv("madness_bout", None)
    if bout and bout.get("active"):
        raise HTTPException(
            status_code=409,
            detail="当前处于疯狂发作期，无法自由输入，请从三个冲动选项中选择。",
        )
    entries = db.list_stream_entries()

    # Mandatory involuntary checks (Sanity SC & Melee Combat Defense) CANNOT be skipped!
    MANDATORY_DICE_KINDS = {"sanity", "combat_defense"}
    for entry in entries:
        if entry.get("type") == "dice_card" and entry.get("status") == "pending":
            kind = str((entry.get("request") or {}).get("kind") or "skill")
            if kind in MANDATORY_DICE_KINDS:
                label = "理智检定（SC）" if kind == "sanity" else "近战受击应对"
                raise HTTPException(
                    status_code=409,
                    detail=f"当前存在必须结算的{label}，无法跳过，请先完成对话流中的掷骰卡片。",
                )

    # Non-blocking check handling: voluntary pending dice cards (`skill` / `push_confirm`) become skipped cleanly!
    skipped_titles: list[str] = []
    for entry in entries:
        if entry.get("type") == "dice_card" and entry.get("status") == "pending":
            req_obj = entry["request"]
            roll_id = req_obj["id"]
            skipped_titles.append(req_obj.get("title", "检定"))
            db.resolve_pending_roll(roll_id, "skipped")
            updated = db.update_stream_entry(
                entry["id"],
                lambda e: {
                    **e,
                    "status": "skipped",
                    "skipNote": "玩家未投此骰，直接采取了新行动",
                },
            )
            if updated:
                await hub.broadcast(campaign_id, "stream_entry_updated", {"entry": updated})

    # Atomic ability/spell casting deduction attached to this player turn (prevents double-deduction by KP!)
    cast_entry_meta: dict[str, Any] | None = None
    cast_rollback_meta: dict[str, Any] | None = None
    cast_kp_block = ""
    if attached_cast:
        sheet_cast = db.get_kv("investigator_sheet")
        if not sheet_cast:
            raise HTTPException(status_code=404, detail="未找到角色卡")
        cast_cost = max(0, int(attached_cast.get("cost") or 0))
        cast_name = str(attached_cast.get("name") or "能力").strip()
        use_hp = bool(attached_cast.get("useHpFallback"))
        cast_sec_id = str(attached_cast.get("sectionId") or "").strip()
        cast_comp = str(attached_cast.get("components") or "").strip()
        cast_eff = str(attached_cast.get("effect") or "").strip()
        vitals_c = sheet_cast.get("vitals") or {}
        cur_mp = int(vitals_c.get("mp", 0) or 0)
        cur_hp = int(vitals_c.get("hp", 0) or 0)
        prev_slot_swap = copy.deepcopy((sheet_cast.get("rulesetData") or {}).get("slotSwapUnlocked"))
        if not use_hp:
            if cast_cost > cur_mp:
                raise HTTPException(status_code=400, detail=f"当前魔法值不足（需要 {cast_cost}，剩余 {cur_mp}）")
            vitals_c["mp"] = cur_mp - cast_cost
            res_label = "MP"
            res_after = vitals_c["mp"]
        else:
            if cast_cost >= cur_hp:
                raise HTTPException(status_code=400, detail=f"当前体力不足以血代蓝（需要 {cast_cost}，剩余 {cur_hp}）")
            vitals_c["hp"] = cur_hp - cast_cost
            res_label = "HP（奋力一搏）"
            res_after = vitals_c["hp"]
        sheet_cast["vitals"] = vitals_c
        rs_data_c = dict(sheet_cast.get("rulesetData") or {})
        swap_map_c = dict(rs_data_c.get("slotSwapUnlocked") or {})
        if cast_sec_id and swap_map_c.get(cast_sec_id):
            swap_map_c[cast_sec_id] = False
            rs_data_c["slotSwapUnlocked"] = swap_map_c
            sheet_cast["rulesetData"] = rs_data_c
        elif any(swap_map_c.values()):
            rs_data_c["slotSwapUnlocked"] = {k: False for k in swap_map_c}
            sheet_cast["rulesetData"] = rs_data_c
        db.set_kv("investigator_sheet", sheet_cast)
        sync_state_to_excel(
            sheet_cast,
            campaign_mgr.campaign_dir(campaign_id) / sheet_cast.get("excelFileName", "investigator.xlsx"),
            template_path=campaign_mgr.template_xlsx,
        )
        await hub.broadcast(campaign_id, "sheet_updated", {"investigator": sheet_cast})
        cast_rollback_meta = {
            "mp": cur_mp,
            "hp": cur_hp,
            "slotSwapUnlocked": prev_slot_swap,
            "attachedCast": dict(attached_cast),
        }
        cast_entry_meta = {
            "name": cast_name,
            "cost": cast_cost,
            "useHpFallback": use_hp,
            "resourceLabel": res_label,
            "resourceAfter": res_after,
            "components": cast_comp,
        }
        cast_kp_block = (
            f"\n\n【系统已原子结算玩家本次施法/能力消耗（重要：请勿重复扣蓝或扣血！）】\n"
            f"- 施放项目：「{cast_name}」\n"
            + (f"- 组件与构成：{cast_comp}\n" if cast_comp else "")
            + (f"- 效果说明：{cast_eff}\n" if cast_eff else "")
            + f"- 费用结算：系统已自动扣除 {cast_cost} 点 {res_label}（当前剩余 {res_after}）。请结合规则判断本次施放是否需要命中/对抗检定（如非瞬发需过射击：魔法），并叙述施放效果。"
        )

    # Staged modular composition request (kept as pending draft; auto-enrolled ONLY after check succeeds!)
    compose_entry_meta: dict[str, Any] | None = None
    compose_rollback_meta: dict[str, Any] | None = None
    compose_kp_block = ""
    if attached_compose:
        prev_pending_draft = db.get_kv("pending_ability_draft", None)
        comp_name = str(attached_compose.get("name") or "未命名构筑").strip()
        comp_cost = max(1, int(attached_compose.get("cost") or 1))
        comp_sec_id = str(attached_compose.get("sectionId") or "spells").strip()
        comp_str = str(attached_compose.get("components") or "").strip()
        comp_eff = str(attached_compose.get("effect") or "").strip()
        comp_skill = str(attached_compose.get("checkSkill") or "").strip()
        comp_diff = str(attached_compose.get("difficulty") or "regular").strip()
        if comp_diff not in ("regular", "hard", "extreme"):
            comp_diff = "regular"
        diff_cn_map = {"regular": "常规", "hard": "困难", "extreme": "极难"}
        comp_diff_cn = diff_cn_map.get(comp_diff, "常规")

        rid_comp = str(meta_check.get("rulesetId") or BUILTIN_COC7E_ID)
        manifest_comp = ruleset_mgr.get_manifest(rid_comp, snapshot=db.get_kv("ruleset_snapshot", None))
        composer_cfg = ((manifest_comp or {}).get("mechanics") or {}).get("modularComposer") or {}
        skip_check_chargen_downtime = bool(composer_cfg.get("skipCheckInChargenAndDowntime"))
        is_chargen_compose = meta_check.get("status") == "chargen"

        if skip_check_chargen_downtime and is_chargen_compose:
            # Chargen free-compose: auto-enroll immediately without any skill check!
            sheet_comp = db.get_kv("investigator_sheet") or {}
            rs_data_c = dict(sheet_comp.get("rulesetData") or {})
            secs_c = dict(rs_data_c.get("sections") or {})
            prev_sec_list = copy.deepcopy(secs_c.get(comp_sec_id)) if isinstance(secs_c.get(comp_sec_id), list) else []
            cur_list_c = list(prev_sec_list)
            sec_def_c = None
            if isinstance(manifest_comp, dict):
                for s in (manifest_comp.get("sheet") or {}).get("customSections") or []:
                    if isinstance(s, dict) and s.get("id") == comp_sec_id:
                        sec_def_c = s
                        break
            slot_key_c = str((sec_def_c or {}).get("slotResourceKey") or "").strip()
            raw_lim_c = (rs_data_c.get("extraResources") or {}).get(slot_key_c) if slot_key_c else None
            prep_cnt_c = sum(1 for it in cur_list_c if isinstance(it, dict) and it.get("prepared", True) is not False)
            will_prep_c = True
            if raw_lim_c is not None:
                try:
                    will_prep_c = prep_cnt_c < int(raw_lim_c)
                except (TypeError, ValueError):
                    will_prep_c = True
            new_item_c = {
                "name": comp_name,
                "components": comp_str,
                "cost": comp_cost,
                "effect": comp_eff,
                "prepared": will_prep_c,
            }
            cur_list_c = [
                it
                for it in cur_list_c
                if not (isinstance(it, dict) and str(it.get("name") or "").strip() == comp_name)
            ]
            cur_list_c.append(new_item_c)
            secs_c[comp_sec_id] = cur_list_c
            rs_data_c["sections"] = secs_c
            sheet_comp["rulesetData"] = rs_data_c
            db.set_kv("investigator_sheet", sheet_comp)
            db.set_kv("pending_ability_draft", None)
            try:
                sync_state_to_excel(
                    sheet_comp,
                    campaign_mgr.campaign_dir(campaign_id) / sheet_comp.get("excelFileName", "investigator.xlsx"),
                    template_path=campaign_mgr.template_xlsx,
                )
            except Exception:
                pass
            await hub.broadcast(campaign_id, "sheet_updated", {"investigator": sheet_comp})
            compose_rollback_meta = {
                "hadDraft": True,
                "prevDraft": prev_pending_draft,
                "autoEnrolledSectionId": comp_sec_id,
                "prevSectionList": prev_sec_list,
            }
            compose_entry_meta = {
                "name": comp_name,
                "cost": comp_cost,
                "components": comp_str,
                "checkSkill": "",
                "difficulty": comp_diff,
                "difficultyLabel": "开团前免检定",
            }
            slot_hint_c = "已装入空槽位" if will_prep_c else "已存入备用列表（槽位已满）"
            compose_kp_block = (
                f"\n\n【开团前车卡阶段 · 模块化构筑已免检定自动入卡（严禁发起检定！）】\n"
                f"- 构筑名称：「{comp_name}」（总复杂度 / 消耗：{comp_cost}，{slot_hint_c}）\n"
                + (f"- 组件构成：{comp_str}\n" if comp_str else "")
                + (f"- 预期效果：{comp_eff}\n" if comp_eff else "")
                + "- 裁定指引：按规则包设定，第一幕开始前（车卡阶段）使用已掌握组件构筑无需任何检定！**严禁调用 `request_player_roll` 要求构筑检定**。你只需核对组件掌握是否合法（若含开放式限制/触发条款且玩家未写明细则，可顺手拟定一句细则并用 `update_investigator_ruleset_data` 追加进该条目的 `effect` 中），否则直接确认入卡即可。"
            )
        else:
            db.set_kv(
                "pending_ability_draft",
                {
                    "sectionId": comp_sec_id,
                    "checkSkill": comp_skill,
                    "difficulty": comp_diff,
                    "item": {
                        "name": comp_name,
                        "components": comp_str,
                        "cost": comp_cost,
                        "effect": comp_eff,
                    },
                },
            )
            compose_rollback_meta = {"hadDraft": True, "prevDraft": prev_pending_draft}
            compose_entry_meta = {
                "name": comp_name,
                "cost": comp_cost,
                "components": comp_str,
                "checkSkill": comp_skill,
                "difficulty": comp_diff,
                "difficultyLabel": comp_diff_cn,
            }
            if skip_check_chargen_downtime:
                guidance_line = (
                    "- 裁定指引（休整期免检定规则）：请先判断当前是否处于**安全休整期**（如长休、安稳据点/旅馆空闲、无危机干扰与紧迫时限）。"
                    "若当前为安全休整期且所用组件均已掌握，按规则**无需进行任何检定——严禁调用 `request_player_roll`**，核对限制条款后请直接调用 `update_investigator_ruleset_data` 将此构筑追加写入角色卡（保留原有条目）；"
                    "仅在紧张现场/危机压力下临时现拼，或研习含未掌握组件的新条目时，才调用 `request_player_roll` 发起检定（检定成功后系统会自动写入角色卡）。"
                )
            else:
                guidance_line = "- 裁定指引：请结合当前场景判断是否允许构筑及有无环境奖惩骰；若允许，请调用 `request_player_roll` 发起检定。一旦该检定成功，系统会自动把此构筑写入角色卡槽位/备用区，你无需重复写入。"
            compose_kp_block = (
                f"\n\n【玩家提交了模块化构筑申请（尚未写入角色卡）】\n"
                f"- 构筑名称：「{comp_name}」（总复杂度 / 消耗：{comp_cost}）\n"
                + (f"- 组件构成：{comp_str}\n" if comp_str else "")
                + (f"- 预期效果：{comp_eff}\n" if comp_eff else "")
                + (
                    f"- 现场构筑检定参考：`{comp_skill}`（按最高阶组件要求：**{comp_diff_cn}** 难度 `{comp_diff}`）\n"
                    if comp_skill
                    else ""
                )
                + guidance_line
            )

    player_entry: dict[str, Any] = {
        "id": f"player-{uuid.uuid4().hex[:8]}",
        "type": "player_action",
        "timestamp": _current_time_str(campaign_id),
        "content": display_text,
    }
    if cast_entry_meta:
        player_entry["attachedCast"] = cast_entry_meta
    if compose_entry_meta:
        player_entry["attachedCompose"] = compose_entry_meta
    if attached_notes:
        player_entry["attachedNotes"] = attached_notes
    if attached_handout_objs:
        player_entry["attachedHandouts"] = [
            {
                "id": h["id"],
                "title": h["title"],
                "category": h["category"],
                "fileName": h["fileName"],
            }
            for h in attached_handout_objs
        ]
    db.append_stream_entry(player_entry)
    # Record anti-cheat baseline before KP processes this turn
    meta_now = db.get_meta()
    sheet_now = db.get_kv("investigator_sheet") or {}
    db.set_kv(
        "last_turn_guard",
        {
            "playerEntryId": player_entry["id"],
            "rawText": text,
            "day": int(meta_now.get("day", 1)),
            "clockMinutes": int(meta_now.get("clockMinutes", 0)),
            "vitals": dict(sheet_now.get("vitals") or {}),
            "madnessState": str(sheet_now.get("madnessState", "清醒")),
            "npcTurnCount": db.count_npc_turns(),
            "secretRollSeq": db.get_secret_roll_seq(),
            "castRollback": cast_rollback_meta,
            "composeRollback": compose_rollback_meta,
        },
    )
    await hub.broadcast(campaign_id, "stream_entry", {"entry": player_entry})
    await hub.broadcast(
        campaign_id,
        "undo_status_updated",
        {"undoStatus": _public_undo_status(campaign_id, db)},
    )

    # Forward to official agy acp KP (including checked handouts & notebook excerpts shown to NPC)
    handouts_block = ""
    if attached_handout_objs:
        h_lines = [
            f"【调查员当面出示的随身档案原件/副本（共 {len(attached_handout_objs)} 份）——若正在与核心角色交流，请把这些具体文件内容转达给 `consult_core_npc`，并顺手调用 `grant_npc_document_access` 把实际过目该文件的核心角色加入经手人白名单】"
        ]
        for idx, h in enumerate(attached_handout_objs, 1):
            h_lines.append(f"{idx}. {_format_handout_excerpt_for_kp(h)}")
        handouts_block = "\n\n" + "\n".join(h_lines)

    notes_block = ""
    if attached_notes:
        n_lines = [
            f"【调查员当面出示的随身笔记本记录（共 {len(attached_notes)} 条）——若正在与核心角色交流，请把这些具体记录内容转达给 `consult_core_npc`，让对方真实看到调查员出示的笔记内容】"
        ]
        for idx, n in enumerate(attached_notes, 1):
            meta_tag = n["source"] + (f" · {n['createdAt']}" if n["createdAt"] else "")
            parts = []
            if n["quote"]:
                parts.append(f"摘录：「{n['quote']}」")
            if n["comment"]:
                parts.append(f"批注：{n['comment']}")
            n_lines.append(f"{idx}. [{meta_tag}] " + " / ".join(parts))
        notes_block = "\n\n" + "\n".join(n_lines)

    if skipped_titles:
        kp_input = (
            f"[系统客观记录：玩家未执行先前的待投检定（{'、'.join(skipped_titles)}），直接改用以下新行动回应，请顺着玩家的新行动合理裁定后续]\n"
            f"调查员行动：{display_text}{handouts_block}{notes_block}{cast_kp_block}{compose_kp_block}"
        )
    else:
        kp_input = f"调查员行动：{display_text}{handouts_block}{notes_block}{cast_kp_block}{compose_kp_block}"

    if is_archived_debrief:
        kp_input = (
            "[系统说明 · 结团后日谈与复盘商议：本局已标记结团归档，但玩家尚未封档锁盘，仍可自由与你商量善后安排、休整期成长/新法术与组件习得、角色卡微调或索要无保留的幕后真相与暗线复盘。"
            "请直接自然回应玩家；若涉及更新角色卡数值、背景或已掌握组件，请照常调用工具同步落盘并更新 `investigator.xlsx`。]\n"
            f"{kp_input}"
        )

    _active_kp_turns.add(campaign_id)
    await _broadcast_busy_state(campaign_id)

    async def _run_guarded_turn() -> None:
        try:
            if is_archived_debrief:
                await _run_kp_turn(campaign_id, kp_input, enable_post_reactions=False)
            else:
                await _run_kp_turn(campaign_id, kp_input)
        finally:
            if campaign_id in _active_kp_turns and campaign_id not in _active_kp_stream_ids:
                _active_kp_turns.discard(campaign_id)
                await _broadcast_busy_state(campaign_id)

    asyncio.create_task(_run_guarded_turn())
    return {"accepted": True, "playerEntry": player_entry}


class MadnessChoiceReq(BaseModel):
    choiceSetId: str
    choiceIndex: int


@app.post("/api/campaigns/{campaign_id}/madness-choice")
async def submit_madness_choice(campaign_id: str, req: MadnessChoiceReq):
    """Resolve a player's 1-of-3 madness impulse choice with true server-side 20% involuntary slip."""
    db = campaign_mgr.get_db(campaign_id)
    bout = db.get_kv("madness_bout", None)
    if not bout or not bout.get("active"):
        raise HTTPException(status_code=400, detail="当前未处于疯狂发作期")

    choices = bout.get("choices") or []
    if not choices or bout.get("choiceSetId") != req.choiceSetId:
        raise HTTPException(status_code=409, detail="该组疯狂选项已失效或已被执行")
    if req.choiceIndex < 0 or req.choiceIndex >= len(choices):
        raise HTTPException(status_code=400, detail="选项索引越界")

    # Authoritative server-side 20% slip roll (locked immediately to prevent any reroll!)
    slip_res = resolve_madness_choice_slip(req.choiceIndex, len(choices), slip_prob=0.20)
    chosen_text = str(choices[slip_res["chosen_index"]]["text"])
    executed_text = str(choices[slip_res["executed_index"]]["text"])
    slipped = bool(slip_res["slipped"])

    round_idx = int(bout.get("roundIndex", 1))
    total_rounds = int(bout.get("totalRounds", 1))
    remaining_after = max(0, int(bout.get("remainingRounds", 1)) - 1)
    symptom_name = str(bout.get("symptomName", "疯狂发作"))
    madness_type = str(bout.get("madnessType", "临时疯狂"))

    player_entry = {
        "id": f"player-{uuid.uuid4().hex[:8]}",
        "type": "player_action",
        "timestamp": _current_time_str(campaign_id),
        "content": executed_text,
        "madnessMeta": {
            "slipped": slipped,
            "chosenText": chosen_text,
            "executedText": executed_text,
            "symptomName": symptom_name,
            "madnessType": madness_type,
            "roundIndex": round_idx,
            "totalRounds": total_rounds,
        },
    }
    db.append_stream_entry(player_entry)
    await hub.broadcast(campaign_id, "stream_entry", {"entry": player_entry})
    await hub.broadcast(
        campaign_id,
        "undo_status_updated",
        {"undoStatus": _public_undo_status(campaign_id, db)},
    )

    # Update or conclude the 1d4 bout
    next_bout: dict[str, Any] | None = None
    if remaining_after > 0:
        next_include_normal = roll_include_near_normal(0.60)
        next_bout = {
            **bout,
            "active": True,
            "remainingRounds": remaining_after,
            "roundIndex": round_idx + 1,
            "includeNearNormal": next_include_normal,
            "choiceSetId": None,
            "choices": [],
        }
        db.set_kv("madness_bout", next_bout)
        await hub.broadcast(campaign_id, "madness_bout_updated", {"madnessBout": next_bout})

        mix_rule = (
            "下一轮服务端 60% 判定命中【允许混入 1 个接近正常但略带仓皇的选项 + 2 个疯狂冲动选项】（顺序打乱、勿标注哪条接近正常）。"
            if next_include_normal
            else "下一轮服务端 60% 判定未命中【无理性正常选项】：全部 3 个都必须是不同程度的疯狂冲动/扭曲选项（不要无脑必死自杀）。"
        )
        bout_tail = (
            f"本次发作尚余 {remaining_after} 轮（即将进入第 {round_idx + 1}/{total_rounds} 轮）。"
            f"请结算上述冲动行为的后果后，若未触发需玩家先投的检定卡片，请立刻调用 `present_madness_choices(choices=[...])` 提供下一轮的 3 个选项。{mix_rule}"
        )
    else:
        db.set_kv("madness_bout", None)
        sheet = db.get_kv("investigator_sheet") or {}
        if madness_type == "临时疯狂" and sheet:
            sheet["madnessState"] = "清醒"
            sheet["madnessNote"] = ""
            db.set_kv("investigator_sheet", sheet)
            cdir = campaign_mgr.campaign_dir(campaign_id)
            sync_state_to_excel(sheet, cdir / sheet.get("excelFileName", "investigator.xlsx"))
            await hub.broadcast(campaign_id, "sheet_updated", {"investigator": sheet})
        await hub.broadcast(campaign_id, "madness_bout_updated", {"madnessBout": None})
        bout_tail = (
            f"这是本次 {total_rounds} 轮【{madness_type}】即时发作期的最后一轮。"
            "请结算这次冲动行为的后果，并自然描写调查员逐渐喘过气来、勉强夺回身体控制权（自由输入栏已解锁，无需再调用 `present_madness_choices`）。"
        )

    slip_clause = (
        f"（服务端 20% 意志失控判定触发！调查员原本试图「{chosen_text}」，但理智与身体失控偏离，实际做出的举动是「{executed_text}」。请在描写中自然呈现这种手脚不听使唤的失控反差。）"
        if slipped
        else f"（调查员在【{madness_type} · {symptom_name}】状态下选择了该冲动行动并执行。）"
    )
    kp_input = (
        f"[疯狂发作期第 {round_idx}/{total_rounds} 轮 · {symptom_name}]\n"
        f"调查员实际执行：{executed_text}\n"
        f"{slip_clause}\n"
        f"{bout_tail}"
    )
    asyncio.create_task(_run_kp_turn(campaign_id, kp_input))
    return {
        "accepted": True,
        "slipped": slipped,
        "chosenText": chosen_text,
        "executedText": executed_text,
        "playerEntry": player_entry,
        "madnessBout": next_bout,
    }


class DiceRollActionReq(BaseModel):
    combatChoice: str | None = None  # 'dodge' | 'fight_back'
    teammateId: str = ""             # Optional following teammate id for substitute/assist
    assistMode: str = "none"         # 'none' | 'substitute' | 'assist'


@app.post("/api/campaigns/{campaign_id}/dice/{roll_id}/roll")
async def execute_dice_roll(campaign_id: str, roll_id: str, req: DiceRollActionReq):
    """Execute true server-side CoC 7e d100 roll for an inline pending dice card."""
    db = campaign_mgr.get_db(campaign_id)
    pending = db.get_pending_roll(roll_id)
    if not pending:
        raise HTTPException(status_code=404, detail="未找到该检定请求")

    # Anti-reroll server lock: if this roll_id was already rolled once, NEVER roll again!
    existing_preview = db.get_kv(f"roll_preview:{roll_id}")
    if existing_preview:
        return existing_preview

    request = pending["request"]
    sheet = db.get_kv("investigator_sheet") or {}
    vitals = sheet.get("vitals", {})
    kind = request.get("kind", "skill")

    effective_skill_name = request["skillName"]
    effective_skill_val = int(request["skillValue"])
    difficulty = request.get("difficulty", "regular")
    bp = int(request.get("bonusPenalty", 0))

    # Optional co-op virtual teammate substitute or assist (skill checks only, 0 extra LLM tokens)
    assist_mode = req.assistMode if req.assistMode in ("none", "substitute", "assist") else "none"
    chosen_tm: dict[str, Any] | None = None
    actor_name = ""
    actor_luck = int(vitals.get("luck", 50))
    if kind == "skill" and req.teammateId.strip() and assist_mode in ("substitute", "assist"):
        tm_list = db.get_kv("teammates", []) or []
        cand = next((t for t in tm_list if isinstance(t, dict) and t.get("id") == req.teammateId.strip()), None)
        if not cand:
            raise HTTPException(status_code=404, detail="未找到该虚拟队友")
        if cand.get("status") != "following":
            raise HTTPException(status_code=400, detail=f"队友「{cand.get('name')}」当前不在现场同行，无法参与本次检定")
        chosen_tm = cand
        actor_name = str(cand.get("name") or "搭档")
        if assist_mode == "substitute":
            effective_skill_val = lookup_teammate_skill_value(cand, effective_skill_name)
            actor_luck = int((cand.get("vitals") or {}).get("luck", 50))
        elif assist_mode == "assist":
            bp = min(2, bp + 1)

    if kind == "combat_defense" and req.combatChoice:
        effective_skill_name = "闪避" if req.combatChoice == "dodge" else "斗殴（反击）"
        lookup_key = "闪避" if req.combatChoice == "dodge" else "斗殴"
        for sk in sheet.get("skills", []):
            if sk["name"] == lookup_key:
                effective_skill_val = int(sk["value"])
                break

    roll_data = roll_d100(bp)
    rolled = int(roll_data["rolled"])
    outcome = evaluate_roll(rolled, effective_skill_val, difficulty)

    luck_cost = None
    if kind == "skill" and outcome == "fail" and request.get("allowLuck", True):
        luck_cost = calculate_luck_cost(rolled, effective_skill_val, difficulty)

    san_formula = None
    san_loss_fixed = None
    if kind == "sanity":
        succeeded = outcome not in ("fail", "fumble")
        if is_fumble(rolled, effective_skill_val):
            from mcp_server.rules.coc7_dice import formula_max_value

            san_formula = request.get("sanLossFail", "1d6")
            san_loss_fixed = formula_max_value(san_formula)
        else:
            san_formula = request.get("sanLossSuccess", "0") if succeeded else request.get("sanLossFail", "1d6")
            if str(san_formula).isdigit():
                san_loss_fixed = int(san_formula)

    preview = {
        "roll_id": roll_id,
        "skillName": effective_skill_name,
        "skillValue": effective_skill_val,
        "difficulty": difficulty,
        "threshold": get_threshold(effective_skill_val, difficulty) if kind != "sanity" else effective_skill_val,
        **roll_data,
        "outcome": outcome,
        "luckCost": luck_cost,
        "currentLuck": actor_luck,
        "sanFormula": san_formula,
        "sanLossFixed": san_loss_fixed,
        "combatChoice": req.combatChoice,
        "teammateId": chosen_tm["id"] if chosen_tm else "",
        "actorName": actor_name,
        "assistMode": assist_mode if chosen_tm else "none",
    }
    db.set_kv(f"roll_preview:{roll_id}", preview)
    # Persist preview onto the stream card so switching campaigns or refreshing cannot reset it!
    updated_card = db.update_stream_entry(
        f"card-{roll_id}",
        lambda e: {**e, "preview": preview},
    )
    if updated_card:
        await hub.broadcast(campaign_id, "stream_entry_updated", {"entry": updated_card})
    await hub.broadcast(
        campaign_id,
        "undo_status_updated",
        {"undoStatus": _public_undo_status(campaign_id, db)},
    )
    return preview


@app.post("/api/campaigns/{campaign_id}/dice/{roll_id}/san-loss")
async def roll_san_loss_die(campaign_id: str, roll_id: str):
    """Roll the secondary SAN loss dice (e.g. 1d6) server-side (idempotent anti-reroll)."""
    db = campaign_mgr.get_db(campaign_id)
    preview = db.get_kv(f"roll_preview:{roll_id}")
    if not preview or not preview.get("sanFormula"):
        raise HTTPException(status_code=400, detail="无待掷理智损失骰")
    if preview.get("sanLossFixed") is not None:
        return {
            "sanLost": preview["sanLossFixed"],
            "rolls": preview.get("sanLossRolls", [preview["sanLossFixed"]]),
            "formula": preview["sanFormula"],
        }
    res = roll_formula(preview["sanFormula"])
    preview["sanLossFixed"] = res["total"]
    preview["sanLossRolls"] = res["rolls"]
    db.set_kv(f"roll_preview:{roll_id}", preview)
    updated_card = db.update_stream_entry(
        f"card-{roll_id}",
        lambda e: {**e, "preview": preview},
    )
    if updated_card:
        await hub.broadcast(campaign_id, "stream_entry_updated", {"entry": updated_card})
    return {"sanLost": res["total"], "rolls": res["rolls"], "formula": preview["sanFormula"]}


class DiceCommitReq(BaseModel):
    spendLuck: bool = False
    modifierId: str = ""


_OUTCOME_LADDER = ["fumble", "fail", "regular", "hard", "extreme", "critical"]


@app.post("/api/campaigns/{campaign_id}/dice/{roll_id}/commit")
async def commit_dice_result(campaign_id: str, roll_id: str, req: DiceCommitReq):
    """Commit rolled dice result to state + Excel + stream, then notify KP via ACP."""
    db = campaign_mgr.get_db(campaign_id)
    pending = db.get_pending_roll(roll_id)
    preview = db.get_kv(f"roll_preview:{roll_id}")
    if not pending or not preview:
        raise HTTPException(status_code=404, detail="未找到待确认的掷骰结果")

    request = pending["request"]
    sheet = db.get_kv("investigator_sheet")
    vitals = sheet["vitals"]
    kind = request.get("kind", "skill")

    outcome = preview["outcome"]
    luck_spent = 0
    modifier_note = ""
    tm_id = str(preview.get("teammateId") or "").strip()
    tm_assist_mode = str(preview.get("assistMode") or "none")
    tm_actor_name = str(preview.get("actorName") or "").strip()
    tm_luck_remaining: int | None = None

    if req.spendLuck and preview.get("luckCost"):
        cost = int(preview["luckCost"])
        if tm_id and tm_assist_mode == "substitute":
            tm_list = db.get_kv("teammates", []) or []
            for t in tm_list:
                if isinstance(t, dict) and t.get("id") == tm_id:
                    tv = t.get("vitals") or {}
                    cur_tl = int(tv.get("luck", 50))
                    if cost <= cur_tl:
                        tv["luck"] = cur_tl - cost
                        t["vitals"] = tv
                        tm_luck_remaining = tv["luck"]
                        luck_spent = cost
                        outcome = request.get("difficulty", "regular")
                        db.set_kv("teammates", tm_list)
                        await hub.broadcast(campaign_id, "teammates_updated", {"teammates": tm_list})
                    break
        elif cost <= int(vitals["luck"]):
            vitals["luck"] = int(vitals["luck"]) - cost
            luck_spent = cost
            outcome = request.get("difficulty", "regular")

    # Declarative ruleset rollModifier (e.g. upgrade_success_level with 24h cooldown)
    # Supports both regular skill checks and pushed rolls, stepping up from the roll's
    # RAW natural success level (e.g. 81 on skill 89 is raw 'regular' -> upgrades to 'hard'!).
    if req.modifierId.strip() and not luck_spent:
        from app.ruleset_manager import is_roll_modifier_available

        meta_cur = db.get_meta()
        rid = str(meta_cur.get("rulesetId") or BUILTIN_COC7E_ID)
        manifest = ruleset_mgr.get_manifest(rid, snapshot=db.get_kv("ruleset_snapshot", None))
        mods = ((manifest or {}).get("mechanics") or {}).get("rollModifiers") or []
        chosen_mod = next((m for m in mods if isinstance(m, dict) and m.get("id") == req.modifierId.strip()), None)
        rolled_skill_name = str(request.get("skillName") or "")
        raw_out = raw_success_level(int(preview["rolled"]), int(preview["skillValue"]))
        req_diff = str(request.get("difficulty") or "regular")
        if (
            chosen_mod
            and chosen_mod.get("effect") == "upgrade_success_level"
            and kind in ("skill", "push_confirm")
            and raw_out != "fumble"
            and is_roll_modifier_available(chosen_mod, sheet, skill_name=rolled_skill_name)
        ):
            max_out = str(chosen_mod.get("maxOutcome") or "extreme")
            if raw_out in _OUTCOME_LADDER and max_out in _OUTCOME_LADDER:
                cur_idx = _OUTCOME_LADDER.index(raw_out)
                max_idx = _OUTCOME_LADDER.index(max_out)
                if cur_idx < max_idx:
                    upgraded_out = _OUTCOME_LADDER[cur_idx + 1]
                    if (
                        req_diff in _OUTCOME_LADDER
                        and _OUTCOME_LADDER.index(upgraded_out) >= _OUTCOME_LADDER.index(req_diff)
                    ):
                        outcome = upgraded_out
                    else:
                        outcome = "fail"
                    modifier_note = f"发动「{chosen_mod.get('label', chosen_mod['id'])}」将自然结果（{raw_out}）提升为 {upgraded_out}"
                    rs_data = dict(sheet.get("rulesetData") or {})
                    cools = dict(rs_data.get("cooldowns") or {})
                    cd_h = int(chosen_mod.get("cooldownGameHours") or 0)
                    if cd_h > 0:
                        cools[chosen_mod["id"]] = f"已使用（冷却 {cd_h}h · {meta_cur.get('inGameTime', '')}）"
                    rs_data["cooldowns"] = cools
                    sheet["rulesetData"] = rs_data

    san_lost = None
    madness_triggered = None
    if kind == "sanity":
        san_lost = int(preview.get("sanLossFixed") or 0)
        vitals["san"] = max(0, int(vitals["san"]) - san_lost)
        daily_loss = int(vitals.get("sanStartOfDay", vitals["san"])) - int(vitals["san"])
        if vitals["san"] == 0:
            sheet["madnessState"] = "永久疯狂"
            madness_triggered = "理智归零，永久疯狂"
        elif daily_loss >= max(1, int(vitals.get("sanStartOfDay", 50)) // 5):
            sheet["madnessState"] = "不定性疯狂"
            madness_triggered = "单日累计掉 SAN 达 1/5，触发不定性疯狂（请 KP 调用 madness_check）"
        elif san_lost >= 5:
            madness_triggered = "单次掉 SAN ≥ 5，请 KP 立即调用 madness_check 执行 INT 临时疯狂判定"

    # Auto-tick non-Mythos skill on success
    succeeded = outcome not in ("fail", "fumble")
    if succeeded and kind in ("skill", "push_confirm", "combat_defense"):
        base_name = preview["skillName"].replace("（反击）", "")
        for sk in sheet.get("skills", []):
            if sk["name"] == base_name and sk["name"] != "克苏鲁神话":
                sk["ticked"] = True
                break

    # Auto-enroll pending modular composition draft on matching successful check!
    auto_enrolled_note = ""
    draft = db.get_kv("pending_ability_draft", None)
    if (
        isinstance(draft, dict)
        and succeeded
        and kind in ("skill", "push_confirm")
        and isinstance(draft.get("item"), dict)
    ):
        req_skill = str(draft.get("checkSkill") or "").replace(":", "：").strip()
        rolled_skill = str(preview.get("skillName") or "").replace(":", "：").strip()
        req_diff = str(request.get("difficulty") or draft.get("difficulty") or "regular")
        meets_diff = (
            outcome in _OUTCOME_LADDER
            and req_diff in _OUTCOME_LADDER
            and _OUTCOME_LADDER.index(outcome) >= _OUTCOME_LADDER.index(req_diff)
        )
        if (not req_skill or req_skill == rolled_skill) and meets_diff:
            sec_id = str(draft.get("sectionId") or "spells").strip()
            item_obj = dict(draft["item"])
            rs_data_e = dict(sheet.get("rulesetData") or {})
            secs_e = dict(rs_data_e.get("sections") or {})
            cur_list = list(secs_e.get(sec_id)) if isinstance(secs_e.get(sec_id), list) else []
            meta_e = db.get_meta()
            rid_e = str(meta_e.get("rulesetId") or BUILTIN_COC7E_ID)
            manifest_e = ruleset_mgr.get_manifest(rid_e, snapshot=db.get_kv("ruleset_snapshot", None))
            sec_def_e = None
            if isinstance(manifest_e, dict):
                for s in (manifest_e.get("sheet") or {}).get("customSections") or []:
                    if isinstance(s, dict) and s.get("id") == sec_id:
                        sec_def_e = s
                        break
            slot_key_e = str((sec_def_e or {}).get("slotResourceKey") or "").strip()
            raw_lim_e = (rs_data_e.get("extraResources") or {}).get(slot_key_e) if slot_key_e else None
            prep_count = sum(1 for it in cur_list if isinstance(it, dict) and it.get("prepared", True) is not False)
            will_prep = True
            if raw_lim_e is not None:
                try:
                    will_prep = prep_count < int(raw_lim_e)
                except (TypeError, ValueError):
                    will_prep = True
            item_obj["prepared"] = will_prep
            item_name = str(item_obj.get("name") or "新构筑").strip()
            cur_list = [it for it in cur_list if not (isinstance(it, dict) and str(it.get("name") or "").strip() == item_name)]
            cur_list.append(item_obj)
            secs_e[sec_id] = cur_list
            rs_data_e["sections"] = secs_e
            sheet["rulesetData"] = rs_data_e
            db.set_kv("pending_ability_draft", None)
            auto_enrolled_note = (
                f"构筑成功！系统已自动将「{item_name}」"
                + ("装入空槽位" if will_prep else "存入备用笔记（当前槽位已满）")
            )

    db.set_kv("investigator_sheet", sheet)
    sync_state_to_excel(
        sheet,
        campaign_mgr.campaign_dir(campaign_id) / sheet.get("excelFileName", "investigator.xlsx"),
        template_path=campaign_mgr.template_xlsx,
    )
    await hub.broadcast(campaign_id, "sheet_updated", {"investigator": sheet})

    summary_parts = []
    if tm_id and tm_actor_name:
        if tm_assist_mode == "substitute":
            summary_parts.append(f"由搭档「{tm_actor_name}」代投")
        elif tm_assist_mode == "assist":
            summary_parts.append(f"搭档「{tm_actor_name}」协助 (+1 奖励骰)")
    if luck_spent:
        summary_parts.append(f"消耗 {luck_spent} 点幸运改为成功")
    if modifier_note:
        summary_parts.append(modifier_note)
    if san_lost is not None:
        summary_parts.append(f"损失 {san_lost} 点 SAN")
    if preview.get("combatChoice"):
        summary_parts.append("闪避" if preview["combatChoice"] == "dodge" else "反击")
    if not summary_parts:
        summary_parts.append(f"目标 ≤ {preview['threshold']}")

    record = {
        "id": f"rec-{uuid.uuid4().hex[:8]}",
        "kind": kind,
        "skillName": preview["skillName"],
        "skillValue": preview["skillValue"],
        "difficulty": preview["difficulty"],
        "rolled": preview["rolled"],
        "bonusPenalty": preview.get("bonus_penalty", preview.get("bonusPenalty", 0)),
        "tensCandidates": preview.get("tens_candidates", []),
        "outcome": outcome,
        "luckSpent": luck_spent or None,
        "pushed": kind == "push_confirm",
        "sanLost": san_lost,
        "madnessTriggered": madness_triggered,
        "combatChoice": preview.get("combatChoice"),
        "teammateId": tm_id or None,
        "actorName": tm_actor_name or None,
        "assistMode": tm_assist_mode if tm_id else None,
        "summary": " · ".join(summary_parts),
    }

    db.resolve_pending_roll(roll_id, "resolved", record)
    updated_entry = db.update_stream_entry(
        f"card-{roll_id}",
        lambda e: {**e, "status": "resolved", "record": record},
    )
    if updated_entry:
        await hub.broadcast(campaign_id, "stream_entry_updated", {"entry": updated_entry})

    # Auto-record notable teammate substitute outcomes into Layer-5 personal memory (0 tokens)
    if tm_id and tm_actor_name and tm_assist_mode == "substitute":
        social_or_key = any(
            kw in str(record["skillName"])
            for kw in ("说服", "话术", "魅惑", "恐吓", "心理学", "急救", "医学", "精神分析", "锁匠", "潜行", "斗殴", "射击")
        )
        if social_or_key or outcome in ("critical", "extreme", "fumble") or luck_spent:
            tm_list_mem = [normalize_teammate(t) for t in (db.get_kv("teammates", []) or []) if isinstance(t, dict)]
            changed_mem = False
            reason_txt = str(request.get("reason") or "").strip()
            reason_suffix = f"（{reason_txt[:40]}）" if reason_txt else ""
            out_cn = {
                "critical": "大成功",
                "extreme": "极难成功",
                "hard": "困难成功",
                "regular": "成功",
                "fail": "失败",
                "fumble": "大失败",
            }.get(outcome, outcome)
            for t in tm_list_mem:
                if t.get("id") == tm_id:
                    append_teammate_memory(
                        t,
                        f"代为执行【{record['skillName']}】{reason_suffix}，结果：{out_cn}（{record['rolled']}/{record['skillValue']}）",
                        in_game_time=str((db.get_meta() or {}).get("inGameTime") or ""),
                    )
                    changed_mem = True
                    break
            if changed_mem:
                db.set_kv("teammates", tm_list_mem)
                await hub.broadcast(campaign_id, "teammates_updated", {"teammates": tm_list_mem})

    # Send compact mechanical outcome back to KP via ACP
    if tm_id and tm_actor_name and tm_assist_mode == "substitute":
        kp_report = (
            f"[检定结果 #{roll_id}] 同行虚拟队友「{tm_actor_name}」代为执行 {record['skillName']}："
            f"掷出 {record['rolled']} / 技能 {record['skillValue']}（要求 {record['difficulty']}）→ {outcome}"
        )
    elif tm_id and tm_actor_name and tm_assist_mode == "assist":
        kp_report = (
            f"[检定结果 #{roll_id}] 在同行虚拟队友「{tm_actor_name}」协助下（+1 奖励骰），调查员执行 {record['skillName']}："
            f"掷出 {record['rolled']} / 技能 {record['skillValue']}（要求 {record['difficulty']}）→ {outcome}"
        )
    else:
        kp_report = (
            f"[检定结果 #{roll_id}] {record['skillName']}：掷出 {record['rolled']} / 技能 {record['skillValue']}"
            f"（要求 {record['difficulty']}）→ {outcome}"
        )
    if luck_spent:
        if tm_luck_remaining is not None:
            kp_report += f"（队友消耗了 {luck_spent} 点幸运，剩余幸运 {tm_luck_remaining}）"
        else:
            kp_report += f"（玩家消耗了 {luck_spent} 点幸运，剩余幸运 {vitals['luck']}）"
    if modifier_note:
        kp_report += f"（{modifier_note}）"
    if san_lost is not None:
        kp_report += f"（损失 {san_lost} 点 SAN，当前 SAN {vitals['san']}）"
    if madness_triggered:
        kp_report += f"\n[系统规则提醒] {madness_triggered}"
    if record.get("combatChoice"):
        kp_report += f"（玩家选择了{'闪避' if record['combatChoice'] == 'dodge' else '反击'}）"
    if auto_enrolled_note:
        kp_report += f"\n[系统自动入卡] {auto_enrolled_note}（KP 无需重复调用工具写入角色卡）"

    asyncio.create_task(_run_roll_commit_turn(campaign_id, kp_report, kind=kind, outcome=outcome))
    return {"record": record, "investigator": sheet, "autoEnrolledNote": auto_enrolled_note}


@app.post("/api/campaigns/{campaign_id}/dice/{roll_id}/push")
async def request_push_roll(campaign_id: str, roll_id: str):
    db = campaign_mgr.get_db(campaign_id)
    pending = db.get_pending_roll(roll_id)
    preview = db.get_kv(f"roll_preview:{roll_id}")
    if not pending or not preview:
        raise HTTPException(status_code=404, detail="未找到检定记录")

    meta_cur = db.get_meta()
    rid = str(meta_cur.get("rulesetId") or BUILTIN_COC7E_ID)
    manifest = ruleset_mgr.get_manifest(rid, snapshot=db.get_kv("ruleset_snapshot", None))
    no_push = set(((manifest or {}).get("mechanics") or {}).get("noPushSkills") or [])
    sk_name = str(preview.get("skillName") or "")
    if sk_name in no_push:
        raise HTTPException(status_code=400, detail=f"规则限制：技能「{sk_name}」不可孤注一掷")

    db.resolve_pending_roll(roll_id, "skipped")
    updated = db.update_stream_entry(
        f"card-{roll_id}",
        lambda e: {
            **e,
            "status": "skipped",
            "skipNote": f"初掷 {preview['rolled']} 失败，已向 KP 申请孤注一掷",
        },
    )
    if updated:
        await hub.broadcast(campaign_id, "stream_entry_updated", {"entry": updated})

    kp_msg = (
        f"[孤注一掷申请 #{roll_id}] 玩家在「{preview['skillName']}」检定中掷出 {preview['rolled']}/{preview['skillValue']} 失败，"
        "申请孤注一掷。请先向玩家简短明示若再次失败将引发的具体升级后果，并调用 `request_player_roll(kind='push_confirm', push_risk_warning=...)` 发送重投卡片。"
    )
    asyncio.create_task(_run_kp_turn(campaign_id, kp_msg))
    return {"requested": True}


# =========================================================================
# Model Switch, Bright-Vault Local File Open, External Excel Import & MCP Webhook
# =========================================================================

class SwitchModelReq(BaseModel):
    modelId: str


@app.post("/api/campaigns/{campaign_id}/model")
async def switch_model(campaign_id: str, req: SwitchModelReq):
    await _ensure_campaign_session(campaign_id)
    res = await acp_mgr.set_model(campaign_id, req.modelId)
    return {"switched": True, "modelId": req.modelId, "result": res}


class UpdateConfigReq(BaseModel):
    kpModel: str | None = None
    kpThoughtLevel: str | None = None
    npcModelTier: str | None = None


@app.post("/api/campaigns/{campaign_id}/config")
async def update_campaign_config(campaign_id: str, req: UpdateConfigReq):
    """Switch KP model, KP thinking level (Low/Medium/High/Extra), and default Core NPC Subagent tier."""
    db = campaign_mgr.get_db(campaign_id)
    await _ensure_campaign_session(campaign_id)
    latest_cfg: dict[str, Any] = {}
    if req.kpModel:
        latest_cfg = await acp_mgr.set_config_option(campaign_id, "model", req.kpModel)
    if req.kpThoughtLevel:
        latest_cfg = await acp_mgr.set_config_option(campaign_id, "thought_level", req.kpThoughtLevel)

    meta_patch: dict[str, Any] = {}
    if req.kpModel:
        meta_patch["kpModel"] = req.kpModel
    if req.kpThoughtLevel:
        meta_patch["kpThoughtLevel"] = req.kpThoughtLevel
    if req.npcModelTier:
        meta_patch["npcModelTier"] = req.npcModelTier
    meta = db.update_meta(meta_patch)
    return {"updated": True, "meta": meta, **latest_cfg}


class OpenFileReq(BaseModel):
    relativePath: str


class SaveNotesReq(BaseModel):
    notes: list[dict[str, Any]]


class UpdateHandoutPossessionReq(BaseModel):
    possession: str  # 'held' | 'returned'
    possessionNote: str = ""


@app.put("/api/campaigns/{campaign_id}/handouts/{handout_id}/possession")
async def update_handout_possession_api(
    campaign_id: str,
    handout_id: str,
    req: UpdateHandoutPossessionReq,
):
    """Toggle whether a handout is physically held (presentable) or returned/memory-only (viewable only)."""
    if req.possession not in ("held", "returned"):
        raise HTTPException(status_code=400, detail="possession 必须为 held 或 returned")
    db = campaign_mgr.get_db(campaign_id)
    updated = db.update_handout_possession(handout_id, req.possession, req.possessionNote)
    if not updated:
        raise HTTPException(status_code=404, detail="未找到指定档案")
    await hub.broadcast(campaign_id, "handout_updated", {"handout": updated})
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=3.5)
    return {"saved": True, "handout": updated}


@app.put("/api/campaigns/{campaign_id}/notes")
async def save_campaign_notes(campaign_id: str, req: SaveNotesReq):
    try:
        saved = campaign_mgr.save_player_notes(campaign_id, req.notes)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到该跑团存档")
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=3.5)
    return {"saved": True, "notes": saved, "file": "investigator_notes.md"}


class UpdateInventoryReq(BaseModel):
    gear: list[str]
    stashedGear: list[dict[str, Any]] = []


@app.put("/api/campaigns/{campaign_id}/inventory")
async def update_campaign_inventory(campaign_id: str, req: UpdateInventoryReq):
    """Persist carried gear and stashed-elsewhere items into SQLite + investigator.xlsx."""
    db = campaign_mgr.get_db(campaign_id)
    sheet = db.get_kv("investigator_sheet")
    if not sheet:
        raise HTTPException(status_code=404, detail="未找到调查员角色卡")
    sheet["gear"] = [str(g).strip() for g in req.gear if str(g).strip()]
    cleaned_stash: list[dict[str, str]] = []
    for s in req.stashedGear:
        if not isinstance(s, dict):
            continue
        item_name = str(s.get("item") or "").strip()
        loc = str(s.get("location") or "").strip() or "他处"
        note = str(s.get("note") or "").strip()
        if not item_name:
            continue
        obj = {"item": item_name, "location": loc}
        if note:
            obj["note"] = note
        cleaned_stash.append(obj)
    sheet["stashedGear"] = cleaned_stash
    db.set_kv("investigator_sheet", sheet)
    cdir = campaign_mgr.campaign_dir(campaign_id)
    sync_state_to_excel(sheet, cdir / sheet.get("excelFileName", "investigator.xlsx"))
    await hub.broadcast(campaign_id, "sheet_updated", {"investigator": sheet})
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=3.5)
    return {"saved": True, "investigator": sheet}


class InventoryTransferReq(BaseModel):
    direction: str  # "stash" | "retrieve"
    items: list[str]
    location: str = ""


@app.post("/api/campaigns/{campaign_id}/inventory/transfer")
async def request_inventory_transfer(campaign_id: str, req: InventoryTransferReq):
    """Submit a multi-item stash/retrieve request to the main stream for KP feasibility judgment & roleplay."""
    direction = str(req.direction or "").strip().lower()
    if direction not in ("stash", "retrieve"):
        raise HTTPException(status_code=400, detail="无效的物品切换方向，必须为 stash 或 retrieve")

    raw_items = [str(x).strip() for x in (req.items or []) if str(x).strip()]
    # Preserve order while deduplicating
    seen: set[str] = set()
    req_items: list[str] = []
    for it in raw_items:
        if it not in seen:
            seen.add(it)
            req_items.append(it)
    if not req_items:
        raise HTTPException(status_code=400, detail="请至少勾选一件物品")

    if campaign_id in _active_kp_turns:
        raise HTTPException(status_code=409, detail="KP 正在推演当前回合，请等待完成后再整理物品。")

    db = campaign_mgr.get_db(campaign_id)
    bout = db.get_kv("madness_bout", None)
    if bout and bout.get("active"):
        raise HTTPException(
            status_code=409,
            detail="当前处于疯狂发作期，无法自由整理物品，请先完成冲动选择。",
        )

    entries = db.list_stream_entries()
    for entry in entries:
        if entry.get("type") == "dice_card" and entry.get("status") == "pending":
            kind = str((entry.get("request") or {}).get("kind") or "skill")
            if kind in ("sanity", "combat_defense"):
                label = "理智检定（SC）" if kind == "sanity" else "近战受击应对"
                raise HTTPException(
                    status_code=409,
                    detail=f"当前存在必须结算的{label}，无法整理物品，请先完成掷骰卡片。",
                )

    sheet = db.get_kv("investigator_sheet")
    if not sheet:
        raise HTTPException(status_code=404, detail="未找到调查员角色卡")

    meta = db.get_meta()
    curr_location = str(meta.get("location") or "当前所在处").strip()
    target_loc = req.location.strip()

    if direction == "stash":
        carried = [str(g).strip() for g in (sheet.get("gear") or []) if str(g).strip()]
        valid_items = [it for it in req_items if it in carried]
        if not valid_items:
            raise HTTPException(status_code=400, detail="勾选的物品当前不在随身携带清单中")
        items_joined = "、".join(valid_items)
        dest_label = target_loc or f"当前所在处（{curr_location}）"
        display_text = (
            f"（整理物品：尝试将随身携带的「{items_joined}」暂放到「{target_loc}」）"
            if target_loc
            else f"（整理物品：尝试将随身携带的「{items_joined}」暂放在手边/此处）"
        )
        kp_prompt = (
            f"调查员行动：{display_text}\n\n"
            f"【系统提示 · 物品切换裁定（随身 → 存放他处）】\n"
            f"- 调查员当前所在位置：{curr_location}（时间：{meta.get('inGameTime', '')}）\n"
            f"- 申请暂放的物品（共 {len(valid_items)} 件）：{items_joined}\n"
            f"- 玩家指定的暂放地点：{dest_label}\n"
            "请先基于当前空间距离、现场局势、在场人物目光与现实逻辑，逐项判断此刻能否顺利放下这些物品：\n"
            "1. 仅对**此刻能够顺利放下**的物品，调用 `update_investigator_sheet`（使用 `gear_remove` + `stashed_add` 并写明准确存放地点；若确需花费明显时间可顺手 `advance_time`）；\n"
            "2. 若某件物品因地点不在附近、现场不允许或正处紧张对峙而**无法直接放下**，切勿修改该物品的清单状态；\n"
            "3. **无论能否切换（全部成功、部分成功或无法做到），都必须在主对话中用 1~3 句克制平实的白描自然扮演出来**（切勿说“系统已更新/拒绝切换”等出戏表述）。"
        )
    else:
        stashed = [s for s in (sheet.get("stashedGear") or []) if isinstance(s, dict)]
        stashed_map = {str(s.get("item") or "").strip(): s for s in stashed if str(s.get("item") or "").strip()}
        matched_objs = [stashed_map[it] for it in req_items if it in stashed_map]
        if not matched_objs:
            raise HTTPException(status_code=400, detail="勾选的物品当前不在存放他处清单中")
        detail_lines = [
            f"- 「{o['item']}」（当前存放在：{o.get('location') or '他处'}"
            + (f"；备注：{o['note']}" if o.get("note") else "")
            + "）"
            for o in matched_objs
        ]
        items_joined = "、".join(str(o["item"]) for o in matched_objs)
        locs_unique: list[str] = []
        for o in matched_objs:
            loc = str(o.get("location") or "他处").strip()
            if loc not in locs_unique:
                locs_unique.append(loc)
        display_text = (
            f"（整理物品：尝试将存放在「{' / '.join(locs_unique)}」的「{items_joined}」带回身上）"
        )
        kp_prompt = (
            f"调查员行动：{display_text}\n\n"
            f"【系统提示 · 物品切换裁定（存放他处 → 带回身上）】\n"
            f"- 调查员当前所在位置：{curr_location}（时间：{meta.get('inGameTime', '')}）\n"
            f"- 申请取回带在身上的物品（共 {len(matched_objs)} 件）：\n"
            + "\n".join(detail_lines)
            + "\n请先基于现实空间距离、物品存放处是否触手可及、是否上锁/被他人看管、以及随身负重合理性，逐项判断此刻能否立刻带回身上：\n"
            "1. 仅对**此刻能够顺利取回并随身携带**的物品，调用 `update_investigator_sheet`（使用 `stashed_remove` + `gear_add`；若确需花费明显时间可顺手 `advance_time`）；\n"
            "2. 若某件物品存放在较远的别处、当前够不着、被锁住或体积过重无法随身塞进口袋，切勿调用工具将其移回随身清单；\n"
            "3. **无论能否切换（全部取回、部分取回或眼下够不着），都必须在主对话中用 1~3 句克制平实的白描自然扮演出来**（切勿说“系统已更新/拒绝切换”等出戏表述）。"
        )

    player_entry: dict[str, Any] = {
        "id": f"player-{uuid.uuid4().hex[:8]}",
        "type": "player_action",
        "timestamp": _current_time_str(campaign_id),
        "content": display_text,
    }
    db.append_stream_entry(player_entry)
    db.set_kv(
        "last_turn_guard",
        {
            "playerEntryId": player_entry["id"],
            "rawText": "",
            "day": int(meta.get("day", 1)),
            "clockMinutes": int(meta.get("clockMinutes", 0)),
            "vitals": dict(sheet.get("vitals") or {}),
            "madnessState": str(sheet.get("madnessState", "清醒")),
            "npcTurnCount": db.count_npc_turns(),
            "secretRollSeq": db.get_secret_roll_seq(),
        },
    )
    await hub.broadcast(campaign_id, "stream_entry", {"entry": player_entry})
    await hub.broadcast(
        campaign_id,
        "undo_status_updated",
        {"undoStatus": _public_undo_status(campaign_id, db)},
    )
    asyncio.create_task(_run_kp_turn(campaign_id, kp_prompt))
    return {"accepted": True, "playerEntry": player_entry}


class SaveCharacterBoardReq(BaseModel):
    characters: list[dict[str, Any]] = []
    relations: list[dict[str, Any]] = []


@app.put("/api/campaigns/{campaign_id}/characters")
async def save_campaign_character_board(campaign_id: str, req: SaveCharacterBoardReq):
    """Persist player's personal notes/annotations on the Character Relationships board."""
    db = campaign_mgr.get_db(campaign_id)
    board = {"characters": req.characters, "relations": req.relations}
    db.set_kv("character_board", board)
    await hub.broadcast(campaign_id, "character_board_updated", {"characterBoard": board})
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=3.5)
    return {"saved": True, "characterBoard": board}


@app.post("/api/campaigns/{campaign_id}/characters/refresh")
async def refresh_campaign_character_board(campaign_id: str):
    """Silently wake KP to update `character_board` from latest public events without adding any chat turn."""
    if campaign_id in _active_kp_turns:
        raise HTTPException(status_code=409, detail="KP 当前正在回应剧情，请等本轮结束后再刷新人物关系。")
    if campaign_id in _char_refresh_inflight:
        raise HTTPException(status_code=409, detail="正在后台静默整理人物关系，请稍候…")

    db = campaign_mgr.get_db(campaign_id)
    _char_refresh_inflight.add(campaign_id)
    try:
        handle = await _ensure_campaign_session(campaign_id)

        # Build concise public-only context (last 12 public entries + current board without private playerNote)
        recent_entries = db.list_stream_entries()[-12:]
        recap_lines: list[str] = []
        for e in recent_entries:
            t = e.get("type")
            ts = e.get("timestamp", "")
            if t == "kp_narration":
                recap_lines.append(f"[KP {ts}] {str(e.get('content', ''))[:320]}")
            elif t == "player_action":
                recap_lines.append(f"[调查员 {ts}] {str(e.get('content', ''))[:200]}")
            elif t == "npc_speech":
                recap_lines.append(f"[{e.get('npcName', 'NPC')} {ts}] {str(e.get('dialogue', ''))[:220]}")
            elif t == "handout_delivered":
                recap_lines.append(f"[资料 {ts}] {e.get('title', '')}：{e.get('summary', '')}")

        cur_board = db.get_kv("character_board", {"characters": [], "relations": []})
        public_chars = [
            {k: v for k, v in c.items() if k != "playerNote"}
            for c in (cur_board.get("characters") or [])
            if isinstance(c, dict)
        ]
        public_board_json = json.dumps(
            {"characters": public_chars, "relations": cur_board.get("relations") or []},
            ensure_ascii=False,
        )

        silent_prompt = (
            "[系统静默维护指令 · 严禁输出任何剧情正文，本次回复绝不会展示给玩家，也不会加入对话流]\n"
            "玩家点击了「静默刷新人物关系」。请对照下方【目前人物关系板】与【最近公开剧情记录】，"
            "检查是否有新结识且知晓姓名的重要人物漏记，或已有重要人物的公开已知信息、外显态度、人物间公开关系需要更新。\n"
            "严格遵守：\n"
            "1. **仅收录玩家已经正式见过且知晓姓名的重要人物**；未见过面、只闻其名、无名路人、马车夫/店员等龙套绝不收录；\n"
            "2. **绝对防剧透铁律（重中之重）**：严禁剧透任何暗仓秘密或幕后动机；**特别是角色之间在幕后暗线（`offstage` / 延迟情报）发生的任何互动、密谋、通风报信、交易或关系变化，只要调查员本人尚未亲眼目击、当面听闻或从公开证据中知晓，绝对禁止写入人物卡片或关系连线！**本板只记录调查员视角已公开确认的事实；\n"
            "3. 已有 `metAt`（首次见面时间地点）与玩家私密备注由系统自动保留，无需覆盖；\n"
            "4. **由你自行判断是否需要修改**：只需增量传入确实有新增或实质变化的人物/关系（`update_character_board` 支持按 ID 局部增量更新，没变的人物不必重传、不要硬改）；如果检查后认为当前全部人物与关系都已是最新，**完全可以一个也不改、不调用工具**，直接回复“已整理”即可。\n"
            "完成后只回复“已整理”。\n\n"
            f"【目前人物关系板（公开字段）】\n{public_board_json}\n\n"
            f"【最近公开剧情记录】\n" + ("\n".join(recap_lines) if recap_lines else "（暂无记录）")
        )

        await acp_mgr.send_prompt(handle, silent_prompt, suppress_stream=True, timeout=150)
        updated_board = db.get_kv("character_board", {"characters": [], "relations": []})
        changed = updated_board != cur_board
        if changed:
            await hub.broadcast(campaign_id, "character_board_updated", {"characterBoard": updated_board})
            sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=0.0)
        return {"refreshed": True, "changed": changed, "characterBoard": updated_board}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"静默刷新人物关系失败：{exc}")
    finally:
        _char_refresh_inflight.discard(campaign_id)


class RefreshHandoutsReq(BaseModel):
    hint: str = ""


@app.post("/api/campaigns/{campaign_id}/handouts/refresh")
async def refresh_campaign_handouts(campaign_id: str, req: RefreshHandoutsReq):
    """Silently wake KP to backfill missed physical handouts or sync possession status without adding chat turns."""
    if campaign_id in _active_kp_turns:
        raise HTTPException(status_code=409, detail="KP 当前正在回应剧情，请等本轮结束后再同步档案。")
    if campaign_id in _handout_refresh_inflight:
        raise HTTPException(status_code=409, detail="正在后台静默整理档案，请稍候…")

    db = campaign_mgr.get_db(campaign_id)
    hint = str(req.hint or "").strip()
    _handout_refresh_inflight.add(campaign_id)
    try:
        handle = await _ensure_campaign_session(campaign_id)

        before_handouts = db.list_handouts()
        before_ids = {str(h.get("id")) for h in before_handouts}
        before_stream_ids = {str(e.get("id")) for e in db.list_stream_entries()}

        recent_entries = db.list_stream_entries()[-14:]
        recap_lines: list[str] = []
        for e in recent_entries:
            t = e.get("type")
            ts = e.get("timestamp", "")
            if t == "kp_narration":
                recap_lines.append(f"[KP {ts}] {str(e.get('content', ''))[:420]}")
            elif t == "player_action":
                recap_lines.append(f"[调查员 {ts}] {str(e.get('content', ''))[:240]}")
            elif t == "npc_speech":
                recap_lines.append(f"[{e.get('npcName', 'NPC')} {ts}] {str(e.get('dialogue', ''))[:240]}")
            elif t == "handout_delivered":
                recap_lines.append(f"[已发档案 {ts}] {e.get('title', '')}（{e.get('fileName', '')}）")

        cur_handouts_summary = [
            {
                "id": h.get("id"),
                "title": h.get("title"),
                "fileName": h.get("fileName"),
                "category": h.get("category"),
                "possession": h.get("possession", "held"),
                "acquiredAt": h.get("acquiredAt"),
            }
            for h in before_handouts
        ]

        hint_clause = (
            f"玩家本次**指定希望补录/核查的文书**：『{hint}』。\n"
            "请先严格核对下方公开剧情记录与当前真相：只有当调查员在剧情中**确实已经实际获得、签署、抄录或亲眼过目过**这份文书，才调用 `deliver_handout(..., silent=True)` 按真实平实原件风格补录（或用 `update_handout_possession` 更新其持有/收回状态）；"
            "如果剧情里调查员根本还没拿到、没见过或无权获得该文件，**绝不可凭空编造或提前剧透**，直接不调工具并回复“无需补录”即可。\n"
            if hint
            else "玩家点击了「静默同步档案」。请对照下方【已有档案列表】与【最近公开剧情记录】，"
            "检查最近几轮里调查员是否已经实际获得、签署、抄录或亲眼过目了具有证据/契约/信息价值的实体文书（如同意书、证词、介绍信、化验/病历单、账本、信件、草图）但漏发进明仓，或有原件已交还/收回且无副本但漏标 `possession='returned'`。\n"
        )

        silent_prompt = (
            "[系统静默维护指令 · 严禁输出任何剧情正文，本次回复绝不会展示给玩家，也不会加入对话流]\n"
            f"{hint_clause}"
            "严格遵守：\n"
            "1. **零剧透与零造假**：只能补录调查员在公开剧情中确实已到手或已过目的文书；绝不塞入调查员尚未发现的隐藏线索，也绝不替普通车票/找零小票等无内容杂物建档；\n"
            "2. **静默入档**：调用 `deliver_handout` 时务必传 `silent=True`（若调查员只是过目未带走则同时传 `possession='returned'` 与 `possession_note`）；原件格式遵循平实枯燥的真实原件风格，不要自带解说旁注；\n"
            "3. **宁缺毋滥**：若核查后认为档案列表与持有状态均已是最新（或玩家指定的文书在剧情中尚未获得），**直接不调用任何工具**，回复“已核查”即可。\n"
            "完成后只回复“已核查”。\n\n"
            f"【已有档案列表】\n{json.dumps(cur_handouts_summary, ensure_ascii=False)}\n\n"
            f"【最近公开剧情记录】\n" + ("\n".join(recap_lines) if recap_lines else "（暂无记录）")
        )

        await acp_mgr.send_prompt(handle, silent_prompt, suppress_stream=True, timeout=150)

        # Hard guarantee: zero stream pollution even if KP omitted silent=True
        after_stream = db.list_stream_entries()
        stray_ids = [
            str(e.get("id"))
            for e in after_stream
            if str(e.get("id")) not in before_stream_ids
            and e.get("type") == "handout_delivered"
        ]
        if stray_ids:
            db.delete_stream_entries(stray_ids)

        updated_handouts = db.list_handouts()
        added_handouts = [h for h in updated_handouts if str(h.get("id")) not in before_ids]
        changed = updated_handouts != before_handouts
        if changed:
            await hub.broadcast(
                campaign_id,
                "handouts_synced",
                {
                    "handouts": updated_handouts,
                    "addedIds": [str(h.get("id")) for h in added_handouts],
                },
            )
            sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=1.5)
        return {
            "refreshed": True,
            "changed": changed,
            "addedCount": len(added_handouts),
            "addedTitles": [str(h.get("title") or "") for h in added_handouts],
            "handouts": updated_handouts,
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"静默同步档案失败：{exc}")
    finally:
        _handout_refresh_inflight.discard(campaign_id)


class MapChatReq(BaseModel):
    text: str


async def _run_map_chat_turn(campaign_id: str, user_text: str) -> None:
    db = campaign_mgr.get_db(campaign_id)
    msg_id = f"map-kp-{uuid.uuid4().hex[:8]}"

    async def _map_cb(event_type: str, payload: dict[str, Any]) -> None:
        if event_type == "kp_chunk":
            await hub.broadcast(campaign_id, "map_chat_chunk", {"id": msg_id, "text": payload.get("text", "")})

    try:
        handle = await acp_mgr.ensure_map_session(
            campaign_id=campaign_id,
            campaign_dir=campaign_mgr.campaign_dir(campaign_id),
            event_cb=_map_cb,
        )

        # Build incremental public-only explored scene transcript (zero dark-vault secrets!)
        all_entries = db.list_stream_entries()
        synced_count = 0 if handle.is_fresh_session else int(db.get_kv("map_synced_count", 0))
        new_entries = all_entries[synced_count:]

        scene_lines: list[str] = []
        for e in new_entries:
            t = e.get("type")
            if t == "kp_narration":
                scene_lines.append(f"[KP {e.get('timestamp', '')}] {e.get('content', '')}")
            elif t == "player_action":
                scene_lines.append(f"[调查员 {e.get('timestamp', '')}] {e.get('content', '')}")
            elif t == "npc_speech":
                scene_lines.append(
                    f"[{e.get('npcName', 'NPC')} {e.get('timestamp', '')}] {e.get('dialogue', '')}"
                )
            elif t == "handout_delivered":
                scene_lines.append(
                    f"[获得资料] {e.get('title', '')}：{e.get('summary', '')}"
                )

        meta = db.get_meta()
        prompt_parts: list[str] = []
        if handle.is_fresh_session:
            handle.is_fresh_session = False
            prompt_parts.append(
                "你是当前 CoC 7e 跑团侧栏的【地图与区域整理助手（KP 场外地形速记）】。\n"
                "规则：\n"
                "1. 严格只根据下方提供的【玩家已公开经历的现场记录】来整理方位、路线、建筑相对位置与已知地标；\n"
                "2. 绝不编造玩家未去过或未听说的隐藏房间/密道/剧情真相；未知区域明确标注“（未探明）”或“（仅听说）”；\n"
                "3. 尽量用清晰克制的纯文字结构 + 简洁的等宽代码块 ASCII 方位示意图呈现，方便玩家一眼看懂；\n"
                "4. 禁止调用任何文件或外部工具，直接回答玩家问题。\n"
                f"当前时代与大地点：{meta.get('era', '')} · {meta.get('location', '')} · 当前时间：{meta.get('inGameTime', '')}"
            )

        if scene_lines:
            joined = "\n".join(scene_lines)
            # Keep prompt compact if a very long history is synced at once
            if len(joined) > 14000:
                joined = joined[-14000:]
            prompt_parts.append(f"【最新已探索的公开现场记录】\n{joined}")

        prompt_parts.append(f"【玩家在侧栏地图面板的提问】\n{user_text}")
        full_prompt = "\n\n".join(prompt_parts)

        await hub.broadcast(campaign_id, "map_chat_start", {"id": msg_id})
        reply_text = await acp_mgr.send_map_prompt(handle, full_prompt, timeout=180)
        db.set_kv("map_synced_count", len(all_entries))

        kp_msg = {
            "id": msg_id,
            "role": "kp",
            "timestamp": _current_time_str(campaign_id),
            "content": reply_text or "目前尚未记录到足够的空间信息。",
        }
        history = db.get_kv("map_chat", [])
        history.append(kp_msg)
        db.set_kv("map_chat", history)
        await hub.broadcast(campaign_id, "map_chat_done", {"message": kp_msg})
        sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=0.0)
    except Exception as exc:
        err_msg = str(exc) or type(exc).__name__
        await hub.broadcast(campaign_id, "map_chat_error", {"message": err_msg})


@app.post("/api/campaigns/{campaign_id}/map-chat")
async def send_map_chat(campaign_id: str, req: MapChatReq):
    text = req.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="提问不能为空")
    db = campaign_mgr.get_db(campaign_id)
    user_msg = {
        "id": f"map-u-{uuid.uuid4().hex[:8]}",
        "role": "user",
        "timestamp": _current_time_str(campaign_id),
        "content": text,
    }
    history = db.get_kv("map_chat", [])
    history.append(user_msg)
    db.set_kv("map_chat", history)
    await hub.broadcast(campaign_id, "map_chat_user", {"message": user_msg})
    asyncio.create_task(_run_map_chat_turn(campaign_id, text))
    return {"accepted": True, "message": user_msg}


@app.delete("/api/campaigns/{campaign_id}/map-chat")
async def clear_map_chat(campaign_id: str):
    db = campaign_mgr.get_db(campaign_id)
    db.set_kv("map_chat", [])
    db.set_kv("map_synced_count", 0)
    # Close isolated map session so next question starts clean
    handle = acp_mgr.map_sessions.pop(campaign_id, None)
    if handle:
        if handle.reader_task:
            handle.reader_task.cancel()
        if handle.proc.returncode is None:
            handle.proc.terminate()
    return {"cleared": True}


class SaveMapBoardReq(BaseModel):
    currentLocationId: str = ""
    currentRoomId: str = ""
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    indoors: dict[str, Any] = {}


class SupplementMapBoardReq(BaseModel):
    instruction: str


@app.put("/api/campaigns/{campaign_id}/map-board")
async def save_campaign_map_board(campaign_id: str, req: SaveMapBoardReq):
    """Persist player's manually dragged node coordinates and personal notes on the Map Board."""
    db = campaign_mgr.get_db(campaign_id)
    board = db.save_map_board(req.model_dump())
    await hub.broadcast(campaign_id, "map_board_updated", {"mapBoard": board})
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=3.5)
    return {"saved": True, "mapBoard": board}


@app.post("/api/campaigns/{campaign_id}/map-board/supplement")
async def supplement_campaign_map_board(campaign_id: str, req: SupplementMapBoardReq):
    """Silently wake KP to perform a targeted, player-directed supplement of `map_board` without adding a chat turn."""
    instruction = str(req.instruction or "").strip()
    if not instruction:
        raise HTTPException(status_code=400, detail="请填写具体要补充的地点、楼层平面或路线说明。")
    if campaign_id in _active_kp_turns:
        raise HTTPException(status_code=409, detail="KP 当前正在回应剧情，请等本轮结束后再补充地图。")
    if campaign_id in _map_supplement_inflight:
        raise HTTPException(status_code=409, detail="正在后台静默补充地图，请稍候…")

    db = campaign_mgr.get_db(campaign_id)
    _map_supplement_inflight.add(campaign_id)
    try:
        handle = await _ensure_campaign_session(campaign_id)

        # Public-only recent entries + current map board stripped of player private notes & coordinates
        recent_entries = db.list_stream_entries()[-24:]
        recap_lines: list[str] = []
        for e in recent_entries:
            t = e.get("type")
            ts = e.get("timestamp", "")
            if t == "kp_narration":
                recap_lines.append(f"[KP {ts}] {str(e.get('content', ''))[:360]}")
            elif t == "player_action":
                recap_lines.append(f"[调查员 {ts}] {str(e.get('content', ''))[:200]}")
            elif t == "npc_speech":
                recap_lines.append(f"[{e.get('npcName', 'NPC')} {ts}] {str(e.get('dialogue', ''))[:200]}")
            elif t == "handout_delivered":
                recap_lines.append(f"[资料 {ts}] {e.get('title', '')}：{e.get('summary', '')}")

        cur_board = db.get_map_board()
        public_nodes = [
            {k: v for k, v in n.items() if k not in ("playerNote", "pos")}
            for n in cur_board["nodes"]
        ]
        public_indoors: dict[str, Any] = {}
        for bid, b in (cur_board.get("indoors") or {}).items():
            if not isinstance(b, dict):
                continue
            public_indoors[bid] = {
                "buildingId": b.get("buildingId", bid),
                "buildingName": b.get("buildingName", bid),
                "floors": [
                    {
                        "floor": fl.get("floor", "1F"),
                        "title": fl.get("title", ""),
                        "rooms": [
                            {k: v for k, v in r.items() if k != "playerNote"}
                            for r in (fl.get("rooms") or [])
                            if isinstance(r, dict)
                        ],
                        "doors": fl.get("doors") or [],
                    }
                    for fl in (b.get("floors") or [])
                    if isinstance(fl, dict)
                ],
            }
        public_board_json = json.dumps(
            {
                "currentLocationId": cur_board["currentLocationId"],
                "currentRoomId": cur_board["currentRoomId"],
                "nodes": public_nodes,
                "edges": cur_board["edges"],
                "indoors": public_indoors,
            },
            ensure_ascii=False,
        )

        silent_prompt = (
            "[系统静默地图定向补充指令 · 严禁输出剧情正文，本次回复绝不会展示给玩家，也不会加入对话流]\n"
            f"玩家提出定向地图补充请求：「{instruction[:400]}」\n"
            "请对照下方【当前公开勘察地图】与【最近公开剧情记录】，仅围绕玩家指定的补充方向调用 `update_map_board` 增量补齐对应地点、八方位连线或建筑室内楼层网格。\n"
            "铁律（严禁违反）：\n"
            "1. **绝对防剧透**：只画调查员已经到访、亲眼见过或从公开对话/公开档案听闻的地点、房间与通道；暗仓里的密道、未发现暗门、未听说的隐藏地点**绝不写入**；\n"
            "2. **严禁标注线索**：`summary` 仅写 1~2 句纯客观物理环境外观，绝不标注“此处有几条线索”或归纳线索清单；\n"
            "3. **无损增量更新**：只传需要新增或修正的 `nodes_upsert` / `edges_upsert` / `indoors_upsert` / `current_location_id` / `current_room_id`，系统会自动保留玩家已拖拽的坐标与玩家自写备注；\n"
            "4. 若玩家提到的区域在公开剧情中尚无依据，切勿编造或剧透，仅补齐已有公开依据的部分；完成后只回复“已补充”。\n\n"
            f"【当前公开勘察地图】\n{public_board_json}\n\n"
            f"【最近公开剧情记录】\n" + ("\n".join(recap_lines) if recap_lines else "（暂无记录）")
        )

        await acp_mgr.send_prompt(handle, silent_prompt, suppress_stream=True, timeout=150)
        updated_board = db.get_map_board()
        changed = updated_board != cur_board
        if changed:
            await hub.broadcast(campaign_id, "map_board_updated", {"mapBoard": updated_board})
            sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=0.0)
        return {"supplemented": True, "changed": changed, "mapBoard": updated_board}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"定向补充地图失败：{exc}")
    finally:
        _map_supplement_inflight.discard(campaign_id)


@app.post("/api/campaigns/{campaign_id}/open-file")
async def open_local_file(campaign_id: str, req: OpenFileReq):
    try:
        opened = campaign_mgr.open_bright_file(campaign_id, req.relativePath)
        return {"opened": True, "path": opened}
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="明仓中未找到该文件")


# =========================================================================
# Post-Campaign Literary Novel Generator (Archived Campaigns ONLY)
# =========================================================================

class NovelGenerateReq(BaseModel):
    povMode: str = "investigator_first"  # investigator_first | investigator_third | omniscient | npc | custom
    npcId: str = ""
    customPov: str = ""
    lengthMode: str = "short"  # short | chapters
    includeTruth: bool = True
    styleNote: str = ""


async def _run_novel_generation_background(campaign_id: str, req: NovelGenerateReq) -> None:
    _novel_inflight.add(campaign_id)
    writer_handle = None
    try:
        db = campaign_mgr.get_db(campaign_id)
        cdir = campaign_mgr.campaign_dir(campaign_id)
        meta = db.get_meta()

        async def _emit_progress(stage: str, message: str, current: int = 0, total: int = 1) -> None:
            prog = {
                "stage": stage,
                "message": message,
                "currentChapter": current,
                "totalChapters": total,
            }
            _novel_progress[campaign_id] = prog
            await hub.broadcast(campaign_id, "novel_progress", prog)

        await _emit_progress("compiling", "正在汇总本局跑团实录、幕次脉络与档案素材…", 0, 1)
        dossier = compile_campaign_novel_dossier(
            db,
            include_truth=bool(req.includeTruth),
            focus_npc_id=req.npcId.strip() if req.povMode == "npc" else "",
        )
        focus_npc = dossier.get("focusNpc")
        npc_name = str(focus_npc.get("name") or "") if isinstance(focus_npc, dict) else ""

        await _emit_progress("spawning", "正在启动独立文学创作会话（不污染原跑团记忆）…", 0, 1)
        writer_handle = await acp_mgr.create_disposable_session(
            campaign_id=campaign_id,
            campaign_dir=cdir,
            model_id=str(meta.get("kpModel") or ""),
            thought_level=str(meta.get("kpThoughtLevel") or "high"),
            role_label="keeper-desk-novel",
        )

        if req.lengthMode == "chapters":
            await _emit_progress("outlining", "正在依据本局实际幕次与高光事件拟定分章提纲…", 0, 1)
            pov_label, outline_prompt = build_chapter_outline_prompt(
                dossier,
                pov_mode=req.povMode,
                custom_pov=req.customPov,
                style_note=req.styleNote,
                include_truth=bool(req.includeTruth),
            )
            outline_raw = await acp_mgr.prompt_disposable_session(
                writer_handle, outline_prompt, timeout=240
            )
            outline = parse_outline_json(
                outline_raw,
                fallback_title=dossier["campaignTitle"],
                acts=dossier.get("acts") or [],
            )
            book_title = str(outline.get("bookTitle") or dossier["campaignTitle"])
            epigraph = str(outline.get("epigraph") or "").strip()
            chapters = list(outline.get("chapters") or [])
            total_ch = max(1, len(chapters))
            _, pov_inst = _pov_instruction(
                req.povMode, dossier["investigatorName"], focus_npc, req.customPov
            )

            parts: list[str] = [f"# {book_title}"]
            subtitle_bits = [dossier.get("era"), pov_label]
            subtitle = " · ".join(b for b in subtitle_bits if b)
            if subtitle:
                parts.append(f"*{subtitle}*")
            if epigraph:
                parts.append(f"> {epigraph}")

            for ch in chapters:
                idx = int(ch.get("index") or 1)
                ctitle = str(ch.get("title") or f"第{idx}章")
                await _emit_progress(
                    "writing",
                    f"正在撰写第 {idx}/{total_ch} 章：《{ctitle}》…",
                    idx,
                    total_ch,
                )
                ch_prompt = build_single_chapter_prompt(
                    ch,
                    total_ch,
                    book_title,
                    pov_inst=pov_inst,
                    style_note=req.styleNote,
                )
                ch_text = await acp_mgr.prompt_disposable_session(
                    writer_handle, ch_prompt, timeout=300
                )
                if ch_text:
                    parts.append(ch_text.strip())

            final_md = "\n\n---\n\n".join(parts)
            chapter_count = total_ch
            final_title = book_title
        else:
            await _emit_progress("writing", "正在将跑团实录改编为完整中短篇小说…", 1, 1)
            pov_label, short_prompt = build_short_novel_prompt(
                dossier,
                pov_mode=req.povMode,
                custom_pov=req.customPov,
                style_note=req.styleNote,
                include_truth=bool(req.includeTruth),
            )
            final_md = await acp_mgr.prompt_disposable_session(
                writer_handle, short_prompt, timeout=360
            )
            if not final_md:
                raise RuntimeError("模型未返回有效小说内容，请重试。")
            final_title = extract_markdown_title(final_md, fallback=dossier["campaignTitle"])
            chapter_count = 1

        record = save_generated_novel(
            db,
            cdir,
            title=final_title,
            markdown_content=final_md,
            pov_mode=req.povMode,
            pov_label=pov_label,
            length_mode=req.lengthMode,
            include_truth=bool(req.includeTruth),
            npc_id=req.npcId.strip() if req.povMode == "npc" else "",
            npc_name=npc_name,
            custom_style=req.styleNote.strip(),
            chapter_count=chapter_count,
        )
        await hub.broadcast(campaign_id, "novel_ready", {"novel": record})
    except Exception as exc:
        err_msg = str(exc) or type(exc).__name__
        await hub.broadcast(campaign_id, "novel_error", {"message": err_msg})
    finally:
        await acp_mgr.close_disposable_session(writer_handle)
        _novel_inflight.discard(campaign_id)
        _novel_progress.pop(campaign_id, None)


@app.get("/api/campaigns/{campaign_id}/novels")
async def get_campaign_novels(campaign_id: str):
    db = campaign_mgr.get_db(campaign_id)
    cdir = campaign_mgr.campaign_dir(campaign_id)
    meta = db.get_meta()
    is_archived = meta.get("status") == "archived"
    # Strictly withhold full Core NPC roster until archived so unencountered NPCs never leak!
    core_npcs = (
        [
            {
                "id": str(n.get("npc_id") or n.get("id") or ""),
                "name": str(n.get("name") or ""),
                "role": str(n.get("role") or ""),
            }
            for n in db.list_core_npcs()
        ]
        if is_archived
        else []
    )
    return {
        "status": meta.get("status"),
        "canGenerate": is_archived,
        "generating": campaign_id in _novel_inflight,
        "progress": _novel_progress.get(campaign_id),
        "novels": list_generated_novels(db, cdir),
        "coreNpcs": core_npcs,
    }


@app.get("/api/campaigns/{campaign_id}/novels/{novel_id}")
async def get_single_campaign_novel(campaign_id: str, novel_id: str):
    db = campaign_mgr.get_db(campaign_id)
    cdir = campaign_mgr.campaign_dir(campaign_id)
    try:
        record, content = read_generated_novel(db, cdir, novel_id)
        return {"novel": record, "content": content}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/campaigns/{campaign_id}/novels/generate")
async def start_novel_generation(campaign_id: str, req: NovelGenerateReq):
    db = campaign_mgr.get_db(campaign_id)
    meta = db.get_meta()
    if meta.get("status") != "archived":
        raise HTTPException(
            status_code=409,
            detail="为防止提前剧透，结团小说仅在当前跑团正式结团（archived）后开放生成。",
        )
    if campaign_id in _novel_inflight:
        raise HTTPException(status_code=409, detail="当前跑团正在生成结团小说，请稍候完成。")
    if req.povMode == "npc" and not req.npcId.strip():
        raise HTTPException(status_code=400, detail="选择「核心人物视角」时请指定一位人物。")
    if req.povMode == "custom" and not req.customPov.strip():
        raise HTTPException(status_code=400, detail="选择「自定义视角」时请填写视角说明。")
    asyncio.create_task(_run_novel_generation_background(campaign_id, req))
    return {"started": True}


@app.delete("/api/campaigns/{campaign_id}/novels/{novel_id}")
async def remove_campaign_novel(campaign_id: str, novel_id: str):
    db = campaign_mgr.get_db(campaign_id)
    cdir = campaign_mgr.campaign_dir(campaign_id)
    removed = delete_generated_novel(db, cdir, novel_id)
    if not removed:
        raise HTTPException(status_code=404, detail="未找到该小说版本")
    return {"deleted": True, "id": novel_id}


_PLACEHOLDER_INVESTIGATOR_NAMES = {"", "待定", "未命名", "未命名调查员", "新调查员", "调查员"}


def _extract_mythos_skill_value(sheet: dict[str, Any]) -> int:
    skills = sheet.get("skills")
    if isinstance(skills, list):
        for s in skills:
            if not isinstance(s, dict):
                continue
            nm = str(s.get("name") or "").strip().lower()
            if "克苏鲁神话" in nm or "cthulhu mythos" in nm:
                try:
                    return int(s.get("value") or 0)
                except Exception:
                    return 0
    return 0


def _build_excel_review_prompt(safe_name: str, source_note: str) -> str:
    return (
        f"[玩家关联/上传了已有调查员车卡] `{safe_name}`（{source_note}）已复制到本局明仓目录（不会改动原存档文件）。\n"
        f"请先调用 `inspect_excel_file(relative_path='{safe_name}')` 完整核对这份车卡的年代、身份、属性、技能、SAN、克苏鲁神话、背景经历与随身装备，"
        "**先由你作为守秘人客观判断这位调查员是否适合本局跑团，切勿盲目覆盖导入**：\n"
        "1. **年代与时空适配**：核对原卡年代与本局时代舞台是否吻合或可合理顺延（如年代接近需说明合理年龄递增；若跨度极大则坦诚指出冲突，不可硬塞）；\n"
        "2. **地域、语言与入局边界**：核对国籍/常住地/职业/语言能否自然切入本局舞台，以及哪些不合本局开局边界的旧随身物品应先归入「存放他处」；\n"
        "3. **数值与氛围契合度**：检查老卡的 SAN、克苏鲁神话技能、核心技能强度或过往经历是否会破坏本局基调或需要微调；\n"
        "4. **向玩家给出清晰评估与确认**：若完全适配，说明评估要点（含需暂存他处的旧物/年龄微调建议）并询问是否确认以此卡落盘开局（或先确认后再调 `update_investigator_sheet` 写入本局 `investigator.xlsx`）；若明显不适合，如实说明原因并给出「按本局年代改建平行变体」或「另车新卡」的建议，把最终决定权交给玩家。"
    )


@app.get("/api/investigators/existing")
async def list_existing_investigators(excludeCampaignId: str = ""):
    """List existing local campaigns' investigator Excel sheets for one-click linking during chargen (spoiler-free)."""
    excl = excludeCampaignId.strip()
    items: list[dict[str, Any]] = []
    for meta in campaign_mgr.list_campaigns():
        cid = str(meta.get("id") or "").strip()
        if not cid or cid == excl:
            continue
        try:
            db = campaign_mgr.get_db(cid)
            sheet = db.get_kv("investigator_sheet")
        except Exception:
            continue
        if not isinstance(sheet, dict):
            continue
        name = str(sheet.get("name") or "").strip()
        if name in _PLACEHOLDER_INVESTIGATOR_NAMES:
            continue
        cdir = campaign_mgr.campaign_dir(cid)
        excel_name = str(sheet.get("excelFileName") or "investigator.xlsx").strip() or "investigator.xlsx"
        xlsx_path = cdir / excel_name
        if not xlsx_path.is_file():
            fallback = cdir / "investigator.xlsx"
            if fallback.is_file():
                excel_name = "investigator.xlsx"
                xlsx_path = fallback
            else:
                continue
        vitals = sheet.get("vitals") if isinstance(sheet.get("vitals"), dict) else {}
        mtime = xlsx_path.stat().st_mtime
        items.append(
            {
                "campaignId": cid,
                "campaignTitle": str(meta.get("title") or cid),
                "campaignStatus": str(meta.get("status") or "active"),
                "campaignEra": str(meta.get("era") or ""),
                "campaignLocation": str(meta.get("location") or ""),
                "shelved": bool(meta.get("shelved", False)),
                "name": name,
                "occupation": str(sheet.get("occupation") or ""),
                "age": sheet.get("age"),
                "era": str(sheet.get("era") or meta.get("era") or ""),
                "residence": str(sheet.get("residence") or ""),
                "san": vitals.get("san"),
                "sanMax": vitals.get("sanMax"),
                "hp": vitals.get("hp"),
                "hpMax": vitals.get("hpMax"),
                "mythos": _extract_mythos_skill_value(sheet),
                "excelFileName": excel_name,
                "updatedAt": mtime,
            }
        )
    # Archived (completed veteran) cards first, then most recently updated
    items.sort(key=lambda x: (0 if x["campaignStatus"] == "archived" else 1, -float(x["updatedAt"])))
    return {"investigators": items}


class LinkInvestigatorReq(BaseModel):
    sourceCampaignId: str


@app.post("/api/campaigns/{campaign_id}/link-investigator")
async def link_existing_investigator(campaign_id: str, req: LinkInvestigatorReq):
    """Copy an existing campaign's investigator `.xlsx` into this campaign and ask KP to review suitability."""
    target_db = campaign_mgr.get_db(campaign_id)
    if target_db.get_meta().get("tutorialMode"):
        raise HTTPException(status_code=400, detail="新手引导模式禁止关联已有车卡，请跟随守秘人一步步完成建卡")
    source_id = req.sourceCampaignId.strip()
    if not source_id or source_id == campaign_id:
        raise HTTPException(status_code=400, detail="请选择其他存档中的已有调查员车卡")
    src_dir = campaign_mgr.campaign_dir(source_id)
    if not (src_dir / ".internal" / "state.db").is_file():
        raise HTTPException(status_code=404, detail="未找到来源存档")

    src_db = campaign_mgr.get_db(source_id)
    src_meta = src_db.get_meta()
    src_sheet = src_db.get_kv("investigator_sheet") or {}
    excel_name = str(src_sheet.get("excelFileName") or "investigator.xlsx").strip() or "investigator.xlsx"
    src_xlsx = src_dir / excel_name
    if not src_xlsx.is_file():
        src_xlsx = src_dir / "investigator.xlsx"
        excel_name = "investigator.xlsx"
    if not src_xlsx.is_file():
        raise HTTPException(status_code=404, detail="来源存档中未找到有效的 .xlsx 调查员车卡")

    cdir = campaign_mgr.campaign_dir(campaign_id)
    safe_name = f"linked_{source_id}_{Path(excel_name).name}"
    dst = cdir / safe_name
    dst.write_bytes(src_xlsx.read_bytes())

    inv_name = str(src_sheet.get("name") or "已有调查员").strip()
    inv_occ = str(src_sheet.get("occupation") or "").strip()
    src_title = str(src_meta.get("title") or source_id).strip()
    src_era = str(src_meta.get("era") or src_sheet.get("era") or "").strip()
    occ_part = f"（{inv_occ}）" if inv_occ else ""

    db = campaign_mgr.get_db(campaign_id)
    target_meta = db.get_meta()
    src_rs_id = str(src_meta.get("rulesetId") or BUILTIN_COC7E_ID)
    target_rs_id = str(target_meta.get("rulesetId") or BUILTIN_COC7E_ID)
    src_rs_name = str(src_meta.get("rulesetName") or src_rs_id)

    src_rs_data_raw = src_sheet.get("rulesetData") if isinstance(src_sheet.get("rulesetData"), dict) else {}
    clean_rs_data: dict[str, Any] = {}
    if src_rs_data_raw:
        clean_rs_data = {
            "identity": dict(src_rs_data_raw.get("identity") or {}),
            "extraResources": dict(src_rs_data_raw.get("extraResources") or {}),
            "sections": copy.deepcopy(src_rs_data_raw.get("sections") or {}),
            "cooldowns": {},
        }
    src_skills_all = [
        {"name": str(s.get("name") or ""), "category": str(s.get("category") or "学术"), "base": int(s.get("base") or 1), "value": int(s.get("value") or 0)}
        for s in (src_sheet.get("skills") or [])
        if isinstance(s, dict) and str(s.get("name") or "").strip()
    ]
    non_base_skills = [s for s in src_skills_all if s["value"] != s["base"] or not s["name"].isascii()]
    has_rs_extensions = bool(
        clean_rs_data.get("identity")
        or any(
            (isinstance(v, list) and len(v) > 0) or (isinstance(v, str) and v.strip() and v != "ground")
            for v in (clean_rs_data.get("sections") or {}).values()
        )
    )

    if src_rs_id == target_rs_id and (has_rs_extensions or non_base_skills):
        db.set_kv(
            "linked_investigator_ruleset_draft",
            {
                "sourceCampaignId": source_id,
                "sourceRulesetId": src_rs_id,
                "name": inv_name,
                "rulesetData": clean_rs_data,
                "extraSkills": src_skills_all,
                "vitals": dict(src_sheet.get("vitals") or {}),
            },
        )
    else:
        db.set_kv("linked_investigator_ruleset_draft", None)

    player_entry = {
        "id": f"player-{uuid.uuid4().hex[:8]}",
        "type": "player_action",
        "timestamp": _current_time_str(campaign_id),
        "content": f"关联已有调查员车卡：{inv_name}{occ_part}（来自《{src_title}》· {excel_name}），请守秘人审阅其是否适合本局。",
    }
    db.append_stream_entry(player_entry)
    await hub.broadcast(campaign_id, "stream_entry", {"entry": player_entry})

    source_note = f"来自本机已有存档《{src_title}》{(' · ' + src_era) if src_era else ''}，角色：{inv_name}{occ_part}，原规则包：{src_rs_name} ({src_rs_id})"
    kp_msg = _build_excel_review_prompt(safe_name, source_note)
    if has_rs_extensions or src_rs_id != BUILTIN_COC7E_ID:
        rs_dump = json.dumps(clean_rs_data, ensure_ascii=False)
        skills_dump = ", ".join(
            f"{s['name']}={s['value']}"
            for s in src_skills_all
            if s["value"] > s["base"]
        )
        vitals_dump = json.dumps(src_sheet.get("vitals") or {}, ensure_ascii=False)
        same_rs_hint = (
            "（同规则包：玩家确认采用此卡后，调用 `update_investigator_sheet` 落盘时，系统会自动一并合并原存档的 `rulesetData` 身份/特质/法术槽与专属技能并重算衍生值；如需微调可再调 `update_investigator_ruleset_data`。）"
            if src_rs_id == target_rs_id
            else f"（注意：原卡来自规则包 `{src_rs_id}`，与本局 `{target_rs_id}` 不同，请如实评估跨规则适配性并和玩家商议如何转换。）"
        )
        kp_msg += (
            "\n\n【系统已从原存档数据库完整提取规则包扩展项与技能（标准 .xlsx 不包含这些扩展字段，请以本段为准一并审阅，切勿误判为缺失！）】\n"
            f"- 规则包扩展数据 (`rulesetData`)：{rs_dump}\n"
            f"- 全部非初始技能值：{skills_dump or '无'}\n"
            f"- 原状态值 (`vitals`)：{vitals_dump}\n"
            f"{same_rs_hint}"
        )
    asyncio.create_task(_run_kp_turn(campaign_id, kp_msg))
    return {"linked": True, "fileName": safe_name, "playerEntry": player_entry}


class AutoGenerateTeammateReq(BaseModel):
    relationship: str = "ally"  # 'ally' | 'colleague' | 'stranger'
    entryHook: str = ""


class LinkTeammateReq(BaseModel):
    sourceCampaignId: str
    relationship: str = "ally"
    entryHook: str = ""


class UpdateTeammateReq(BaseModel):
    name: str | None = None
    occupation: str | None = None
    age: int | None = None
    personality: str | None = None
    specialty: str | None = None
    background: str | None = None
    relationship: str | None = None
    entryHook: str | None = None
    rulesetIdentity: dict[str, str] | None = None
    gear: list[str] | None = None
    skills: list[dict[str, Any]] | None = None
    notes: str | None = None


class AskTeammateReq(BaseModel):
    question: str = ""


class OocDiscussReq(BaseModel):
    message: str = ""
    targetTeammateId: str = "all"  # specific teammate id or 'all'
    attachedHandoutIds: list[str] = []


class OocDirectiveReq(BaseModel):
    teammateId: str = ""
    instruction: str = ""
    immediate: bool = False
    oocMessageId: str = ""
    attachedHandoutIds: list[str] = []


def _require_chargen_teammate_slot(db: Any) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
    meta = db.get_meta()
    enabled = bool(meta.get("allowTeammates") or int(meta.get("teammateSlots") or 0) > 0)
    slots = max(2, int(meta.get("teammateSlots") or 0)) if enabled else 0
    if slots <= 0:
        raise HTTPException(status_code=400, detail="本局未开启虚拟队友功能（仅可在新开一局时开启）")
    if meta.get("status") != "chargen":
        raise HTTPException(status_code=400, detail="仅可在车卡阶段配置或移除虚拟队友，正式开演后不可中途增删")
    tm_list = [normalize_teammate(t) for t in (db.get_kv("teammates", []) or []) if isinstance(t, dict)]
    if len(tm_list) >= slots:
        raise HTTPException(status_code=400, detail=f"本局虚拟队友槽位已满（上限 {slots} 位），请先移除已有搭档再更换")
    return meta, tm_list, slots


def _read_investigator_notes_for_teammates(cdir: Path, db: Any) -> str:
    """Read player's public `investigator_notes.md` (with fallback to `player_notes` KV)."""
    notes_path = cdir / "investigator_notes.md"
    if notes_path.exists():
        try:
            txt = notes_path.read_text(encoding="utf-8", errors="ignore").strip()
            if txt and "（暂无记录）" not in txt:
                return txt
        except Exception:
            pass
    raw_notes = db.get_kv("player_notes", []) or []
    if not isinstance(raw_notes, list) or not raw_notes:
        return ""
    lines: list[str] = []
    for n in raw_notes:
        if not isinstance(n, dict):
            continue
        src = str(n.get("source") or "随记").strip()
        q = str(n.get("quote") or "").strip()
        c = str(n.get("comment") or "").strip()
        if q or c:
            lines.append(f"- [{src}] {q} {('｜批注：' + c) if c else ''}".strip())
    return "\n".join(lines)


def _collect_public_npcs_for_blind_teammates(db: Any, stream_with_seq: list[tuple[int, dict[str, Any]]]) -> list[dict[str, Any]]:
    """Collect ONLY already-encountered public NPCs with sanitized public identities (strict zero-spoiler)."""
    from mcp_server.server import _sanitize_public_npc_role

    spoken_ids: set[str] = set()
    spoken_names: set[str] = set()
    for _, e in stream_with_seq:
        if e.get("type") == "npc_speech":
            if e.get("npcId"):
                spoken_ids.add(str(e["npcId"]))
            if e.get("npcName"):
                spoken_names.add(str(e["npcName"]).strip())

    cboard = db.get_kv("character_board", {}) or {}
    board_names = {
        str(c.get("name") or "").strip()
        for c in (cboard.get("characters") or [])
        if isinstance(c, dict) and c.get("name")
    }

    public_list: list[dict[str, Any]] = []
    for npc in db.list_core_npcs_slim():
        nid = str(npc.get("npc_id") or "")
        pub_name = str(npc.get("public_name") or npc.get("name") or "").strip()
        raw_name = str(npc.get("name") or "").strip()
        pres = str(npc.get("presence") or "absent")
        encountered = (
            pres == "present"
            or nid in spoken_ids
            or pub_name in spoken_names
            or raw_name in spoken_names
            or pub_name in board_names
            or raw_name in board_names
        )
        if not encountered or not pub_name:
            continue
        pub_role = str(npc.get("public_role") or "").strip() or _sanitize_public_npc_role(str(npc.get("role") or ""))
        public_list.append(
            {
                "npcId": nid,
                "publicName": pub_name,
                "publicRole": pub_role,
                "presence": pres,
            }
        )
    return public_list


@app.post("/api/campaigns/{campaign_id}/teammates/auto-generate")
async def auto_generate_teammate(campaign_id: str, req: AutoGenerateTeammateReq | None = None):
    """Deterministically generate a skill-complementary virtual teammate during chargen (0 LLM tokens)."""
    db = campaign_mgr.get_db(campaign_id)
    meta, tm_list, _ = _require_chargen_teammate_slot(db)
    sheet = db.get_kv("investigator_sheet") or {}
    rid = str(meta.get("rulesetId") or BUILTIN_COC7E_ID)
    manifest = ruleset_mgr.get_manifest(rid, snapshot=db.get_kv("ruleset_snapshot", None))
    tm = generate_complementary_teammate(
        sheet,
        tm_list,
        ruleset_manifest=manifest,
        era_hint=str(meta.get("era") or ""),
        relationship=req.relationship if req else "ally",
        entry_hook=req.entryHook if req else "",
    )
    tm_list.append(tm)
    db.set_kv("teammates", tm_list)
    await hub.broadcast(campaign_id, "teammates_updated", {"teammates": tm_list})
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=2.5)
    return {"teammate": tm, "teammates": tm_list}


@app.post("/api/campaigns/{campaign_id}/teammates/link-existing")
async def link_existing_teammate(campaign_id: str, req: LinkTeammateReq):
    """Copy an existing campaign's investigator sheet as a guest virtual teammate during chargen (never mutates source)."""
    db = campaign_mgr.get_db(campaign_id)
    _, tm_list, _ = _require_chargen_teammate_slot(db)
    src_cid = req.sourceCampaignId.strip()
    if not src_cid or src_cid == campaign_id:
        raise HTTPException(status_code=400, detail="请选择其他存档的调查员作为客串搭档")
    try:
        src_db = campaign_mgr.get_db(src_cid)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到来源存档")
    src_sheet = src_db.get_kv("investigator_sheet")
    if not isinstance(src_sheet, dict) or not str(src_sheet.get("name") or "").strip() or src_sheet.get("name") == "待车卡":
        raise HTTPException(status_code=400, detail="来源存档尚未完成车卡，无法作为搭档导入")
    src_meta = src_db.get_meta()
    src_title = str(src_meta.get("title") or src_cid)
    used_tones = {str(t.get("avatarTone") or "") for t in tm_list if isinstance(t, dict)}
    tm = build_teammate_from_sheet(
        src_sheet,
        source_label=f"老卡客串（《{src_title}》）",
        existing_tones=used_tones,
        relationship=req.relationship,
        entry_hook=req.entryHook,
    )
    tm_list.append(tm)
    db.set_kv("teammates", tm_list)
    await hub.broadcast(campaign_id, "teammates_updated", {"teammates": tm_list})
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=2.5)
    return {"teammate": tm, "teammates": tm_list}


@app.post("/api/campaigns/{campaign_id}/teammates/import-excel")
async def import_excel_teammate(
    campaign_id: str,
    file: UploadFile = File(...),
    relationship: str = Form("ally"),
    entryHook: str = Form(""),
):
    """Import an external `.xlsx` character sheet as a virtual teammate during chargen."""
    db = campaign_mgr.get_db(campaign_id)
    meta, tm_list, _ = _require_chargen_teammate_slot(db)
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="请上传 .xlsx 格式的角色卡文件")
    raw = await file.read()
    if not raw or len(raw) > 20 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="无效或过大的 .xlsx 文件")

    cdir = campaign_mgr.campaign_dir(campaign_id)
    tmp_path = cdir / ".internal" / f"tm_import_{uuid.uuid4().hex[:8]}.xlsx"
    tmp_path.write_bytes(raw)
    try:
        rid = str(meta.get("rulesetId") or BUILTIN_COC7E_ID)
        snap = db.get_kv("ruleset_snapshot", None)
        excel_mapping = (snap or {}).get("excelMapping") if isinstance(snap, dict) else None
        if not excel_mapping and rid != BUILTIN_COC7E_ID:
            excel_mapping = ruleset_mgr.get_excel_mapping(rid)
        if excel_mapping:
            from mcp_server.excel_sheet import read_mapped_excel_to_state

            parsed = await asyncio.to_thread(read_mapped_excel_to_state, tmp_path, excel_mapping)
        else:
            parsed = await asyncio.to_thread(read_standard_excel_to_state, tmp_path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"解析 .xlsx 角色卡失败：{exc}")
    finally:
        tmp_path.unlink(missing_ok=True)

    used_tones = {str(t.get("avatarTone") or "") for t in tm_list if isinstance(t, dict)}
    tm = build_teammate_from_sheet(
        parsed,
        source_label=f"导入车卡（{Path(file.filename).name}）",
        existing_tones=used_tones,
        relationship=relationship,
        entry_hook=entryHook,
    )
    tm_list.append(tm)
    db.set_kv("teammates", tm_list)
    await hub.broadcast(campaign_id, "teammates_updated", {"teammates": tm_list})
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=2.5)
    return {"teammate": tm, "teammates": tm_list}


class TeammateSettingsReq(BaseModel):
    modelId: str | None = None    # "" / "inherit" = follow KP, or exact ACP modelId
    modelTier: str | None = None  # backward-compatible: 'flash_lite' | 'flash' | 'inherit'


def _resolve_teammate_model_and_thought(
    tier: str = "flash_lite",
    meta: dict[str, Any] | None = None,
    campaign_id: str = "",
) -> tuple[str, str]:
    """Resolve `(model_id, thought_level)` for stateless blind virtual teammate calls."""
    meta_dict = meta or {}
    explicit_id = str(meta_dict.get("teammateModelId") or "").strip()
    t = str(tier or "flash_lite").strip().lower()
    if t not in ("flash_lite", "flash", "inherit"):
        t = "flash_lite"

    if getattr(acp_mgr, "engine_mode", "acp") == "openai_api":
        if explicit_id and explicit_id.lower() != "inherit":
            return (explicit_id, "medium")
        return ("", "low" if t == "flash_lite" else "medium")

    # 1. Exact ACP modelId explicitly selected by player from availableModels
    if explicit_id and explicit_id.lower() != "inherit":
        # Empty thought_level so ACP honors the exact combined modelId (e.g. *-low / *-medium / *-high)
        return (explicit_id, "")

    # 2. Explicitly following KP ("inherit")
    if explicit_id.lower() == "inherit" or t == "inherit":
        kp_mid = ""
        if campaign_id:
            h_cur = acp_mgr.sessions.get(campaign_id)
            if h_cur is not None:
                kp_mid = str(getattr(h_cur, "current_model_id", "") or "").strip()
        if not kp_mid:
            for h in list(acp_mgr.sessions.values()):
                cur = str(getattr(h, "current_model_id", "") or "").strip()
                if cur:
                    kp_mid = cur
                    break
        if kp_mid:
            return (kp_mid, "")
        return (
            str(meta_dict.get("kpModel") or "").strip(),
            str(meta_dict.get("kpThoughtLevel") or "high").strip(),
        )

    # 3. Auto lightweight fallback when player hasn't picked a specific ACP model yet
    cached = getattr(acp_mgr, "_cached_models", None) or []
    if not cached:
        for h in list(acp_mgr.sessions.values()):
            avail = getattr(h, "available_models", None) or []
            if avail:
                cached = avail
                break

    def _find_model(predicate) -> str:
        for m in cached:
            mid = str(m.get("modelId") or m.get("value") or "").strip()
            if mid and predicate(mid.lower()):
                return mid
        return ""

    if t == "flash":
        mid = (
            _find_model(lambda s: "carbon" in s and "medium" in s)
            or _find_model(lambda s: "carbon" in s)
            or _find_model(lambda s: "flash" in s and "lite" not in s)
            or _find_model(lambda s: "flash" in s)
        )
        return (mid, "" if mid else "medium")

    # Default: lightest available model (hydrogen-low / flash-lite / flash)
    mid = (
        _find_model(lambda s: "hydrogen" in s and "low" in s)
        or _find_model(lambda s: "hydrogen" in s)
        or _find_model(lambda s: "flash-lite" in s or "flash_lite" in s)
        or _find_model(lambda s: "flash" in s)
    )
    return (mid, "" if mid else "low")


# IMPORTANT: Static `/teammates/settings` route MUST be declared BEFORE
# `/teammates/{teammate_id}`, otherwise FastAPI captures "settings" as `teammate_id`.
@app.patch("/api/campaigns/{campaign_id}/teammates/settings")
async def update_teammate_settings(campaign_id: str, req: TeammateSettingsReq):
    """Persist the player's chosen model (`teammateModelId` from ACP or fallback `teammateModelTier`) for virtual teammates."""
    db = campaign_mgr.get_db(campaign_id)
    patch: dict[str, Any] = {}
    if req.modelId is not None:
        raw_id = str(req.modelId).strip()
        if len(raw_id) > 120:
            raise HTTPException(status_code=400, detail="模型名称过长")
        if raw_id == "" or raw_id.lower() == "auto":
            patch["teammateModelId"] = ""
            patch["teammateModelTier"] = "flash_lite"
        elif raw_id.lower() == "inherit":
            patch["teammateModelId"] = "inherit"
            patch["teammateModelTier"] = "inherit"
        else:
            patch["teammateModelId"] = raw_id
    elif req.modelTier is not None:
        tier = str(req.modelTier or "flash_lite").strip().lower()
        if tier not in ("flash_lite", "flash", "inherit"):
            raise HTTPException(status_code=400, detail="无效的搭档模型档位（仅支持 flash_lite / flash / inherit）")
        patch["teammateModelTier"] = tier
        patch["teammateModelId"] = "inherit" if tier == "inherit" else ""
    else:
        raise HTTPException(status_code=400, detail="请提供 modelId 或 modelTier")

    meta = db.update_meta(patch)
    await hub.broadcast(campaign_id, "campaign_meta_updated", {"meta": meta})
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=2.5)
    return {
        "meta": meta,
        "teammateModelId": str(meta.get("teammateModelId") or ""),
        "teammateModelTier": str(meta.get("teammateModelTier") or "flash_lite"),
    }


@app.patch("/api/campaigns/{campaign_id}/teammates/{teammate_id}")
async def update_teammate_profile_api(campaign_id: str, teammate_id: str, req: UpdateTeammateReq):
    """Manual chargen-only customization for a virtual teammate (0 LLM tokens)."""
    db = campaign_mgr.get_db(campaign_id)
    meta = db.get_meta()
    if meta.get("status") != "chargen":
        raise HTTPException(status_code=400, detail="仅可在车卡阶段编辑虚拟队友设定，正式开演后已锁定")
    tm_list = [normalize_teammate(t) for t in (db.get_kv("teammates", []) or []) if isinstance(t, dict)]
    idx = next((i for i, t in enumerate(tm_list) if t.get("id") == teammate_id), -1)
    if idx < 0:
        raise HTTPException(status_code=404, detail="未找到该虚拟队友")
    patch = req.model_dump(exclude_none=True)
    try:
        updated = apply_teammate_patch(tm_list[idx], patch, enforce_skill_budget=False)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    tm_list[idx] = updated
    db.set_kv("teammates", tm_list)
    await hub.broadcast(campaign_id, "teammates_updated", {"teammates": tm_list})
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=2.5)
    return {"teammate": updated, "teammates": tm_list}


@app.delete("/api/campaigns/{campaign_id}/teammates/{teammate_id}")
async def delete_teammate(campaign_id: str, teammate_id: str):
    """Remove a configured virtual teammate during chargen only."""
    db = campaign_mgr.get_db(campaign_id)
    meta = db.get_meta()
    if meta.get("status") != "chargen":
        raise HTTPException(status_code=400, detail="正式开演后不可移除虚拟队友")
    tm_list = list(db.get_kv("teammates", []) or [])
    new_list = [t for t in tm_list if not (isinstance(t, dict) and t.get("id") == teammate_id)]
    if len(new_list) == len(tm_list):
        raise HTTPException(status_code=404, detail="未找到该虚拟队友")
    db.set_kv("teammates", new_list)
    await hub.broadcast(campaign_id, "teammates_updated", {"teammates": new_list})
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=2.5)
    return {"deleted": True, "teammates": new_list}


@app.post("/api/campaigns/{campaign_id}/teammates/ooc/discuss")
async def teammate_ooc_discuss(campaign_id: str, req: OocDiscussReq):
    """Dedicated OOC blind discussion with 1 or 2 virtual teammates using the complete 5-layer memory engine.

    Strictly isolated from `kp_memo`, `truth_archive`, and dark-vault NPC secrets; never disturbs main KP session.
    """
    db = campaign_mgr.get_db(campaign_id)
    cdir = campaign_mgr.campaign_dir(campaign_id)
    meta = db.get_meta()
    tm_list = [normalize_teammate(t) for t in (db.get_kv("teammates", []) or []) if isinstance(t, dict)]
    if not tm_list:
        raise HTTPException(status_code=400, detail="当前剧本没有配置同行虚拟队友")

    target_key = (req.targetTeammateId or "all").strip()
    if target_key and target_key != "all":
        targets = [t for t in tm_list if t.get("id") == target_key]
        if not targets:
            raise HTTPException(status_code=404, detail="未找到指定虚拟队友")
    else:
        targets = [t for t in tm_list if t.get("status") != "incapacitated"]
        if not targets:
            raise HTTPException(status_code=400, detail="所有同行队友当前均失去行动能力，无法回应")

    if all(t.get("status") == "incapacitated" for t in targets):
        raise HTTPException(status_code=400, detail="指定队友当前失去行动能力，无法回应")

    user_msg_text = req.message.strip() or "结合目前卷宗、笔记和现场情况，说说你的看法或交涉/行动方案。"
    attached_ids = [str(h).strip() for h in (req.attachedHandoutIds or []) if str(h).strip()]
    target_names = "、".join(t["name"] for t in targets)
    user_ooc = db.add_ooc_message(
        role="user",
        sender_id="player",
        sender_name=f"问 {target_names}" if len(targets) == 1 else "全队 OOC",
        action_kind="discuss",
        content=user_msg_text,
        attached_handout_ids=attached_ids,
    )
    await hub.broadcast(campaign_id, "teammate_ooc_message", {"message": user_ooc})

    stream_with_seq = db.list_stream_with_seq()
    handouts = db.list_handouts()
    public_npcs = _collect_public_npcs_for_blind_teammates(db, stream_with_seq)
    investigator_notes = _read_investigator_notes_for_teammates(cdir, db)
    ooc_history = db.list_ooc_messages(80)

    prompt = build_five_layer_teammate_prompt(
        target_teammates=targets,
        all_teammates=tm_list,
        meta=meta,
        handouts=handouts,
        public_npcs=public_npcs,
        stream_with_seq=stream_with_seq,
        ooc_messages=ooc_history,
        investigator_notes=investigator_notes,
        user_question=user_msg_text,
        attached_handout_ids=attached_ids,
        mode="discuss",
    )

    handle = None
    try:
        tm_model_id, tm_thought = _resolve_teammate_model_and_thought(
            str(meta.get("teammateModelTier") or "flash_lite"),
            meta=meta,
            campaign_id=campaign_id,
        )
        handle = await acp_mgr.create_disposable_session(
            campaign_id=campaign_id,
            campaign_dir=cdir,
            model_id=tm_model_id,
            thought_level=tm_thought,
            role_label="keeper-desk-teammate-ooc",
        )
        raw_reply = await acp_mgr.send_prompt(handle, prompt, suppress_stream=True, timeout=75)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"队友 OOC 回应失败：{exc}")
    finally:
        if handle is not None:
            try:
                await acp_mgr.close_disposable_session(handle)
            except Exception:
                pass

    cleaned = sanitize_leaked_thought_text(raw_reply).strip()
    parsed = parse_ooc_teammate_replies(cleaned, targets)
    tm_by_id = {t["id"]: t for t in tm_list}
    reply_msgs: list[dict[str, Any]] = []
    for item in parsed:
        tm = tm_by_id.get(item["teammateId"]) or targets[0]
        proposal = item.get("actionProposal") or ""
        msg_obj = db.add_ooc_message(
            role="teammate",
            sender_id=tm["id"],
            sender_name=tm["name"],
            avatar_tone=str(tm.get("avatarTone") or "teal"),
            action_kind="proposal" if proposal else "discuss",
            content=item["reply"],
            action_proposal=proposal,
            attached_handout_ids=attached_ids,
        )
        reply_msgs.append(msg_obj)
        await hub.broadcast(campaign_id, "teammate_ooc_message", {"message": msg_obj})

    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=3.0)
    return {"userMessage": user_ooc, "replies": reply_msgs, "messages": db.list_ooc_messages(80)}


@app.post("/api/campaigns/{campaign_id}/teammates/ooc/directive")
async def teammate_ooc_directive(campaign_id: str, req: OocDirectiveReq):
    """Give a tactical directive to a teammate: either queue for next main turn (0 tokens) or hand off immediately to KP."""
    db = campaign_mgr.get_db(campaign_id)
    tm_list = [normalize_teammate(t) for t in (db.get_kv("teammates", []) or []) if isinstance(t, dict)]
    if not tm_list:
        raise HTTPException(status_code=400, detail="当前剧本没有配置同行虚拟队友")

    tm = next((t for t in tm_list if t.get("id") == req.teammateId.strip()), None)
    if not tm:
        tm = next((t for t in tm_list if t.get("status") == "following"), None) or tm_list[0]

    instruction = req.instruction.strip()
    if not instruction:
        raise HTTPException(status_code=400, detail="指挥指令不能为空")

    if req.immediate:
        busy_now = _get_campaign_busy_state(campaign_id)
        if busy_now["busy"]:
            raise HTTPException(status_code=409, detail=busy_now["reason"] or "当前回合尚未结束，请稍候再执行。")
        if tm.get("status") != "following":
            status_err = (
                f"队友「{tm['name']}」尚未在主线中会合，暂无法出面执行主线行动"
                if tm.get("status") == "unmet"
                else f"队友「{tm['name']}」当前状态（{tm.get('status')}）无法出面执行现场行动"
            )
            raise HTTPException(status_code=400, detail=status_err)

        updated_ooc = db.mark_ooc_executed(req.oocMessageId.strip()) if req.oocMessageId.strip() else None
        if not updated_ooc:
            updated_ooc = db.add_ooc_message(
                role="user",
                sender_id="player",
                sender_name=f"指挥 {tm['name']}",
                action_kind="directive",
                content=instruction,
                action_proposal=instruction,
                attached_handout_ids=req.attachedHandoutIds,
                executed=True,
            )
            await hub.broadcast(campaign_id, "teammate_ooc_message", {"message": updated_ooc})
        else:
            await hub.broadcast(campaign_id, "teammate_ooc_updated", {"messages": db.list_ooc_messages(80)})

        # Clear any queued directive on this teammate since we are executing right now
        for t in tm_list:
            if t.get("id") == tm["id"]:
                t["pendingDirective"] = None
        db.set_kv("teammates", tm_list)
        await hub.broadcast(campaign_id, "teammates_updated", {"teammates": tm_list})

        # Append player-side IC action entry and dispatch to KP with explicit default_teammate_id guidance
        attached_ids = [str(h).strip() for h in (req.attachedHandoutIds or []) if str(h).strip()]
        handout_suffix = ""
        if attached_ids:
            hmap = {str(h.get("id")): h for h in db.list_handouts()}
            hnames = [f"《{hmap[h]['title']}》" for h in attached_ids if h in hmap]
            if hnames:
                handout_suffix = f"\n（随身出示/引用卷宗：{'、'.join(hnames)}）"

        display_text = f"【由同行队友「{tm['name']}」出面执行】{instruction}"
        player_entry = {
            "id": f"pl-{uuid.uuid4().hex[:8]}",
            "type": "player_action",
            "timestamp": _current_time_str(campaign_id),
            "content": display_text,
        }
        db.append_stream_entry(player_entry)
        await hub.broadcast(campaign_id, "stream_entry", {"entry": player_entry})

        kp_handoff_prompt = (
            f"主调查员拍板由同行虚拟队友【{tm['name']}】（id=`{tm['id']}`，职业：{tm.get('occupation', '搭档')}，"
            f"性格：{tm.get('personality', '')}）当面出面执行以下方案：\n"
            f"「{instruction}」{handout_suffix}\n\n"
            f"[KP 执行提示] 请直接在主剧情中演出【{tm['name']}】走上前按其性格与上述方案开口/行动的经过。"
            f"若此行动需要技能检定（例如交涉类的说服/话术/魅惑/恐吓，或侦查/锁匠/急救等），"
            f"调用 `request_player_roll` 时请务必传入 `default_teammate_id='{tm['id']}'`，让骰子卡默认切到该队友及其真实技能值由玩家掷骰确认。"
        )
        asyncio.create_task(_run_kp_turn(campaign_id, kp_handoff_prompt))
        sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=2.5)
        return {
            "executed": True,
            "teammate": tm,
            "playerEntry": player_entry,
            "messages": db.list_ooc_messages(80),
        }

    # Deferred directive: 0 tokens now, injected automatically into KP's next turn
    for t in tm_list:
        if t.get("id") == tm["id"]:
            t["pendingDirective"] = instruction[:220]
    db.set_kv("teammates", tm_list)
    ooc_msg = db.add_ooc_message(
        role="user",
        sender_id="player",
        sender_name=f"待执行指挥 → {tm['name']}",
        action_kind="directive",
        content=instruction,
        attached_handout_ids=req.attachedHandoutIds,
        executed=False,
    )
    await hub.broadcast(campaign_id, "teammates_updated", {"teammates": tm_list})
    await hub.broadcast(campaign_id, "teammate_ooc_message", {"message": ooc_msg})
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=2.5)
    return {"queued": True, "teammate": tm, "message": ooc_msg, "teammates": tm_list}


@app.post("/api/campaigns/{campaign_id}/teammates/{teammate_id}/ask")
async def ask_blind_teammate_advice(campaign_id: str, teammate_id: str, req: AskTeammateReq):
    """Legacy convenience endpoint routing directly into the 5-layer blind OOC engine."""
    res = await teammate_ooc_discuss(
        campaign_id,
        OocDiscussReq(message=req.question, targetTeammateId=teammate_id),
    )
    first = (res.get("replies") or [{}])[0]
    return {"entry": first, "replies": res.get("replies") or []}


@app.get("/api/campaigns/{campaign_id}/investigator-excel")
async def download_investigator_excel(campaign_id: str):
    """Sync latest SQLite investigator state into `.xlsx` and stream it to the client (works over local HTTP and E2EE Relay)."""
    from urllib.parse import quote as _url_quote

    db = campaign_mgr.get_db(campaign_id)
    cdir = campaign_mgr.campaign_dir(campaign_id)
    meta = db.get_meta()
    sheet = db.get_kv("investigator_sheet") or {}
    excel_name = Path(str(sheet.get("excelFileName") or "investigator.xlsx").strip() or "investigator.xlsx").name
    if not excel_name.lower().endswith(".xlsx"):
        excel_name = "investigator.xlsx"
    xlsx_path = cdir / excel_name

    # Keep the exported workbook strictly up to date with latest SQLite sheet state
    try:
        if sheet:
            await asyncio.to_thread(
                sync_state_to_excel,
                sheet,
                xlsx_path,
                template_path=campaign_mgr.template_xlsx,
            )
    except Exception:
        if not xlsx_path.is_file():
            fallback = cdir / "investigator.xlsx"
            if fallback.is_file():
                xlsx_path = fallback

    if not xlsx_path.is_file():
        raise HTTPException(status_code=404, detail="当前存档尚未生成有效的 .xlsx 角色卡文件")

    inv_name = re.sub(r'[\\/:*?"<>|\r\n]+', "", str(sheet.get("name") or "").strip())
    camp_title = re.sub(r'[\\/:*?"<>|\r\n]+', "", str(meta.get("title") or "").strip())
    if inv_name and inv_name != "待车卡":
        dl_name = f"{inv_name}_{camp_title}.xlsx" if camp_title else f"{inv_name}_角色卡.xlsx"
    elif camp_title:
        dl_name = f"{camp_title}_角色卡.xlsx"
    else:
        dl_name = excel_name
    dl_name = dl_name[:96]
    if not dl_name.lower().endswith(".xlsx"):
        dl_name += ".xlsx"

    encoded = _url_quote(dl_name)
    raw = xlsx_path.read_bytes()
    return Response(
        content=raw,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename=\"investigator.xlsx\"; filename*=UTF-8''{encoded}",
            "X-Download-Filename": encoded,
            "Cache-Control": "no-store",
        },
    )


@app.post("/api/campaigns/{campaign_id}/import-excel")
async def import_excel_sheet(campaign_id: str, file: UploadFile = File(...)):
    db_check = campaign_mgr.get_db(campaign_id)
    if db_check.get_meta().get("tutorialMode"):
        raise HTTPException(status_code=400, detail="新手引导模式禁止上传外部 Excel 车卡，请跟随守秘人一步步完成建卡")
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="请上传 .xlsx 格式的 CoC 车卡文件")
    cdir = campaign_mgr.campaign_dir(campaign_id)
    safe_name = f"imported_{Path(file.filename).name}"
    dst = cdir / safe_name
    dst.write_bytes(await file.read())

    db = campaign_mgr.get_db(campaign_id)
    player_entry = {
        "id": f"player-{uuid.uuid4().hex[:8]}",
        "type": "player_action",
        "timestamp": _current_time_str(campaign_id),
        "content": f"上传外部调查员车卡：{Path(file.filename).name}，请守秘人审阅其是否适合本局。",
    }
    db.append_stream_entry(player_entry)
    await hub.broadcast(campaign_id, "stream_entry", {"entry": player_entry})

    kp_msg = _build_excel_review_prompt(safe_name, f"外部上传文件 {Path(file.filename).name}")
    asyncio.create_task(_run_kp_turn(campaign_id, kp_msg))
    return {"uploaded": True, "fileName": safe_name, "playerEntry": player_entry}


class McpEventPayload(BaseModel):
    campaign_id: str
    type: str
    payload: dict[str, Any]


@app.post("/internal/mcp-event")
async def internal_mcp_event(evt: McpEventPayload):
    if evt.type == "deferred_dice_card":
        card_entry = evt.payload.get("entry")
        if card_entry:
            if evt.campaign_id in _active_kp_turns:
                _deferred_turn_entries.setdefault(evt.campaign_id, []).append(card_entry)
                db = campaign_mgr.get_db(evt.campaign_id)
                await hub.broadcast(
                    evt.campaign_id,
                    "undo_status_updated",
                    {"undoStatus": _public_undo_status(evt.campaign_id, db)},
                )
            else:
                db = campaign_mgr.get_db(evt.campaign_id)
                db.append_stream_entry(card_entry)
                await hub.broadcast(evt.campaign_id, "stream_entry", {"entry": card_entry})
        return {"ok": True}

    if evt.type == "deferred_madness_bout":
        bout_obj = evt.payload.get("madnessBout")
        if bout_obj is not None:
            if evt.campaign_id in _active_kp_turns:
                _deferred_madness_bout[evt.campaign_id] = bout_obj
                db = campaign_mgr.get_db(evt.campaign_id)
                await hub.broadcast(
                    evt.campaign_id,
                    "undo_status_updated",
                    {"undoStatus": _public_undo_status(evt.campaign_id, db)},
                )
            else:
                await hub.broadcast(evt.campaign_id, "madness_bout_updated", {"madnessBout": bout_obj})
        return {"ok": True}

    if evt.type == "handout_delivered" and evt.campaign_id in _handout_refresh_inflight:
        ho = evt.payload.get("handout")
        if ho:
            await hub.broadcast(evt.campaign_id, "handout_updated", {"handout": ho})
        return {"ok": True}

    await hub.broadcast(evt.campaign_id, evt.type, evt.payload)
    # If another NPC emits speech mid-turn, invalidate any stale preconsult cache for other NPCs
    if evt.type == "stream_entry":
        entry_obj = evt.payload.get("entry") if isinstance(evt.payload, dict) else None
        if isinstance(entry_obj, dict) and entry_obj.get("type") == "npc_speech":
            cached = _turn_preconsulted_npc.get(evt.campaign_id)
            if cached and cached.get("npc_id") != entry_obj.get("npcId"):
                _turn_preconsulted_npc.pop(evt.campaign_id, None)
    if evt.campaign_id in _active_kp_turns and evt.type in (
        "handout_delivered",
        "stream_entry",
        "campaign_meta_updated",
        "investigator_updated",
    ):
        db = campaign_mgr.get_db(evt.campaign_id)
        await hub.broadcast(
            evt.campaign_id,
            "undo_status_updated",
            {"undoStatus": _public_undo_status(evt.campaign_id, db)},
        )
    return {"ok": True}


def _format_npc_dual_turns_block(turns: list[dict[str, Any]]) -> str:
    """Format an NPC's own recent dual-track turns (both raw thoughts and KP-polished spoken words)."""
    if not turns:
        return ""
    lines: list[str] = ["【你最近几轮的双轨互动记录（含你原本的想法与最终实际说出口的话）】"]
    for t in turns:
        ts = t.get("in_game_time", "")
        mode = t.get("mode", "dialogue")
        obs = str(t.get("scene_input") or "").strip()
        raw = str(t.get("raw_response") or "").strip()
        pol = str(t.get("polished_dialogue") or "").strip()
        cue = str(t.get("kp_cue") or "").strip()
        lines.append(f"- [{ts} · {mode}]")
        if obs:
            lines.append(f"  外界情况：{obs}")
        if raw:
            lines.append(f"  你原本的内心反应/答复：{raw}")
        if pol:
            cue_part = f"（动作神态：{cue}）" if cue else ""
            lines.append(f"  你最终实际说出口的话（KP 润色定稿）：「{pol}」{cue_part}")
    return "\n".join(lines)


async def _run_npc_compaction(campaign_id: str, npc_id: str) -> dict[str, Any]:
    """Independent 3-step lossless compaction for a single Core NPC session, preserving its recent dual-track turns."""
    key = (campaign_id, npc_id)
    if key in _npc_compact_inflight:
        return {"compacted": False, "reason": "already_running"}
    _npc_compact_inflight.add(key)
    try:
        db = campaign_mgr.get_db(campaign_id)
        cdir = campaign_mgr.campaign_dir(campaign_id)
        saved_sid = db.get_kv(f"npc_acp_sid:{npc_id}", None)
        host, sid, _ = await acp_mgr.ensure_npc_session(campaign_id, cdir, npc_id, saved_session_id=saved_sid)
        if sid != saved_sid:
            db.set_kv(f"npc_acp_sid:{npc_id}", sid)

        # Step 1: NPC checkpoints its own first-person diary & plan
        step1 = (
            "[系统维护指令] 你的独立会话即将压缩。请立刻调用 `save_my_memory(memory_md=..., current_plan=...)`，"
            "用第一人称把你至今掌握的关键事实、对调查员及其他人的真实看法、撒过的谎或隐瞒的事、以及接下来的打算精炼保存下来。完成后仅回复“已自存”。"
        )
        await acp_mgr.prompt_npc_session(host, sid, step1, timeout=120)

        # Step 2: Native `/compact` on this NPC's session ONLY
        await acp_mgr.prompt_npc_session(host, sid, "/compact", timeout=120)

        # Step 3: Re-anchor own memory + latest 8 dual-track turns (raw + KP-polished!)
        recent_turns = db.list_npc_turns(npc_id, limit=8)
        dual_block = _format_npc_dual_turns_block(recent_turns)
        step3 = (
            "[系统维护指令] 会话已压缩。请先调用 `read_my_memory` 载入你的第一人称核心记忆与当前计划，"
            "并结合下方保留的最近 8 轮双轨对话记录保持记忆连贯（更早的旧话头可随时用 `search_my_past_turns` 按关键词回查 2~3 轮）。完成后仅回复“已就绪”。"
            + (f"\n\n{dual_block}" if dual_block else "")
        )
        _, after_used = await acp_mgr.prompt_npc_session(host, sid, step3, timeout=120)
        return {"compacted": True, "npc_id": npc_id, "afterUsed": after_used}
    finally:
        _npc_compact_inflight.discard(key)


class NpcConsultReq(BaseModel):
    campaign_id: str
    npc_id: str
    scene_observation: str
    mode: str = "dialogue"  # 'dialogue' | 'offstage' | 'prequel'


class TeammateConsultReq(BaseModel):
    campaign_id: str
    teammate_id: str
    trigger_reason: str = ""
    scene_cue: str = ""


@app.post("/internal/teammate-consult")
async def internal_teammate_consult(req: TeammateConsultReq):
    """Wake a following virtual teammate in a strictly blind 5-layer disposable call to speak & act in-character.

    Automatically emits a right-aligned `teammate_speech` bubble into the main chat stream (opposite Core NPCs)
    and returns the teammate's words + intended action/skill to KP.
    """
    db = campaign_mgr.get_db(req.campaign_id)
    cdir = campaign_mgr.campaign_dir(req.campaign_id)
    meta = db.get_meta()
    tm_list = [normalize_teammate(t) for t in (db.get_kv("teammates", []) or []) if isinstance(t, dict)]
    tm = next((t for t in tm_list if t.get("id") == req.teammate_id.strip()), None)
    if not tm:
        raise HTTPException(status_code=404, detail=f"未找到虚拟队友：{req.teammate_id}")
    if tm.get("status") != "following":
        raise HTTPException(
            status_code=400,
            detail=f"队友「{tm['name']}」当前状态为 {tm.get('status')}，无法在现场被唤醒接戏（若为未会合陌生人请先调 set_teammate_status 设为 following）",
        )

    stream_with_seq = db.list_stream_with_seq()
    handouts = db.list_handouts()
    public_npcs = _collect_public_npcs_for_blind_teammates(db, stream_with_seq)
    investigator_notes = _read_investigator_notes_for_teammates(cdir, db)
    ooc_history = db.list_ooc_messages(80)

    prompt = build_ic_wake_teammate_prompt(
        teammate=tm,
        all_teammates=tm_list,
        meta=meta,
        handouts=handouts,
        public_npcs=public_npcs,
        stream_with_seq=stream_with_seq,
        ooc_messages=ooc_history,
        investigator_notes=investigator_notes,
        trigger_reason=req.trigger_reason,
        scene_cue=req.scene_cue,
    )

    handle = None
    try:
        tm_model_id, tm_thought = _resolve_teammate_model_and_thought(
            str(meta.get("teammateModelTier") or "flash_lite"),
            meta=meta,
            campaign_id=req.campaign_id,
        )
        handle = await acp_mgr.create_disposable_session(
            campaign_id=req.campaign_id,
            campaign_dir=cdir,
            model_id=tm_model_id,
            thought_level=tm_thought,
            role_label="keeper-desk-teammate-ic",
        )
        raw_reply = await acp_mgr.send_prompt(handle, prompt, suppress_stream=True, timeout=65)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"唤醒虚拟队友失败：{exc}")
    finally:
        if handle is not None:
            try:
                await acp_mgr.close_disposable_session(handle)
            except Exception:
                pass

    cleaned = sanitize_leaked_thought_text(raw_reply).strip()
    parsed = parse_ic_wake_teammate_reply(cleaned)

    entry = {
        "id": f"tmsp-{uuid.uuid4().hex[:8]}",
        "type": "teammate_speech",
        "timestamp": _current_time_str(req.campaign_id),
        "teammateId": tm["id"],
        "teammateName": tm["name"],
        "teammateOccupation": tm.get("occupation", "同行搭档"),
        "avatarTone": tm.get("avatarTone", "teal"),
        "action": parsed["action"] or None,
        "dialogue": parsed["dialogue"],
        "intendedSkill": parsed["intendedSkill"] or None,
        "intendedGoal": parsed["intendedGoal"] or None,
    }
    db.append_stream_entry(entry)
    await hub.broadcast(req.campaign_id, "stream_entry", {"entry": entry})
    sync_mgr.schedule_auto_push(req.campaign_id, debounce_seconds=3.0)

    sk_hint = (
        f"队友尝试了【{parsed['intendedSkill']}】相关行动（目的：{parsed['intendedGoal'] or '推进眼前局势'}）。"
        f"若当前需要技能检定，请调用 `request_player_roll(skill_name='{parsed['intendedSkill']}', ..., default_teammate_id='{tm['id']}')` 让玩家以队友真实技能值掷骰确认。"
        if parsed["intendedSkill"]
        else "队友的发言气泡已直接显示在聊天流右侧，你无需重复复述其台词，直接顺势演出在场人物的反应与后续发展即可。"
    )
    return {
        "ok": True,
        "teammate_id": tm["id"],
        "teammate_name": tm["name"],
        "action": parsed["action"],
        "dialogue": parsed["dialogue"],
        "intended_skill": parsed["intendedSkill"],
        "intended_goal": parsed["intendedGoal"],
        "entry_id": entry["id"],
        "kp_hint": sk_hint,
    }


@app.post("/internal/npc-consult")
async def internal_npc_consult(req: NpcConsultReq):
    """Consult a Core NPC's isolated self-memorizing ACP session and record the raw half of its dual-track turn."""
    # One-shot idempotency: if Scheme C already preconsulted this exact NPC for the current beat, return cached result once
    if req.mode == "dialogue":
        cached = _turn_preconsulted_npc.get(req.campaign_id)
        if cached and cached.get("npc_id") == req.npc_id:
            _turn_preconsulted_npc.pop(req.campaign_id, None)
            return cached["payload"]

    db = campaign_mgr.get_db(req.campaign_id)
    npc = db.get_core_npc(req.npc_id)
    if not npc:
        raise HTTPException(status_code=404, detail=f"未找到核心角色：{req.npc_id}")

    cdir = campaign_mgr.campaign_dir(req.campaign_id)
    saved_sid = db.get_kv(f"npc_acp_sid:{req.npc_id}", None)
    host, sid, is_fresh = await acp_mgr.ensure_npc_session(
        req.campaign_id, cdir, req.npc_id, saved_session_id=saved_sid
    )
    if sid != saved_sid:
        db.set_kv(f"npc_acp_sid:{req.npc_id}", sid)

    meta = db.get_meta()
    time_label = str(meta.get("inGameTime", "当前"))
    custom_style = _sanitize_legacy_voice_text(str(meta.get("dialogueStyle") or "").strip())
    style_line = (
        f"本局语感基调：{custom_style}"
        if custom_style
        else f"本局舞台：{meta.get('era', '')} · {meta.get('location', '')}（使用干净流畅的现代日常口语，仅古典/古代舞台略带平实古雅但仍说自然活人话）"
    )
    voice_profile = _sanitize_legacy_voice_text(str(npc.get("voice_profile") or "").strip())
    voice_line = f"你的个人性格与表达特征：{voice_profile}" if voice_profile else ""
    def _compose_npc_prompt(fresh_flag: bool) -> str:
        parts: list[str] = []
        if fresh_flag:
            db.pop_unsynced_polished_lines(req.npc_id)
            recent_turns = db.list_npc_turns(req.npc_id, limit=8)
            dual_block = _format_npc_dual_turns_block(recent_turns)
            my_docs = db.list_npc_handouts(req.npc_id)
            doc_titles = "、".join(f"《{d['title']}》" for d in my_docs) if my_docs else "（暂无单独归档原件）"
            my_alarms = db.list_npc_alarms(npc_id=req.npc_id, status="pending")
            alarms_line = (
                "；".join(f"{a['trigger_time_label']}：{a['intention']}" for a in my_alarms)
                if my_alarms
                else "（暂无待办倒计时）"
            )
            parts.append(
                f"你是独立核心角色【{npc['name']}】（身份：{npc['role']}）。{style_line}。"
                + (f"\n{voice_line}" if voice_line else "")
                + "\n"
                "你拥有完全独立的个人视野与专属工具（`read_my_memory` / `save_my_memory` / `set_my_alarm` / `cancel_my_alarm` / `read_my_documents` / `search_my_past_turns`），不知道自己未亲历的事情；"
                "若需核对你自己包里或亲眼过目的文件原件，可调用 `read_my_documents`；若对方提起超过最近 8 轮之外的更早旧话头，可调用 `search_my_past_turns` 按关键词检索自己 2~3 轮过往记录。\n"
                "回复方式（直声出演 · 鲜明性格 · 活人口语）：\n"
                "- **直接用你自己的原声开口**：对话模式下，你写出的台词（用「」标出）会被守秘人尽量原样直接呈给调查员！请充分展现你独有的脾气、情绪起伏、口语节奏与关注焦点（可以急躁、毒舌、嘴硬、吐槽、紧张结巴、直率热心或慢热审慎，完全忠于你的真实人设，不必刻意端着冷静体面）；\n"
                "- **干净自然口语，拒绝陈旧古腔与公文汇报**：除明确的古代/古典背景外，一律使用现代日常生活里的自然口语（如同自然流畅的影视中文字幕口语），拒绝文绉绉或过时的旧白话词句；也不把所有线索打包成工整的战报通稿，按活人真实说话的零碎感与个人偏重自然表达；\n"
                "- 展现真实主观能动性（但守住人物分寸）：你不是被动受审的答录机，也不是等调查员发号施令的跟班。带着你的职业判断、职权范围与个人日程在场——遇局势受挫、新状况或分内事务时，可主动提专业思路、反问试探、顺手办妥自己职权内的杂务；若调查员的做法触及你的底线、利益冲突或你另有紧迫要事，也可直言反对、提议分头，甚至在情势紧迫或确信自身判断时按自己的主意先行一步（是否配合或反驳完全根植于你真实的性格、利害与信任度，切忌为冲突而无端唱反调或刻意叛逆）；\n"
                "- 个人行动倒计时（闹钟）：当你定下明确的时间表、等待底线或分头约定（例如“若 45 分钟后没眉目我就先去某处”或“一小时后查完回旅店汇合”）时，可调用 `set_my_alarm(after_minutes, intention, urgency)` 挂上倒计时（克制使用，仅在真有明确计划时设定；计划作废时用 `cancel_my_alarm` 取消）；\n"
                "- **严格守住自己的三档边界（仅当你确有隐瞒时）**：对照你记忆里「公开可聊 / 有所顾忌 / 非铁证拆穿绝口不提的底牌」的界限——若你本就直爽无愧则自然坦诚；若你确有隐瞒或私心，即便对方套话、施压或常规交涉成功，也只按你的防备松口一点边角或顾忌，未见无法抵赖的铁证或当面拆穿前绝不主动把底牌与完整内幕全盘托出；\n"
                "- 已经说过的提醒或未发生变化的静态姿势不要每轮反复复述，只有真正发生变化或你有新想法/新动作时才提；\n"
                "- 当认知、位置或计划发生实质变化时，顺手调用 `save_my_memory` 自行更新记忆与打算。\n\n"
                f"【你已有的第一人称记忆】\n{npc.get('memory_md') or '（初始状态）'}\n"
                f"【你当前的打算】\n{npc.get('current_plan') or '（按日常行事）'}\n"
                f"【你已定下的个人行动倒计时】\n{alarms_line}\n"
                f"【你手头持有或过目过的文件原件（可调 read_my_documents 翻阅）】\n{doc_titles}"
                + (f"\n\n{dual_block}" if dual_block else "")
            )
        else:
            unsynced = db.pop_unsynced_polished_lines(req.npc_id)
            if unsynced:
                echo_lines = [
                    f"- [{u['in_game_time']}] 「{u['polished_dialogue']}」"
                    + (f"（{u['kp_cue']}）" if u.get("kp_cue") else "")
                    for u in unsynced
                ]
                parts.append(
                    "【上轮你实际对调查员说出口的话（KP 润色定稿，请纳入你自己的对话记忆）】\n"
                    + "\n".join(echo_lines)
                )

        if req.mode == "offstage":
            parts.append(
                f"【幕后时间同步 · 当前 {time_label}】\n{req.scene_observation}\n"
                "按你本人的性格、紧迫感、职权日程与心里惦记的事，用一两句中性简明的话说明你这段时间实际人在哪、主动推进了什么事或打算下一步去办什么（不必默认原地干等）；若位置、认知或计划有更新，顺手调用 `save_my_memory` 自行存盘。"
            )
        elif req.mode == "prequel":
            parts.append(
                f"【前传推演 · {time_label}】\n{req.scene_observation}\n"
                "以第一人称简短说明你的真实反应与下一步行动，并在重要节点调用 `save_my_memory` 记下你的专属记忆。"
            )
        else:
            parts.append(
                f"【当前现场你客观看到/听到的情况 · {time_label}】\n{req.scene_observation}\n"
                f"（{style_line}" + (f"；{voice_line}" if voice_line else "") + "）\n"
                "请跳过编号报告与陈旧古腔，用自然流畅的日常口语**直接写出你要说出口的第一人称原声台词**（用「」括起，守秘人会尽量原样呈给调查员），再附一句此刻的真实内心盘算或动作："
                "充分展现你鲜明的性格脾气、情绪起伏与个人视角（不必强装冷静克制，也不必一口气把所有情况工整打包播报）；"
                "若涉及分内职责可顺手推进，若真与你的立场/紧迫事冲突亦可直言异议、提议分头或自行先办（须贴合你的真实性格与信任度，勿刻意叛逆；若记忆里标注了不愿轻提的顾忌或绝不主动吐露的底牌，未见无法抵赖的铁证前严守防线不主动交底；若对方是记忆里已见过的调查员请直接认人；未变化的静态姿势不必每轮复述；有新认知或计划变更顺手 `save_my_memory`）。"
            )
        return "\n\n".join(parts)

    npc_poisoned = False
    raw_reply = ""
    npc_used = 0
    try:
        raw_reply, npc_used = await acp_mgr.prompt_npc_session(
            host, sid, _compose_npc_prompt(is_fresh), timeout=180
        )
        if _is_poisoned_session_error_text(raw_reply):
            npc_poisoned = True
    except Exception as npc_exc:
        if _is_poisoned_session_error_text(str(npc_exc)):
            npc_poisoned = True
        else:
            raise

    if npc_poisoned:
        await acp_mgr.reset_npc_session(req.campaign_id, req.npc_id)
        db.set_kv(f"npc_acp_sid:{req.npc_id}", "")
        host, sid, _ = await acp_mgr.ensure_npc_session(
            req.campaign_id, cdir, req.npc_id, saved_session_id=None
        )
        db.set_kv(f"npc_acp_sid:{req.npc_id}", sid)
        raw_reply, npc_used = await acp_mgr.prompt_npc_session(
            host, sid, _compose_npc_prompt(True), timeout=180
        )
        if _is_poisoned_session_error_text(raw_reply):
            raise HTTPException(status_code=500, detail=raw_reply.strip())
    db.append_npc_turn(
        npc_id=req.npc_id,
        in_game_time=time_label,
        mode=req.mode,
        scene_input=req.scene_observation,
        raw_response=raw_reply,
    )

    if npc_used >= SOFT_NPC_COMPACT_TOKENS and (req.campaign_id, req.npc_id) not in _npc_compact_inflight:
        asyncio.create_task(_run_npc_compaction(req.campaign_id, req.npc_id))

    return {
        "npc_id": req.npc_id,
        "name": npc["name"],
        "role": npc["role"],
        "voice_profile": voice_profile,
        "raw_response": raw_reply,
    }


@app.post("/api/campaigns/{campaign_id}/npcs/{npc_id}/compact")
async def compact_single_npc(campaign_id: str, npc_id: str):
    return await _run_npc_compaction(campaign_id, npc_id)


# =========================================================================
# Tier-B E2EE Cloud Sync API (Cloudflare Workers + R2)
# =========================================================================

class SyncConfigReq(BaseModel):
    workerUrl: str | None = None
    syncKey: str | None = None
    enabled: bool | None = None
    autoSync: bool | None = None
    deviceName: str | None = None


class ImportPairingReq(BaseModel):
    pairingCode: str
    deviceName: str | None = None


class ResolveConflictReq(BaseModel):
    strategy: str  # 'use_remote' | 'use_local' | 'fork_remote'


class RestoreSnapshotReq(BaseModel):
    rev: int


class ImportLocalCampaignReq(BaseModel):
    sourceDir: str


@app.get("/api/sync/status")
async def get_sync_status():
    return sync_mgr.get_status()


@app.post("/api/sync/generate-key")
async def generate_new_sync_key():
    return {"syncKey": generate_sync_key()}


@app.put("/api/sync/config")
async def update_sync_config(req: SyncConfigReq):
    try:
        res = sync_mgr.update_config(
            worker_url=req.workerUrl,
            sync_key=req.syncKey,
            enabled=req.enabled,
            auto_sync=req.autoSync,
            device_name=req.deviceName,
        )
        if relay_client.enabled:
            await relay_client.restart()
        return res
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


class RelayConfigReq(BaseModel):
    enabled: bool


@app.get("/api/relay/status")
async def get_relay_status():
    return relay_client.get_status()


@app.put("/api/relay/config")
async def update_relay_config(req: RelayConfigReq):
    cfg = _load_runtime_config()
    cfg["remoteRelayEnabled"] = "true" if req.enabled else "false"
    _save_runtime_config(cfg)
    if req.enabled:
        if not sync_mgr.config.worker_url or not sync_mgr.config.sync_key:
            raise HTTPException(status_code=400, detail="请先配置云同步 Worker 地址与密钥，再开启手机远程连接")
        await relay_client.start()
    else:
        await relay_client.stop()
    return relay_client.get_status()


@app.get("/api/sync/pairing-code")
async def get_sync_pairing_code():
    if not sync_mgr.config.worker_url or not sync_mgr.config.sync_key:
        raise HTTPException(status_code=400, detail="请先配置服务端地址和同步密钥")
    return {
        "pairingCode": encode_pairing_code(sync_mgr.config.worker_url, sync_mgr.config.sync_key),
        "workerUrl": sync_mgr.config.worker_url,
    }


@app.post("/api/sync/import-pairing")
async def import_sync_pairing(req: ImportPairingReq):
    try:
        url, key = decode_pairing_code(req.pairingCode)
        status = sync_mgr.update_config(
            worker_url=url,
            sync_key=key,
            enabled=True,
            auto_sync=True,
            device_name=req.deviceName,
        )
        test_res = await sync_mgr.test_and_init_vault()
        return {"ok": True, "status": status, "test": test_res}
    except (ValueError, PermissionError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"连接同步服务失败：{e}")


@app.post("/api/sync/test")
async def test_sync_connection():
    try:
        return await sync_mgr.test_and_init_vault()
    except (ValueError, PermissionError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"连接同步服务失败：{e}")


@app.get("/api/sync/campaigns")
async def list_cloud_campaigns():
    try:
        items = await sync_mgr.list_remote_campaigns()
        return {"campaigns": items}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"拉取云端战役列表失败：{e}")


@app.post("/api/sync/check")
async def check_cloud_updates():
    return await sync_mgr.check_remote_updates()


@app.post("/api/sync/campaigns/{campaign_id}")
async def sync_single_campaign(campaign_id: str, forceBase: bool = False):
    res = await sync_mgr.sync_campaign(campaign_id, force_base=forceBase)
    return {**res, "status": sync_mgr.get_status()}


@app.post("/api/sync/now")
async def sync_all_campaigns():
    """Sync all local campaigns + pull any remote-only campaigns."""
    if not sync_mgr.is_ready:
        raise HTTPException(status_code=400, detail="请先开启并配置云端同步")
    results: dict[str, Any] = {}
    local_ids = {m["id"] for m in campaign_mgr.list_campaigns()}
    try:
        remotes = await sync_mgr.list_remote_campaigns()
        remote_ids = {r["campaignId"] for r in remotes}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"连接云端失败：{e}")

    for cid in sorted(local_ids | remote_ids):
        results[cid] = await sync_mgr.sync_campaign(cid)
    return {"ok": True, "results": results, "status": sync_mgr.get_status()}


@app.post("/api/sync/campaigns/{campaign_id}/conflict")
async def resolve_sync_conflict(campaign_id: str, req: ResolveConflictReq):
    try:
        res = await sync_mgr.resolve_conflict(campaign_id, req.strategy)
        return {**res, "status": sync_mgr.get_status()}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"解决冲突失败：{e}")


@app.get("/api/sync/campaigns/{campaign_id}/snapshots")
async def list_campaign_snapshots(campaign_id: str):
    try:
        return await sync_mgr.list_snapshots(campaign_id)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"获取历史快照失败：{e}")


@app.post("/api/sync/campaigns/{campaign_id}/restore")
async def restore_campaign_snapshot(campaign_id: str, req: RestoreSnapshotReq):
    try:
        res = await sync_mgr.restore_snapshot(campaign_id, req.rev)
        return {**res, "status": sync_mgr.get_status()}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"恢复历史快照失败：{e}")


@app.post("/api/sync/import-local")
async def import_local_campaign_dir(req: ImportLocalCampaignReq):
    try:
        meta = campaign_mgr.import_campaign_directory(req.sourceDir)
        sync_mgr.schedule_auto_push(meta["id"], debounce_seconds=0.0)
        return {"ok": True, "campaign": meta}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/mcp/keeper/{campaign_id}")
async def mcp_keeper_http(campaign_id: str, request: Request):
    """In-process Streamable HTTP MCP endpoint for coc7-keeper-mcp (<5ms preload)."""
    try:
        cdir = campaign_mgr.campaign_dir(campaign_id)
        db = campaign_mgr.get_db(campaign_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到该跑团存档")
    return await handle_keeper_mcp_request(
        request,
        campaign_id=campaign_id,
        db=db,
        campaign_dir=cdir,
        history_file=campaign_mgr.history_file,
        bridge_url=BRIDGE_EVENT_URL,
        ruleset_mgr=ruleset_mgr,
    )


# =========================================================================
# Declarative Ruleset Pack Management, Local FTS5 KB & Campaign State
# =========================================================================


@app.get("/api/rulesets")
async def list_rulesets():
    return {"rulesets": ruleset_mgr.list_rulesets()}


@app.get("/api/rulesets/{ruleset_id}")
async def get_ruleset_detail(ruleset_id: str):
    m = ruleset_mgr.get_manifest(ruleset_id)
    if not m:
        raise HTTPException(status_code=404, detail=f"未找到规则包：{ruleset_id}")
    return {"ruleset": m}


@app.post("/api/rulesets/import")
async def import_ruleset_pack(file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="请上传 .zip 格式的规则包")
    data = await file.read()
    if len(data) > 30 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="规则包文件不能超过 30 MB")
    try:
        installed = await asyncio.to_thread(ruleset_mgr.import_ruleset_zip, data)
        return {"ok": True, "ruleset": installed, "rulesets": ruleset_mgr.list_rulesets()}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/api/rulesets/{ruleset_id}")
async def delete_ruleset_pack(ruleset_id: str):
    try:
        res = ruleset_mgr.delete_ruleset(ruleset_id)
        return {**res, "rulesets": ruleset_mgr.list_rulesets()}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/rulesets/{ruleset_id}/consent")
async def consent_ruleset_external(ruleset_id: str):
    try:
        res = ruleset_mgr.grant_external_consent(ruleset_id)
        return {**res, "ruleset": ruleset_mgr.get_manifest(ruleset_id), "rulesets": ruleset_mgr.list_rulesets()}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/rulesets/{ruleset_id}/kb")
async def query_ruleset_knowledge_base(
    ruleset_id: str,
    q: str = "",
    category: str = "",
    limit: int = 12,
    campaignId: str = "",
):
    snap = None
    if campaignId.strip():
        try:
            snap = campaign_mgr.get_db(campaignId.strip()).get_kv("ruleset_snapshot", None)
        except Exception:
            snap = None
    items = ruleset_mgr.query_kb(ruleset_id, q, category=category, limit=limit, snapshot=snap)
    return {"rulesetId": ruleset_id, "query": q, "category": category, "items": items}


@app.get("/api/rulesets/{ruleset_id}/scenarios")
async def list_ruleset_bundled_scenarios(ruleset_id: str):
    return {"rulesetId": ruleset_id, "scenarios": ruleset_mgr.list_bundled_scenarios(ruleset_id)}


@app.get("/api/rulesets/{ruleset_id}/remote-modules/{source_id}")
async def search_ruleset_remote_modules(ruleset_id: str, source_id: str, q: str = ""):
    proxy = resolve_archive_proxy(campaign_mgr.history_file)
    try:
        return await ruleset_mgr.search_remote_module_source(ruleset_id, source_id, query=q, proxy_url=proxy)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class UpdateCampaignRulesetStateReq(BaseModel):
    sectionId: str = ""
    sectionValue: Any = None
    identityPatch: dict[str, Any] | None = None
    castAbility: dict[str, Any] | None = None  # { name, cost, useHpFallback?: bool, sectionId?: str }
    lockSlotSwapSectionId: str = ""


@app.put("/api/campaigns/{campaign_id}/ruleset-state")
async def update_campaign_ruleset_state(campaign_id: str, req: UpdateCampaignRulesetStateReq):
    """Update player-interactive ruleset state (status mode toggle, composed abilities/spells, or casting resource spend)."""
    db = campaign_mgr.get_db(campaign_id)
    meta = db.get_meta()
    sheet = db.get_kv("investigator_sheet")
    if not sheet:
        raise HTTPException(status_code=404, detail="未找到角色卡")

    rs_data = dict(sheet.get("rulesetData") or {})
    rs_data.setdefault("identity", {})
    rs_data.setdefault("extraResources", {})
    rs_data.setdefault("sections", {})
    rs_data.setdefault("cooldowns", {})
    rs_data.setdefault("slotSwapUnlocked", {})

    rid = str(meta.get("rulesetId") or BUILTIN_COC7E_ID)
    manifest = ruleset_mgr.get_manifest(rid, snapshot=db.get_kv("ruleset_snapshot", None))

    if req.lockSlotSwapSectionId.strip():
        swap_map = dict(rs_data.get("slotSwapUnlocked") or {})
        swap_map[req.lockSlotSwapSectionId.strip()] = False
        rs_data["slotSwapUnlocked"] = swap_map

    if isinstance(req.identityPatch, dict):
        rs_data["identity"] = {**rs_data["identity"], **req.identityPatch}
    if req.sectionId.strip():
        sid = req.sectionId.strip()
        new_val = req.sectionValue
        # Enforce declarative slot capacity and rest-gated swap lock on abilities sections
        sec_def = None
        if isinstance(manifest, dict):
            for s in (manifest.get("sheet") or {}).get("customSections") or []:
                if isinstance(s, dict) and s.get("id") == sid:
                    sec_def = s
                    break
        if sec_def and sec_def.get("kind") == "abilities" and isinstance(new_val, list):
            slot_key = str(sec_def.get("slotResourceKey") or "").strip()
            swap_hours = float(sec_def.get("swapRestHours") or 0)
            new_prepared = [
                it for it in new_val if isinstance(it, dict) and it.get("prepared", True) is not False
            ]
            if slot_key:
                raw_lim = (rs_data.get("extraResources") or {}).get(slot_key)
                if raw_lim is not None:
                    try:
                        slot_lim = int(raw_lim)
                        if len(new_prepared) > slot_lim:
                            raise HTTPException(
                                status_code=400,
                                detail=f"「{sec_def.get('title', sid)}」准备槽位已满（最多 {slot_lim} 个）",
                            )
                    except ValueError:
                        pass
            swap_unlocked = bool((rs_data.get("slotSwapUnlocked") or {}).get(sid))
            if swap_hours > 0 and meta.get("status") != "chargen" and not swap_unlocked:
                prev_raw = (rs_data.get("sections") or {}).get(sid)
                prev_list = prev_raw if isinstance(prev_raw, list) else []
                prev_prepared_names = {
                    str(it.get("name") or "").strip()
                    for it in prev_list
                    if isinstance(it, dict) and it.get("prepared", True) is not False and str(it.get("name") or "").strip()
                }
                new_prepared_names = {
                    str(it.get("name") or "").strip()
                    for it in new_prepared
                    if str(it.get("name") or "").strip()
                }
                removed_prepared = prev_prepared_names - new_prepared_names
                if removed_prepared:
                    h_label = int(swap_hours) if swap_hours.is_integer() else swap_hours
                    raise HTTPException(
                        status_code=400,
                        detail=f"非休整期不可卸下或替换已装槽项目（需长休满 {h_label} 小时后解锁换槽）",
                    )
        rs_data["sections"] = {**rs_data["sections"], sid: new_val}

    cast_note = ""
    if isinstance(req.castAbility, dict):
        cost = max(0, int(req.castAbility.get("cost") or 0))
        ab_name = str(req.castAbility.get("name") or "能力").strip()
        use_hp = bool(req.castAbility.get("useHpFallback"))
        vitals = sheet.get("vitals") or {}
        cur_mp = int(vitals.get("mp", 0) or 0)
        cur_hp = int(vitals.get("hp", 0) or 0)
        if not use_hp:
            if cost > cur_mp:
                raise HTTPException(status_code=400, detail=f"当前魔法值不足（需要 {cost}，剩余 {cur_mp}）")
            vitals["mp"] = cur_mp - cost
            cast_note = f"发动「{ab_name}」（消耗 {cost} 点 MP，剩余 {vitals['mp']}）"
        else:
            if cost >= cur_hp:
                raise HTTPException(status_code=400, detail=f"当前体力不足以血代蓝（需要 {cost}，剩余 {cur_hp}）")
            vitals["hp"] = cur_hp - cost
            cast_note = f"奋力一搏发动「{ab_name}」（消耗 {cost} 点体力，剩余 {vitals['hp']}）"
        sheet["vitals"] = vitals
        # Casting closes any open rest-swap window on that section (or all sections)
        cast_sec_id = str(req.castAbility.get("sectionId") or "").strip()
        swap_map = dict(rs_data.get("slotSwapUnlocked") or {})
        if cast_sec_id and swap_map.get(cast_sec_id):
            swap_map[cast_sec_id] = False
            rs_data["slotSwapUnlocked"] = swap_map
        elif any(swap_map.values()):
            rs_data["slotSwapUnlocked"] = {k: False for k in swap_map}

    sheet["rulesetData"] = rs_data
    if manifest:
        sheet = apply_ruleset_sheet_overrides(sheet, manifest)

    db.set_kv("investigator_sheet", sheet)
    await hub.broadcast(campaign_id, "sheet_updated", {"investigator": sheet})
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=1.5)
    return {"ok": True, "investigator": sheet, "note": cast_note}


@app.get("/mcp/keeper/{campaign_id}")
async def mcp_keeper_http_get(campaign_id: str):
    return Response(status_code=405)


@app.post("/mcp/npc/{campaign_id}/{npc_id}")
async def mcp_npc_http(campaign_id: str, npc_id: str, request: Request):
    """In-process Streamable HTTP MCP endpoint for isolated coc7-npc-memory."""
    try:
        db = campaign_mgr.get_db(campaign_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到该跑团存档")
    return await handle_npc_mcp_request(
        request,
        campaign_id=campaign_id,
        npc_id=npc_id,
        db=db,
    )


@app.get("/mcp/npc/{campaign_id}/{npc_id}")
async def mcp_npc_http_get(campaign_id: str, npc_id: str):
    return Response(status_code=405)


def _evaluate_undo_eligibility(campaign_id: str, db: Any) -> dict[str, Any]:
    """Strict server-side anti-cheat evaluator for undoing the latest player turn.

    Never allows undoing rolled/previewed dice, mandatory SC/combat cards, hidden/rule rolls,
    NPC memory turns, handout acquisitions, clock progression, or vitals/madness changes.
    """
    entries = db.list_stream_entries()
    last_idx: int | None = None
    for idx in range(len(entries) - 1, -1, -1):
        if entries[idx].get("type") == "player_action":
            last_idx = idx
            break

    if last_idx is None:
        return {
            "allowed": False,
            "targetEntryId": None,
            "reason": "暂无可撤回的玩家回合",
            "turnEntryIds": [],
            "pendingRollIds": [],
        }

    last_player = entries[last_idx]
    target_id = str(last_player.get("id") or "")
    turn_entries = entries[last_idx:]
    trail = entries[last_idx + 1 :]

    def _deny(reason: str) -> dict[str, Any]:
        return {
            "allowed": False,
            "targetEntryId": target_id,
            "reason": reason,
            "turnEntryIds": [],
            "pendingRollIds": [],
        }

    bout = db.get_kv("madness_bout", None)
    deferred_bout = _deferred_madness_bout.get(campaign_id)
    if (bout and bout.get("active")) or (deferred_bout and deferred_bout.get("active")):
        return _deny("疯狂发作期间已锁定，禁止撤回")

    if last_player.get("madnessMeta"):
        return _deny("疯狂冲动触发的行动不可撤回")

    pending_roll_ids: list[str] = []
    combined_trail = list(trail) + list(_deferred_turn_entries.get(campaign_id) or [])
    for e in combined_trail:
        etype = e.get("type")
        if etype == "dice_result":
            return _deny("本轮已产生检定结果，禁止撤回")
        if etype == "dice_card":
            req_obj = e.get("request") or {}
            status = str(e.get("status") or "")
            kind = str(req_obj.get("kind") or "skill")
            roll_id = str(req_obj.get("id") or "")
            has_preview = bool(e.get("preview")) or bool(
                roll_id and db.get_kv(f"roll_preview:{roll_id}")
            )
            if status == "resolved" or has_preview:
                return _deny("本轮已掷骰产生点数，禁止撤回")
            if kind in ("sanity", "combat_defense"):
                return _deny("本轮已触发强制理智/受击检定，禁止撤回")
            if roll_id:
                pending_roll_ids.append(roll_id)
        elif etype == "handout_delivered":
            return _deny("本轮已获取新档案线索，禁止撤回")
        elif etype == "npc_speech":
            return _deny("本轮已有角色实质回应并记入记忆，禁止撤回")
        elif etype == "system_divider":
            return _deny("跨阶段节点不可撤回")

    guard = db.get_kv("last_turn_guard", None)
    if isinstance(guard, dict) and guard.get("playerEntryId") == target_id:
        meta_now = db.get_meta()
        sheet_now = db.get_kv("investigator_sheet") or {}
        vitals_now = sheet_now.get("vitals") or {}
        vitals_before = guard.get("vitals") or {}
        for k in ("hp", "mp", "san", "luck"):
            if vitals_now.get(k) != vitals_before.get(k):
                return _deny("本轮已发生角色状态或数值变动，禁止撤回")
        if str(sheet_now.get("madnessState", "清醒")) != str(guard.get("madnessState", "清醒")):
            return _deny("本轮已发生理智状态变动，禁止撤回")
        if (
            int(meta_now.get("day", 1)) != int(guard.get("day", 1))
            or int(meta_now.get("clockMinutes", 0)) != int(guard.get("clockMinutes", 0))
        ):
            return _deny("本轮已推进游戏时间与局势，禁止撤回")
        if db.count_npc_turns() > int(guard.get("npcTurnCount", 0)):
            return _deny("本轮已有角色实质回应并记入记忆，禁止撤回")
        # Neutral umbrella phrasing so hidden rolls are NEVER leaked!
        if db.get_secret_roll_seq() > int(guard.get("secretRollSeq", 0)):
            return _deny("本轮已触发局势检定或状态演进，不可撤回")

    return {
        "allowed": True,
        "targetEntryId": target_id,
        "reason": "",
        "turnEntryIds": [str(e.get("id") or "") for e in turn_entries if e.get("id")],
        "pendingRollIds": pending_roll_ids,
    }


def _public_undo_status(campaign_id: str, db: Any) -> dict[str, Any]:
    ev = _evaluate_undo_eligibility(campaign_id, db)
    return {
        "allowed": bool(ev["allowed"]),
        "targetEntryId": ev["targetEntryId"],
        "reason": str(ev["reason"] or ""),
    }


@app.post("/api/campaigns/{campaign_id}/undo-last-turn")
async def undo_last_turn(campaign_id: str):
    """Safely undo the latest player turn (including cancelling an in-flight KP deduction) ONLY when all anti-cheat guards pass."""
    db = campaign_mgr.get_db(campaign_id)
    ev = _evaluate_undo_eligibility(campaign_id, db)
    if not ev["allowed"]:
        raise HTTPException(status_code=409, detail=ev["reason"] or "当前回合不可撤回")

    # If KP is currently deducing this turn, abort it cleanly before rolling back state
    if campaign_id in _active_kp_turns:
        cur_sid = _active_kp_stream_ids.get(campaign_id)
        if cur_sid:
            _cancelled_turn_ids.add(cur_sid)
        cur_task = _active_kp_tasks.get(campaign_id)
        # Terminate ACP subprocess first so no further MCP tool calls can execute
        db.set_acp_session_id(None)
        await acp_mgr.reset_campaign_session(campaign_id)
        if cur_task and not cur_task.done():
            cur_task.cancel()
            try:
                await asyncio.wait_for(asyncio.gather(cur_task, return_exceptions=True), timeout=1.5)
            except Exception:
                pass
        _active_kp_turns.discard(campaign_id)
        _active_kp_tasks.pop(campaign_id, None)
        _active_kp_stream_ids.pop(campaign_id, None)
        _deferred_turn_entries.pop(campaign_id, None)
        _deferred_madness_bout.pop(campaign_id, None)
        await hub.broadcast(campaign_id, "focus", {"text": None})
        if cur_sid:
            await hub.broadcast(
                campaign_id,
                "kp_stream_end",
                {"id": cur_sid, "entry": None, "cancelled": True},
            )
        # Re-verify anti-cheat guards in case an irreversible tool committed milliseconds before cancel
        ev = _evaluate_undo_eligibility(campaign_id, db)
        if not ev["allowed"]:
            await hub.broadcast(
                campaign_id,
                "undo_status_updated",
                {"undoStatus": _public_undo_status(campaign_id, db)},
            )
            raise HTTPException(status_code=409, detail=ev["reason"] or "本轮已产生不可撤回的状态演进")

    entries_before = db.list_stream_entries()
    target_entry = next((e for e in entries_before if e.get("id") == ev["targetEntryId"]), None)
    guard = db.get_kv("last_turn_guard", None)

    restored_text = ""
    if isinstance(guard, dict) and guard.get("playerEntryId") == ev["targetEntryId"]:
        restored_text = str(guard.get("rawText") or "")
    elif target_entry:
        content = str(target_entry.get("content") or "")
        if not content.startswith("（向对方出示以下"):
            restored_text = content

    restored_handout_ids = [
        str(h.get("id"))
        for h in ((target_entry or {}).get("attachedHandouts") or [])
        if isinstance(h, dict) and h.get("id")
    ]
    restored_note_ids = [
        str(n.get("id"))
        for n in ((target_entry or {}).get("attachedNotes") or [])
        if isinstance(n, dict) and n.get("id")
    ]

    db.delete_stream_entries(ev["turnEntryIds"])
    if ev["pendingRollIds"]:
        db.delete_pending_rolls(ev["pendingRollIds"])
    # If the undone turn inserted an act_divider, cleanly roll back meta["acts"] & currentAct
    removed_set = set(ev["turnEntryIds"])
    meta_cur = db.get_meta()
    acts_cur = meta_cur.get("acts")
    if isinstance(acts_cur, list) and any(str(a.get("id")) in removed_set for a in acts_cur if isinstance(a, dict)):
        kept_acts = [a for a in acts_cur if isinstance(a, dict) and str(a.get("id")) not in removed_set]
        meta_updated = db.update_meta({"acts": kept_acts})
        meta_updated["currentAct"] = kept_acts[-1] if kept_acts else None
        db.set_kv("campaign_meta", meta_updated)
        prev_act = kept_acts[-1] if kept_acts else None
        if prev_act:
            db.set_act_reminder_state(
                {
                    "baseTurns": int(prev_act.get("turnIndex") or 0),
                    "baseDay": int(prev_act.get("day") or 1),
                    "lastActTurns": int(prev_act.get("turnIndex") or 0),
                    "resetCount": 0,
                }
            )
        await hub.broadcast(campaign_id, "campaign_meta_updated", {"meta": meta_updated})

    # Refund atomic cast resource deductions (MP/HP & slot swap unlock) and restore pending compose draft on undo
    restored_cast: dict[str, Any] | None = None
    if isinstance(guard, dict) and guard.get("playerEntryId") == ev["targetEntryId"]:
        cast_rb = guard.get("castRollback")
        if isinstance(cast_rb, dict):
            sheet_rb = db.get_kv("investigator_sheet")
            if isinstance(sheet_rb, dict):
                vitals_rb = dict(sheet_rb.get("vitals") or {})
                if cast_rb.get("mp") is not None:
                    vitals_rb["mp"] = int(cast_rb["mp"])
                if cast_rb.get("hp") is not None:
                    vitals_rb["hp"] = int(cast_rb["hp"])
                sheet_rb["vitals"] = vitals_rb
                rs_rb = dict(sheet_rb.get("rulesetData") or {})
                if cast_rb.get("slotSwapUnlocked") is not None:
                    rs_rb["slotSwapUnlocked"] = copy.deepcopy(cast_rb["slotSwapUnlocked"])
                    sheet_rb["rulesetData"] = rs_rb
                elif "slotSwapUnlocked" in rs_rb:
                    rs_rb.pop("slotSwapUnlocked", None)
                    sheet_rb["rulesetData"] = rs_rb
                db.set_kv("investigator_sheet", sheet_rb)
                try:
                    sync_state_to_excel(
                        sheet_rb,
                        campaign_mgr.campaign_dir(campaign_id)
                        / sheet_rb.get("excelFileName", "investigator.xlsx"),
                        template_path=campaign_mgr.template_xlsx,
                    )
                except Exception:
                    pass
                await hub.broadcast(campaign_id, "sheet_updated", {"investigator": sheet_rb})
            if isinstance(cast_rb.get("attachedCast"), dict):
                restored_cast = dict(cast_rb["attachedCast"])
        comp_rb = guard.get("composeRollback")
        if isinstance(comp_rb, dict) and comp_rb.get("hadDraft"):
            db.set_kv("pending_ability_draft", comp_rb.get("prevDraft"))
            auto_sec = str(comp_rb.get("autoEnrolledSectionId") or "").strip()
            if auto_sec and isinstance(comp_rb.get("prevSectionList"), list):
                sheet_rb2 = db.get_kv("investigator_sheet")
                if isinstance(sheet_rb2, dict):
                    rs_rb2 = dict(sheet_rb2.get("rulesetData") or {})
                    secs_rb2 = dict(rs_rb2.get("sections") or {})
                    secs_rb2[auto_sec] = comp_rb["prevSectionList"]
                    rs_rb2["sections"] = secs_rb2
                    sheet_rb2["rulesetData"] = rs_rb2
                    db.set_kv("investigator_sheet", sheet_rb2)
                    try:
                        sync_state_to_excel(
                            sheet_rb2,
                            campaign_mgr.campaign_dir(campaign_id)
                            / sheet_rb2.get("excelFileName", "investigator.xlsx"),
                            template_path=campaign_mgr.template_xlsx,
                        )
                    except Exception:
                        pass
                    await hub.broadcast(campaign_id, "sheet_updated", {"investigator": sheet_rb2})

    db.set_kv("last_turn_guard", None)

    # Reset KP ACP session so the LLM conversation history also forgets the undone turn cleanly
    db.set_acp_session_id(None)
    await acp_mgr.reset_campaign_session(campaign_id)

    remaining = db.list_stream_entries()
    undo_status = _public_undo_status(campaign_id, db)
    await hub.broadcast(
        campaign_id,
        "turn_undone",
        {
            "entries": remaining,
            "undoStatus": undo_status,
            "removedEntryIds": ev["turnEntryIds"],
        },
    )
    sync_mgr.schedule_auto_push(campaign_id, debounce_seconds=0.0)
    _active_kp_turns.discard(campaign_id)
    _reaction_beats_inflight.discard(campaign_id)
    await _broadcast_busy_state(campaign_id)
    return {
        "undone": True,
        "removedEntryIds": ev["turnEntryIds"],
        "restoredText": restored_text,
        "restoredHandoutIds": restored_handout_ids,
        "restoredNoteIds": restored_note_ids,
        "restoredCast": restored_cast,
        "entries": remaining,
        "undoStatus": undo_status,
    }


@app.websocket("/ws/{campaign_id}")
async def ws_campaign(ws: WebSocket, campaign_id: str):
    await hub.connect(campaign_id, ws)
    try:
        await ws.send_json({"type": "busy_state_changed", "payload": _get_campaign_busy_state(campaign_id)})
    except Exception:
        pass
    pending_dl = _pending_module_downloads.get(campaign_id)
    if pending_dl and pending_dl.get("prompt"):
        try:
            await ws.send_json({"type": "prequel_download_needed", "payload": pending_dl["prompt"]})
        except Exception:
            pass
    try:
        while True:
            # Keepalive / optional ping
            await ws.receive_text()
    except WebSocketDisconnect:
        hub.disconnect(campaign_id, ws)


# Serve built frontend in production if dist/ exists (unless disabled in relay-only mode)
_DIST_DIR = (
    Path(getattr(sys, "_MEIPASS", "")) / "frontend_dist"
    if getattr(sys, "frozen", False)
    else _PROJECT_ROOT / "frontend" / "dist"
)
_STATIC_UI_DISABLED = os.environ.get("KEEPER_DESK_DISABLE_STATIC_UI", "").strip().lower() in ("1", "true", "yes")
if _DIST_DIR.exists() and not _STATIC_UI_DISABLED:
    app.mount("/", StaticFiles(directory=str(_DIST_DIR), html=True), name="static")
