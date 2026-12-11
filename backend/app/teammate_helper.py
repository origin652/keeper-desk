"""Virtual Teammate (Companion Investigator) helpers for solo play of multi-player scenarios.

Strictly generic and ruleset-agnostic (reads declarative `manifest.sheet.identityFields`
when present, with zero hardcoded third-party setting names).
"""

from __future__ import annotations

import math
import random
import uuid
from typing import Any

# Standard CoC 7e base skill percentages for lookup fallback
_BASE_SKILLS: dict[str, int] = {
    "侦查": 25,
    "聆听": 20,
    "图书馆使用": 20,
    "心理学": 10,
    "说服": 10,
    "话术": 5,
    "魅惑": 15,
    "恐吓": 15,
    "信用评级": 0,
    "急救": 30,
    "医学": 1,
    "精神分析": 1,
    "潜行": 20,
    "锁匠": 1,
    "妙手": 10,
    "闪避": 25,
    "斗殴": 25,
    "格斗": 25,
    "射击": 20,
    "追踪": 10,
    "攀爬": 20,
    "跳跃": 20,
    "游泳": 20,
    "机械维修": 10,
    "电气维修": 10,
    "历史": 5,
    "神秘学": 5,
    "自然学": 10,
    "博物学": 10,
    "化学": 1,
    "法律": 5,
    "估价": 5,
    "导航": 10,
    "乔装": 5,
    "会计": 5,
    "人类学": 1,
    "考古学": 1,
}

# Complementary teammate archetypes (zero LLM calls to generate!)
_ARCHETYPES: list[dict[str, Any]] = [
    {
        "key": "medic",
        "label": "随行医师 / 急救支援",
        "checkSkills": ("急救", "医学", "精神分析"),
        "names": ("周砚青", "林素闻", "苏晚舟", "陈知微"),
        "occupation": "外科与急救医师",
        "specialty": "急救、医学诊断与精神安抚",
        "personality": "平时话不多、偏谨慎务实，遇险先护人再讲理，嘴上会埋怨你冒险但手脚极稳。",
        "background": "与主调查员有过交情的诊所医生，受托同行照应，随身带着齐备的急救包。",
        "tone": "teal",
        "chars": {"STR": 50, "CON": 60, "SIZ": 55, "DEX": 60, "APP": 55, "INT": 70, "POW": 65, "EDU": 75},
        "skills": [
            ("急救", 70), ("医学", 65), ("精神分析", 55), ("心理学", 50),
            ("侦查", 50), ("聆听", 45), ("说服", 45), ("闪避", 40), ("拉丁文/药理", 45),
        ],
        "gear": ["皮革急救医药箱（绷带、止血粉、缝合针线）", "怀表", "随身手记本"],
    },
    {
        "key": "scout",
        "label": "护卫侦探 / 潜行破门",
        "checkSkills": ("斗殴", "潜行", "锁匠", "闪避"),
        "names": ("陆沉", "顾明川", "韩骁", "许长风"),
        "occupation": "私家调查员 / 退役巡警",
        "specialty": "现场警戒、潜行开锁与近身护卫",
        "personality": "直觉敏锐、行动力强，遇到装腔作势的对象容易不耐烦，习惯先看退路再进门。",
        "background": "和主调查员熟识的旧友，擅长跑外勤、盯梢与应对突发暴力冲突。",
        "tone": "amber",
        "chars": {"STR": 70, "CON": 65, "SIZ": 65, "DEX": 70, "APP": 50, "INT": 60, "POW": 55, "EDU": 55},
        "skills": [
            ("侦查", 65), ("聆听", 60), ("潜行", 65), ("锁匠", 55),
            ("斗殴", 65), ("闪避", 60), ("追踪", 55), ("恐吓", 50), ("急救", 40),
        ],
        "gear": ["便携撬锁工具组", "结实手提灯", "细麻绳（10米）", "指节护套"],
    },
    {
        "key": "scholar",
        "label": "档案学者 / 文献考据",
        "checkSkills": ("图书馆使用", "历史", "神秘学"),
        "names": ("沈清辞", "谢明岚", "唐景行", "叶书宁"),
        "occupation": "古籍整理员 / 地方史学者",
        "specialty": "图书馆检索、旧档比对与民俗考据",
        "personality": "好奇心重、记性极好，爱从纸堆和旧账本里挑刺，遇到怪异传闻既害怕又忍不住想查清。",
        "background": "熟悉地方档案馆与藏书体系的学者朋友，常帮主调查员核查背景文献与隐秘典故。",
        "tone": "slate",
        "chars": {"STR": 45, "CON": 50, "SIZ": 50, "DEX": 55, "APP": 55, "INT": 75, "POW": 65, "EDU": 80},
        "skills": [
            ("图书馆使用", 75), ("历史", 65), ("神秘学", 60), ("心理学", 50),
            ("侦查", 55), ("说服", 55), ("估价", 45), ("闪避", 35), ("急救", 35),
        ],
        "gear": ["放大镜", "活页考据笔记与炭笔", "档案馆借阅介绍信"],
    },
    {
        "key": "tinker",
        "label": "机械技师 / 巧手交涉",
        "checkSkills": ("机械维修", "电气维修", "话术", "说服"),
        "names": ("方致远", "宋秋白", "程一鸣", "乔安"),
        "occupation": "工坊技师 / 外勤记者",
        "specialty": "机械机关检修、打听市井风声与随机应变",
        "personality": "嘴甜自来熟、点子多，擅长跟车夫门房套近乎，对门锁、钟表和老旧设备格外敏感。",
        "background": "常年跑外勤的机灵搭档，既能鼓捣机关设施，也擅长在街头巷尾套出闲话。",
        "tone": "rose",
        "chars": {"STR": 55, "CON": 60, "SIZ": 55, "DEX": 65, "APP": 65, "INT": 65, "POW": 55, "EDU": 60},
        "skills": [
            ("机械维修", 65), ("话术", 65), ("说服", 60), ("魅惑", 55),
            ("侦查", 55), ("聆听", 55), ("锁匠", 50), ("闪避", 45), ("急救", 40),
        ],
        "gear": ["便携螺丝刀与钳具袋", "小瓶润滑油", "便携记录本"],
    },
]


def _skill_map(sheet_or_tm: dict[str, Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    for sk in sheet_or_tm.get("skills") or []:
        if isinstance(sk, dict) and sk.get("name"):
            try:
                out[str(sk["name"]).strip()] = int(sk.get("value", 0) or 0)
            except (TypeError, ValueError):
                pass
    return out


def lookup_teammate_skill_value(teammate: dict[str, Any], skill_name: str) -> int:
    """Resolve a teammate's effective percentage for `skill_name` (supports exact, prefix, and characteristic checks)."""
    target = str(skill_name or "").strip()
    if not target:
        return 25

    # Direct characteristic check support (STR/CON/SIZ/DEX/APP/INT/POW/EDU/灵感/意志/幸运)
    chars = teammate.get("characteristics") or {}
    vitals = teammate.get("vitals") or {}
    char_aliases = {
        "力量": "STR", "str": "STR",
        "体质": "CON", "con": "CON",
        "体型": "SIZ", "siz": "SIZ",
        "敏捷": "DEX", "dex": "DEX",
        "外貌": "APP", "app": "APP",
        "智力": "INT", "灵感": "INT", "int": "INT",
        "意志": "POW", "pow": "POW",
        "教育": "EDU", "edu": "EDU",
    }
    low = target.lower()
    if target in ("幸运", "luck") or low == "luck":
        return max(1, int(vitals.get("luck", 50) or 50))
    if target in ("理智", "san") or low == "san":
        return max(1, int(vitals.get("san", 50) or 50))
    if low in char_aliases or target in char_aliases:
        ck = char_aliases.get(low) or char_aliases.get(target)
        if ck and ck in chars:
            return max(1, int(chars[ck] or 50))

    smap = _skill_map(teammate)
    if target in smap:
        return smap[target]

    # Prefix / fuzzy match (e.g. "斗殴（反击）" -> "斗殴", "格斗（斗殴）" -> "斗殴")
    for k, v in smap.items():
        if target.startswith(k) or k.startswith(target):
            return v
    if "斗殴" in target or "格斗" in target:
        for k in ("斗殴", "格斗", "近战"):
            if k in smap:
                return smap[k]
    if "闪避" in target:
        if "闪避" in smap:
            return smap["闪避"]
        return max(1, int(chars.get("DEX", 50) or 50) // 2)

    for bk, bv in _BASE_SKILLS.items():
        if target == bk or target.startswith(bk):
            return bv
    return 15


def generate_complementary_teammate(
    investigator_sheet: dict[str, Any],
    existing_teammates: list[dict[str, Any]],
    *,
    ruleset_manifest: dict[str, Any] | None = None,
    era_hint: str = "",
) -> dict[str, Any]:
    """Deterministically build a complementary Virtual Teammate that covers the investigator's weak skills (0 LLM tokens)."""
    inv_skills = _skill_map(investigator_sheet)
    used_names = {str(investigator_sheet.get("name") or "").strip()} | {
        str(t.get("name") or "").strip() for t in existing_teammates if isinstance(t, dict)
    }
    used_occupations = {str(t.get("occupation") or "").strip() for t in existing_teammates if isinstance(t, dict)}

    # Score each archetype by how weakly the main investigator covers its core skills
    def _gap_score(arch: dict[str, Any]) -> tuple[int, float]:
        already = 1 if arch["occupation"] in used_occupations else 0
        vals = [inv_skills.get(sk, _BASE_SKILLS.get(sk, 10)) for sk in arch["checkSkills"]]
        avg = sum(vals) / max(1, len(vals))
        return (already, avg)

    ranked = sorted(_ARCHETYPES, key=_gap_score)
    chosen = ranked[0]

    # Pick a non-colliding name
    cand_names = [n for n in chosen["names"] if n not in used_names]
    name = random.choice(cand_names) if cand_names else f"{chosen['names'][0]}·搭档"

    chars = dict(chosen["chars"])
    hp_max = max(6, math.floor((chars["CON"] + chars["SIZ"]) / 10))
    mp_max = max(5, math.floor(chars["POW"] / 5))
    san_val = int(chars["POW"])
    luck_val = (random.randint(1, 6) + random.randint(1, 6) + random.randint(1, 6)) * 5
    mov = 8
    if chars["STR"] < chars["SIZ"] and chars["DEX"] < chars["SIZ"]:
        mov = 7
    elif chars["STR"] > chars["SIZ"] and chars["DEX"] > chars["SIZ"]:
        mov = 9

    # Generically populate declarative ruleset identity fields if the active ruleset defines them
    rs_identity: dict[str, str] = {}
    if isinstance(ruleset_manifest, dict):
        id_fields = (ruleset_manifest.get("sheet") or {}).get("identityFields") or []
        for f in id_fields:
            if not isinstance(f, dict) or not f.get("key"):
                continue
            opts = [str(o) for o in (f.get("options") or []) if str(o).strip()]
            if opts:
                # Pick a random option to add party variety
                rs_identity[str(f["key"])] = random.choice(opts)

    return {
        "id": f"tm-{uuid.uuid4().hex[:6]}",
        "name": name,
        "occupation": chosen["occupation"],
        "age": random.randint(24, 38),
        "era": era_hint or str(investigator_sheet.get("era") or ""),
        "residence": str(investigator_sheet.get("residence") or ""),
        "avatarTone": chosen["tone"],
        "personality": chosen["personality"],
        "specialty": chosen["specialty"],
        "background": chosen["background"],
        "sourceLabel": f"技能互补生成 · {chosen['label']}",
        "status": "following",
        "dispatchedTask": None,
        "vitals": {
            "hp": hp_max,
            "hpMax": hp_max,
            "mp": mp_max,
            "mpMax": mp_max,
            "san": san_val,
            "sanMax": 99,
            "luck": luck_val,
            "mov": mov,
        },
        "characteristics": chars,
        "skills": [{"name": k, "value": v} for k, v in chosen["skills"]],
        "gear": list(chosen["gear"]),
        "madnessState": "清醒",
        "rulesetIdentity": rs_identity,
        "notes": "",
    }


def build_teammate_from_sheet(
    sheet: dict[str, Any],
    *,
    source_label: str = "导入角色卡",
    existing_tones: set[str] | None = None,
) -> dict[str, Any]:
    """Convert an InvestigatorSheet (from another campaign or uploaded .xlsx) into a VirtualTeammate."""
    tones = ["teal", "amber", "rose", "slate"]
    used = existing_tones or set()
    tone = next((t for t in tones if t not in used), "teal")

    chars_in = sheet.get("characteristics") or {}
    chars = {
        k: int(chars_in.get(k, 50) or 50)
        for k in ("STR", "CON", "SIZ", "DEX", "APP", "INT", "POW", "EDU")
    }
    v_in = sheet.get("vitals") or {}
    hp_max = int(v_in.get("hpMax") or max(6, (chars["CON"] + chars["SIZ"]) // 10))
    mp_max = int(v_in.get("mpMax") or max(5, chars["POW"] // 5))
    san_cur = int(v_in.get("san") or chars["POW"])
    san_max = int(v_in.get("sanMax") or 99)
    luck = int(v_in.get("luck") or 50)
    mov = int(v_in.get("mov") or 8)

    raw_skills = [
        {"name": str(s.get("name") or "").strip(), "value": int(s.get("value", 0) or 0)}
        for s in (sheet.get("skills") or [])
        if isinstance(s, dict) and str(s.get("name") or "").strip()
    ]
    top_skills = sorted(raw_skills, key=lambda x: x["value"], reverse=True)[:4]
    specialty = "、".join(f"{s['name']}({s['value']})" for s in top_skills) or "综合调查支援"

    bg = sheet.get("background") or {}
    traits = str(bg.get("traits") or "").strip()
    belief = str(bg.get("personalBelief") or "").strip()
    personality = traits or belief or "沉着可靠的同行搭档，说话自然直率，习惯先观察再开口。"
    summary_parts = [p for p in (str(bg.get("summary") or "").strip(), belief) if p]
    background_txt = "；".join(summary_parts)[:240] or "受托或结伴同行的调查员搭档。"

    rs_data = sheet.get("rulesetData") or {}
    rs_id = dict(rs_data.get("identity") or {}) if isinstance(rs_data.get("identity"), dict) else {}

    return {
        "id": f"tm-{uuid.uuid4().hex[:6]}",
        "name": str(sheet.get("name") or "同行搭档").strip() or "同行搭档",
        "occupation": str(sheet.get("occupation") or "调查员搭档").strip() or "调查员搭档",
        "age": int(sheet.get("age", 26) or 26),
        "era": str(sheet.get("era") or ""),
        "residence": str(sheet.get("residence") or ""),
        "avatarTone": tone,
        "personality": personality[:180],
        "specialty": specialty,
        "background": background_txt,
        "sourceLabel": source_label,
        "status": "following",
        "dispatchedTask": None,
        "vitals": {
            "hp": min(hp_max, max(1, int(v_in.get("hp") or hp_max))),
            "hpMax": hp_max,
            "mp": min(mp_max, max(0, int(v_in.get("mp") or mp_max))),
            "mpMax": mp_max,
            "san": max(1, san_cur),
            "sanMax": san_max,
            "luck": max(1, luck),
            "mov": mov,
        },
        "characteristics": chars,
        "skills": raw_skills,
        "gear": [str(g) for g in (sheet.get("gear") or []) if str(g).strip()][:16],
        "madnessState": "清醒",
        "rulesetIdentity": rs_id,
        "notes": "",
    }


def format_teammates_for_kp_prompt(teammates: list[dict[str, Any]]) -> str:
    """Compact ~120-char-per-teammate block injected into KP turn context ONLY when teammates exist."""
    if not teammates:
        return ""
    lines = [
        "【玩家同行虚拟队友（副调查员卡 · 站玩家阵营）】",
    ]
    for tm in teammates:
        v = tm.get("vitals") or {}
        top_sk = sorted(
            [s for s in (tm.get("skills") or []) if isinstance(s, dict)],
            key=lambda x: int(x.get("value", 0) or 0),
            reverse=True,
        )[:5]
        sk_str = "/".join(f"{s['name']}{s['value']}" for s in top_sk)
        st = str(tm.get("status") or "following")
        if st == "dispatched":
            dt = tm.get("dispatchedTask") or {}
            st_label = f"外派中（前往：{dt.get('destination', '未知')}｜任务：{dt.get('goal', '')}）"
        elif st == "incapacitated":
            st_label = "失去行动能力/重伤"
        else:
            st_label = "同行中"
        id_parts = [f"{k}:{val}" for k, val in (tm.get("rulesetIdentity") or {}).items() if val]
        id_str = f"（{' / '.join(id_parts)}）" if id_parts else ""
        lines.append(
            f"- id=`{tm['id']}` | {tm['name']}{id_str}（{tm.get('occupation', '搭档')}）| 状态：{st_label} | "
            f"HP {v.get('hp')}/{v.get('hpMax')} SAN {v.get('san')}/{v.get('sanMax')} MP {v.get('mp')}/{v.get('mpMax')} 幸运 {v.get('luck')} | "
            f"擅长：{sk_str} | 性格：{tm.get('personality', '')}"
        )
    lines.append(
        "- 协同守则：平时不必每轮替队友长篇抢戏；若玩家安排其分头行动，请调用 `dispatch_teammate_errand` 标记外派，汇合或结算时调用 `resolve_teammate_errand` 让后端按队友真实技能连续多步实骰滚出随机事件与线索/代价；若主调查员陷入疯狂发作或重伤濒死，清醒的同行队友可按自身急救/精神分析/战斗技能尝试救场，并用 `update_teammate_vitals` 同步队友状态变化。"
    )
    return "\n".join(lines)


def build_blind_teammate_advice_prompt(
    teammate: dict[str, Any],
    meta: dict[str, Any],
    handouts: list[dict[str, Any]],
    stream_entries: list[dict[str, Any]],
    question: str = "",
) -> str:
    """Build a strictly dark-vault-free, ultra-compact prompt for on-demand blind teammate advice."""
    top_sk = sorted(
        [s for s in (teammate.get("skills") or []) if isinstance(s, dict)],
        key=lambda x: int(x.get("value", 0) or 0),
        reverse=True,
    )[:6]
    sk_str = "、".join(f"{s['name']}({s['value']})" for s in top_sk)

    # Only recent 8 public entries (strictly NO kp_memo, NO truth_archive!)
    recent_lines: list[str] = []
    for e in stream_entries[-10:]:
        et = e.get("type")
        if et == "player_action":
            recent_lines.append(f"调查员：{str(e.get('content') or '')[:180]}")
        elif et == "kp_narration":
            recent_lines.append(f"现场：{str(e.get('content') or '')[:220]}")
        elif et == "npc_speech":
            recent_lines.append(f"{e.get('npcName', '人物')}：「{str(e.get('dialogue') or '')[:180]}」")
        elif et == "teammate_errand_report":
            recent_lines.append(f"外派简报（{e.get('teammateName', '')}）：{str(e.get('summary') or '')[:160]}")
        elif et == "dice_card" and e.get("status") == "resolved":
            rec = e.get("resolvedRecord") or {}
            if rec.get("summary"):
                recent_lines.append(f"检定：{str(rec['summary'])[:120]}")

    recent_block = "\n".join(recent_lines[-8:]) or "（刚开始行动，尚未积累更多公开进展）"
    handout_lines = [
        f"- 《{h.get('title', '')}》：{str(h.get('summary') or '')[:60]}"
        for h in handouts[-6:]
        if isinstance(h, dict) and h.get("title")
    ]
    handout_block = "\n".join(handout_lines) if handout_lines else "（暂无公开纸质档案）"

    q_line = question.strip() or "结合眼前情况，说说你的直觉判断、觉得漏掉了什么，或者咱们接下来怎么分工比较稳妥。"
    style_hint = str(meta.get("dialogueStyle") or "自然流畅的日常口语")
    return (
        f"你正在桌面跑团中扮演主调查员的同行搭档【{teammate.get('name')}】（职业：{teammate.get('occupation')}）。\n"
        f"- 你的性格与说话风格：{teammate.get('personality', '')}\n"
        f"- 你的特长技能：{sk_str}\n"
        f"- 当前舞台：{meta.get('title', '')} · {meta.get('era', '')} · {meta.get('location', '')}（{meta.get('inGameTime', '')}）\n"
        f"- 语境要求：{style_hint}\n\n"
        f"【目前已掌握的公开档案】\n{handout_block}\n\n"
        f"【最近几轮公开经过】\n{recent_block}\n\n"
        f"主调查员此刻扭头问你：{q_line}\n\n"
        "请严格遵守以下要求回复：\n"
        "1. 你和玩家一样不知道幕后真相，只能基于上面已知的公开细节做第一人称盲推理、吐槽或分工建议（可以合理怀疑，也可以提出你愿意代劳跑腿的方向）；\n"
        "2. 篇幅严格控制在 **2~4 句自然口语**（约 60~140 字），直接说出你的台词，不要加动作描写长段、不要列 1/2/3 清单、不要替主调查员拍板做决定。"
    )
