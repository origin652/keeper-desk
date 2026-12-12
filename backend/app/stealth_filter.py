"""Stealth Tool Filter: guarantees secret KP checks, delayed intel, and background subagents
NEVER leak into the player-facing UI.
"""

from __future__ import annotations

import re

# Any tool name containing one of these tokens is 100% hidden from the player UI.
STEALTH_TOOL_TOKENS = (
    "hidden_roll",
    "schedule_delayed_intel",
    "cancel_intel",
    "cancel_npc_alarm",
    "set_scene_presence",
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
    ("update_map_board", "KP 正在更新勘察地图…"),
    ("emit_npc_speech", "在场人物正在回应…"),
    ("request_player_roll", "KP 正在准备检定…"),
    ("present_madness_choices", "理智正在动摇…"),
    ("madness_check", "KP 正在结算疯狂症状…"),
    ("development_phase", "KP 正在结算幕间成长…"),
    ("dispatch_teammate_errand", "KP 正在安排搭档分头行动…"),
    ("resolve_teammate_errand", "KP 正在按搭档技能掷骰结算分头行动…"),
    ("update_teammate_vitals", "KP 正在更新搭档状态…"),
    ("set_teammate_status", "KP 正在更新搭档会合状态…"),
    ("customize_teammate", "KP 正在按协商定制搭档档案…"),
    ("consult_virtual_teammate", "同行搭档正在临场思索并接话…"),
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


def prequel_activity_label_for_tool(
    tool_name: str,
    npc_count: int = 0,
    npc_turn_count: int = 0,
) -> str:
    """Map a tool invocation during silent prequel worldgen to a 100% spoiler-free live status line.

    Never reveals NPC names, plot terms, search queries, or anomaly details — only what
    high-level stage the Keeper is currently working on.
    """
    low = (tool_name or "").lower()
    if "read_play_history" in low:
        return "正在翻阅历史跑团记录，避开过往时空与冲突骨架…"
    if "search_historical_archives" in low or "search_web" in low:
        return "正在检索时代切面与现实背景资料…"
    if "sample_scifi_sparks" in low:
        return "正在抽取奇思灵感与异常种子…"
    if "query_ruleset_kb" in low or "search_ruleset_wiki" in low:
        return "正在查阅规则书设定与世界观词条…"
    if "read_source_module" in low:
        return "正在研读参考模组正文结构…"
    if "register_core_npc" in low:
        suffix = f"（已落盘 {npc_count} 位）" if npc_count > 0 else ""
        return f"正在塑造核心人物档案与独立人格{suffix}…"
    if "consult_core_npc" in low:
        suffix = f"（已完成 {npc_turn_count} 轮互动）" if npc_turn_count > 0 else ""
        return f"正在后台推演人物间的前传暗流与碰撞{suffix}…"
    if "list_core_npcs" in low or "get_npc_history" in low or "get_npc_memory" in low:
        return "正在汇总已登记人物的现有前传进度…"
    if "update_kp_memo" in low:
        return "正在加密归档暗仓真相与开局现场状态…"
    if "read_kp_memo" in low:
        return "正在读取已归档的前传档案，准备开局简报…"
    if "update_campaign_meta" in low:
        return "正在定稿时空锚点、舞台与天气信息…"
    if "append_play_history" in low:
        return "正在归档本次创世的四维避重标签…"
    if "read_file" in low or "view_file" in low:
        return "正在加载守秘人执业守则与规则指引…"
    return "守秘人正在构思世界骨架与人物动线…"


_THOUGHT_LEAK_RE = re.compile(
    r"(?:^|\n\n|\n)"
    r"(?:Wait[\s—\-:,]+(?:let's|I\s+should|actually|check|hold\s+on)|"
    r"Let's\s+(?:check|verify|double[- ]check|make\s+sure|fix|adjust|rewrite|send\s+it)\b|"
    r"Actually[\s—\-:,]+(?:let's|I\s+should|wait)\b|"
    r"Hmm[\s—\-:,]+(?:let's|wait|check)\b)"
    r"[^\n]{15,900}?"
    r"(?:Let's\s+(?:send|output|write|go\s+with|keep|emit|present)[^\n!.。]*[!.]|"
    r"Ready\s+to\s+(?:send|output|respond)[^\n!.。]*[!.]|"
    r"Looks\s+good[!.]|"
    r"Send\s+it[!.]|"
    r"(?=\n\n[\u4e00-\u9fff]))",
    flags=re.IGNORECASE,
)


_HALLUCINATED_TURN_RE = re.compile(
    r"(?:<USER_REQUEST>|\[隐性执业锚点|<ADDITIONAL_METADATA>)[\s\S]*$",
    flags=re.IGNORECASE,
)


def _strip_hallucinated_turn_envelope(raw: str) -> str:
    """Truncate hallucinated next-turn prompt envelopes (e.g. `<USER_REQUEST>` / `[隐性执业锚点`)
    if an upstream model accidentally continues generating a synthetic user turn."""
    m = _HALLUCINATED_TURN_RE.search(raw)
    if not m:
        return raw
    tail = raw[m.start() :]
    before = raw[: m.start()].rstrip()
    # If the model echoed a fake first-person player action line right before `<USER_REQUEST>`,
    # and the same text appears after `调查员行动：` inside the hallucinated envelope, strip that line too.
    act_m = re.search(r"调查员行动[：:]\s*([^\n]+)", tail)
    if act_m and before:
        fake_act = act_m.group(1).strip()
        lines = before.splitlines()
        if lines and fake_act and (lines[-1].strip() == fake_act or fake_act.startswith(lines[-1].strip()[:12])):
            before = "\n".join(lines[:-1]).rstrip()
    return before


def sanitize_leaked_thought_text(text: str) -> str:
    """Conservatively strip unmistakable upstream reasoning-chain or prompt-envelope leaks from KP narration.

    Never touches ordinary in-world English names, places, or quotations.
    If the model drafted Chinese prose, slipped into English meta-self-check, and then rewrote the
    same Chinese prose right after the leak, keep the clean final rewrite without duplicating it.
    """
    raw = _strip_hallucinated_turn_envelope((text or "").strip())
    if not raw:
        return raw
    m = _THOUGHT_LEAK_RE.search(raw)
    if not m:
        return raw

    before = raw[: m.start()].strip()
    after = raw[m.end() :].strip()
    # Recursively clean if multiple leaks occurred
    if after:
        after = sanitize_leaked_thought_text(after)

    if before and after:
        # Check if `after` is a rewrite of `before` (shared opening Chinese prefix or high char overlap)
        b_zh = "".join(re.findall(r"[\u4e00-\u9fff]", before))
        a_zh = "".join(re.findall(r"[\u4e00-\u9fff]", after))
        if b_zh and a_zh:
            if b_zh[:12] == a_zh[:12]:
                return after
            overlap = len(set(b_zh) & set(a_zh)) / max(1, min(len(set(b_zh)), len(set(a_zh))))
            if overlap >= 0.65 and len(a_zh) >= len(b_zh) * 0.6:
                return after
        return f"{before}\n\n{after}"
    return after or before
