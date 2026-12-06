"""coc7-npc-memory: Strictly self-scoped MCP Server for a single Core NPC session.

Physically isolated from dark-vault `truth_archive`, `kp_memo`, investigator sheet,
player handouts, and all other NPCs. Hard-locks access solely to `--npc-id` passed at spawn.
"""

from __future__ import annotations

import argparse
import contextvars
import os
import re
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]

_BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from mcp_server.db import CampaignDB


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="CoC 7e Isolated Core NPC Memory MCP")
    parser.add_argument("--campaign-dir", default=os.environ.get("COC_CAMPAIGN_DIR", ""))
    parser.add_argument("--npc-id", default=os.environ.get("COC_NPC_ID", ""))
    args, _ = parser.parse_known_args()
    return args


_ARGS = _parse_args()
_CAMPAIGN_DIR = Path(_ARGS.campaign_dir or ".").resolve()
_NPC_ID = str(_ARGS.npc_id or "").strip()

DB: CampaignDB | None = CampaignDB(_CAMPAIGN_DIR) if _ARGS.campaign_dir else None
mcp = MCPServer("coc7-npc-memory")
_CTX_DB: contextvars.ContextVar[CampaignDB | None] = contextvars.ContextVar("npc_db", default=None)
_CTX_NPC_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar("npc_id", default=None)


def _db() -> CampaignDB:
    ctx_db = _CTX_DB.get()
    if ctx_db is not None:
        return ctx_db
    global DB
    if DB is None:
        DB = CampaignDB(_CAMPAIGN_DIR)
    return DB


def _npc_id() -> str:
    override = _CTX_NPC_ID.get()
    return str(override if override is not None else _NPC_ID).strip()


@contextmanager
def use_npc_context(db: CampaignDB, npc_id: str) -> Iterator[None]:
    t1 = _CTX_DB.set(db)
    t2 = _CTX_NPC_ID.set(str(npc_id or "").strip())
    try:
        yield
    finally:
        _CTX_DB.reset(t1)
        _CTX_NPC_ID.reset(t2)


@mcp.tool()
def read_my_memory() -> dict[str, Any]:
    """读取你自己的第一人称核心记忆档案、当前计划，以及最近 8 轮与外界的完整双轨对话（含你原本的内心想法与实际说出口的话）。"""
    nid = _npc_id()
    if not nid:
        return {"error": "未绑定角色 ID"}
    db = _db()
    npc = db.get_core_npc(nid)
    if not npc:
        return {"error": f"未找到角色档案：{nid}"}
    recent_turns = db.list_npc_turns(nid, limit=8)
    my_docs = db.list_npc_handouts(nid)
    my_alarms = db.list_npc_alarms(npc_id=nid, status="pending")
    return {
        "npc_id": npc["npc_id"],
        "name": npc["name"],
        "role": npc["role"],
        "my_memory_md": npc["memory_md"],
        "my_current_plan": npc["current_plan"],
        "my_pending_alarms": [
            {
                "alarm_id": a["alarm_id"],
                "trigger_time": a["trigger_time_label"],
                "intention": a["intention"],
                "urgency": a["urgency"],
            }
            for a in my_alarms
        ],
        "my_documents": [
            {"id": d["id"], "title": d["title"], "category": d["category"], "summary": d.get("summary", "")}
            for d in my_docs
        ],
        "recent_turns": [
            {
                "time": t["in_game_time"],
                "mode": t["mode"],
                "scene_observed": t["scene_input"],
                "my_raw_thought": t["raw_response"],
                "my_actual_spoken_words": t["polished_dialogue"],
            }
            for t in recent_turns
        ],
    }


@mcp.tool()
def save_my_memory(memory_md: str, current_plan: str = "") -> dict[str, Any]:
    """由你自己更新并保存专属的第一人称记忆摘要（`memory_md`）与当前打算/行踪（`current_plan`）。"""
    nid = _npc_id()
    if not nid:
        return {"error": "未绑定角色 ID"}
    db = _db()
    existing = db.get_core_npc(nid)
    if not existing:
        return {"error": f"未找到角色档案：{nid}"}
    updated = db.upsert_core_npc(
        npc_id=nid,
        name=existing["name"],
        role=existing["role"],
        avatar_initials=existing["avatar_initials"],
        avatar_tone=existing["avatar_tone"],
        subagent_id=existing["subagent_id"],
        memory_md=memory_md.strip(),
        current_plan=current_plan.strip() or existing["current_plan"],
    )
    return {
        "saved": True,
        "npc_id": updated["npc_id"],
        "memory_length": len(updated["memory_md"]),
    }


def _format_doc_for_npc(doc: dict[str, Any]) -> dict[str, Any]:
    cat = doc.get("category")
    out: dict[str, Any] = {
        "id": doc.get("id"),
        "title": doc.get("title"),
        "category": cat,
        "summary": doc.get("summary", ""),
    }
    if cat == "ledger" and doc.get("ledger"):
        lg = doc["ledger"]
        out["sheet_name"] = lg.get("sheetName", "")
        out["columns"] = lg.get("columns", [])
        out["rows"] = [r.get("cells", []) for r in (lg.get("rows") or [])]
    elif cat == "sketch":
        svg = str(doc.get("svgMarkup") or "")
        labels = [
            re.sub(r"\s+", " ", m).strip()
            for m in re.findall(r"<text[^>]*>(.*?)</text>", svg, flags=re.IGNORECASE | re.DOTALL)
            if m.strip()
        ]
        out["sketch_labels"] = labels
    else:
        if doc.get("masthead"):
            out["masthead"] = doc["masthead"]
        if doc.get("dateline"):
            out["dateline"] = doc["dateline"]
        if doc.get("sender"):
            out["sender"] = doc["sender"]
        out["paragraphs"] = doc.get("paragraphs") or []
        if doc.get("marginalia"):
            out["marginalia"] = doc["marginalia"]
    return out


@mcp.tool()
def read_my_documents(handout_id_or_title: str = "") -> dict[str, Any]:
    """翻阅你自己手头持有、撰写或亲眼过目过的文件/账本/草图原件全文（未经过你手的文件不可见）。"""
    nid = _npc_id()
    if not nid:
        return {"error": "未绑定角色 ID"}
    docs = _db().list_npc_handouts(nid)
    q = handout_id_or_title.strip()
    if q:
        docs = [
            d for d in docs
            if q in (d.get("id"), d.get("fileName"), d.get("title")) or q in str(d.get("title", ""))
        ]
    return {
        "npc_id": nid,
        "count": len(docs),
        "documents": [_format_doc_for_npc(d) for d in docs],
    }


@mcp.tool()
def search_my_past_turns(keywords: str, limit: int = 3) -> dict[str, Any]:
    """按关键词检索你自己更早亲历过的对话与幕后记录（严格仅限你本人视野，单次上限 2~3 轮）。

    适用场景：当有人提起超过最近 8 轮之外的旧对话、旧约定、旧人名或物品细节时，传入 1~3 个简短关键词（空格分隔，例如 `"旅店 冯医生"`）快速回查；若查无结果即说明你确实没经历过或没说过，切勿反复空搜。
    """
    nid = _npc_id()
    if not nid:
        return {"error": "未绑定角色 ID"}
    clamped = max(1, min(int(limit or 3), 3))
    hits = _db().search_npc_turns(nid, keywords=keywords, limit=clamped)
    return {
        "npc_id": nid,
        "query": keywords,
        "count": len(hits),
        "matches": [
            {
                "turn_id": t["turn_id"],
                "time": t["in_game_time"],
                "mode": t["mode"],
                "matched_keywords": t.get("matched_keywords", []),
                "scene_observed": str(t.get("scene_input") or "")[:360],
                "my_raw_thought": str(t.get("raw_response") or "")[:360],
                "my_actual_spoken_words": str(t.get("polished_dialogue") or "")[:360],
            }
            for t in hits
        ],
    }


@mcp.tool()
def set_my_alarm(after_minutes: int, intention: str, urgency: str = "normal") -> dict[str, Any]:
    """为自己设定一条游戏内个人行动倒计时（闹钟）。当游戏时间跨过该时间点时，系统会自动把这条到期意志交给守秘人触发你的行动。

    适用场景：当你心里定下明确的时间表、底线或急事（例如“若 45 分钟后仍无进展我就先去镇公所调档”“一小时后查完资料回旅店找调查员”“傍晚交班前必须赶回岗位”）时调用。
    请克制使用：只在你真有具体日程、底线或行动计划时才设，避免无意义刷闹钟；`urgency` 可选 `"normal"` 或 `"high"`。
    """
    nid = _npc_id()
    if not nid:
        return {"error": "未绑定角色 ID"}
    db = _db()
    npc = db.get_core_npc(nid)
    if not npc:
        return {"error": f"未找到角色档案：{nid}"}
    clean_intent = (intention or "").strip()
    if not clean_intent:
        return {"error": "intention 不能为空"}
    mins = max(5, min(int(after_minutes or 30), 24 * 60))
    meta = db.get_meta()
    now_min = int(meta.get("clockMinutes", 540))
    trigger_min = now_min + mins
    day = 1 + trigger_min // (24 * 60)
    hh = (trigger_min % (24 * 60)) // 60
    mm = trigger_min % 60
    trigger_label = f"第{day}日 {hh:02d}:{mm:02d}"
    alarm = db.schedule_npc_alarm(
        npc_id=nid,
        trigger_min=trigger_min,
        trigger_time_label=trigger_label,
        intention=clean_intent,
        urgency=urgency,
    )
    return {"scheduled": True, **alarm}


@mcp.tool()
def cancel_my_alarm(alarm_id: str = "") -> dict[str, Any]:
    """取消你先前定下的个人行动倒计时；若 `alarm_id` 留空则取消你名下全部尚未触发的待办闹钟。"""
    nid = _npc_id()
    if not nid:
        return {"error": "未绑定角色 ID"}
    count = _db().cancel_npc_alarms(nid, alarm_id=alarm_id.strip() or None)
    return {"cancelled_count": count, "npc_id": nid}


if __name__ == "__main__":
    mcp.run(transport="stdio")
