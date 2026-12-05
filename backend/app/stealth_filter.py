"""Stealth Tool Filter: guarantees secret KP checks, delayed intel, and background subagents
NEVER leak into the player-facing UI.
"""

from __future__ import annotations

# Any tool name containing one of these tokens is 100% hidden from the player UI.
STEALTH_TOOL_TOKENS = (
    "hidden_roll",
    "schedule_delayed_intel",
    "cancel_intel",
    "update_kp_memo",
    "read_kp_memo",
    "register_core_npc",
    "consult_core_npc",
    "grant_npc_document_access",
    "save_npc_memory",
    "get_npc_memory",
    "get_npc_history",
    "list_core_npcs",
    "read_play_history",
    "append_play_history",
    "define_subagent",
    "invoke_subagent",
    "send_message",
    "manage_subagents",
    "advance_time",
    "update_focus",
    "update_steps",
)

# Visible non-secret live focus hints (quiet, non-spoiler)
PUBLIC_FOCUS_MAP = (
    ("sample_scifi_sparks", "KP 正在抽取科幻脑洞盲盒…"),
    ("search_historical_archives", "KP 正在检索历史档案库…"),
    ("search_web", "KP 正在检索历史档案…"),
    ("roll_characteristics", "KP 正在掷属性骰…"),
    ("update_investigator_sheet", "KP 正在同步角色卡 (.xlsx)…"),
    ("inspect_excel_file", "KP 正在审阅 Excel 表格…"),
    ("deliver_handout", "KP 正在整理纸质资料…"),
    ("update_handout_possession", "KP 正在更新档案持有状态…"),
    ("update_character_board", "KP 正在更新人物关系档…"),
    ("emit_npc_speech", "在场人物正在回应…"),
    ("request_player_roll", "KP 正在准备检定…"),
    ("present_madness_choices", "理智正在动摇…"),
    ("madness_check", "KP 正在结算疯狂症状…"),
    ("development_phase", "KP 正在结算幕间成长…"),
)


def is_stealth_tool(tool_name: str) -> bool:
    low = (tool_name or "").lower()
    return any(tok in low for tok in STEALTH_TOOL_TOKENS)


def focus_label_for_tool(tool_name: str) -> str:
    """Map any tool call to a calm, non-spoiler Live Focus message.

    Secret tools ALWAYS collapse to the generic 'KP 正在推演局势…' so players
    can never deduce whether a hidden Psychology/Listen check just happened.
    """
    low = (tool_name or "").lower()
    if is_stealth_tool(low):
        return "KP 正在推演局势…"
    for token, label in PUBLIC_FOCUS_MAP:
        if token in low:
            return label
    return "KP 正在推演局势…"
