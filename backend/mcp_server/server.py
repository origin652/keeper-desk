"""coc7-keeper-mcp: Official CoC 7th Edition Keeper Rulebook MCP Server.

Runs over stdio, mounted per-campaign into official `agy acp` sessions.
Persists all secret KP state in `.internal/state.db`, syncs investigator sheet
to `investigator.xlsx` without touching formulas, writes player-acquired paper
materials to `handouts/`, and notifies the local FastAPI UI bridge ONLY for
player-visible events (never for hidden_roll, delayed intel, or KP memos).
"""

from __future__ import annotations

import argparse
import contextvars
import json
import os
import random
import re
import shutil
import sys
import time
import urllib.request
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Literal

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]

# Ensure `backend/` is importable when invoked as a script by `agy acp`
_BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from mcp_server.archives import (
    append_structured_history,
    read_structured_history,
    resolve_archive_proxy,
    sample_scifi_sparks_live,
    search_historical_archives_live,
)
from mcp_server.db import ACT_REMINDER_THRESHOLDS, CampaignDB, format_act_label
from mcp_server.excel_sheet import (
    create_handout_excel,
    inspect_any_excel,
    read_standard_excel_to_state,
    sync_state_to_excel,
)
from mcp_server.rules.coc7_chargen import (
    age_modifier_guidance,
    compute_derived_stats,
    default_skills_for_chars,
    roll_characteristics_set,
    roll_edu_improvement,
    skill_development_check,
)
from mcp_server.rules.coc7_combat import (
    apply_damage_calculation,
    resolve_melee_exchange,
    resolve_ranged_attack,
    sort_initiative,
)
from mcp_server.rules.coc7_dice import (
    combined_skill_roll,
    evaluate_roll,
    get_threshold,
    load_tables,
    opposed_roll,
    roll_d100,
)
from mcp_server.rules.coc7_sanity import (
    resolve_madness_check,
    resolve_sanity_check,
    roll_include_near_normal,
    roll_madness_bout_rounds,
)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="CoC 7e Keeper MCP Server")
    parser.add_argument(
        "--campaign-dir",
        default=os.environ.get("COC_CAMPAIGN_DIR", ""),
        help="Path to active campaign workspace directory",
    )
    parser.add_argument(
        "--history-file",
        default=os.environ.get("COC_HISTORY_FILE", ""),
        help="Path to global history.txt for anti-repeat campaign logs",
    )
    parser.add_argument(
        "--bridge-url",
        default=os.environ.get("COC_BRIDGE_URL", ""),
        help="Optional local FastAPI internal webhook URL for pushing UI updates",
    )
    args, _ = parser.parse_known_args()
    return args


_ARGS = _parse_args()
_CAMPAIGN_DIR = Path(_ARGS.campaign_dir or Path.cwd()).resolve()
_HISTORY_FILE = (
    Path(_ARGS.history_file).resolve()
    if _ARGS.history_file
    else (_CAMPAIGN_DIR.parent / "history.txt")
)
_TEMPLATE_XLSX = _BACKEND_ROOT / "templates" / "coc7_investigator_template.xlsx"
_BRIDGE_URL = _ARGS.bridge_url.strip()

DB: CampaignDB | None = CampaignDB(_CAMPAIGN_DIR) if _ARGS.campaign_dir else None
mcp = MCPServer("coc7-keeper-mcp")
_CTX_DB: contextvars.ContextVar[CampaignDB | None] = contextvars.ContextVar("keeper_db", default=None)
_CTX_CDIR: contextvars.ContextVar[Path | None] = contextvars.ContextVar("keeper_cdir", default=None)
_CTX_HFILE: contextvars.ContextVar[Path | None] = contextvars.ContextVar("keeper_hfile", default=None)
_CTX_BURL: contextvars.ContextVar[str | None] = contextvars.ContextVar("keeper_burl", default=None)
_CTX_RMGR: contextvars.ContextVar[Any] = contextvars.ContextVar("keeper_rmgr", default=None)


def _cdir() -> Path:
    return _CTX_CDIR.get() or _CAMPAIGN_DIR


def _hfile() -> Path:
    return _CTX_HFILE.get() or _HISTORY_FILE


def _burl() -> str:
    override = _CTX_BURL.get()
    return str(override if override is not None else _BRIDGE_URL).strip()


def _db() -> CampaignDB:
    ctx_db = _CTX_DB.get()
    if ctx_db is not None:
        return ctx_db
    global DB
    if DB is None:
        DB = CampaignDB(_cdir())
    return DB


def _rmgr() -> Any:
    return _CTX_RMGR.get()


def _active_ruleset_manifest() -> dict[str, Any] | None:
    db = _db()
    meta = db.get_meta()
    rid = str(meta.get("rulesetId") or "coc7e")
    snap = db.get_kv("ruleset_snapshot", None)
    rmgr = _rmgr()
    if rmgr is not None:
        return rmgr.get_manifest(rid, snapshot=snap)
    if isinstance(snap, dict) and isinstance(snap.get("manifest"), dict):
        return snap["manifest"]
    return None


@contextmanager
def use_campaign_context(
    db: CampaignDB,
    campaign_dir: Path,
    history_file: Path,
    bridge_url: str = "",
    ruleset_mgr: Any = None,
) -> Iterator[None]:
    t1 = _CTX_DB.set(db)
    t2 = _CTX_CDIR.set(Path(campaign_dir).resolve())
    t3 = _CTX_HFILE.set(Path(history_file).resolve())
    t4 = _CTX_BURL.set(bridge_url)
    t5 = _CTX_RMGR.set(ruleset_mgr)
    try:
        yield
    finally:
        _CTX_DB.reset(t1)
        _CTX_CDIR.reset(t2)
        _CTX_HFILE.reset(t3)
        _CTX_BURL.reset(t4)
        _CTX_RMGR.reset(t5)


def _push_ui_event(event_type: str, payload: dict[str, Any]) -> None:
    """Push player-visible state updates to the local FastAPI WebSocket bridge."""
    burl = _burl()
    if not burl:
        return
    body = json.dumps(
        {
            "campaign_id": _cdir().name,
            "type": event_type,
            "payload": payload,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        burl,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=2.0):
            pass
    except Exception:
        # Never crash MCP tool execution if frontend bridge isn't listening
        pass


def _default_investigator() -> dict[str, Any]:
    chars = {"STR": 50, "CON": 50, "SIZ": 55, "DEX": 50, "APP": 50, "INT": 60, "POW": 50, "EDU": 60}
    derived = compute_derived_stats(chars, age=25)
    return {
        "name": "待车卡",
        "occupation": "待定",
        "age": 25,
        "era": _db().get_meta().get("era", "1920s"),
        "residence": "",
        "excelFileName": "investigator.xlsx",
        "characteristics": chars,
        "vitals": {
            "hp": derived["hp_max"],
            "hpMax": derived["hp_max"],
            "mp": derived["mp_max"],
            "mpMax": derived["mp_max"],
            "san": derived["starting_san"],
            "sanMax": derived["san_max"],
            "sanStartOfDay": derived["starting_san"],
            "luck": 50,
            "db": derived["db"],
            "build": derived["build"],
            "mov": derived["mov"],
            "majorWound": False,
        },
        "madnessState": "清醒",
        "creditRating": 0,
        "cash": "",
        "skills": default_skills_for_chars(chars),
        "backstory": [
            {"label": "个人形象", "value": ""},
            {"label": "思想信念", "value": ""},
            {"label": "重要之人", "value": ""},
            {"label": "意义非凡之地", "value": ""},
            {"label": "宝贵之物", "value": ""},
            {"label": "特质", "value": ""},
            {"label": "伤口与疤痕", "value": ""},
        ],
        "gear": [],
    }


def _get_sheet() -> dict[str, Any]:
    sheet = _db().get_kv("investigator_sheet")
    if sheet is None:
        sheet = _default_investigator()
        _db().set_kv("investigator_sheet", sheet)
    return sheet


def _save_sheet(sheet: dict[str, Any], sync_excel: bool = True) -> dict[str, Any]:
    # Recompute derived maximums cleanly whenever saved
    chars = sheet.get("characteristics", {})
    age = int(sheet.get("age", 25))
    cm_skill = 0
    for sk in sheet.get("skills", []):
        if sk.get("name") == "克苏鲁神话":
            cm_skill = int(sk.get("value", 0))
            break
    derived = compute_derived_stats(chars, age=age, mythos_skill=cm_skill)
    v = sheet.setdefault("vitals", {})
    v["hpMax"] = derived["hp_max"]
    v["mpMax"] = derived["mp_max"]
    v["sanMax"] = derived["san_max"]
    v["db"] = derived["db"]
    v["build"] = derived["build"]
    v["mov"] = derived["mov"]

    # Preserve active ruleset's declarative derivedOverrides & extraResources (e.g. custom mpMax / slots)
    rs_snap = _db().get_kv("ruleset_snapshot", None)
    rs_manifest = None
    rmgr = _rmgr()
    if rmgr is not None:
        rs_manifest = rmgr.get_manifest(str(_db().get_meta().get("rulesetId") or "coc7e"), snapshot=rs_snap)
    elif isinstance(rs_snap, dict):
        rs_manifest = rs_snap.get("manifest")
    if isinstance(rs_manifest, dict):
        from app.ruleset_manager import apply_ruleset_sheet_overrides

        sheet = apply_ruleset_sheet_overrides(sheet, rs_manifest)
        v = sheet.setdefault("vitals", {})

    v["hp"] = min(int(v.get("hp", v["hpMax"])), int(v["hpMax"]))
    v["mp"] = min(int(v.get("mp", v["mpMax"])), int(v["mpMax"]))
    v["san"] = min(int(v.get("san", derived["starting_san"])), int(v["sanMax"]))
    if "sanStartOfDay" not in v or _db().get_meta().get("status") in ("prequel", "chargen"):
        v["sanStartOfDay"] = v["san"]

    _db().set_kv("investigator_sheet", sheet)
    _db().update_meta({"investigatorName": sheet.get("name", "待车卡")})

    if sync_excel:
        xlsx_path = _cdir() / sheet.get("excelFileName", "investigator.xlsx")
        sync_state_to_excel(sheet, xlsx_path, template_path=_TEMPLATE_XLSX)

    _push_ui_event("sheet_updated", {"investigator": sheet})
    return sheet


def _lookup_skill_value(sheet: dict[str, Any], skill_name: str) -> int:
    # Allow characteristic rolls (STR/CON/SIZ/DEX/APP/INT/POW/EDU/LUCK/SAN) too
    alias_map = {
        "力量": "STR", "str": "STR",
        "体质": "CON", "con": "CON",
        "体型": "SIZ", "siz": "SIZ",
        "敏捷": "DEX", "dex": "DEX",
        "外貌": "APP", "app": "APP",
        "智力": "INT", "灵感": "INT", "int": "INT",
        "意志": "POW", "pow": "POW",
        "教育": "EDU", "edu": "EDU",
    }
    raw = skill_name.strip()
    key = raw.lower()
    if key in ("幸运", "luck"):
        return int(sheet["vitals"].get("luck", 50))
    if key in ("理智", "san", "sanity"):
        return int(sheet["vitals"].get("san", 50))
    if key in alias_map:
        return int(sheet["characteristics"].get(alias_map[key], 50))

    # Strip optional parenthesized specialization (e.g. "科学（化学）" -> "科学")
    import re
    base_name = re.sub(r"[\(（].*?[\)）]", "", raw).strip()
    base_key = base_name.lower()

    skill_alias = {
        "信用": "信用评级",
        "credit rating": "信用评级",
        "图书馆": "图书馆使用",
        "克苏鲁": "克苏鲁神话",
        "格斗": "斗殴",
        "近战": "斗殴",
        "射击": "手枪",
        "侦察": "侦查",
    }
    canonical = skill_alias.get(key) or skill_alias.get(base_key)

    skills = sheet.get("skills", [])
    # 1. Exact match first (handles custom specialized skills if explicitly on sheet)
    for sk in skills:
        if sk["name"] == raw or sk["name"].lower() == key or sk.get("en", "").lower() == key:
            return int(sk["value"])
    # 2. Base name (without parentheses) or common alias match
    for target in (base_name, canonical):
        if not target:
            continue
        t_low = target.lower()
        for sk in skills:
            if sk["name"] == target or sk["name"].lower() == t_low:
                return int(sk["value"])
    if canonical == "信用评级" or key in ("信用评级", "信用"):
        return int(sheet.get("creditRating", 10))
    return 10


def _current_time_label() -> str:
    meta = _db().get_meta()
    t = str(meta.get("inGameTime", "09:00"))
    return t.split("·")[-1].strip() if "·" in t else t


# =========================================================================
# 1. 检定与经典掷骰工具 (CoC 7e Chapter 5)
# =========================================================================

@mcp.tool()
def request_player_roll(
    skill_name: str,
    reason: str = "",
    difficulty: str = "regular",
    bonus_penalty: int | str | None = 0,
    kind: str = "skill",
    san_loss_success: str = "0",
    san_loss_fail: str = "1d6",
    attacker_name: str = "",
    attacker_success_level: str | None = "regular",
    attacker_roll: int | str | None = 0,
    push_risk_warning: str = "",
    allow_luck: bool = True,
    allow_push: bool = True,
    default_teammate_id: str = "",
) -> dict[str, Any]:
    """向玩家对话流发送一张非阻塞矩形掷骰卡片（明骰）。

    触发准则（积极交骰）：
    - 只要玩家主动尝试观察细查（侦查/聆听/追踪等）、社交破防（说服/话术/魅惑/恐吓/信用——对方有防备、收了钱、怕惹祸或立场对立时必检，好扮演给奖励骰 `+1` 而非免检定）、体能潜行（攀爬/跳跃/潜行/妙手/锁匠等）、专业分析实操（医学/科学/会计/维修/急救等）或格斗冲突（斗殴/闪避/射击/combat_defense），先停在结果之前调用本工具交由玩家掷骰，失败按“代价/残缺信息/对方起疑”推演而非免检定。
    - 仅纯零风险日常行为（正常走路、拿明摆着的物件）免检定。
    - `reason` 必须简短客观，只说明当前检定对应哪一具体动作或状况，严禁在其中建议或暗示玩家下一步可以做什么。
    - `allow_push`（孤注一掷，默认 `True`）：按 CoC 7e 规则，**常规主动技能检定**（说服/话术/恐吓/魅惑/侦查/图书馆使用/科学/医学/锁匠/机械维修/攀爬/潜行等）**务必保持 `allow_push=True`**，把是否冒更大风险加码重投的选择权留给玩家；**仅在**战斗检定（斗殴/闪避/射击）、理智检定（SC）、幸运检定、二次孤注一掷（`push_confirm`），或客观上无法靠加码行动重来的瞬时感知/纯脑内回忆（如灵感/知识）时才设 `allow_push=False`。
    - 若判定本次属于孤注一掷（Pushed Roll），必须传 `kind="push_confirm"`（并写清 `push_risk_warning`，系统会自动禁用烧幸运与二次孤注一掷）。
    - 调用后请结束本轮发言等待玩家掷骰（或玩家选择跳过直接输入新行动）。
    """
    # Normalize flexible LLM arguments (Chinese aliases, empty strings, None) so schema validation never drops a roll card!
    _diff_raw = str(difficulty or "regular").strip().lower()
    _diff_alias = {
        "regular": "regular",
        "normal": "regular",
        "常规": "regular",
        "普通": "regular",
        "hard": "hard",
        "困难": "hard",
        "extreme": "extreme",
        "极难": "extreme",
    }
    difficulty = _diff_alias.get(_diff_raw, "regular")
    _kind_raw = str(kind or "skill").strip().lower()
    kind = _kind_raw if _kind_raw in ("skill", "sanity", "combat_defense", "push_confirm") else "skill"
    _asl_raw = str(attacker_success_level or "regular").strip().lower()
    attacker_success_level = _diff_alias.get(_asl_raw, _asl_raw if _asl_raw in ("regular", "hard", "extreme", "fail") else "regular")
    try:
        bonus_penalty_int = int(bonus_penalty) if bonus_penalty not in (None, "") else 0
    except (TypeError, ValueError):
        bonus_penalty_int = 0
    try:
        attacker_roll_int = int(attacker_roll) if attacker_roll not in (None, "") else 0
    except (TypeError, ValueError):
        attacker_roll_int = 0

    raw_sk = str(skill_name or "").strip()
    sk_low = raw_sk.lower()
    _non_pushable_skills = {
        "幸运", "luck", "理智", "san", "sanity",
        "斗殴", "闪避", "射击", "手枪", "步枪", "霰弹枪", "格斗", "近战",
        "brawl", "dodge", "firearms", "handgun", "rifle", "shotgun",
    }
    if kind != "skill":
        allow_push = False
    if kind in ("push_confirm", "sanity"):
        allow_luck = False
    if sk_low in _non_pushable_skills or any(sk_low.startswith(k) for k in ("斗殴", "射击", "格斗", "手枪", "步枪", "霰弹枪", "闪避")):
        allow_push = False
    if sk_low in ("幸运", "luck", "理智", "san", "sanity"):
        allow_luck = False
    sheet = _get_sheet()
    skill_val = (
        int(sheet["vitals"]["san"])
        if kind == "sanity"
        else _lookup_skill_value(sheet, raw_sk)
    )
    roll_id = f"roll-{uuid.uuid4().hex[:8]}"
    title_map = {
        "skill": f"{raw_sk}检定",
        "sanity": "理智检定",
        "combat_defense": f"近战应对 · {attacker_name}" if attacker_name else "近战应对",
        "push_confirm": f"{raw_sk} · 孤注一掷",
    }
    default_tm_id = ""
    default_tm_name = ""
    if kind == "skill" and str(default_teammate_id or "").strip():
        tm_list_roll = _db().get_kv("teammates", []) or []
        cand_tm = next(
            (
                t
                for t in tm_list_roll
                if isinstance(t, dict)
                and t.get("id") == str(default_teammate_id).strip()
                and t.get("status") == "following"
            ),
            None,
        )
        if cand_tm:
            default_tm_id = str(cand_tm["id"])
            default_tm_name = str(cand_tm.get("name") or "")

    request = {
        "id": roll_id,
        "kind": kind,
        "title": f"{default_tm_name} · {title_map[kind]}" if default_tm_name else title_map[kind],
        "skillName": "理智" if kind == "sanity" else raw_sk,
        "skillValue": skill_val,
        "difficulty": difficulty,
        "bonusPenalty": max(-2, min(2, bonus_penalty_int)),
        "reason": str(reason or "").strip(),
        "allowLuck": bool(allow_luck) and kind == "skill",
        "allowPush": bool(allow_push) and kind == "skill",
        "sanLossSuccess": str(san_loss_success or "0"),
        "sanLossFail": str(san_loss_fail or "1d6"),
        "attackerName": attacker_name or None,
        "attackerSuccessLevel": attacker_success_level if kind == "combat_defense" else None,
        "attackerRoll": attacker_roll_int if kind == "combat_defense" else None,
        "pushRiskWarning": str(push_risk_warning or "") or None,
        "defaultTeammateId": default_tm_id or None,
        "defaultTeammateName": default_tm_name or None,
    }
    _db().create_pending_roll(roll_id, request)

    entry = {
        "id": f"card-{roll_id}",
        "type": "dice_card",
        "timestamp": _current_time_label(),
        "status": "pending",
        "request": request,
    }
    if _burl():
        # Defer insertion until KP finishes streaming narration for this turn so the
        # dice card always appears cleanly BELOW KP's scene text.
        _push_ui_event("deferred_dice_card", {"entry": entry})
    else:
        _db().append_stream_entry(entry)

    return {
        "status": "pending_player_action",
        "roll_id": roll_id,
        "skill_name": request["skillName"],
        "skill_value": skill_val,
        "threshold": get_threshold(skill_val, difficulty) if kind != "sanity" else skill_val,
        "instruction": "掷骰卡片已推送到玩家对话流。请简短收尾并等待玩家投掷（或玩家直接打字采取其他行动）。",
    }


@mcp.tool()
def hidden_roll(
    skill_name: str,
    difficulty: Literal["regular", "hard", "extreme"] = "regular",
    bonus_penalty: int = 0,
    context_note: str = "",
) -> dict[str, Any]:
    """【暗骰 - 玩家完全不可见】KP 私下替调查员投掷 d100。

    适用场景：心理学判谎、被动察觉伏击/跟踪/窃听/陷阱（侦查/聆听）、潜行是否已被暗中盯上、辨认伪造品或毒物等一旦暴露失败就会让玩家用上帝视角猜真相的检定。
    绝不会向前端推送任何可见卡片或提示。
    """
    sheet = _get_sheet()
    skill_val = _lookup_skill_value(sheet, skill_name)
    r = roll_d100(bonus_penalty)
    _db().bump_secret_roll_seq()
    outcome = evaluate_roll(r["rolled"], skill_val, difficulty)
    passed = outcome not in ("fail", "fumble")

    # Auto-tick skill on successful hidden roll (standard CoC 7e)
    if passed:
        for sk in sheet.get("skills", []):
            if sk["name"] == skill_name and sk["name"] != "克苏鲁神话":
                sk["ticked"] = True
                _save_sheet(sheet, sync_excel=True)
                break

    # In Tutorial Mode, emit ONE gentle educational card on the FIRST hidden roll (zero spoilers/numbers!)
    meta = _db().get_meta()
    if meta.get("tutorialMode"):
        explained = list(_db().get_kv("tutorial_explained_topics", []) or [])
        if "hidden_roll" not in explained:
            explained.append("hidden_roll")
            _db().set_kv("tutorial_explained_topics", explained)
            tip_entry = {
                "id": f"tut-hidden-{uuid.uuid4().hex[:8]}",
                "type": "tutorial_rule_tip",
                "timestamp": meta.get("inGameTime", ""),
                "topic": "暗骰机制（Hidden Roll）",
                "content": (
                    "刚才守秘人在后台悄悄进行了一次**暗骰**。\n\n"
                    "**什么是暗骰？** 当检定结果本身如果暴露就会引发“上帝视角猜真相”时（例如：判断对方是否撒谎的心理学、是否察觉暗处潜伏/陷阱的被动侦查或聆听、辨别伪造品与毒物），守秘人会替你在后台私下掷骰并直接把对应感知写进叙事。\n\n"
                    "**正式团里不会弹出本提示**——这是教学模式特意为你演示的一次幕后透视，具体点数与暗仓信息仍会为你保留悬念！"
                ),
            }
            _db().append_stream_entry(tip_entry)
            _push_ui_event("stream_entry", {"entry": tip_entry})

    return {
        "secret": True,
        "skill_name": skill_name,
        "skill_value": skill_val,
        "difficulty": difficulty,
        "threshold": get_threshold(skill_val, difficulty),
        **r,
        "outcome": outcome,
        "passed": passed,
        "context_note": context_note,
        "reminder": "这是暗骰，切勿在回复中向玩家透露点数或提及你刚投了暗骰，直接将对应感知结果自然融入叙述。",
    }


@mcp.tool()
def opposed_skill_roll(
    actor_a_name: str,
    actor_a_skill_value: int,
    actor_b_name: str,
    actor_b_skill_value: int,
    a_bonus_penalty: int = 0,
    b_bonus_penalty: int = 0,
) -> dict[str, Any]:
    """CoC 7e 标准对抗检定（先比成功等级，同级比技能值高者胜）。"""
    _db().bump_secret_roll_seq()
    return opposed_roll(
        actor_a_name,
        actor_a_skill_value,
        actor_b_name,
        actor_b_skill_value,
        a_bonus_penalty,
        b_bonus_penalty,
    )


@mcp.tool()
def combined_skill_check(
    skill_a_name: str,
    skill_b_name: str,
    difficulty_a: Literal["regular", "hard", "extreme"] = "regular",
    difficulty_b: Literal["regular", "hard", "extreme"] = "regular",
    bonus_penalty: int = 0,
) -> dict[str, Any]:
    """CoC 7e 联合检定：掷一次 d100 同时判定两项技能。"""
    sheet = _get_sheet()
    val_a = _lookup_skill_value(sheet, skill_a_name)
    val_b = _lookup_skill_value(sheet, skill_b_name)
    return combined_skill_roll(
        skill_a_name, val_a, skill_b_name, val_b, difficulty_a, difficulty_b, bonus_penalty
    )


# =========================================================================
# 2. 理智与疯狂工具 (CoC 7e Chapter 8)
# =========================================================================

@mcp.tool()
def sanity_check(
    loss_on_success: str,
    loss_on_fail: str,
    source_key: str = "",
    is_mythos_source: bool = False,
    forced_roll: int | None = None,
) -> dict[str, Any]:
    """直接结算一次理智检定 (SC)，自动扣减 SAN、处理同种恐怖上限与克苏鲁神话技能增幅，并回写角色卡与 Excel。

    注：若想让玩家亲手点击投掷 SC，请先用 `request_player_roll(kind="sanity", ...)`；
    若需由引擎直接结算（例如玩家已投完或触发直接理智损失），则调用本工具。
    """
    sheet = _get_sheet()
    vitals = sheet["vitals"]
    cm_skill = _lookup_skill_value(sheet, "克苏鲁神话")
    prior_loss = _db().get_entity_san_loss(source_key) if source_key else 0
    first_mythos = is_mythos_source and cm_skill == 0

    res = resolve_sanity_check(
        current_san=int(vitals["san"]),
        san_start_of_day=int(vitals.get("sanStartOfDay", vitals["san"])),
        loss_on_success=loss_on_success,
        loss_on_fail=loss_on_fail,
        source_key=source_key,
        prior_loss_from_source=prior_loss,
        mythos_skill=cm_skill,
        is_mythos_source=is_mythos_source,
        first_mythos_exposure=first_mythos,
        forced_roll=forced_roll,
    )

    if source_key and res["san_lost"] > 0:
        _db().add_entity_san_loss(source_key, res["san_lost"])

    vitals["san"] = res["new_san"]
    vitals["sanMax"] = res["new_san_max"]
    if res["mythos_gain"] > 0:
        for sk in sheet["skills"]:
            if sk["name"] == "克苏鲁神话":
                sk["value"] = res["new_mythos"]
                break
    if res["madness_trigger"] == "permanent_madness":
        sheet["madnessState"] = "永久疯狂"
    elif res["madness_trigger"] == "indefinite_madness":
        sheet["madnessState"] = "不定性疯狂"

    _save_sheet(sheet, sync_excel=True)
    return res


@mcp.tool()
def madness_check(
    trigger_type: Literal["temporary", "indefinite", "permanent"] = "temporary",
    mode: Literal["realtime", "summary"] = "realtime",
) -> dict[str, Any]:
    """执行 CoC 7e 疯狂判定（临时疯狂先做 INT 智力检定，成功即理解恐怖陷入疯狂）并抽取官方症状表。

    若判定进入临时疯狂或不定性疯狂发作期，系统会自动掷出 1d4 轮发作锁定并决定本轮 60% 是否混入 1 个接近正常选项；
    KP 随后必须调用 `present_madness_choices` 向玩家推送 3 个冲动行动选项。
    """
    sheet = _get_sheet()
    int_val = int(sheet["characteristics"].get("INT", 60))
    res = resolve_madness_check(int_value=int_val, trigger_type=trigger_type, mode=mode)
    if res.get("insane"):
        sheet["madnessState"] = res["madness_state"]
        if trigger_type in ("temporary", "indefinite"):
            rounds = roll_madness_bout_rounds()
            include_near_normal = roll_include_near_normal(0.60)
            bout_state = {
                "active": True,
                "madnessType": res["madness_state"],
                "symptomName": res.get("bout_name", "急性歇斯底里"),
                "symptomEffect": res.get("bout_effect", ""),
                "totalRounds": rounds,
                "remainingRounds": rounds,
                "roundIndex": 1,
                "includeNearNormal": include_near_normal,
                "choiceSetId": None,
                "choices": [],
            }
            _db().set_kv("madness_bout", bout_state)
            sheet["madnessNote"] = f"{bout_state['symptomName']}（发作期 {rounds} 轮）"
            _save_sheet(sheet, sync_excel=True)
            _push_ui_event("madness_bout_updated", {"madnessBout": bout_state})

            mix_rule = (
                "本轮服务端 60% 判定命中【允许混入 1 个接近正常选项】：请生成 1 个接近正常但略带仓皇/勉强克制的举动 + 2 个顺着当前症状失控或偏激的举动，顺序随机打乱、不要标注哪条接近正常。"
                if include_near_normal
                else "本轮服务端 60% 判定未命中【无理性正常选项】：全部 3 个都必须是不同程度的疯狂冲动/扭曲举动（贴合当前症状与现场，不要设计无脑必死自杀项）。"
            )
            res["bout_rounds"] = rounds
            res["include_near_normal"] = include_near_normal
            res["next_suggested"] = (
                f"调查员已进入【{res['madness_state']} · 即时发作期】（共 {rounds} 轮，症状：{bout_state['symptomName']}）。"
                f"玩家自由打字栏已锁定。请在简短描写恐怖冲击与症状发作后，立刻调用 `present_madness_choices(choices=[...])` 提供本轮（第 1/{rounds} 轮）的 3 个冲动选项。{mix_rule}"
            )
        else:
            sheet["madnessNote"] = f"{res.get('bout_name', '永久疯狂')}"
            _save_sheet(sheet, sync_excel=True)
    return res


@mcp.tool()
def present_madness_choices(
    choices: list[str],
    symptom_cue: str = "",
) -> dict[str, Any]:
    """在调查员处于临时疯狂/不定性疯狂发作期时，向锁定后的输入区推送 3 个冲动行动选项。

    规则：
    - 必须提供恰好 3 个简洁、具体、第一人称可执行动作（如“抓起桌上的煤油灯砸向门口”“缩到壁炉后面死死捂住耳朵”）；
    - 严格遵守本轮系统指示的 `include_near_normal` 配比（60% 混入 1 条接近正常但略带仓皇的选项，40% 全员疯狂冲动），顺序自然打乱，切勿标注哪个正常；
    - 玩家点击后由服务端以 20% 概率判定意志失控滑向另两项之一。
    """
    cleaned = [str(c).strip() for c in (choices or []) if str(c).strip()][:3]
    if len(cleaned) < 3:
        return {"error": "必须提供 3 个非空的疯狂冲动行动选项。"}

    bout = _db().get_kv("madness_bout", None)
    if not bout or not bout.get("active"):
        sheet = _get_sheet()
        rounds = roll_madness_bout_rounds()
        bout = {
            "active": True,
            "madnessType": sheet.get("madnessState") if sheet.get("madnessState") != "清醒" else "临时疯狂",
            "symptomName": sheet.get("madnessNote") or "急性精神错乱",
            "symptomEffect": "",
            "totalRounds": rounds,
            "remainingRounds": rounds,
            "roundIndex": 1,
            "includeNearNormal": roll_include_near_normal(0.60),
            "choiceSetId": None,
            "choices": [],
        }

    choice_set_id = f"mad-{uuid.uuid4().hex[:8]}"
    bout["choiceSetId"] = choice_set_id
    bout["choices"] = [{"id": f"opt-{i}", "text": txt} for i, txt in enumerate(cleaned)]
    if symptom_cue.strip():
        bout["symptomCue"] = symptom_cue.strip()

    _db().set_kv("madness_bout", bout)
    if _burl():
        _push_ui_event("deferred_madness_bout", {"madnessBout": bout})
    return {
        "presented": True,
        "choice_set_id": choice_set_id,
        "round_index": bout["roundIndex"],
        "total_rounds": bout["totalRounds"],
        "instruction": "3 个疯狂冲动选项已锁定推送至玩家输入栏，请简短收尾等待玩家选择。",
    }


@mcp.tool()
def resolve_madness_bout(reason: str = "精神分析安抚或发作平息") -> dict[str, Any]:
    """提前结束当前的即时疯狂发作期并解锁玩家自由输入（例如同伴精神分析检定成功或脱离刺激源）。"""
    bout = _db().get_kv("madness_bout", None)
    _db().set_kv("madness_bout", None)
    sheet = _get_sheet()
    if bout and bout.get("madnessType") == "临时疯狂":
        sheet["madnessState"] = "清醒"
        sheet["madnessNote"] = ""
    elif sheet.get("madnessState") == "临时疯狂":
        sheet["madnessState"] = "清醒"
        sheet["madnessNote"] = ""
    _save_sheet(sheet, sync_excel=True)
    _push_ui_event("madness_bout_updated", {"madnessBout": None})
    return {"resolved": True, "reason": reason, "madness_state": sheet.get("madnessState")}


@mcp.tool()
def alter_backstory(entry_label: str, new_text: str) -> dict[str, Any]:
    """疯狂发作或重大事件后，按 CoC 7e 规则改写调查员某一条背景故事并同步至 Excel。"""
    sheet = _get_sheet()
    updated = False
    for item in sheet.get("backstory", []):
        if item["label"] == entry_label:
            item["value"] = new_text
            updated = True
            break
    if not updated:
        sheet.setdefault("backstory", []).append({"label": entry_label, "value": new_text})
    _save_sheet(sheet, sync_excel=True)
    return {"updated": True, "label": entry_label, "value": new_text}


# =========================================================================
# 3. 战斗与伤势工具 (CoC 7e Chapter 6)
# =========================================================================

@mcp.tool()
def combat_initiative(combatants: list[dict[str, Any]]) -> dict[str, Any]:
    """按 CoC 7e 规则排定战斗先攻（敏捷降序，持已备枪械 +50 敏捷）。

    combatants 每项格式：{"name": str, "dex": int, "readied_firearm": bool, "is_player": bool}
    """
    order = sort_initiative(combatants)
    _db().set_kv("active_combat", {"round": 1, "order": order})
    return {"round": 1, "order": order}


@mcp.tool()
def melee_exchange(
    attacker_name: str,
    attacker_skill: int,
    defender_name: str,
    defender_skill: int,
    defense_choice: Literal["dodge", "fight_back"],
    attacker_bonus_penalty: int = 0,
    defender_bonus_penalty: int = 0,
) -> dict[str, Any]:
    """CoC 7e 近战对抗结算（严格执行闪避平级即胜、反击须高于对方成功等级的不对称规则）。"""
    return resolve_melee_exchange(
        attacker_name,
        attacker_skill,
        defender_name,
        defender_skill,
        defense_choice,
        attacker_bonus_penalty,
        defender_bonus_penalty,
    )


@mcp.tool()
def ranged_attack(
    shooter_name: str,
    shooter_skill: int,
    range_band: Literal["point_blank", "base", "long", "extreme"] = "base",
    cover_penalty: bool = False,
    into_melee: bool = False,
    malfunction_threshold: int = 100,
    extra_bonus_penalty: int = 0,
) -> dict[str, Any]:
    """CoC 7e 远程火器/射击检定（射程难度、贴身奖励、掩体/混战惩罚、故障值判定）。"""
    return resolve_ranged_attack(
        shooter_name,
        shooter_skill,
        range_band,
        cover_penalty,
        into_melee,
        malfunction_threshold,
        extra_bonus_penalty,
    )


@mcp.tool()
def apply_damage_and_heal(
    target: Literal["investigator", "npc"] = "investigator",
    damage_formula: str = "1d4",
    heal_amount: int = 0,
    armor: int = 0,
    include_db: bool = False,
    damage_bonus: str = "0",
    impale_max_plus_roll: bool = False,
    npc_hp: int = 10,
    npc_max_hp: int = 10,
) -> dict[str, Any]:
    """结算伤害（含护甲、重伤、濒死、即死判定）或急救/医学治疗，并自动回写调查员角色卡和 Excel。"""
    if target == "investigator":
        sheet = _get_sheet()
        vitals = sheet["vitals"]
        if heal_amount > 0:
            vitals["hp"] = min(int(vitals["hpMax"]), int(vitals["hp"]) + int(heal_amount))
            _save_sheet(sheet, sync_excel=True)
            return {"target": "investigator", "healed": heal_amount, "new_hp": vitals["hp"], "max_hp": vitals["hpMax"]}

        res = apply_damage_calculation(
            damage_formula=damage_formula,
            damage_bonus=damage_bonus,
            armor=armor,
            current_hp=int(vitals["hp"]),
            max_hp=int(vitals["hpMax"]),
            already_major_wound=bool(vitals.get("majorWound", False)),
            include_db=include_db,
            impale_max_plus_roll=impale_max_plus_roll,
        )
        vitals["hp"] = res["new_hp"]
        vitals["majorWound"] = res["major_wound"]
        _save_sheet(sheet, sync_excel=True)
        return {"target": "investigator", **res}

    if heal_amount > 0:
        return {"target": "npc", "new_hp": min(npc_max_hp, npc_hp + heal_amount), "max_hp": npc_max_hp}

    return {
        "target": "npc",
        **apply_damage_calculation(
            damage_formula=damage_formula,
            damage_bonus=damage_bonus,
            armor=armor,
            current_hp=npc_hp,
            max_hp=npc_max_hp,
            include_db=include_db,
            impale_max_plus_roll=impale_max_plus_roll,
        ),
    }


# =========================================================================
# 4. 车卡、标准 Excel 模板与成长工具 (CoC 7e Chapter 3 & 5)
# =========================================================================

@mcp.tool()
def roll_characteristics(sets: int = 1) -> dict[str, Any]:
    """按 CoC 7e 官方规则随机掷出 1~3 组基础属性与幸运值，供玩家车卡挑选。若本局为「新手友好」模式，自动附带幸运保底 ≥ 55。"""
    count = max(1, min(5, int(sets)))
    diff_mode = str(_db().get_meta().get("difficultyMode") or "classic")
    rolled_sets = [roll_characteristics_set() for _ in range(count)]
    if diff_mode == "beginner":
        for s in rolled_sets:
            if int(s.get("luck", 50)) < 55:
                s["luck_raw"] = s["luck"]
                s["luck"] = 55
        return {
            "sets": rolled_sets,
            "difficultyMode": "beginner",
            "note": "本局为「新手友好」模式：起步幸运已自动保底 ≥ 55，且后续跨幕时会自动小幅回补幸运；剧情张力与矛盾不变，但对无预警一击即死提供缓冲。",
        }
    return {"sets": rolled_sets, "difficultyMode": "classic"}


@mcp.tool()
def get_chargen_rules(age: int = 25) -> dict[str, Any]:
    """查询 CoC 7e 车卡参考：指定年龄的修正规则、经典职业列表与所有基础技能初始值。"""
    tables = load_tables()
    return {
        "age_guidance": age_modifier_guidance(age),
        "occupations": tables["occupations"],
        "base_skills": tables["skills"],
    }


@mcp.tool()
def roll_age_edu_improvement(current_edu: int, checks: int = 1) -> dict[str, Any]:
    """执行车卡年龄修正中的教育 (EDU) 增强检定。"""
    return roll_edu_improvement(current_edu, max(1, min(4, int(checks))))


@mcp.tool()
def get_investigator_sheet() -> dict[str, Any]:
    """读取当前调查员完整角色卡状态（属性、衍生值、技能、背景与装备）。"""
    return _get_sheet()


@mcp.tool()
def update_investigator_sheet(
    name: str | None = None,
    occupation: str | None = None,
    age: int | None = None,
    era: str | None = None,
    residence: str | None = None,
    credit_rating: int | None = None,
    cash: str | None = None,
    characteristics: dict[str, int] | None = None,
    hp: int | None = None,
    mp: int | None = None,
    san: int | None = None,
    luck: int | None = None,
    skill_updates: dict[str, int] | None = None,
    backstory_updates: dict[str, str] | None = None,
    gear_add: list[str] | None = None,
    gear_remove: list[str] | None = None,
    gear_update: dict[str, str] | None = None,
    stashed_add: list[dict[str, str]] | None = None,
    stashed_remove: list[str] | None = None,
    stashed_update: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """更新调查员角色卡，并自动公式安全地写入明仓 `investigator.xlsx` 与推送前端实时刷新。

    车卡阶段与跑团过程中（数值变动、拾取/消耗随身物品、物品损坏/部分消耗/数量增减，或将物资存放在他处）均调用此工具：
    - 随身携带物品：新增/移除用 `gear_add` / `gear_remove`；**物品损坏、部分消耗、数量增减或状态改变时，用 `gear_update={"旧名称或唯一关键词": "新描述与数量/状态"}` 原位改写**（避免产生新旧重复条目）；
    - 存放在别处的物品：新增/移除用 `stashed_add=[{"item": "物品名", "location": "存放地点", "note": "可选备注"}]` 与 `stashed_remove=["物品名"]`；原位改写存放物品的名称/数量/损坏状态或备注用 `stashed_update=[{"old_item": "旧名称或唯一关键词", "item": "新名称（可选）", "location": "新地点（可选）", "note": "新备注（可选）"}]`。
    """
    sheet = _get_sheet()
    if name is not None:
        sheet["name"] = name
    if occupation is not None:
        sheet["occupation"] = occupation
    if age is not None:
        sheet["age"] = int(age)
    if era is not None:
        sheet["era"] = era
    if residence is not None:
        sheet["residence"] = residence
    if credit_rating is not None:
        sheet["creditRating"] = int(credit_rating)
    if cash is not None:
        sheet["cash"] = cash

    if characteristics:
        for k, v in characteristics.items():
            if k.upper() in sheet["characteristics"]:
                sheet["characteristics"][k.upper()] = int(v)
        # Re-anchor Dodge & Own Language bases if characteristics changed during chargen
        derived = compute_derived_stats(sheet["characteristics"], age=int(sheet["age"]))
        for sk in sheet["skills"]:
            if sk["name"] == "闪避":
                sk["base"] = derived["dodge_base"]
                sk["value"] = max(sk["value"], derived["dodge_base"])
            elif sk["name"] == "母语":
                sk["base"] = derived["own_language_base"]
                sk["value"] = max(sk["value"], derived["own_language_base"])
        # If vitals still uninitialized during chargen, initialize them
        if hp is None and sheet["vitals"]["hp"] == 10 and derived["hp_max"] != 10:
            sheet["vitals"]["hp"] = derived["hp_max"]
        if mp is None and sheet["vitals"]["mp"] == 10 and derived["mp_max"] != 10:
            sheet["vitals"]["mp"] = derived["mp_max"]
        if san is None and sheet["vitals"]["san"] == 50 and derived["starting_san"] != 50:
            sheet["vitals"]["san"] = derived["starting_san"]
            sheet["vitals"]["sanStartOfDay"] = derived["starting_san"]

    if hp is not None:
        sheet["vitals"]["hp"] = max(0, int(hp))
    if mp is not None:
        sheet["vitals"]["mp"] = max(0, int(mp))
    if san is not None:
        sheet["vitals"]["san"] = max(0, int(san))
    if luck is not None:
        sheet["vitals"]["luck"] = max(0, int(luck))

    if skill_updates:
        existing_map = {sk["name"]: sk for sk in sheet["skills"]}
        for sk_name, sk_val in skill_updates.items():
            if sk_name in existing_map:
                existing_map[sk_name]["value"] = max(0, min(99, int(sk_val)))
            else:
                sheet["skills"].append(
                    {
                        "name": sk_name,
                        "category": "学术",
                        "base": 1,
                        "value": max(0, min(99, int(sk_val))),
                        "ticked": False,
                    }
                )

    if backstory_updates:
        bs_map = {item["label"]: item for item in sheet.get("backstory", [])}
        for lbl, txt in backstory_updates.items():
            if lbl in bs_map:
                bs_map[lbl]["value"] = txt
            else:
                sheet.setdefault("backstory", []).append({"label": lbl, "value": txt})

    def _find_gear_idx(items: list[str], query: str) -> int | None:
        q = query.strip()
        if not q:
            return None
        for idx, val in enumerate(items):
            if val == q:
                return idx
        matches = [idx for idx, val in enumerate(items) if q in val]
        return matches[0] if len(matches) == 1 else None

    def _find_stashed_idx(items: list[dict[str, Any]], query: str) -> int | None:
        q = query.strip()
        if not q:
            return None
        for idx, obj in enumerate(items):
            if str(obj.get("item") or "").strip() == q:
                return idx
        matches = [idx for idx, obj in enumerate(items) if q in str(obj.get("item") or "")]
        return matches[0] if len(matches) == 1 else None

    gear_list = list(sheet.get("gear") or [])
    if gear_update:
        for old_k, new_v in gear_update.items():
            old_clean = str(old_k or "").strip()
            new_clean = str(new_v or "").strip()
            idx = _find_gear_idx(gear_list, old_clean)
            if idx is not None:
                if not new_clean:
                    gear_list.pop(idx)
                else:
                    gear_list[idx] = new_clean
            elif new_clean and new_clean not in gear_list:
                gear_list.append(new_clean)
        # Deduplicate while preserving order
        seen_gear: set[str] = set()
        deduped_gear: list[str] = []
        for g in gear_list:
            if g and g not in seen_gear:
                seen_gear.add(g)
                deduped_gear.append(g)
        gear_list = deduped_gear
    if gear_remove:
        for rm_raw in gear_remove:
            idx = _find_gear_idx(gear_list, str(rm_raw or ""))
            if idx is not None:
                gear_list.pop(idx)
    if gear_add:
        for item in gear_add:
            clean_item = str(item or "").strip()
            if clean_item and clean_item not in gear_list:
                gear_list.append(clean_item)
    sheet["gear"] = gear_list

    stashed = list(sheet.get("stashedGear") or [])
    if stashed_update:
        for upd in stashed_update:
            if not isinstance(upd, dict):
                continue
            old_q = str(upd.get("old_item") or upd.get("item") or "").strip()
            idx = _find_stashed_idx(stashed, old_q)
            if idx is None:
                continue
            target = dict(stashed[idx])
            if "item" in upd and str(upd.get("item") or "").strip():
                target["item"] = str(upd["item"]).strip()
            if "location" in upd and str(upd.get("location") or "").strip():
                target["location"] = str(upd["location"]).strip()
            if "note" in upd:
                note_val = str(upd.get("note") or "").strip()
                if note_val:
                    target["note"] = note_val
                else:
                    target.pop("note", None)
            stashed[idx] = target
    if stashed_remove:
        for rm_raw in stashed_remove:
            idx = _find_stashed_idx(stashed, str(rm_raw or ""))
            if idx is not None:
                stashed.pop(idx)
    if stashed_add:
        for entry in stashed_add:
            if not isinstance(entry, dict):
                continue
            item_name = str(entry.get("item") or "").strip()
            loc = str(entry.get("location") or "").strip() or "他处"
            note = str(entry.get("note") or "").strip()
            if not item_name:
                continue
            existing = next((s for s in stashed if s.get("item") == item_name), None)
            if existing:
                existing["location"] = loc
                if note:
                    existing["note"] = note
            else:
                obj = {"item": item_name, "location": loc}
                if note:
                    obj["note"] = note
                stashed.append(obj)
    sheet["stashedGear"] = stashed

    # Auto-inherit ruleset extensions & custom skills if KP is committing a linked same-ruleset investigator
    linked_draft = _db().get_kv("linked_investigator_ruleset_draft", None)
    if isinstance(linked_draft, dict):
        cur_rs_id = str(_db().get_meta().get("rulesetId") or "coc7e")
        if str(linked_draft.get("sourceRulesetId") or "") == cur_rs_id:
            rs_now = dict(sheet.get("rulesetData") or {})
            draft_rs = linked_draft.get("rulesetData") if isinstance(linked_draft.get("rulesetData"), dict) else {}
            if draft_rs and not rs_now.get("identity"):
                merged_rs = {
                    "identity": dict(draft_rs.get("identity") or {}),
                    "extraResources": {
                        **dict(rs_now.get("extraResources") or {}),
                        **dict(draft_rs.get("extraResources") or {}),
                    },
                    "sections": {
                        **dict(rs_now.get("sections") or {}),
                        **dict(draft_rs.get("sections") or {}),
                    },
                    "cooldowns": dict(rs_now.get("cooldowns") or {}),
                }
                sheet["rulesetData"] = merged_rs
            draft_skills = linked_draft.get("extraSkills")
            if isinstance(draft_skills, list):
                explicit_names = set(skill_updates.keys()) if isinstance(skill_updates, dict) else set()
                existing_map2 = {sk["name"]: sk for sk in sheet["skills"]}
                for dsk in draft_skills:
                    if not isinstance(dsk, dict):
                        continue
                    sname = str(dsk.get("name") or "").strip()
                    if not sname or sname in explicit_names:
                        continue
                    sval = max(0, min(99, int(dsk.get("value") or 0)))
                    sbase = int(dsk.get("base") or 1)
                    if sname in existing_map2:
                        if int(existing_map2[sname].get("value") or 0) <= int(existing_map2[sname].get("base") or 0) and sval > sbase:
                            existing_map2[sname]["value"] = sval
                    elif sval > 0:
                        sheet["skills"].append(
                            {
                                "name": sname,
                                "category": str(dsk.get("category") or "学术"),
                                "base": sbase,
                                "value": sval,
                                "ticked": False,
                            }
                        )
            _db().set_kv("linked_investigator_ruleset_draft", None)

    manifest = _active_ruleset_manifest()
    if manifest:
        from app.ruleset_manager import apply_ruleset_sheet_overrides

        sheet = apply_ruleset_sheet_overrides(sheet, manifest)
        if mp is None:
            v_now = sheet.get("vitals") or {}
            if int(v_now.get("mp", 0) or 0) == 10 and int(v_now.get("mpMax", 10) or 10) != 10:
                v_now["mp"] = int(v_now["mpMax"])
                sheet["vitals"] = v_now

    saved = _save_sheet(sheet, sync_excel=True)
    return {"saved": True, "excel_file": saved["excelFileName"], "investigator": saved}


@mcp.tool()
def inspect_excel_file(relative_path: str) -> dict[str, Any]:
    """扫描当前跑团明仓目录内的任意 `.xlsx` 文件（用于审阅玩家自带车卡表或检查 Excel 账本）。"""
    safe_path = (_cdir() / relative_path).resolve()
    if not str(safe_path).startswith(str(_cdir())):
        return {"error": "路径越界：仅允许读取当前跑团目录内的文件。"}
    if not safe_path.exists():
        return {"error": f"文件不存在：{relative_path}"}
    # Try standard sheet import helper if matching our standard structure
    info = inspect_any_excel(safe_path)
    if any(s["name"] == "调查员档案" for s in info["sheets"]) and any(
        s["name"] == "技能表" for s in info["sheets"]
    ):
        info["standard_coc7_parsed"] = read_standard_excel_to_state(safe_path)
    else:
        rmgr = _rmgr()
        db = _db()
        meta = db.get_meta()
        rid = str(meta.get("rulesetId") or "coc7e")
        snap = db.get_kv("ruleset_snapshot", None)
        mapping = rmgr.get_excel_mapping(rid, snapshot=snap) if rmgr else (snap or {}).get("excelMapping")
        if isinstance(mapping, dict):
            try:
                from .excel_sheet import read_mapped_excel_to_state

                info["ruleset_mapped_parsed"] = read_mapped_excel_to_state(
                    safe_path, mapping, manifest=_active_ruleset_manifest()
                )
            except Exception as exc:
                info["ruleset_mapped_error"] = str(exc)
    return info


@mcp.tool()
def development_phase() -> dict[str, Any]:
    """结团或幕间成长：对所有已打勾的技能一键投掷 CoC 7e 成长检定并回写 Excel。"""
    sheet = _get_sheet()
    results = []
    for sk in sheet.get("skills", []):
        if sk.get("ticked") and sk["name"] != "克苏鲁神话":
            r = skill_development_check(sk["name"], int(sk["value"]))
            sk["value"] = r["after"]
            sk["ticked"] = False
            results.append(r)
    _save_sheet(sheet, sync_excel=True)
    return {"growth_results": results, "excel_synced": True}


# =========================================================================
# 5. 活世界、独立核心角色、延迟失真情报与明仓证物
# =========================================================================

def _build_unconfirmed_presence_warning(prev_loc: str, new_loc: str, flagged: list[dict[str, Any]]) -> str:
    names = "、".join(
        f"{n['name']}({n['npc_id']}, 原状态:{'同行' if n['presence'] == 'companion' else '同场'})"
        for n in flagged
    )
    return (
        f"⚠️【在场状态待确认 · 已暂停自动举手】地点已从「{prev_loc or '原处'}」变更为「{new_loc}」，"
        f"以下此前在场/同行核心角色尚未明确去留：{names}。"
        "请立刻调用 `set_scene_presence(present_npc_ids=[...], companion_npc_ids=[...])` 明确此刻究竟谁仍在场、谁已离场！"
    )


@mcp.tool()
def set_scene_presence(
    present_npc_ids: list[str] | None = None,
    companion_npc_ids: list[str] | None = None,
) -> dict[str, Any]:
    """明确登记此刻正与调查员处于同一现场的核心角色名单（区分临时同场 `present_npc_ids` 与随行同行 `companion_npc_ids`），未列入的核心角色记为离场（`absent`）。

    凡发生换场、人物入场、离队或分头行动，或收到系统“在场状态待确认”提醒时调用。
    """
    return _db().set_scene_presence(
        present_npc_ids=present_npc_ids or [],
        companion_npc_ids=companion_npc_ids or [],
    )


@mcp.tool()
def update_campaign_meta(
    title: str | None = None,
    era: str | None = None,
    location: str | None = None,
    in_game_time: str | None = None,
    weather: str | None = None,
    real_event_seed: str | None = None,
    dialogue_style: str | None = None,
    status: Literal["prequel", "chargen", "active", "archived"] | None = None,
    present_npc_ids: list[str] | None = None,
    companion_npc_ids: list[str] | None = None,
) -> dict[str, Any]:
    """更新本局跑团的基础元信息（标题、时代、地点、当前时间、天气与可选的本局人物对话语感基调 `dialogue_style`），同步推送至前端顶栏。

    `title` 命名不限字数与体例（短语、长句、地名或编号、副标题式、文学片语皆可，贴合本局气质且不剧透底层真相即可，不必拘泥于固定字数）。
    若同步变更 `location`，可顺手传入 `present_npc_ids` / `companion_npc_ids` 更新在场核心角色；若未传入且原先有在场角色，系统将冻结其自动举手并要求调用 `set_scene_presence` 确认去留。
    """
    prev_loc = str(_db().get_meta().get("location") or "").strip()
    meta = _db().update_meta(
        {
            "title": title,
            "era": era,
            "location": location,
            "inGameTime": in_game_time,
            "weather": weather,
            "realEventSeed": real_event_seed,
            "dialogueStyle": dialogue_style,
            "status": status,
        }
    )
    _push_ui_event("campaign_meta_updated", {"meta": meta})
    out: dict[str, Any] = dict(meta)
    new_loc = str(location or "").strip()
    if present_npc_ids is not None or companion_npc_ids is not None:
        out["scene_presence"] = _db().set_scene_presence(
            present_npc_ids=present_npc_ids or [],
            companion_npc_ids=companion_npc_ids or [],
        )
    elif new_loc and new_loc != prev_loc:
        flagged = _db().flag_presence_unconfirmed_on_location_change()
        if flagged:
            out["presence_confirmation_required"] = _build_unconfirmed_presence_warning(prev_loc, new_loc, flagged)
            out["unconfirmed_npcs"] = flagged
    return out


@mcp.tool()
def start_new_act(
    title: str,
    kind: Literal["act", "epilogue"] = "act",
) -> dict[str, Any]:
    """在叙事迎来自然大转折、正式开演或落幕尾声时，向事件流插入精致的切幕横幅并自动递增幕次。

    使用原则：
    - 绝不预设总幕数，也绝不为了切幕而打断对话中途或强推剧情；
    - 务必在输出新一幕正文**之前**调用本工具，横幅会自动排在你的叙述正文正上方；
    - `title` 的风格与意象完全由你自由发挥，不作固定格式要求，唯一硬底线是**严禁剧透玩家尚未触及的真相或未出场存在**；
    - 切幕当轮不是普通回合的平推延续，而是一次节奏换气或基调翻页；具体起笔手法完全随当下剧情自由发挥（不套固定起手式），仅严守三条禁区：① 禁切上帝视角剧透幕后密谋；② 禁写“上集回顾”式报告清单；③ 禁吞掉玩家刚做的动作或替调查员做决定；
    - `kind="act"` 由后端自动递增编号（第一幕、第二幕…，老存档自动补录第一幕并从第二幕续编）；`kind="epilogue"` 用于终局收束「尾声」。
    """
    clean_title = str(title or "").strip().strip("《》「」\"' ")
    if not clean_title:
        return {"error": "title 不能为空，请提供一个简短且不含剧透的幕名。"}

    db = _db()
    meta = db.ensure_legacy_act_backfilled()
    acts: list[dict[str, Any]] = list(meta.get("acts") or [])
    current_turns = db.count_player_turns()
    cur_day = int(meta.get("day") or 1)
    reminder_state = db.get_act_reminder_state()
    last_act_turns = int(reminder_state.get("lastActTurns") or 0)

    cooldown_note: str | None = None
    if acts and kind != "epilogue" and (current_turns - last_act_turns) < 8:
        cooldown_note = (
            f"提示：距离上一幕仅间隔 {max(0, current_turns - last_act_turns)} 轮对话，"
            "非剧烈剧情拐点建议保持克制，避免过于频繁切幕。"
        )

    existing_act_nums = [int(a.get("number") or 0) for a in acts if a.get("kind") != "epilogue"]
    next_number = (max(existing_act_nums) if existing_act_nums else 0) + 1
    label = format_act_label(next_number, kind)

    entry_id = f"act-{uuid.uuid4().hex[:8]}"
    in_game_time = str(meta.get("inGameTime") or "")
    location = str(meta.get("location") or "")
    weather = str(meta.get("weather") or "")

    act_record: dict[str, Any] = {
        "id": entry_id,
        "number": next_number,
        "kind": kind,
        "label": label,
        "title": clean_title,
        "inGameTime": in_game_time,
        "location": location,
        "weather": weather,
        "day": cur_day,
        "turnIndex": current_turns,
    }
    stream_entry: dict[str, Any] = {
        "id": entry_id,
        "type": "act_divider",
        "actNumber": next_number,
        "kind": kind,
        "label": label,
        "title": clean_title,
        "inGameTime": in_game_time,
        "location": location,
        "weather": weather,
        "timestamp": in_game_time,
    }

    db.append_stream_entry(stream_entry)
    acts.append(act_record)
    meta = db.update_meta({"acts": acts, "currentAct": act_record})
    db.set_act_reminder_state(
        {
            "baseTurns": current_turns,
            "baseDay": cur_day,
            "lastActTurns": current_turns,
            "resetCount": 0,
        }
    )

    beginner_luck_recovery: dict[str, Any] | None = None
    if (
        str(meta.get("difficultyMode") or "classic") == "beginner"
        and kind == "act"
        and next_number >= 2
    ):
        sheet = _get_sheet()
        old_luck = int(sheet["vitals"].get("luck", 50))
        gain = random.randint(1, 10)
        new_luck = min(99, old_luck + gain)
        sheet["vitals"]["luck"] = new_luck
        _save_sheet(sheet, sync_excel=True)
        _push_ui_event("investigator_updated", {"investigator": sheet})
        beginner_luck_recovery = {"gained": new_luck - old_luck, "before": old_luck, "after": new_luck}

    _push_ui_event("stream_entry", {"entry": stream_entry})
    _push_ui_event("campaign_meta_updated", {"meta": meta})
    out: dict[str, Any] = {
        "created": True,
        "act": act_record,
        "totalActs": len(acts),
        "cooldownNote": cooldown_note,
    }
    if beginner_luck_recovery is not None:
        out["beginnerLuckRecovery"] = beginner_luck_recovery
    return out


@mcp.tool()
def retire_and_hand_off_investigator(
    fate: Literal["dead", "insane", "retired"],
    epitaph: str,
    successor_hook: str = "",
) -> dict[str, Any]:
    """当单人团调查员确认死亡、陷入永久疯狂或彻底退出，且玩家选择「换人接棒续查」时调用：无损封存原调查员档案与 `.xlsx`，重置角色卡位并切回 `chargen` 接棒车卡态（完整保留全部明仓档案、玩家笔记本、核心 NPC 记忆与世界时钟）。"""
    db = _db()
    meta = db.get_meta()
    old_sheet = _get_sheet()
    old_name = str(old_sheet.get("name") or "前任调查员").strip()
    old_occ = str(old_sheet.get("occupation") or "").strip()

    # Non-destructively archive fallen investigator's Excel copy
    cdir = _cdir()
    old_xlsx_name = str(old_sheet.get("excelFileName") or "investigator.xlsx").strip() or "investigator.xlsx"
    old_xlsx_path = cdir / old_xlsx_name
    safe_tag = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", old_name).strip("_") or "investigator"
    archived_xlsx_name = f"fallen_{safe_tag}_{int(time.time())}.xlsx"
    if old_xlsx_path.is_file():
        shutil.copy2(old_xlsx_path, cdir / archived_xlsx_name)

    fate_labels = {"dead": "殒命", "insane": "陷入永久疯狂", "retired": "退场"}
    fate_cn = fate_labels.get(fate, "退场")
    fallen_list = list(meta.get("fallenInvestigators") or [])
    fallen_record = {
        "name": old_name,
        "occupation": old_occ,
        "fate": fate,
        "fateLabel": fate_cn,
        "epitaph": epitaph.strip(),
        "inGameTime": str(meta.get("inGameTime") or ""),
        "location": str(meta.get("location") or ""),
        "archivedExcel": archived_xlsx_name,
        "sheet": old_sheet,
    }
    fallen_list.append(fallen_record)

    # Clear active madness bout if any
    db.set_kv("madness_bout", None)
    _push_ui_event("madness_bout_updated", {"madnessBout": None})

    # Seed clean successor sheet slot while preserving campaign handouts, notes, and NPC memories
    chars = {"STR": 50, "CON": 50, "SIZ": 55, "DEX": 50, "APP": 50, "INT": 60, "POW": 50, "EDU": 60}
    derived = compute_derived_stats(chars, age=25)
    blank_sheet = {
        "name": "待接棒车卡",
        "occupation": "待定",
        "age": 25,
        "era": str(meta.get("era") or old_sheet.get("era") or "待定"),
        "residence": "",
        "excelFileName": "investigator.xlsx",
        "characteristics": chars,
        "vitals": {
            "hp": derived["hp_max"],
            "hpMax": derived["hp_max"],
            "mp": derived["mp_max"],
            "mpMax": derived["mp_max"],
            "san": derived["starting_san"],
            "sanMax": derived["san_max"],
            "sanStartOfDay": derived["starting_san"],
            "luck": 55 if str(meta.get("difficultyMode") or "classic") == "beginner" else 50,
            "db": derived["db"],
            "build": derived["build"],
            "mov": derived["mov"],
            "majorWound": False,
        },
        "madnessState": "清醒",
        "creditRating": 0,
        "cash": "",
        "skills": default_skills_for_chars(chars),
        "backstory": [
            {"label": "个人形象", "value": ""},
            {"label": "思想信念", "value": ""},
            {"label": "重要之人", "value": ""},
            {"label": "意义非凡之地", "value": ""},
            {"label": "宝贵之物", "value": ""},
            {"label": "特质", "value": ""},
        ],
        "gear": [],
        "stashedGear": [],
    }
    _save_sheet(blank_sheet, sync_excel=True)

    meta = db.update_meta(
        {
            "status": "chargen",
            "investigatorName": "待接棒车卡",
            "fallenInvestigators": fallen_list,
        }
    )
    divider = {
        "id": f"sys-handoff-{uuid.uuid4().hex[:8]}",
        "type": "system_divider",
        "label": f"调查员【{old_name}】{fate_cn} · 换人接棒车卡（明仓档案、笔记本与世界进度已完整保留）",
        "timestamp": str(meta.get("inGameTime") or ""),
    }
    db.append_stream_entry(divider)
    _push_ui_event("stream_entry", {"entry": divider})
    _push_ui_event("campaign_meta_updated", {"meta": meta})
    _push_ui_event("investigator_updated", {"investigator": blank_sheet})
    return {
        "handed_off": True,
        "fallen": {"name": old_name, "fate": fate, "archivedExcel": archived_xlsx_name},
        "status": "chargen",
        "successor_hook": successor_hook.strip(),
        "next_step": "请向玩家交代前任调查员的结局与遗留线索，引导其车一位新调查员、通过顶部快捷栏关联已有老卡，或接管本局某位同行 NPC 继续调查；确认后将 `status` 改回 `active` 继续推进世界时钟。",
    }


@mcp.tool()
def reset_act_reminder(reason: str = "") -> dict[str, Any]:
    """当幕次软提醒触发、且当前一段事件已经完整结束但确实没有迎来叙事大转折时，静默重置幕次计轮进度。

    注意：如果正处于对话或同一事件中途，请先演完当前事件再决定是否切幕，不必急着重置；
    仅当整段阶段已平稳收束、确认暂无切幕必要时再调用本工具，重新开始累计本档轮数（短团 20 / 标准 50 / 长团 100）。
    """
    db = _db()
    meta = db.ensure_legacy_act_backfilled()
    current_turns = db.count_player_turns()
    cur_day = int(meta.get("day") or 1)
    prev = db.get_act_reminder_state()
    scope = str(meta.get("campaignScope") or "standard").strip().lower()
    threshold = ACT_REMINDER_THRESHOLDS.get(scope, 50)
    next_state = {
        "baseTurns": current_turns,
        "baseDay": cur_day,
        "lastActTurns": int(prev.get("lastActTurns") or 0),
        "resetCount": int(prev.get("resetCount") or 0) + 1,
        "lastResetReason": str(reason or "").strip()[:200],
    }
    db.set_act_reminder_state(next_state)
    return {
        "reset": True,
        "baseTurns": current_turns,
        "baseDay": cur_day,
        "nextThresholdTurns": threshold,
        "resetCount": next_state["resetCount"],
    }


@mcp.tool()
def register_core_npc(
    npc_id: str,
    name: str,
    role: str,
    avatar_initials: str = "",
    avatar_tone: Literal["amber", "slate", "teal", "rose"] = "slate",
    subagent_id: str = "",
    initial_memory_md: str = "",
    current_plan: str = "",
    voice_profile: str = "",
    initial_presence: Literal["present", "absent"] = "present",
    public_name: str = "",
    public_role: str = "",
) -> dict[str, Any]:
    """【暗仓】登记或更新一名独立核心角色 (Tier 1) 及其声线语态档案、开局第一人称初始记忆。

    参数 `role`（⚠️ **玩家可见表面身份，严禁剧透！**）：`emit_npc_speech` 发言气泡可能向玩家展示该角色身份标签，因此 `role` **只能写玩家第一眼可见或角色公开自报的表面身份/职业/住址**（例如「前商事顾问」「2008室住户」「旅店老板」），**严禁把幕后首脑、主谋、真凶、教徒、卧底、伪装者、非人本体等未揭露真相写入 `role`**（所有隐藏身份、暗线立场与秘密底牌一律只写在 `initial_memory_md` 与 `truth_archive` 中）。
    参数 `public_name` / `public_role`（可选 · 玩家视角初始对外称呼与身份）：若该角色出场时玩家尚不知其真名或真实职业（如蒙面神秘人、陌生访客、化名幕后黑手），可在此填玩家第一眼看到的代称与表面标签（如 `public_name="黑斗篷来客"`、`public_role="身份不明"`）；留空则默认沿用 `name`/`role`。随着玩家在正篇中获得线索或揭穿真相，可随时调用 `update_npc_public_identity` 逐步更新。
    参数 `voice_profile`（极重要）：写清该角色的**鲜明性格底色、情绪表达方式、说话节奏与习惯措辞**（切忌全员写成同一种“冷静克制务实人”，核心角色之间必须拉开性格反差），
    并**务必附带 2 句该角色日常会直接说出口的原声短台词示例**（用自然日常口语写，作为后续直声演出的语感锚点）。
    参数 `initial_memory_md`：用第一人称写清该角色的背景认知与立场；**若该角色确有隐瞒或私心，请在其中显式划清三档守口边界——「公开可聊的见闻」「熟络或承压后才肯露一二的顾忌」「未遇无法抵赖的铁证或当面拆穿前绝口不提的底牌」**（清白直爽的角色无需强行编造隐瞒层级）。
    参数 `initial_presence`（可选，默认 `"present"`）：开局时该角色的物理在场状态；若该角色身在镇上别处、暂未抵达或居于幕后，可设为 `"absent"`（不会暴露给玩家）。
    登记后，该角色拥有由后端独立托管的隔离会话与专属自存记忆库，后续直接调用 `consult_core_npc` 即可交互，KP 无需再代管其记忆。
    """
    existing = _db().get_core_npc(npc_id)
    presence_arg: str | None = (
        initial_presence if (existing is None or initial_presence == "absent") else None
    )
    npc = _db().upsert_core_npc(
        npc_id=npc_id,
        name=name,
        role=role,
        avatar_initials=avatar_initials or None,
        avatar_tone=avatar_tone,
        subagent_id=subagent_id or None,
        memory_md=initial_memory_md if initial_memory_md else None,
        current_plan=current_plan if current_plan else None,
        voice_profile=voice_profile.strip() if voice_profile else None,
        presence=presence_arg,
        public_name=public_name if public_name else None,
        public_role=public_role if public_role else None,
    )
    return {
        "registered": True,
        "npc": {
            "npc_id": npc["npc_id"],
            "name": npc["name"],
            "role": npc["role"],
            "public_name": npc.get("public_name", ""),
            "public_role": npc.get("public_role", ""),
            "presence": npc.get("presence", "present"),
            "voice_profile": npc.get("voice_profile", ""),
            "current_plan": npc["current_plan"],
        },
    }


@mcp.tool()
def update_npc_public_identity(
    npc_id: str,
    public_name: str = "",
    public_role: str = "",
    avatar_initials: str = "",
    sync_character_board: bool = True,
) -> dict[str, Any]:
    """【玩家可见身份演进】按调查员当前已掌握的线索进度，随时更新某位核心角色对外显示的称呼与身份标签。

    适用场景：
    - 神秘人/幕后黑手初登场时玩家尚不知其真名或底细（例如最初显示「黑衣来客 · 身份不明」）；
    - 随着玩家问出姓名、查出头衔或彻底拆穿伪装，可按阶段调用本工具逐步更新其 `public_name` 与 `public_role`（例如从「一楼门房老者」→「商行东家」→「商社幕后首脑」）；
    - 仅更新玩家可见的发言气泡标题（`emit_npc_speech`）及已收录的人物关系板条目，**绝不影响该角色暗仓真名、独立记忆与隔离会话**。
    - 仅传入需要修改的字段即可，留空的字段保持原状不变。
    """
    existing = _db().get_core_npc(npc_id)
    if not existing:
        return {"updated": False, "error": f"未找到核心角色 `{npc_id}`，请先用 `list_core_npcs` 核对 npc_id。"}

    pub_name_arg = public_name.strip() if public_name.strip() else None
    pub_role_arg = public_role.strip() if public_role.strip() else None
    initials_arg = avatar_initials.strip() if avatar_initials.strip() else None
    if pub_name_arg is None and pub_role_arg is None and initials_arg is None:
        return {"updated": False, "error": "请至少传入 `public_name`、`public_role` 或 `avatar_initials` 之一。"}

    updated = _db().update_npc_public_identity(
        npc_id=npc_id,
        public_name=pub_name_arg,
        public_role=pub_role_arg,
        avatar_initials=initials_arg,
    )
    if not updated:
        return {"updated": False, "error": f"更新核心角色 `{npc_id}` 失败。"}

    display_name = str(updated.get("public_name") or "").strip() or updated["name"]
    display_role = str(updated.get("public_role") or "").strip() or updated["role"]

    board_synced = False
    if sync_character_board:
        board = _db().get_kv("character_board", None)
        if isinstance(board, dict) and isinstance(board.get("characters"), list):
            chars = list(board["characters"])
            changed = False
            for ch in chars:
                if isinstance(ch, dict) and str(ch.get("id") or "").strip() == npc_id:
                    if pub_name_arg is not None:
                        ch["name"] = display_name
                        changed = True
                    if pub_role_arg is not None:
                        ch["role"] = display_role
                        changed = True
            if changed:
                board["characters"] = chars
                _db().set_kv("character_board", board)
                _push_ui_event("character_board_updated", {"characterBoard": board})
                board_synced = True

    return {
        "updated": True,
        "npc_id": npc_id,
        "display_name": display_name,
        "display_role": display_role,
        "avatar_initials": updated.get("avatar_initials", ""),
        "character_board_synced": board_synced,
    }


@mcp.tool()
def dispatch_teammate_errand(
    teammate_id: str,
    destination: str,
    goal: str,
    expected_minutes: int = 60,
) -> dict[str, Any]:
    """【虚拟队友 · 分头行动外派】当玩家安排某位同行虚拟队友去另一处地点查资料、打听消息、盯梢或跑腿时调用。

    调用后该队友切入 `dispatched`（外派中）状态，期间无法为现场调查员代投检定；
    待游戏时间推进到预计汇合时刻、或调查员前去汇合时，请调用 `resolve_teammate_errand` 让后端按该队友真实技能连续进行多次随机检定来决定事情发展与收获/代价。
    """
    tm_list = list(_db().get_kv("teammates", []) or [])
    target = next((t for t in tm_list if isinstance(t, dict) and t.get("id") == teammate_id.strip()), None)
    if not target:
        return {"ok": False, "error": f"未找到虚拟队友 `{teammate_id}`"}
    if target.get("status") == "unmet":
        return {"ok": False, "error": f"陌生人队友「{target.get('name')}」尚未在主线中会合，请先安排碰面并调用 `set_teammate_status` 设为 following"}
    if target.get("status") == "incapacitated":
        return {"ok": False, "error": f"队友「{target.get('name')}」当前失去行动能力，无法外派"}

    meta = _db().get_meta()
    now_label = _current_time_label()
    cur_day = max(1, int(meta.get("day", 1) or 1))
    cur_min = int(meta.get("clockMinutes", 540) or 540)
    exp_min = max(10, min(int(expected_minutes or 60), 720))
    ret_abs = (cur_day - 1) * 1440 + cur_min + exp_min
    ret_day = (ret_abs // 1440) + 1
    ret_hh, ret_mm = (ret_abs % 1440) // 60, ret_abs % 60
    if ret_day > cur_day:
        ret_label = f"第 {ret_day} 日 约 {ret_hh:02d}:{ret_mm:02d}（+{exp_min} 分钟）"
    else:
        ret_label = f"约 {ret_hh:02d}:{ret_mm:02d}（+{exp_min} 分钟）"

    target["status"] = "dispatched"
    target["dispatchedSinceSeq"] = _db().get_latest_stream_seq()
    target["dispatchedTask"] = {
        "destination": destination.strip() or "分头调查地点",
        "goal": goal.strip() or "分头调查与搜集信息",
        "dispatchedAt": now_label,
        "dispatchedDay": cur_day,
        "expectedMinutes": exp_min,
        "expectedReturn": ret_label,
        "expectedReturnAbsMin": ret_abs,
    }
    _db().set_kv("teammates", tm_list)
    _push_ui_event("teammates_updated", {"teammates": tm_list})
    return {
        "ok": True,
        "teammate_id": target["id"],
        "teammate_name": target["name"],
        "status": "dispatched",
        "dispatched_task": target["dispatchedTask"],
    }


@mcp.tool()
def resolve_teammate_errand(
    teammate_id: str,
    steps: list[dict[str, Any]],
    summary: str = "",
    hp_delta: int = 0,
    san_delta: int = 0,
    mp_delta: int = 0,
    luck_delta: int = 0,
) -> dict[str, Any]:
    """【虚拟队友 · 分头行动多步实骰结算】对分头行动的虚拟队友执行 1~4 步真实随机技能检定（后端按队友真实技能点掷 d100），决定该行动的成败、线索完整度与意外代价。

    参数 `steps`（1~4 项列表）：每项为 dict，包含：
    - `step`（必填，步骤简述，如「翻查旧报刊档案」「避开巡夜保安潜出后巷」）
    - `skillName`（必填，CoC 技能或属性名，如「图书馆使用」「潜行」「侦查」「说服」）
    - `difficulty`（可选，`"regular"` | `"hard"` | `"extreme"`，默认 `"regular"`）
    - `bonusPenalty`（可选，奖励/惩罚骰 `-2..2`，默认 `0`）
    - `note`（可选，补充说明）
    后端会依据队友真实技能值逐项掷出真实 d100、更新其状态为归队 `following`（若 HP≤0 则为 `incapacitated`），并向聊天流插入一张紧凑的「搭档外派实骰简报」卡片。
    **KP 必须严格忠于本工具返回的真实骰点结果来叙述搭档带回的线索、残缺信息、受伤或惊动眼线的后果（如大失败/失败可顺手调 `schedule_delayed_intel`）。**
    """
    from app.teammate_helper import append_teammate_memory, lookup_teammate_skill_value

    tm_list = list(_db().get_kv("teammates", []) or [])
    target = next((t for t in tm_list if isinstance(t, dict) and t.get("id") == teammate_id.strip()), None)
    if not target:
        return {"ok": False, "error": f"未找到虚拟队友 `{teammate_id}`"}

    clean_steps = [s for s in (steps or []) if isinstance(s, dict)][:4]
    if not clean_steps:
        return {"ok": False, "error": "至少需要传入 1 个检定步骤（steps）"}

    prev_task = target.get("dispatchedTask") or {}
    rolled_results: list[dict[str, Any]] = []
    for idx, st in enumerate(clean_steps, 1):
        step_label = str(st.get("step") or f"阶段 {idx}").strip()
        skill_name = str(st.get("skillName") or st.get("skill_name") or "侦查").strip()
        diff = str(st.get("difficulty") or "regular").strip().lower()
        if diff not in ("regular", "hard", "extreme"):
            diff = "regular"
        try:
            bp = max(-2, min(2, int(st.get("bonusPenalty", st.get("bonus_penalty", 0)) or 0)))
        except (TypeError, ValueError):
            bp = 0
        sk_val = lookup_teammate_skill_value(target, skill_name)
        rd = roll_d100(bp)
        rolled = int(rd["rolled"])
        out = evaluate_roll(rolled, sk_val, diff)
        rolled_results.append(
            {
                "step": step_label,
                "skillName": skill_name,
                "skillValue": sk_val,
                "difficulty": diff,
                "bonusPenalty": bp,
                "rolled": rolled,
                "outcome": out,
                "note": str(st.get("note") or "").strip(),
            }
        )

    vitals = dict(target.get("vitals") or {})
    if hp_delta:
        vitals["hp"] = max(0, min(int(vitals.get("hpMax", 10)), int(vitals.get("hp", 10)) + int(hp_delta)))
    if san_delta:
        vitals["san"] = max(0, min(int(vitals.get("sanMax", 99)), int(vitals.get("san", 50)) + int(san_delta)))
    if mp_delta:
        vitals["mp"] = max(0, min(int(vitals.get("mpMax", 10)), int(vitals.get("mp", 10)) + int(mp_delta)))
    if luck_delta:
        vitals["luck"] = max(0, min(99, int(vitals.get("luck", 50)) + int(luck_delta)))
    target["vitals"] = vitals
    # Close perspective-boundary dispatch window and record Layer-5 personal memory (0 tokens)
    start_seq = target.get("dispatchedSinceSeq")
    if isinstance(start_seq, int) and start_seq > 0:
        wins = list(target.get("dispatchedWindows") or [])
        wins.append({"startSeq": start_seq, "endSeq": _db().get_latest_stream_seq()})
        target["dispatchedWindows"] = wins[-12:]
    target["dispatchedSinceSeq"] = None
    target["dispatchedTask"] = None
    target["status"] = "incapacitated" if int(vitals.get("hp", 1)) <= 0 else "following"

    out_cn_map = {
        "critical": "大成功",
        "extreme": "极难成功",
        "hard": "困难成功",
        "regular": "成功",
        "fail": "失败",
        "fumble": "大失败",
    }
    step_brief = "；".join(
        f"{r['step']}({r['skillName']}{out_cn_map.get(r['outcome'], r['outcome'])})"
        for r in rolled_results
    )
    delta_notes: list[str] = []
    if hp_delta:
        delta_notes.append(f"HP {hp_delta:+d}")
    if san_delta:
        delta_notes.append(f"SAN {san_delta:+d}")
    cost_suffix = f"（{'，'.join(delta_notes)}）" if delta_notes else ""
    dest_lbl = str(prev_task.get("destination") or "分头调查")
    mem_text = f"独自前往「{dest_lbl}」：{step_brief}{cost_suffix}"
    if summary.strip():
        mem_text += f" — {summary.strip()[:70]}"
    append_teammate_memory(target, mem_text, in_game_time=_current_time_label())

    _db().set_kv("teammates", tm_list)
    _push_ui_event("teammates_updated", {"teammates": tm_list})

    entry = {
        "id": f"tmerr-{uuid.uuid4().hex[:8]}",
        "type": "teammate_errand_report",
        "timestamp": _current_time_label(),
        "teammateId": target["id"],
        "teammateName": target["name"],
        "avatarTone": target.get("avatarTone", "teal"),
        "destination": str(prev_task.get("destination") or "分头行动"),
        "goal": str(prev_task.get("goal") or ""),
        "steps": rolled_results,
        "summary": summary.strip(),
        "deltas": {
            "hp": int(hp_delta or 0),
            "san": int(san_delta or 0),
            "mp": int(mp_delta or 0),
            "luck": int(luck_delta or 0),
        },
    }
    _db().append_stream_entry(entry)
    _push_ui_event("stream_entry", {"entry": entry})
    return {
        "ok": True,
        "teammate_id": target["id"],
        "teammate_name": target["name"],
        "status": target["status"],
        "vitals": vitals,
        "rolled_steps": rolled_results,
    }


@mcp.tool()
def update_teammate_vitals(
    teammate_id: str,
    hp_delta: int = 0,
    san_delta: int = 0,
    mp_delta: int = 0,
    luck_delta: int = 0,
    status: str = "",
    madness_state: str = "",
    gear_add: list[str] | None = None,
    gear_remove: list[str] | None = None,
    note: str = "",
) -> dict[str, Any]:
    """【虚拟队友 · 状态同步】在战斗受伤、疯狂安抚、理智冲击或物品交接后更新同行虚拟队友的 HP/SAN/MP/幸运、状态与装备。"""
    tm_list = list(_db().get_kv("teammates", []) or [])
    target = next((t for t in tm_list if isinstance(t, dict) and t.get("id") == teammate_id.strip()), None)
    if not target:
        return {"ok": False, "error": f"未找到虚拟队友 `{teammate_id}`"}

    vitals = dict(target.get("vitals") or {})
    if hp_delta:
        vitals["hp"] = max(0, min(int(vitals.get("hpMax", 10)), int(vitals.get("hp", 10)) + int(hp_delta)))
    if san_delta:
        vitals["san"] = max(0, min(int(vitals.get("sanMax", 99)), int(vitals.get("san", 50)) + int(san_delta)))
    if mp_delta:
        vitals["mp"] = max(0, min(int(vitals.get("mpMax", 10)), int(vitals.get("mp", 10)) + int(mp_delta)))
    if luck_delta:
        vitals["luck"] = max(0, min(99, int(vitals.get("luck", 50)) + int(luck_delta)))
    target["vitals"] = vitals

    from app.teammate_helper import append_teammate_memory

    if status in ("unmet", "following", "dispatched", "incapacitated"):
        prev_st = target.get("status")
        target["status"] = status
        if prev_st == "unmet" and status == "following":
            target["metAtSeq"] = _db().get_latest_stream_seq()
            append_teammate_memory(target, note.strip() or "与主调查员正式碰面并结伴同行", in_game_time=_current_time_label())
        if status != "dispatched":
            target["dispatchedTask"] = None
    elif int(vitals.get("hp", 1)) <= 0:
        target["status"] = "incapacitated"

    if madness_state in ("清醒", "临时疯狂", "不定性疯狂", "永久疯狂"):
        target["madnessState"] = madness_state

    if hp_delta < 0 or san_delta <= -3:
        shock_parts = []
        if hp_delta < 0:
            shock_parts.append(f"受伤 HP {hp_delta:+d}")
        if san_delta <= -3:
            shock_parts.append(f"理智受创 SAN {san_delta:+d}")
        if note.strip():
            shock_parts.append(note.strip()[:80])
        append_teammate_memory(target, "，".join(shock_parts), in_game_time=_current_time_label())

    gear = list(target.get("gear") or [])
    for g in gear_add or []:
        gs = str(g).strip()
        if gs and gs not in gear:
            gear.append(gs)
    for g in gear_remove or []:
        gs = str(g).strip()
        gear = [x for x in gear if x != gs]
    target["gear"] = gear
    if note.strip():
        target["notes"] = note.strip()[:300]

    _db().set_kv("teammates", tm_list)
    _push_ui_event("teammates_updated", {"teammates": tm_list})
    return {"ok": True, "teammate": target}


@mcp.tool()
def set_teammate_status(
    teammate_id: str,
    status: str,
    meet_note: str = "",
) -> dict[str, Any]:
    """【虚拟队友 · 会合/状态切换】当开场处于 `unmet`（尚未会合）的陌生人队友在第一幕与主调查员自然碰面并结伴同行时，调用本工具将其设为 `following` 解锁全部协同权限。"""
    from app.teammate_helper import append_teammate_memory, normalize_teammate

    if status not in ("unmet", "following", "incapacitated"):
        return {"ok": False, "error": "status 仅支持 'unmet' | 'following' | 'incapacitated'（分头外派请用 dispatch_teammate_errand）"}
    tm_list = [normalize_teammate(t) for t in (_db().get_kv("teammates", []) or []) if isinstance(t, dict)]
    target = next((t for t in tm_list if t.get("id") == teammate_id.strip()), None)
    if not target:
        return {"ok": False, "error": f"未找到虚拟队友 `{teammate_id}`"}
    prev_st = target.get("status")
    target["status"] = status
    if prev_st == "unmet" and status == "following":
        target["metAtSeq"] = _db().get_latest_stream_seq()
        append_teammate_memory(
            target,
            meet_note.strip() or "在现场与主调查员初次碰面并决定结伴同行",
            in_game_time=_current_time_label(),
        )
    if status != "dispatched":
        target["dispatchedTask"] = None
    _db().set_kv("teammates", tm_list)
    _push_ui_event("teammates_updated", {"teammates": tm_list})
    return {
        "ok": True,
        "teammate_id": target["id"],
        "teammate_name": target["name"],
        "status": target["status"],
        "met_at_seq": target.get("metAtSeq"),
    }


@mcp.tool()
def customize_teammate(
    teammate_id: str,
    name: str = "",
    occupation: str = "",
    age: int | None = None,
    personality: str = "",
    background: str = "",
    relationship: str = "",
    entry_hook: str = "",
    ruleset_identity: dict[str, str] | None = None,
    gear: list[str] | None = None,
    skills: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """【虚拟队友 · 车卡期协商定制（仅 chargen 生效）】当玩家在车卡阶段与 KP 协商修改已生成的同行队友（使其姓名、职业、世界观专属身份字段、性格、与主角的关系/陌生人契机、背景、装备更契合当前剧本，或在总点数守恒前提下微调技能分配）时调用。

    正式开演（active）后自动锁定不可再修改。
    """
    from app.teammate_helper import apply_teammate_patch, normalize_teammate

    meta = _db().get_meta()
    if meta.get("status") != "chargen":
        return {"ok": False, "error": "仅可在车卡阶段（chargen）协商修改虚拟队友档案，正式开演后已锁定"}
    tm_list = [normalize_teammate(t) for t in (_db().get_kv("teammates", []) or []) if isinstance(t, dict)]
    idx = next((i for i, t in enumerate(tm_list) if t.get("id") == teammate_id.strip()), -1)
    if idx < 0:
        return {"ok": False, "error": f"未找到虚拟队友 `{teammate_id}`"}

    patch: dict[str, Any] = {}
    if name.strip():
        patch["name"] = name.strip()
    if occupation.strip():
        patch["occupation"] = occupation.strip()
    if age is not None:
        patch["age"] = age
    if personality.strip():
        patch["personality"] = personality.strip()
    if background.strip():
        patch["background"] = background.strip()
    if relationship.strip():
        patch["relationship"] = relationship.strip()
    if entry_hook.strip():
        patch["entryHook"] = entry_hook.strip()
    if isinstance(ruleset_identity, dict) and ruleset_identity:
        patch["rulesetIdentity"] = ruleset_identity
    if isinstance(gear, list) and gear:
        patch["gear"] = gear
    if isinstance(skills, list) and skills:
        patch["skills"] = skills

    try:
        updated = apply_teammate_patch(tm_list[idx], patch, enforce_skill_budget=True)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    tm_list[idx] = updated
    _db().set_kv("teammates", tm_list)
    _push_ui_event("teammates_updated", {"teammates": tm_list})
    return {
        "ok": True,
        "teammate_id": updated["id"],
        "teammate_name": updated["name"],
        "occupation": updated["occupation"],
        "relationship": updated["relationship"],
        "status": updated["status"],
        "specialty": updated["specialty"],
    }


@mcp.tool()
def consult_virtual_teammate(
    teammate_id: str,
    trigger_reason: str,
    scene_cue: str,
) -> dict[str, Any]:
    """【虚拟队友 · 现场盲态自主唤醒】在主剧情中唤醒一位处于 `following` 状态的同行虚拟队友，让 TA 基于自己的 5 层盲态记忆（含公开卷宗、主调查员笔记、OOC 桌下约定与个人经历，绝不接触暗库真相）自行决定当场的动作与台词。

    严格触发红线（避免滥用与抢戏，每回合最多唤醒 1 次）：
    1. 玩家在主剧情里明确把球传给队友（如指了指队友让他开口交涉/让他处理/问他看法）；
    2. 在场 NPC 明确直接点名向该队友发问或施压，须由队友本人作答；
    3. 主调查员重伤/失能/疯狂发作时，由清醒的同行队友自主决定如何急救或掩护救场。
    其他常规回合严禁调用。

    调用后后端会自动把队友的发言与神态作为**右侧独立气泡**（与左侧 NPC 相对）直接显示在聊天流中，并把队友说的话与意图技能返回给 KP。
    KP 无需重复复述其台词，直接顺势演出在场 NPC 的反应；若队友的行动需要检定，务必在 `request_player_roll` 中传入 `default_teammate_id=teammate_id`。
    """
    from app.teammate_helper import normalize_teammate

    tm_list = [normalize_teammate(t) for t in (_db().get_kv("teammates", []) or []) if isinstance(t, dict)]
    target = next((t for t in tm_list if t.get("id") == teammate_id.strip()), None)
    if not target:
        return {"ok": False, "error": f"未找到虚拟队友 `{teammate_id}`"}
    if target.get("status") != "following":
        return {
            "ok": False,
            "error": f"队友「{target['name']}」当前状态为 {target.get('status')}，无法在现场被唤醒（若为陌生人请先调 set_teammate_status 设为 following）",
        }

    burl = _burl()
    if burl:
        consult_url = burl.replace("/internal/mcp-event", "/internal/teammate-consult")
        body = json.dumps(
            {
                "campaign_id": _cdir().name,
                "teammate_id": target["id"],
                "trigger_reason": str(trigger_reason or "").strip(),
                "scene_cue": str(scene_cue or "").strip(),
            },
            ensure_ascii=False,
        ).encode("utf-8")
        req = urllib.request.Request(
            consult_url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=80) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            return {"ok": False, "error": f"唤醒虚拟队友通信异常：{exc}"}

    # Offline / unit-test fallback without live FastAPI bridge
    fallback_dlg = f"我上前一步接过话头：这事由我来跟对方沟通吧。"
    entry = {
        "id": f"tmsp-{uuid.uuid4().hex[:8]}",
        "type": "teammate_speech",
        "timestamp": _current_time_label(),
        "teammateId": target["id"],
        "teammateName": target["name"],
        "teammateOccupation": target.get("occupation", "同行搭档"),
        "avatarTone": target.get("avatarTone", "teal"),
        "action": "微微前倾，顺势接过话茬",
        "dialogue": fallback_dlg,
        "intendedSkill": None,
        "intendedGoal": str(trigger_reason or "").strip() or None,
    }
    _db().append_stream_entry(entry)
    return {
        "ok": True,
        "teammate_id": target["id"],
        "teammate_name": target["name"],
        "action": entry["action"],
        "dialogue": fallback_dlg,
        "intended_skill": "",
        "intended_goal": entry["intendedGoal"] or "",
        "entry_id": entry["id"],
    }


_BRIEFED_NPCS_THIS_SESSION: set[tuple[str, str]] = set()


def _brief_key(npc_id: str) -> tuple[str, str]:
    return (_cdir().name, npc_id)


@mcp.tool()
def get_npc_history(
    npc_ids: list[str],
    include_offstage: bool = True,
    max_chars_per_npc: int = 2400,
) -> dict[str, Any]:
    """【暗仓 · 按人按需调阅】在场与某位（或多位）关键人物交谈前、或某角色幕后暗线触发时，按 `npc_ids` 精准调阅其初见信息、历次当面交谈脉络、幕后暗线动向及关联延迟情报（每人独立字数上限，不浪费无关角色上下文）。"""
    clean_ids = [str(n).strip() for n in (npc_ids or []) if str(n).strip()]
    cap = max(600, min(int(max_chars_per_npc), 5000))
    bundles: list[dict[str, Any]] = []
    for nid in clean_ids:
        bundles.append(
            _db().get_npc_history_bundle(
                nid,
                include_offstage=include_offstage,
                max_chars=cap,
            )
        )
        _BRIEFED_NPCS_THIS_SESSION.add(_brief_key(nid))
    return {"count": len(bundles), "characters": bundles}


@mcp.tool()
def consult_core_npc(
    npc_id: str,
    scene_observation: str,
    mode: Literal["dialogue", "offstage", "prequel"] = "dialogue",
) -> dict[str, Any]:
    """【暗仓 · 独立角色通道】向指定核心角色的独立隔离会话传达它此刻客观看到/听到的情况（或幕后时间流逝），获取其本轮真实态度与意图要点。

    说明：
    - 该角色在物理隔离的独立会话中自己维护终身记忆与双轨对话历史（原本想法 + 实际出口台词），KP 无需读取或代存其记忆，极大节省上下文；
    - **主动唤醒时机**：除玩家直接对某角色发问外，当现场计划受挫、新公开信息落地、场景收尾空档、或事务落入某位在场/同行核心角色的职权与切身关切内时，也应主动挑最相关的 1 位调用本工具，让角色自行决定是否开口提议、推进分内事务、表达异议或分头行动；
    - `scene_observation` 仅能包含该角色客观在场能感知到的言行或送达它的失真情报，严禁混入上帝视角真相；
    - **防吃书铁律**：写 `scene_observation` 涉及调查员时，务必先核对 `read_kp_memo` 中的 `met_characters`（必要时先调 `get_npc_history(npc_ids=[...])` 过一遍在场人物的过往交谈与暗线）；若该角色先前已与调查员见过面，必须明确写明“来者正是先前在 XX 见过的调查员（及其当时自报的姓名/身份）”，**严禁把已见过面的调查员误写成“陌生绅士 / 尚不知姓名”**；
    - 本次会话首次对某个 `npc_id` 调用本工具时（无论是当面交谈还是暗线触发），返回值会自动附带 `kp_briefing_history`（含该角色的历次交谈脉络与幕后暗线摘要），后续轮次不再重复附带；
    - 拿到返回的要点后，若该角色当面开口，请由 KP 写成自然口语调用 `emit_npc_speech`（系统会自动把润色后的实际台词回写进该角色的双轨对话档案）。
    """
    bkey = _brief_key(npc_id)
    first_touch = bkey not in _BRIEFED_NPCS_THIS_SESSION
    briefing_before = (
        _db().get_npc_history_bundle(npc_id, include_offstage=True, max_chars=2400)
        if first_touch
        else None
    )
    _BRIEFED_NPCS_THIS_SESSION.add(bkey)

    # Track deterministic presence / offstage clock (never promote offstage/prequel into scene!)
    if mode == "dialogue":
        _db().touch_npc_present(npc_id, player_turn=_db().count_player_turns(), mark_present=True)
    elif mode == "offstage":
        now_min = int(_db().get_meta().get("clockMinutes", 540))
        _db().update_npc_last_offstage_min(npc_id, now_min)

    burl = _burl()
    if burl:
        consult_url = burl.replace("/internal/mcp-event", "/internal/npc-consult")
        body = json.dumps(
            {
                "campaign_id": _cdir().name,
                "npc_id": npc_id,
                "scene_observation": scene_observation,
                "mode": mode,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        req = urllib.request.Request(
            consult_url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=190) as resp:
                out = json.loads(resp.read().decode("utf-8"))
                if briefing_before is not None:
                    out["kp_briefing_history"] = briefing_before
                return out
        except Exception as exc:
            return {"error": f"独立角色会话通信异常：{exc}"}

    # Offline / unit-test fallback without live FastAPI bridge
    npc = _db().get_core_npc(npc_id)
    if not npc:
        return {"error": f"未找到核心角色：{npc_id}"}
    fallback_raw = f"（{npc['name']} 保持自身立场：{npc.get('current_plan') or '谨慎应对'}）"
    _db().append_npc_turn(
        npc_id=npc_id,
        in_game_time=_current_time_label(),
        mode=mode,
        scene_input=scene_observation,
        raw_response=fallback_raw,
    )
    res: dict[str, Any] = {
        "npc_id": npc_id,
        "name": npc["name"],
        "role": npc["role"],
        "voice_profile": npc.get("voice_profile", ""),
        "raw_response": fallback_raw,
    }
    if briefing_before is not None:
        res["kp_briefing_history"] = briefing_before
    return res


@mcp.tool()
def list_core_npcs() -> dict[str, Any]:
    """【暗仓 · 瘦名册】列出当前团已登记的核心角色索引与当前简短打算（不含长篇个人记忆，节省 KP 上下文）。"""
    return {"core_npcs": _db().list_core_npcs_slim()}


@mcp.tool()
def update_character_board(
    characters_upsert: list[dict[str, Any]] | None = None,
    relations_upsert: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """【玩家可见 · 严格防剧透】更新右侧栏「人物关系」档案与关系网。

    铁律：
    1. **只收录玩家已经亲眼认识且知道姓名的重要人物**（例如关键同行、核心嫌疑人/证人、重要雇主或患者）；绝不收录玩家尚未见面的幕后人物、只照过一面不知姓名的路人、以及车夫/酒保等龙套；
    2. **绝对防剧透铁律**：`role`、`stance`（玩家表面能看出的态度，如“合作谨慎 / 戒备冷淡 / 礼貌疏离”）、`summary` 与 `relations` 必须 100% 只写调查员亲眼见过、当面听闻或从明仓证据中知晓的公开事实；**若两个角色在幕后暗线（`offstage` / 延迟情报）中发生了互动、交易、报信或关系变化，但玩家/调查员尚不知情，绝对禁止写入本关系板！**；
    3. `characters_upsert` 每项格式：`{"id": "npc_id", "name": "姓名", "role": "已知身份", "avatarTone": "amber|slate|teal|rose", "metAt": "初见时间地点", "stance": "外显态度", "summary": "玩家已知的客观信息"}`；
    4. `relations_upsert` 每项格式：`{"id": "rel_id", "fromId": "investigator或人物id", "toId": "人物id", "label": "公开已知关系简述", "tone": "neutral|ally|tension"}`。
    """
    board = _db().get_kv("character_board", {"characters": [], "relations": []})
    chars: list[dict[str, Any]] = list(board.get("characters") or [])
    rels: list[dict[str, Any]] = list(board.get("relations") or [])

    if characters_upsert:
        char_map = {c["id"]: c for c in chars if isinstance(c, dict) and c.get("id")}
        for item in characters_upsert:
            if not isinstance(item, dict):
                continue
            cid = str(item.get("id") or "").strip()
            name = str(item.get("name") or "").strip()
            if not cid or not name:
                continue
            prev = char_map.get(cid, {})
            merged = {
                "id": cid,
                "name": name,
                "role": str(item.get("role") or prev.get("role") or "相关人物").strip(),
                "avatarInitials": str(item.get("avatarInitials") or prev.get("avatarInitials") or name[0]).strip(),
                "avatarTone": str(item.get("avatarTone") or prev.get("avatarTone") or "slate").strip(),
                "metAt": str(prev.get("metAt") or item.get("metAt") or _current_time_label()).strip(),
                "stance": str(item.get("stance") or prev.get("stance") or "初识").strip(),
                "summary": str(item.get("summary") or prev.get("summary") or "").strip(),
                "playerNote": prev.get("playerNote", ""),
            }
            if cid in char_map:
                chars = [merged if c.get("id") == cid else c for c in chars]
            else:
                chars.append(merged)
            char_map[cid] = merged

    if relations_upsert:
        rel_map = {r["id"]: r for r in rels if isinstance(r, dict) and r.get("id")}
        for item in relations_upsert:
            if not isinstance(item, dict):
                continue
            from_id = str(item.get("fromId") or "").strip()
            to_id = str(item.get("toId") or "").strip()
            label = str(item.get("label") or "").strip()
            if not from_id or not to_id or not label:
                continue
            rid = str(item.get("id") or f"rel-{from_id}-{to_id}").strip()
            tone = str(item.get("tone") or "neutral").strip()
            if tone not in ("neutral", "ally", "tension"):
                tone = "neutral"
            merged_rel = {
                "id": rid,
                "fromId": from_id,
                "toId": to_id,
                "label": label,
                "tone": tone,
            }
            if rid in rel_map:
                rels = [merged_rel if r.get("id") == rid else r for r in rels]
            else:
                rels.append(merged_rel)
            rel_map[rid] = merged_rel

    updated_board = {"characters": chars, "relations": rels}
    _db().set_kv("character_board", updated_board)
    _push_ui_event("character_board_updated", {"characterBoard": updated_board})
    return {"updated": True, "charactersCount": len(chars), "relationsCount": len(rels)}


@mcp.tool()
def update_map_board(
    nodes_upsert: list[dict[str, Any]] | None = None,
    edges_upsert: list[dict[str, Any]] | None = None,
    indoors_upsert: list[dict[str, Any]] | None = None,
    current_location_id: str | None = None,
    current_room_id: str | None = None,
) -> dict[str, Any]:
    """【玩家可见 · 严格防剧透 · 严禁标注线索】增量更新右侧栏「地图」的复古勘察空间拓扑与建筑室内楼层平面。

    铁律：
    1. **只传语义，严禁传像素坐标或 SVG**：前端会根据八方位（N/NE/E/SE/S/SW/W/NW）和室内网格自动排版，并永久保留玩家手拖位置与玩家自写备注；
    2. **严禁标注“有几条线索”或提炼线索清单**：`summary` 只能写 1~2 句纯客观物理环境外观（如“三层石砌老宅，铁门挂铜锁”），绝不帮玩家划重点或暗示此处是否藏有线索；
    3. **绝对防剧透铁律**：只收录调查员已到访、亲眼见过、或从公开对话/公开档案听闻的地点、通道与房间；暗仓里的密道、未发现的暗门、未听说的隐藏据点**绝对禁止提前写入**；
    4. **增量低频调用**：仅在开演第一幕落盘、移动到新地点、首次进入建筑/新楼层、解锁/发现新通道、或听闻新地名方位时顺手增量更新，原地闲聊/常规检定无需调用；
    5. 字段格式：
       - `nodes_upsert`: `[{"id": "manor", "name": "格雷老宅", "kind": "hub|building|outdoor|landmark|hazard", "status": "current|visited|heard|locked", "summary": "纯客观环境简述"}]`
       - `edges_upsert`: `[{"from": "station", "to": "manor", "direction": "N|NE|E|SE|S|SW|W|NW", "kind": "road|trail|water|locked|passage", "label": "松林坡道 · 15分"}]`
       - `indoors_upsert`: `[{"buildingId": "manor", "buildingName": "格雷老宅", "floors": [{"floor": "1F", "title": "一楼大厅", "rooms": [{"id": "r_foyer", "name": "门厅", "col": 1, "row": 0, "w": 1, "h": 2, "status": "current|visited|heard|locked", "summary": "纯客观房间外观"}], "doors": [{"from": "r_dining", "to": "r_foyer", "kind": "door|locked|stairs|passage", "label": "双开门"}]}]}]`
    """
    updated = _db().merge_map_board(
        nodes_upsert=nodes_upsert,
        edges_upsert=edges_upsert,
        indoors_upsert=indoors_upsert,
        current_location_id=current_location_id,
        current_room_id=current_room_id,
    )
    _push_ui_event("map_board_updated", {"mapBoard": updated})
    return {
        "updated": True,
        "nodesCount": len(updated["nodes"]),
        "edgesCount": len(updated["edges"]),
        "indoorsCount": len(updated["indoors"]),
        "currentLocationId": updated["currentLocationId"],
        "currentRoomId": updated["currentRoomId"],
    }


_SPOILER_ROLE_TOKENS = (
    "幕后",
    "首脑",
    "主谋",
    "黑手",
    "真凶",
    "凶手",
    "凶犯",
    "杀手",
    "教主",
    "邪教",
    "教团",
    "信徒",
    "邪神",
    "降神",
    "容器",
    "伪装",
    "潜伏",
    "卧底",
    "内鬼",
    "反派",
    "冒充",
    "虚影",
    "幻象",
    "怨灵",
    "死灵",
    "傀儡",
    "拟形",
    "真身",
    "实为",
    "真实身份",
    "实际是",
    "boss",
)


def _sanitize_public_npc_role(raw_role: str) -> str:
    """Strip dark-vault spoiler clauses from a Core NPC role before displaying it on a player-visible speech bubble."""
    txt = str(raw_role or "").strip()
    if not txt:
        return "在场人物"
    parts = [p.strip() for p in re.split(r"[/|｜;；—–]+", txt) if p.strip()]
    safe_parts: list[str] = []
    for part in parts:
        low = part.lower()
        if any(tok in low for tok in _SPOILER_ROLE_TOKENS):
            continue
        safe_parts.append(part)
    if not safe_parts:
        return "在场人物"
    return " / ".join(safe_parts)


def _lookup_public_character_role(npc_id: str, npc_name: str) -> str:
    """Prefer the player-facing Character Board role when already populated, so dark-vault core_npcs.role never leaks."""
    board = _db().get_kv("character_board", None)
    if not isinstance(board, dict):
        return ""
    chars = board.get("characters")
    if not isinstance(chars, list):
        return ""
    for ch in chars:
        if not isinstance(ch, dict):
            continue
        cid = str(ch.get("id") or "").strip()
        cname = str(ch.get("name") or "").strip()
        if (npc_id and cid == npc_id) or (npc_name and cname == npc_name):
            r = str(ch.get("role") or "").strip()
            if r:
                return r
    return ""


@mcp.tool()
def emit_npc_speech(
    npc_id: str,
    dialogue: str,
    kp_cue: str = "",
    npc_name: str = "",
    npc_role: str = "",
    avatar_tone: Literal["amber", "slate", "teal", "rose"] = "slate",
) -> dict[str, Any]:
    """在玩家对话流中以核心角色的独立头像气泡呈现其发言（直声出演模式），并自动将定稿同步至该角色的独立双轨对话记忆。

    规则（独立角色直声出演 · 鲜明性格与自然口语）：
    1. **优先保留独立角色的原声台词**：先调用 `consult_core_npc(npc_id, scene_observation, mode="dialogue")` 获取该角色在独立隔离会话中自己说出的第一人称原声台词（「…」），调用本工具时**尽量直接保留其原本的语气、脾气、停顿与口语习惯**；仅在出现世界观穿帮词或越界剧透时做极轻微调，严禁重写成 KP 统一的书面腔或替角色塞进额外局势播报；
    2. **干净自然的日常口语**：除明确的古代/古典舞台外，人物一律使用流畅自然的现代日常口语（如同自然地道的影视中文字幕口语），避免陈旧过时的书面/旧白话腔调；
    3. **保留活人性格与零碎感**：允许角色按自己的真实性格带出情绪、偏见、抱怨、急躁、犹豫或跑题，哪怕检定成功松口也只按其防备与脾气自然放出一截信息，不把人物当成工整背诵全局四要素的情报播音员；
    4. **拒绝复读静态动作与多余环境尾段**：`kp_cue` 只写本轮新出现的细微变化，未变化的静态姿态不连续复读；纯面对面交谈且 `emit_npc_speech` 已完整呈现回应时，KP 正文可以留空或只补极简 1 句承接，不硬接“窗外环境+对方静静等你回话”的凑字尾段；
    5. **严禁通过 `npc_role` 剧透**：`npc_role` 仅展示玩家当前已知的表面身份，若传入非空 `npc_role` 将优先采用（并自动过滤未揭露幕后词）。
    """
    npc = _db().get_core_npc(npc_id)
    pub_name = str(npc.get("public_name") or "").strip() if npc else ""
    pub_role = str(npc.get("public_role") or "").strip() if npc else ""
    name = npc_name.strip() or pub_name or (npc["name"] if npc else npc_id)
    if npc_role.strip():
        role = npc_role.strip()
    elif pub_role:
        # Explicitly curated player-facing identity (via register_core_npc or update_npc_public_identity)
        role = pub_role
    else:
        board_role = _lookup_public_character_role(npc_id, name)
        raw_role = board_role or (npc["role"] if npc else "在场人物")
        role = _sanitize_public_npc_role(raw_role)
    if npc_name.strip() and npc_name.strip() != (pub_name or (npc["name"] if npc else "")):
        initials = npc_name.strip()[0]
    else:
        initials = (npc["avatar_initials"] if npc else "") or (name[0] if name else "人")
    tone = npc["avatar_tone"] if npc else avatar_tone

    clean_diag = dialogue.strip()
    clean_cue = kp_cue.strip()
    ts_label = _current_time_label()

    entry = {
        "id": f"npc-{uuid.uuid4().hex[:8]}",
        "type": "npc_speech",
        "timestamp": ts_label,
        "npcId": npc_id,
        "npcName": name,
        "npcRole": role,
        "avatarInitials": initials,
        "avatarTone": tone,
        "dialogue": clean_diag,
        "kpCue": clean_cue or None,
    }
    _db().append_stream_entry(entry)
    if npc:
        _db().attach_polished_to_latest_npc_turn(npc_id, ts_label, clean_diag, clean_cue)
        _db().touch_npc_present(npc_id, player_turn=_db().count_player_turns(), mark_present=True)
    _push_ui_event("stream_entry", {"entry": entry})
    return {"emitted": True, "entry_id": entry["id"], "speaker": name}


@mcp.tool()
def schedule_delayed_intel(
    target_npc_id: str,
    messenger: str,
    distorted_content: str,
    delay_minutes: int,
) -> dict[str, Any]:
    """【暗仓 - 玩家不可见】向幕后核心角色挂入一条带真实时代时间差与传话失真的延迟情报。

    当调查员留下破绽、惊动目击者或公开打听某人底细时调用。
    `distorted_content` 必须从 `messenger` 的局限视角与私心改写（可遗漏、误判或夸大），绝非高清无损实况。
    """
    intel_id = f"intel-{uuid.uuid4().hex[:8]}"
    record = _db().schedule_intel(
        intel_id=intel_id,
        target_npc_id=target_npc_id,
        messenger=messenger,
        distorted_content=distorted_content,
        delay_minutes=delay_minutes,
    )
    return {"scheduled": True, **record}


@mcp.tool()
def cancel_intel(intel_id: str, reason: str = "被调查员截断") -> dict[str, Any]:
    """【暗仓】若调查员在消息送达前拦截了报信人或切断了通讯，作废对应的延迟情报。"""
    ok = _db().cancel_intel(intel_id, reason=reason)
    return {"cancelled": ok, "intel_id": intel_id, "reason": reason}


@mcp.tool()
def cancel_npc_alarm(
    npc_id: str,
    alarm_id: str = "",
    reason: str = "已被调查员劝阻或客观条件改变",
) -> dict[str, Any]:
    """【暗仓】当调查员通过检定劝留、提前化解诱因或物理阻断（如锁门、扣钥匙）使某核心角色未到期的个人行动闹钟客观失效时，由 KP 静默取消该闹钟（`alarm_id` 留空则取消该角色全部待触发闹钟）。"""
    count = _db().cancel_npc_alarms(npc_id.strip(), alarm_id=alarm_id.strip() or None)
    return {"cancelled_count": count, "npc_id": npc_id, "alarm_id": alarm_id or None, "reason": reason}


OFFSTAGE_PULSE_MINUTES = 90


@mcp.tool()
def advance_time(
    minutes: int,
    weather: str | None = None,
    location: str | None = None,
    present_npc_ids: list[str] | None = None,
    companion_npc_ids: list[str] | None = None,
) -> dict[str, Any]:
    """推进游戏内时钟，自动检查并弹出所有到期的延迟失真情报与核心角色个人行动闹钟，并按累计游戏时间（每 90 分钟）触发暗部日程同步脉冲。

    跨地点移动、深入搜查、长谈或休整时调用。
    - 移动地点时可顺手传入 `location` 与 `present_npc_ids` / `companion_npc_ids` 同步更新在场核心角色；
    - 若地点变更却未传入在场名单且原先有在场角色，系统会冻结其自动举手并要求你先调用 `set_scene_presence` 确认谁在谁不在。
    """
    prev_meta = _db().get_meta()
    prev_day = int(prev_meta.get("day", 1))
    prev_loc = str(prev_meta.get("location") or "").strip()
    meta, due_intels = _db().advance_clock(minutes)
    patch: dict[str, Any] = {}
    if weather:
        patch["weather"] = weather
    clean_loc = str(location or "").strip()
    if clean_loc:
        patch["location"] = clean_loc
    if patch:
        meta = _db().update_meta(patch)

    # If crossed into a new game day, reset sanStartOfDay for Indefinite Madness tracking
    days_crossed = max(0, int(meta.get("day", 1)) - prev_day)
    sheet = _get_sheet()
    sheet_dirty = False
    if days_crossed > 0:
        sheet["vitals"]["sanStartOfDay"] = sheet["vitals"]["san"]
        sheet_dirty = True

    # Automatic declarative MP recovery & long-rest slot-swap window driven by the campaign's active ruleset
    mp_recovered = 0
    slot_swap_unlocked: list[str] = []
    if minutes > 0:
        from app.ruleset_manager import compute_mp_recovery_delta

        rs_snap = _db().get_kv("ruleset_snapshot", None)
        rs_manifest = None
        rmgr = _rmgr()
        if rmgr is not None:
            rs_manifest = rmgr.get_manifest(str(meta.get("rulesetId") or "coc7e"), snapshot=rs_snap)
        elif isinstance(rs_snap, dict):
            rs_manifest = rs_snap.get("manifest")

        prev_acc = int(_db().get_kv("mp_recovery_acc_min", 0) or 0)
        mp_recovered, new_acc = compute_mp_recovery_delta(
            sheet,
            rs_manifest,
            int(minutes),
            days_crossed=days_crossed,
            acc_minutes=prev_acc,
        )
        _db().set_kv("mp_recovery_acc_min", new_acc)
        if mp_recovered > 0:
            mp_max = int(sheet["vitals"].get("mpMax", 0) or 0)
            sheet["vitals"]["mp"] = min(mp_max, int(sheet["vitals"].get("mp", 0) or 0) + mp_recovered)
            sheet_dirty = True

        # Declarative rest-gated slot swap unlock / auto-relock on custom abilities sections
        if isinstance(rs_manifest, dict):
            rs_data = sheet.setdefault("rulesetData", {})
            swap_map = dict(rs_data.get("slotSwapUnlocked") or {})
            swap_changed = False
            for sec in (rs_manifest.get("sheet") or {}).get("customSections") or []:
                if not isinstance(sec, dict) or sec.get("kind") != "abilities":
                    continue
                sec_id = str(sec.get("id") or "").strip()
                swap_hours = float(sec.get("swapRestHours") or 0)
                if not sec_id or swap_hours <= 0:
                    continue
                if int(minutes) >= int(swap_hours * 60):
                    if not swap_map.get(sec_id):
                        swap_map[sec_id] = True
                        swap_changed = True
                    slot_swap_unlocked.append(str(sec.get("title") or sec_id))
                elif swap_map.get(sec_id):
                    # Resumed adventuring after rest -> auto re-lock swap window
                    swap_map[sec_id] = False
                    swap_changed = True
            if swap_changed:
                rs_data["slotSwapUnlocked"] = swap_map
                sheet_dirty = True

    if sheet_dirty:
        _save_sheet(sheet, sync_excel=True)

    _push_ui_event("campaign_meta_updated", {"meta": meta})
    pending_count = len(_db().list_pending_intel())

    # Presence synchronization / freeze on unconfirmed location change
    scene_presence_result: dict[str, Any] | None = None
    unconfirmed_npcs: list[dict[str, Any]] = []
    if present_npc_ids is not None or companion_npc_ids is not None:
        scene_presence_result = _db().set_scene_presence(
            present_npc_ids=present_npc_ids or [],
            companion_npc_ids=companion_npc_ids or [],
        )
    elif clean_loc and clean_loc != prev_loc:
        unconfirmed_npcs = _db().flag_presence_unconfirmed_on_location_change()

    now_min = int(meta.get("clockMinutes", 540))
    # Pop due personal NPC alarms (Scheme B)
    due_alarms = _db().pop_due_npc_alarms(now_min)
    alarm_npc_ids = {str(a.get("npc_id") or "") for a in due_alarms}

    last_offstage_min = int(_db().get_kv("last_offstage_tick_min", 540))
    elapsed_offstage = max(0, now_min - last_offstage_min)
    offstage_pulse = elapsed_offstage >= OFFSTAGE_PULSE_MINUTES
    if offstage_pulse:
        _db().set_kv("last_offstage_tick_min", now_min)

    action_parts: list[str] = []
    if unconfirmed_npcs:
        action_parts.append(_build_unconfirmed_presence_warning(prev_loc, clean_loc, unconfirmed_npcs))
    if due_alarms:
        alarm_lines = []
        for a in due_alarms:
            loc_tag = "当前在场" if a.get("npc_presence") in ("present", "companion") else "当前离场/幕后"
            mode_hint = "dialogue" if a.get("npc_presence") in ("present", "companion") else "offstage"
            alarm_lines.append(
                f"【{a.get('npc_name') or a['npc_id']}（{a['npc_id']}，{loc_tag}）】"
                f"原定于 {a.get('trigger_time_label') or meta['inGameTime']}（紧急度:{a.get('urgency', 'normal')}）：{a['intention']}"
                f" → 请调用 `consult_core_npc('{a['npc_id']}', ..., mode='{mode_hint}')` 结算其自主行动"
            )
        action_parts.append(
            f"⏰ 已有 {len(due_alarms)} 条核心角色个人行动闹钟到期！\n"
            + "\n".join(f"- {ln}" for ln in alarm_lines)
            + "\n（到期二次自检与可拦截窗口：唤醒角色时请中性询问其“结合刚才这段时间实际发生的事，是仍打算按原计划行动，还是已打消念头/改主意”；若**在场**角色仍决定动身离开或采取行动，须先演出其起身表态或起手动作，把当场劝留、质问、掷说服/阻拦骰的反应窗口留给玩家，绝不一声不吭把人写没；若角色最终离场或赶来汇合，同步调 `set_scene_presence`；若属幕后行动切勿向玩家提前剧透。）"
        )
    if due_intels:
        action_parts.append(
            f"已有 {len(due_intels)} 条幕后延迟情报到期送达！请调用 `consult_core_npc(npc_id, distorted_content, mode='offstage')` "
            "将失真情报送达对应幕后核心角色（角色会自行保存个人记忆），你只需将客观世界层面的变动记入 `update_kp_memo`（切勿向玩家剧透或写入人物关系板）。"
        )
    if offstage_pulse:
        all_core_npcs = _db().list_core_npcs()
        absent_npcs = [
            n for n in _db().list_absent_core_npcs()
            if n["npc_id"] not in alarm_npc_ids
        ]
        if absent_npcs:
            absent_list = "、".join(f"{n['name']}({n['npc_id']})" for n in absent_npcs)
            action_parts.append(
                f"距离上次暗部日程同步已累计经过 {elapsed_offstage} 分钟（当前 {meta['inGameTime']}）。"
                f"当前离场/幕后核心角色：{absent_list}（已在场同行者与刚响过个人闹钟者已自动排除）。"
                "请对其中相关的幕后核心角色调用 `consult_core_npc(npc_id, ..., mode='offstage')` 发一条简短中性时间同步，交由角色自己按本性、手头日程与心里惦记的事决定去向（角色会自行调用专属工具保存个人记忆），你只需把客观世界层面的外显变动更新到 `update_kp_memo`（绝不向玩家剧透暗线，也绝不把玩家未知的暗线互动写入 `character_board`）。"
            )
        elif not all_core_npcs:
            action_parts.append(
                f"距离上次暗部日程同步已累计经过 {elapsed_offstage} 分钟（当前 {meta['inGameTime']}）。"
                "请对相关幕后核心角色调用 `consult_core_npc(npc_id, ..., mode='offstage')` 发一条简短中性时间同步，交由角色自己按本性、手头日程与心里惦记的事决定去向（角色会自行调用专属工具保存个人记忆），你只需把客观世界层面的外显变动更新到 `update_kp_memo`（绝不向玩家剧透暗线，也绝不把玩家未知的暗线互动写入 `character_board`）。"
            )
    if mp_recovered > 0:
        action_parts.append(
            f"✨ 系统已随时间流逝自动为调查员回复 {mp_recovered} 点魔力值（当前 MP {sheet['vitals']['mp']}/{sheet['vitals']['mpMax']}），无需手动修改。"
        )
    if slot_swap_unlocked:
        action_parts.append(
            f"🔄 已完成长休，系统已自动为调查员解锁「{'、'.join(slot_swap_unlocked)}」的换槽窗口，玩家现在可在右侧角色卡自由调整已装备槽位。"
        )
    act_note = _db().build_act_reminder_note()
    if act_note:
        action_parts.append(act_note)

    next_action = "\n".join(action_parts) if action_parts else None

    # When dark-line delayed intels or personal alarms fire, attach per-NPC history bundles!
    affected_histories: list[dict[str, Any]] = []
    seen_targets: set[str] = set()
    for item in [*due_intels, *due_alarms]:
        tid = str(item.get("target_npc_id") or item.get("npc_id") or "").strip()
        if tid and tid not in seen_targets:
            seen_targets.add(tid)
            affected_histories.append(
                _db().get_npc_history_bundle(tid, include_offstage=True, max_chars=2400)
            )
            _BRIEFED_NPCS_THIS_SESSION.add(_brief_key(tid))

    return {
        "in_game_time": meta["inGameTime"],
        "clock_minutes": now_min,
        "mp_recovered": mp_recovered,
        "mp_current": int(sheet["vitals"].get("mp", 0) or 0),
        "mp_max": int(sheet["vitals"].get("mpMax", 0) or 0),
        "slot_swap_unlocked": slot_swap_unlocked,
        "location": meta.get("location", ""),
        "due_intels": due_intels,
        "due_npc_alarms": due_alarms,
        "affected_npc_histories": affected_histories,
        "remaining_pending_intels": pending_count,
        "offstage_pulse_triggered": offstage_pulse,
        "elapsed_since_last_offstage_minutes": elapsed_offstage,
        "scene_presence": scene_presence_result,
        "unconfirmed_npcs": unconfirmed_npcs,
        "next_suggested_action": next_action,
    }


@mcp.tool()
def deliver_handout(
    file_name: str,
    title: str,
    category: Literal["newspaper", "letter", "ledger", "sketch"],
    summary: str,
    paragraphs: list[str] | None = None,
    masthead: str = "",
    dateline: str = "",
    byline: str = "",
    sender: str = "",
    marginalia: str = "",
    ledger_sheet_name: str = "明细",
    ledger_columns: list[str] | None = None,
    ledger_rows: list[list[str]] | None = None,
    svg_markup: str = "",
    known_to_npc_ids: list[str] | None = None,
    possession: Literal["held", "returned"] = "held",
    possession_note: str = "",
    silent: bool = False,
) -> dict[str, Any]:
    """将调查员实际获得的纸质/表格/简图资料写入明仓 `handouts/` 并向对话流推送可点击阅览卡片。

    参数 `known_to_npc_ids`：可选填入原本就持有、撰写或知晓该文件全文的核心角色 `npc_id` 列表（例如由万斯从自己包里拿出的单据填 `["eleanor_vance"]`），以便该角色在独立会话中也能通过 `read_my_documents` 查阅原件全文；未列入的角色看不见该文件。
    参数 `possession`：默认 `"held"`（调查员随身持有原件或副本，可随时当面出示给 NPC）；若调查员只是当场过目、没有带走原件也无副本，填 `"returned"`（保留在档案栏供玩家记忆对照阅读，但锁定不可出示），并可用 `possession_note` 简注去向。

    风格要求（极重要）：
    - 内容必须像现实世界的平实原件：报纸克制简练、账本以平淡日常流水为主（绝不自带红字解说指出破绽）、信件/日志符合写作者真实身份与年代语境，切忌过度戏剧化或把真相直接塞进旁注里。
    """
    def _clean_handout_str(val: str) -> str:
        return str(val or "").replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", "  ")

    summary = _clean_handout_str(summary)
    masthead = _clean_handout_str(masthead)
    dateline = _clean_handout_str(dateline)
    byline = _clean_handout_str(byline)
    sender = _clean_handout_str(sender)
    marginalia = _clean_handout_str(marginalia)
    clean_paragraphs = [_clean_handout_str(p) for p in (paragraphs or [])]

    safe_name = Path(file_name).name
    handout_id = f"ho-{uuid.uuid4().hex[:8]}"
    acquired_at = _db().get_meta().get("inGameTime", "当前")
    out_path = _cdir() / "handouts" / safe_name

    clean_npcs = [str(n).strip() for n in (known_to_npc_ids or []) if str(n).strip()]
    poss = "returned" if possession == "returned" else "held"
    payload: dict[str, Any] = {
        "id": handout_id,
        "fileName": safe_name,
        "title": title,
        "category": category,
        "acquiredAt": acquired_at,
        "summary": summary,
        "unread": True,
        "possession": poss,
        "knownToNpcs": clean_npcs,
    }
    if possession_note.strip():
        payload["possessionNote"] = possession_note.strip()

    if category == "ledger" and ledger_columns and ledger_rows is not None:
        if not safe_name.lower().endswith(".xlsx"):
            safe_name = f"{safe_name}.xlsx"
            out_path = _cdir() / "handouts" / safe_name
            payload["fileName"] = safe_name
        create_handout_excel(out_path, ledger_sheet_name, ledger_columns, ledger_rows)
        payload["ledger"] = {
            "sheetName": ledger_sheet_name,
            "columns": ledger_columns,
            "rows": [{"cells": [str(c) for c in row]} for row in ledger_rows],
        }
    elif category == "sketch" and svg_markup:
        if not safe_name.lower().endswith(".svg"):
            safe_name = f"{safe_name}.svg"
            out_path = _cdir() / "handouts" / safe_name
            payload["fileName"] = safe_name
        out_path.write_text(svg_markup, encoding="utf-8")
        payload["svgMarkup"] = svg_markup
    else:
        # Newspaper or letter/diary saved as crisp Markdown (preserve intentional single line breaks)
        lines = [f"# {title}", ""]
        if masthead:
            lines.append(f"**{masthead}**")
        if dateline:
            lines.append(f"*{dateline}*" + (f" · {byline}" if byline else ""))
        if sender:
            lines.append(f"署名/笔迹：{sender}")
        lines.append("")
        for p in clean_paragraphs:
            lines.append("  \n".join(p.split("\n")))
            lines.append("")
        if marginalia:
            lines.append("> " + "\n> ".join(marginalia.split("\n")))
        out_path.write_text("\n".join(lines), encoding="utf-8")
        payload["masthead"] = masthead or None
        payload["dateline"] = dateline or None
        payload["byline"] = byline or None
        payload["sender"] = sender or None
        payload["paragraphs"] = clean_paragraphs
        payload["marginalia"] = marginalia or None

    _db().save_handout(payload)

    if silent:
        _push_ui_event("handout_updated", {"handout": payload})
        return {"delivered": True, "silent": True, "handout_id": handout_id, "path": f"handouts/{payload['fileName']}"}

    entry = {
        "id": f"ho-slip-{handout_id}",
        "type": "handout_delivered",
        "timestamp": _current_time_label(),
        "handoutId": handout_id,
        "title": title,
        "fileName": payload["fileName"],
        "category": category,
        "summary": summary,
    }
    _db().append_stream_entry(entry)
    _push_ui_event("handout_delivered", {"handout": payload, "entry": entry})
    return {"delivered": True, "handout_id": handout_id, "path": f"handouts/{payload['fileName']}"}


@mcp.tool()
def list_handouts() -> dict[str, Any]:
    """列出玩家当前已获取并存入明仓的所有纸质资料（含各资料已授权可翻阅的 `knownToNpcs` 名单）。"""
    return {"handouts": _db().list_handouts()}


@mcp.tool()
def grant_npc_document_access(handout_id_or_title: str, npc_ids: list[str]) -> dict[str, Any]:
    """【暗仓】当调查员把某份明仓资料当面递给某位核心角色过目（或某角色获得了该资料）时，将该角色 `npc_id` 加入该资料的经手人白名单，使其能通过 `read_my_documents` 查阅原件细节。"""
    updated = _db().grant_handout_to_npcs(handout_id_or_title, npc_ids)
    if not updated:
        return {"error": f"未找到匹配资料或角色列表为空：{handout_id_or_title}"}
    return {
        "granted": True,
        "handout_id": updated["id"],
        "title": updated["title"],
        "known_to_npcs": updated.get("knownToNpcs", []),
    }


@mcp.tool()
def update_handout_possession(
    handout_id_or_title: str,
    possession: Literal["held", "returned"],
    possession_note: str = "",
) -> dict[str, Any]:
    """更新某份明仓档案的物理持有状态（不删除档案，仍保留给玩家记忆对照阅读）。

    - `possession="returned"`：原件被收回、归还他人或留在他处且调查员手里无副本——档案保留可阅，但锁定「无法当面出示给 NPC」；
    - `possession="held"`：调查员重新拿回原件或抄录/获得了副本，恢复可出示状态。
    """
    updated = _db().update_handout_possession(handout_id_or_title, possession, possession_note)
    if not updated:
        return {"error": f"未找到匹配档案：{handout_id_or_title}"}
    _push_ui_event("handout_updated", {"handout": updated})
    return {
        "updated": True,
        "handout_id": updated["id"],
        "title": updated["title"],
        "possession": updated.get("possession", "held"),
        "possession_note": updated.get("possessionNote", ""),
    }


# =========================================================================
# 6. KP 暗仓活笔记 & 全局防重历史日志
# =========================================================================

@mcp.tool()
def update_kp_memo(memo_markdown: str, truth_archive_markdown: str | None = None) -> dict[str, Any]:
    """【暗仓 - 玩家与角色 Subagent 均不可见】更新 KP 自己的活备忘录（及可选的前传真相档案）。"""
    _db().set_kv("kp_memo", memo_markdown)
    if truth_archive_markdown is not None:
        _db().set_kv("truth_archive", truth_archive_markdown)
    return {"saved": True, "memo_length": len(memo_markdown)}


@mcp.tool()
def read_kp_memo() -> dict[str, Any]:
    """【暗仓】读取 KP 活备忘录、前传真相档案、挂起延迟情报、待触发个人闹钟、核心角色瘦名册及极薄的已见面人物初见名录（具体某角色的详细过往交谈与幕后暗线请按需调用 `get_npc_history(npc_ids=[...])` 或在首次 `consult_core_npc` 时自动获取）。"""
    return {
        "kp_memo": _db().get_kv("kp_memo", ""),
        "truth_archive": _db().get_kv("truth_archive", ""),
        "pending_intels": _db().list_pending_intel(),
        "pending_npc_alarms": _db().list_npc_alarms(status="pending"),
        "core_npcs": _db().list_core_npcs_slim(),
        "met_characters": _db().list_met_characters_slim(),
        "meta": _db().get_meta(),
    }


@mcp.tool()
def read_play_history() -> dict[str, Any]:
    """读取全局历史跑团精简避重标签（仅保留年代、地点、舞台类型、异常机制与矛盾骨架等结构化标签，已隐去过往战役标题与冗长旧剧情以防命名与语境同质化），开新局创世前必读以主动避开重复结构。"""
    return read_structured_history(_hfile(), exclude_campaign_id=_cdir().name, compact=True)


@mcp.tool()
def append_play_history(
    summary_line: str,
    region: str = "",
    decade: str = "",
    setting_type: str = "",
    anomaly_type: str = "",
    conflict_structure: str = "",
    opening_hook: str = "",
    antagonist_pattern: str = "",
    spark_titles: list[str] | None = None,
) -> dict[str, Any]:
    """开局或结团后，往全局历史记录追加一行摘要及结构化避重标签（区域/年代/舞台类型/异常机制/矛盾骨架/开局切入方式/是否存在蓄意黑手格局，以及可选采纳的灵感原题），供未来开团负向避重。"""
    drawn = _db().get_kv("scifi_sparks_used")
    merged_sparks = list(spark_titles or [])
    if isinstance(drawn, dict):
        for s in drawn.get("sparks") or []:
            key = str(s.get("internalKey") or s.get("title") or "").strip()
            if key and key not in merged_sparks:
                merged_sparks.append(key)
    mod_key = str(_db().get_meta().get("sourceModuleKey") or "").strip()
    if mod_key and mod_key not in merged_sparks:
        merged_sparks.append(mod_key)
    gap_kv = _db().get_kv("prequel_time_gap")
    time_gap_tier = str(gap_kv.get("tier") or "").strip() if isinstance(gap_kv, dict) else ""
    depth_kv = _db().get_kv("prequel_causal_depth")
    causal_depth_tier = str(depth_kv.get("tier") or "").strip() if isinstance(depth_kv, dict) else ""
    return append_structured_history(
        _hfile(),
        summary_line=summary_line,
        region=region,
        decade=decade,
        setting_type=setting_type,
        anomaly_type=anomaly_type,
        conflict_structure=conflict_structure,
        opening_hook=opening_hook,
        antagonist_pattern=antagonist_pattern,
        time_gap_tier=time_gap_tier,
        causal_depth_tier=causal_depth_tier,
        spark_titles=merged_sparks,
        campaign_id=_cdir().name,
    )


# Retained as an internal helper for backward compatibility; prequel uses native `search_web` directly.
def search_historical_archives(
    query: str,
    region: Literal["any", "us", "eu", "cn"] = "any",
    year_from: int | None = None,
    year_to: int | None = None,
    limit: int = 6,
) -> dict[str, Any]:
    """【仅前传创世使用】检索美/欧/中免 Key 公开历史档案库（已做去广告/去乱码/去重清洗），返回干净的一手史料切片供搭建 90% 现实舞台底座。

    - `region="us"`：Internet Archive（旧报与行业报告）+ EN Wikipedia / Wikisource；
    - `region="eu"`：UK National Archives Discovery（英国国家档案馆卷宗）+ EN Wikipedia / Wikisource + Internet Archive；
    - `region="cn"`：中文维基文库（一手公报/文献）+ 中文维基百科 + OpenAlex（冷门地方/考古/水文/医学调查）；
    - `region="any"`：按检索词语言自动匹配。
    提示：检索词由你完全自由拟定；如需补充地理气候、交通或地方志细节，可随时自由配合原生 `search_web` 使用。
    """
    proxy = resolve_archive_proxy(_hfile())
    return search_historical_archives_live(
        query=query,
        region=region,
        year_from=year_from,
        year_to=year_to,
        limit=limit,
        proxy_url=proxy,
    )


@mcp.tool()
def sample_scifi_sparks(
    count: int = 6,
    topic_hint: str = "",
) -> dict[str, Any]:
    """【仅前传创世 · 每局硬限制最多调用 1 次】从跨界脑洞库（短篇小说池 / 已预剥外壳的异闻异常池，按局单池轮换抽样）抽取 `count`（1~6 个，推荐 6 个）份灵感内核作为脑洞盲盒。

    规则：
    - 仅当玩家本局开启了「奇思脑洞盲盒」开关且系统尚未在提示词中预先注入种子时调用；
    - **每局严格只能调用一次**，不可反复重抽；
    - 严守「剥壳不剥核」：彻底剥去现代收容组织、编号等级、未来科技/太空外壳与原人名，但必须深度保留并完整转译所选种子最核心的反直觉法则、关键反转或困境结构，作为本局不可归约超自然骨架并逆向搭建舞台与人间张力（短/标准团最多 1 个，长团仅天然互补时最多 2 个，全不契合则全部舍弃）。
    """
    meta = _db().get_meta()
    if not bool(meta.get("useScifiSparks", False)):
        return {
            "allowed": False,
            "reason": "玩家本局未开启「奇思脑洞盲盒」开关，请勿调用本工具，直接按纯经典克苏鲁思路构思即可。",
            "sparks": [],
        }

    previous = _db().get_kv("scifi_sparks_used")
    if isinstance(previous, dict) and previous.get("called"):
        return {
            "allowed": False,
            "already_drawn": True,
            "reason": "本局奇思脑洞盲盒已抽取过一次（每局硬限制仅可调用 1 次）。请直接基于已抽出的结果挑选缝合，或放弃掺入。",
            "previous_sparks": previous.get("sparks") or [],
        }

    hist = read_structured_history(_hfile())
    exclude_titles = set(hist.get("avoid_dimensions", {}).get("used_spark_titles") or [])
    recent_records = hist.get("structured_records") or []
    last_sparks = list(recent_records[-1].get("sparkTitles") or []) if recent_records else []
    proxy = resolve_archive_proxy(_hfile())
    import inspect as _inspect
    live_kwargs: dict[str, Any] = {
        "count": count,
        "topic_hint": topic_hint,
        "exclude_titles": exclude_titles,
        "proxy_url": proxy,
    }
    if "recent_spark_titles" in _inspect.signature(sample_scifi_sparks_live).parameters:
        live_kwargs["recent_spark_titles"] = last_sparks
    res = sample_scifi_sparks_live(**live_kwargs)
    _db().set_kv(
        "scifi_sparks_used",
        {
            "called": True,
            "requestedCount": res.get("requestedCount"),
            "splitSummary": res.get("splitSummary"),
            "sparks": res.get("sparks") or [],
        },
    )
    return res


@mcp.tool()
def read_source_module(offset: int = 0, limit: int = 8000) -> dict[str, Any]:
    """【暗仓专用】分段读取本局导入或抽中的参考 CoC 模组原文（`.internal/source_module.md`，玩家物理不可见）。

    用途：
    - 在「已有模组开团」的前传建档阶段通读原模组全貌（若 `hasMore=True`，按 `nextOffset` 续读）；
    - 在正篇跑团中（尤其「原汁原味模式」面对长模组时）随时按需核对房间细节、原版线索措辞或 NPC 设定，确保绝不漏掉细节。
    """
    src_path = _cdir() / ".internal" / "source_module.md"
    meta = _db().get_meta()
    if not src_path.is_file():
        return {
            "exists": False,
            "title": "",
            "moduleOrigin": meta.get("moduleOrigin", "original"),
            "moduleMode": meta.get("moduleMode", ""),
            "text": "",
            "totalChars": 0,
            "hasMore": False,
        }
    raw = src_path.read_text(encoding="utf-8")
    total = len(raw)
    start = max(0, min(total, int(offset)))
    span = max(500, min(16000, int(limit)))
    chunk = raw[start : start + span]
    end = start + len(chunk)
    return {
        "exists": True,
        "title": str(meta.get("sourceModuleTitle") or ""),
        "moduleOrigin": str(meta.get("moduleOrigin") or ""),
        "moduleMode": str(meta.get("moduleMode") or ""),
        "offset": start,
        "endOffset": end,
        "nextOffset": end if end < total else None,
        "totalChars": total,
        "hasMore": end < total,
        "text": chunk,
    }


@mcp.tool()
def query_ruleset_kb(query: str, category: str = "", limit: int = 6) -> dict[str, Any]:
    """查询当前跑团规则包的本地知识库（种族、职业、法术组件、怪物卡、背景设定等）。"""
    db = _db()
    meta = db.get_meta()
    rid = str(meta.get("rulesetId") or "coc7e")
    snap = db.get_kv("ruleset_snapshot", None)
    rmgr = _rmgr()
    if rmgr is not None:
        items = rmgr.query_kb(rid, query, category=category, limit=limit, snapshot=snap)
    elif isinstance(snap, dict) and isinstance(snap.get("kbEntries"), list):
        ql = str(query or "").strip().lower()
        cl = str(category or "").strip().lower()
        items = []
        for ent in snap["kbEntries"]:
            if not isinstance(ent, dict):
                continue
            if cl and str(ent.get("category") or "").lower() != cl:
                continue
            if ql and ql not in f"{ent.get('title', '')} {ent.get('tags', '')} {ent.get('content', '')}".lower():
                continue
            items.append(ent)
            if len(items) >= max(1, min(20, int(limit or 6))):
                break
    else:
        items = []
    return {"rulesetId": rid, "query": query, "category": category, "count": len(items), "items": items}


@mcp.tool()
def search_ruleset_wiki(source_id: str, query: str, limit: int = 3) -> dict[str, Any]:
    """检索当前规则包白名单中声明的外部 MediaWiki 百科（需已获用户域名授权；失败自动降级）。"""
    import asyncio as _asyncio

    db = _db()
    meta = db.get_meta()
    rid = str(meta.get("rulesetId") or "coc7e")
    snap = db.get_kv("ruleset_snapshot", None)
    rmgr = _rmgr()
    if rmgr is None:
        return {"ok": False, "error": "RulesetManager 未初始化", "results": []}
    proxy = resolve_archive_proxy(_hfile())
    try:
        return _asyncio.run(
            rmgr.search_wiki(
                rid,
                source_id,
                query,
                limit=max(1, min(5, int(limit or 3))),
                proxy_url=proxy,
                snapshot=snap,
            )
        )
    except Exception as exc:
        return {"ok": False, "error": str(exc), "results": []}


@mcp.tool()
def update_investigator_ruleset_data(
    identity_patch: dict[str, Any] | None = None,
    extra_resources_patch: dict[str, Any] | None = None,
    section_id: str = "",
    section_value: Any = None,
    cooldown_key: str = "",
    cooldown_until: str = "",
) -> dict[str, Any]:
    """更新当前调查员的规则包扩展字段（如身份/血脉、特质/天赋、法术/能力槽、姿态状态与冷却），并自动重算规则包衍生属性。"""
    sheet = _get_sheet()
    rs_data = dict(sheet.get("rulesetData") or {})
    ident = dict(rs_data.get("identity") or {})
    extra = dict(rs_data.get("extraResources") or {})
    secs = dict(rs_data.get("sections") or {})
    cools = dict(rs_data.get("cooldowns") or {})

    if isinstance(identity_patch, dict):
        for k, v in identity_patch.items():
            ident[str(k)] = v
    if isinstance(extra_resources_patch, dict):
        for k, v in extra_resources_patch.items():
            extra[str(k)] = v
    if section_id.strip():
        secs[section_id.strip()] = section_value
    if cooldown_key.strip():
        if cooldown_until.strip():
            cools[cooldown_key.strip()] = cooldown_until.strip()
        else:
            cools.pop(cooldown_key.strip(), None)

    rs_data["identity"] = ident
    rs_data["extraResources"] = extra
    rs_data["sections"] = secs
    rs_data["cooldowns"] = cools
    sheet["rulesetData"] = rs_data

    manifest = _active_ruleset_manifest()
    if manifest:
        from app.ruleset_manager import apply_ruleset_sheet_overrides

        sheet = apply_ruleset_sheet_overrides(sheet, manifest)

    saved = _save_sheet(sheet, sync_excel=True)
    return {"saved": True, "rulesetData": saved.get("rulesetData"), "vitals": saved.get("vitals")}


if __name__ == "__main__":
    mcp.run(transport="stdio")
