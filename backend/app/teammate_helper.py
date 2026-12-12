"""Virtual Teammate (Companion Investigator) helpers for solo play of multi-player scenarios.

Strictly generic and ruleset-agnostic (reads declarative `manifest.sheet.identityFields`
when present, with zero hardcoded third-party setting names).
Implements complete 5-layer blind teammate memory, 0-token local clue/notes recall,
scenario-scale recommendation, and safe chargen customization.
"""

from __future__ import annotations

import json
import math
import re
import random
import uuid
from pathlib import Path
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
    "计算机使用": 5,
}

RELATIONSHIP_LABELS: dict[str, str] = {
    "ally": "旧识/搭档",
    "colleague": "同僚/共事委托",
    "stranger": "陌生人/临时结伴",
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
        "personality": "平时话不多、偏谨慎务实，遇险先护人再讲理，嘴上会埋怨冒险但手脚极稳。",
        "background": "习惯随身带着齐备急救包的执业医师，对伤情与精神状态变化极其敏感。",
        "strangerHook": "因同一封委托或突发状况被卷入现场的执业医师，暂与主角素昧平生。",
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
        "background": "经验老道的外勤调查员，擅长盯梢、潜入与应对突发暴力冲突。",
        "strangerHook": "受另一条线索牵引而来到同一地点的外勤调查员，开场与主角互不相识。",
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
        "background": "熟悉地方档案馆与藏书体系的学者，擅长核查背景文献与隐秘典故。",
        "strangerHook": "为查阅地方旧档或受邀考证而踏入同一舞台的学者，开场与主角互不相识。",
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
        "background": "常年跑外勤的机灵调查者，既能鼓捣机关设施，也擅长在街头巷尾套出闲话。",
        "strangerHook": "因追踪新闻或承接检修差事而恰好卷入同一事件的同行者，开场与主角素昧平生。",
        "tone": "rose",
        "chars": {"STR": 55, "CON": 60, "SIZ": 55, "DEX": 65, "APP": 65, "INT": 65, "POW": 55, "EDU": 60},
        "skills": [
            ("机械维修", 65), ("话术", 65), ("说服", 60), ("魅惑", 55),
            ("侦查", 55), ("聆听", 55), ("锁匠", 50), ("闪避", 45), ("急救", 40),
        ],
        "gear": ["便携螺丝刀与钳具袋", "小瓶润滑油", "便携记录本"],
    },
]


def normalize_relationship(rel: str | None) -> str:
    r = str(rel or "ally").strip().lower()
    if r in ("stranger", "陌生人", "临时结伴"):
        return "stranger"
    if r in ("colleague", "同僚", "共事", "同僚/共事委托"):
        return "colleague"
    return "ally"


def normalize_teammate(tm: dict[str, Any]) -> dict[str, Any]:
    """Ensure all v2 fields exist on legacy or freshly created teammate dicts."""
    out = dict(tm)
    rel = normalize_relationship(out.get("relationship"))
    out["relationship"] = rel
    out["relationshipLabel"] = RELATIONSHIP_LABELS.get(rel, "旧识/搭档")
    out.setdefault("entryHook", "")
    st = str(out.get("status") or ("unmet" if rel == "stranger" else "following"))
    if st not in ("unmet", "following", "dispatched", "incapacitated"):
        st = "following"
    out["status"] = st
    out.setdefault("dispatchedTask", None)
    out.setdefault("dispatchedSinceSeq", None)
    out.setdefault("dispatchedWindows", [])
    out.setdefault("metAtSeq", None)
    out.setdefault("pendingDirective", None)
    out.setdefault("memoryNotes", [])
    out.setdefault("rulesetIdentity", {})
    out.setdefault("notes", "")
    return out


def append_teammate_memory(
    tm: dict[str, Any],
    text: str,
    *,
    in_game_time: str = "",
    max_items: int = 8,
) -> dict[str, Any]:
    """Append a concise 0-token personal memory entry to Layer 5 (`memoryNotes`)."""
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean:
        return tm
    notes = list(tm.get("memoryNotes") or [])
    if notes and str(notes[-1].get("text") or "").strip() == clean:
        return tm
    notes.append(
        {
            "id": f"mem-{uuid.uuid4().hex[:6]}",
            "time": str(in_game_time or "").strip(),
            "text": clean[:180],
        }
    )
    tm["memoryNotes"] = notes[-max_items:]
    return tm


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


def recommend_teammate_count(
    campaign_dir: Path,
    meta: dict[str, Any],
    core_npc_count: int = 0,
) -> dict[str, Any]:
    """Compute a strictly spoiler-free teammate count recommendation for `chargen` based on scenario scale."""
    min_p: int | None = None
    max_p: int | None = None

    src_path = campaign_dir / ".internal" / "source_module.md"
    if src_path.exists():
        try:
            head = src_path.read_text(encoding="utf-8", errors="ignore")[:6000]
            # Match patterns like "游戏人数：2～4人", "推荐人数: 3-4 人", "Players: 2-4", "单人模组"
            m_range = re.search(
                r"(?:游戏人数|推荐人数|建议人数|适用人数|调查员人数|玩家人数|人数要求|人数|players?)\s*[:：]?\s*(\d+)\s*[~～\-—–至到]\s*(\d+)\s*人?",
                head,
                re.IGNORECASE,
            )
            if m_range:
                a, b = int(m_range.group(1)), int(m_range.group(2))
                if 1 <= a <= 12 and a <= b <= 12:
                    min_p, max_p = a, b
            else:
                m_single = re.search(
                    r"(?:游戏人数|推荐人数|建议人数|调查员人数|玩家人数|人数)\s*[:：]?\s*(\d+)\s*人",
                    head,
                    re.IGNORECASE,
                )
                if m_single:
                    v = int(m_single.group(1))
                    if 1 <= v <= 12:
                        min_p, max_p = v, v
                elif re.search(r"(?:单人模组|单人团|1\s*对\s*1|1v1|solo\s+scenario)", head, re.IGNORECASE):
                    min_p, max_p = 1, 1
        except Exception:
            pass

    if min_p is not None and max_p is not None:
        if max_p <= 1:
            return {
                "recommendedCount": 0,
                "minPlayers": min_p,
                "maxPlayers": max_p,
                "reason": "原模组标明为单人向剧本，推荐独自精跑（0 位队友）；若想减轻检定压力也可酌情带 1 位搭档。",
            }
        if max_p >= 4 or min_p >= 3:
            return {
                "recommendedCount": 2,
                "minPlayers": min_p,
                "maxPlayers": max_p,
                "reason": f"原模组推荐 {min_p}～{max_p} 人游玩，调查线与技能覆盖面广，建议搭配 2 位互补队友（也可精简为 1 位）。",
            }
        return {
            "recommendedCount": 1,
            "minPlayers": min_p,
            "maxPlayers": max_p,
            "reason": f"原模组推荐 {min_p}～{max_p} 人游玩，建议搭配 1 位互补队友分担交涉、查证与关键检定。",
        }

    scope = str(meta.get("scope") or "standard").strip().lower()
    if scope == "long" or core_npc_count >= 7:
        return {
            "recommendedCount": 2,
            "minPlayers": None,
            "maxPlayers": None,
            "reason": "本剧本为多线长篇体量、涉及人物与线索较多，建议搭配 1～2 位互补队友协助推进与分头核查。",
        }
    if scope == "short" and core_npc_count <= 3:
        return {
            "recommendedCount": 0,
            "minPlayers": None,
            "maxPlayers": None,
            "reason": "本剧本节奏紧凑、体量精悍，单人即可从容驾驭；若偏好技能兜底，带 1 位搭档也很合适。",
        }
    return {
        "recommendedCount": 1,
        "minPlayers": None,
        "maxPlayers": None,
        "reason": "本剧本为标准多线索调查规模，推荐搭配 1 位互补队友（可设旧识、同僚或开场偶遇的陌生人）。",
    }


def generate_complementary_teammate(
    investigator_sheet: dict[str, Any],
    existing_teammates: list[dict[str, Any]],
    *,
    ruleset_manifest: dict[str, Any] | None = None,
    era_hint: str = "",
    relationship: str = "ally",
    entry_hook: str = "",
) -> dict[str, Any]:
    """Deterministically build a complementary Virtual Teammate that covers the investigator's weak skills (0 LLM tokens)."""
    inv_skills = _skill_map(investigator_sheet)
    used_names = {str(investigator_sheet.get("name") or "").strip()} | {
        str(t.get("name") or "").strip() for t in existing_teammates if isinstance(t, dict)
    }
    used_occupations = {str(t.get("occupation") or "").strip() for t in existing_teammates if isinstance(t, dict)}

    def _gap_score(arch: dict[str, Any]) -> tuple[int, float]:
        already = 1 if arch["occupation"] in used_occupations else 0
        vals = [inv_skills.get(sk, _BASE_SKILLS.get(sk, 10)) for sk in arch["checkSkills"]]
        avg = sum(vals) / max(1, len(vals))
        return (already, avg)

    ranked = sorted(_ARCHETYPES, key=_gap_score)
    chosen = ranked[0]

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

    rs_identity: dict[str, str] = {}
    if isinstance(ruleset_manifest, dict):
        id_fields = (ruleset_manifest.get("sheet") or {}).get("identityFields") or []
        for f in id_fields:
            if not isinstance(f, dict) or not f.get("key"):
                continue
            opts = [str(o) for o in (f.get("options") or []) if str(o).strip()]
            if opts:
                rs_identity[str(f["key"])] = random.choice(opts)

    rel = normalize_relationship(relationship)
    default_hook = (
        chosen["strangerHook"]
        if rel == "stranger"
        else ("同被指派或共同承接本次委托的同僚。" if rel == "colleague" else "与主调查员有过交情，受托同行照应的旧识。")
    )
    hook_txt = str(entry_hook or "").strip() or default_hook
    init_status = "unmet" if rel == "stranger" else "following"

    return normalize_teammate(
        {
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
            "relationship": rel,
            "entryHook": hook_txt,
            "sourceLabel": f"技能互补生成 · {chosen['label']}",
            "status": init_status,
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
            "memoryNotes": [],
        }
    )


def build_teammate_from_sheet(
    sheet: dict[str, Any],
    *,
    source_label: str = "导入角色卡",
    existing_tones: set[str] | None = None,
    relationship: str = "ally",
    entry_hook: str = "",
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

    rel = normalize_relationship(relationship)
    default_hook = (
        "因同一委托或突发事件而恰好在同一现场碰面的调查者，开场暂与主角互不相识。"
        if rel == "stranger"
        else ("同被委派参与本次调查的共事同僚。" if rel == "colleague" else "与主调查员熟识并应邀同行的可靠旧友。")
    )

    return normalize_teammate(
        {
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
            "relationship": rel,
            "entryHook": str(entry_hook or "").strip() or default_hook,
            "sourceLabel": source_label,
            "status": "unmet" if rel == "stranger" else "following",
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
            "memoryNotes": [],
        }
    )


def apply_teammate_patch(
    teammate: dict[str, Any],
    patch: dict[str, Any],
    *,
    enforce_skill_budget: bool = False,
) -> dict[str, Any]:
    """Apply chargen customization (manual edit or KP negotiation) with optional skill-budget conservation."""
    tm = normalize_teammate(teammate)

    for str_field, max_len in (
        ("name", 40),
        ("occupation", 60),
        ("personality", 220),
        ("specialty", 120),
        ("background", 320),
        ("entryHook", 220),
        ("notes", 300),
    ):
        if str_field in patch and patch[str_field] is not None:
            val = str(patch[str_field]).strip()
            if val or str_field in ("entryHook", "notes", "background"):
                tm[str_field] = val[:max_len]

    if "age" in patch and patch["age"] is not None:
        try:
            tm["age"] = max(12, min(95, int(patch["age"])))
        except (TypeError, ValueError):
            pass

    if "relationship" in patch and patch["relationship"] is not None:
        rel = normalize_relationship(str(patch["relationship"]))
        tm["relationship"] = rel
        tm["relationshipLabel"] = RELATIONSHIP_LABELS[rel]
        if rel == "stranger" and tm.get("status") == "following":
            tm["status"] = "unmet"
        elif rel != "stranger" and tm.get("status") == "unmet":
            tm["status"] = "following"

    if "rulesetIdentity" in patch and isinstance(patch["rulesetIdentity"], dict):
        merged_id = dict(tm.get("rulesetIdentity") or {})
        for k, v in patch["rulesetIdentity"].items():
            kk = str(k).strip()
            if kk:
                vv = str(v or "").strip()
                if vv:
                    merged_id[kk] = vv
                else:
                    merged_id.pop(kk, None)
        tm["rulesetIdentity"] = merged_id

    if "gear" in patch and isinstance(patch["gear"], list):
        tm["gear"] = [str(g).strip() for g in patch["gear"] if str(g).strip()][:16]

    if "skills" in patch and isinstance(patch["skills"], list) and patch["skills"]:
        old_skills = [s for s in (tm.get("skills") or []) if isinstance(s, dict) and s.get("name")]
        old_total = sum(int(s.get("value", 0) or 0) for s in old_skills)
        cleaned: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in patch["skills"]:
            if not isinstance(item, dict):
                continue
            sname = str(item.get("name") or "").strip()
            if not sname or sname in seen:
                continue
            try:
                sval = max(5, min(85, int(item.get("value", 0) or 0)))
            except (TypeError, ValueError):
                continue
            seen.add(sname)
            cleaned.append({"name": sname, "value": sval})

        if cleaned:
            if enforce_skill_budget and old_total > 0:
                new_total = sum(s["value"] for s in cleaned)
                if new_total > old_total + 10:
                    raise ValueError(
                        f"技能总点数超出原预算（原总计 {old_total}，新总计 {new_total}；允许总点数守恒或小幅下调，最多浮动 +10）。"
                    )
            tm["skills"] = cleaned
            top_sk = sorted(cleaned, key=lambda x: x["value"], reverse=True)[:4]
            if "specialty" not in patch or not str(patch.get("specialty") or "").strip():
                tm["specialty"] = "、".join(f"{s['name']}({s['value']})" for s in top_sk)

    return normalize_teammate(tm)


def _compute_errand_delta_minutes(
    dt: dict[str, Any],
    current_day: int | None,
    current_clock_minutes: int | None,
) -> int | None:
    """Return `current_abs - expected_abs` in minutes (negative=early/remaining, >=0=due/overdue)."""
    if current_clock_minutes is None:
        return None
    cur_day = max(1, int(current_day or 1))
    cur_abs = (cur_day - 1) * 1440 + int(current_clock_minutes)

    exp_abs_raw = dt.get("expectedReturnAbsMin")
    if isinstance(exp_abs_raw, (int, float)) and exp_abs_raw > 0:
        return cur_abs - int(exp_abs_raw)

    # Fallback for legacy/already-running dispatched tasks that only store `expectedReturn` ("约 10:10（+25 分钟）")
    exp_str = str(dt.get("expectedReturn") or "")
    m_ret = re.search(r"(\d{1,2}):(\d{2})", exp_str)
    if not m_ret:
        return None
    ret_min = int(m_ret.group(1)) * 60 + int(m_ret.group(2))
    m_day = re.search(r"第\s*(\d+)\s*日", exp_str)
    if m_day:
        ret_day = max(1, int(m_day.group(1)))
    else:
        disp_day = dt.get("dispatchedDay")
        ret_day = max(1, int(disp_day)) if isinstance(disp_day, (int, float)) else cur_day
        m_disp = re.search(r"(\d{1,2}):(\d{2})", str(dt.get("dispatchedAt") or ""))
        if m_disp:
            disp_min = int(m_disp.group(1)) * 60 + int(m_disp.group(2))
            if ret_min < disp_min:
                ret_day += 1
    exp_abs = (ret_day - 1) * 1440 + ret_min
    return cur_abs - exp_abs


def format_teammates_for_kp_prompt(
    teammates: list[dict[str, Any]],
    *,
    is_chargen: bool = False,
    current_day: int | None = None,
    current_clock_minutes: int | None = None,
) -> str:
    """Compact block injected into KP turn context ONLY when teammates exist."""
    if not teammates:
        return ""
    lines = ["【玩家同行虚拟队友（副调查员卡 · 站玩家阵营）】"]
    has_unmet = False
    has_dispatched_early = False
    has_dispatched_overdue = False
    for raw_tm in teammates:
        tm = normalize_teammate(raw_tm)
        v = tm.get("vitals") or {}
        top_sk = sorted(
            [s for s in (tm.get("skills") or []) if isinstance(s, dict)],
            key=lambda x: int(x.get("value", 0) or 0),
            reverse=True,
        )[:5]
        sk_str = "/".join(f"{s['name']}{s['value']}" for s in top_sk)
        st = str(tm.get("status") or "following")
        if st == "unmet":
            has_unmet = True
            st_label = "尚未会合（陌生人队友，待开场/第一幕自然碰面结伴）"
        elif st == "dispatched":
            dt = tm.get("dispatchedTask") or {}
            exp_ret = str(dt.get("expectedReturn") or "").strip()
            delta = _compute_errand_delta_minutes(dt, current_day, current_clock_minutes)
            time_note = ""
            if exp_ret:
                time_note = f"｜预计汇合：{exp_ret}"
            if delta is not None:
                if delta < 0:
                    has_dispatched_early = True
                    time_note += f"｜距预计完成还剩约 {-delta} 分钟"
                elif delta == 0:
                    has_dispatched_overdue = True
                    time_note += "｜⏰ 已到预计汇合时间"
                else:
                    has_dispatched_overdue = True
                    time_note += f"｜⏰ 已超预计汇合时间 +{delta} 分钟"
            st_label = f"外派中（前往：{dt.get('destination', '未知')}｜任务：{dt.get('goal', '')}{time_note}）"
        elif st == "incapacitated":
            st_label = "失去行动能力/重伤"
        else:
            st_label = "同行中"
        id_parts = [f"{k}:{val}" for k, val in (tm.get("rulesetIdentity") or {}).items() if val]
        id_str = f"（{' / '.join(id_parts)}）" if id_parts else ""
        rel_str = tm.get("relationshipLabel") or "旧识/搭档"
        hook_str = f"｜入局契机：{tm['entryHook']}" if tm.get("entryHook") else ""
        directive_str = (
            f"\n    * 【玩家刚刚下达的待执行战术指令】：{tm['pendingDirective']}"
            if tm.get("pendingDirective")
            else ""
        )
        lines.append(
            f"- id=`{tm['id']}` | {tm['name']}{id_str}（{tm.get('occupation', '搭档')} · 关系：{rel_str}）| 状态：{st_label} | "
            f"HP {v.get('hp')}/{v.get('hpMax')} SAN {v.get('san')}/{v.get('sanMax')} MP {v.get('mp')}/{v.get('mpMax')} 幸运 {v.get('luck')} | "
            f"擅长：{sk_str} | 性格：{tm.get('personality', '')}{hook_str}{directive_str}"
        )

    if is_chargen:
        lines.append(
            "- 车卡期协商守则：若玩家希望将上述队友改得更契合当前剧本世界观（改姓名、职业、世界观专属身份字段、与主角的关系/陌生人契机、性格、背景、装备，或在总点数守恒前提下微调技能），直接调用 `customize_teammate` 落盘，无需重新开卡。"
        )
    else:
        if has_unmet:
            lines.append(
                "- 陌生人队友汇合守则：对标记为 `unmet`（尚未会合）的队友，请按其入局契机在开场或第一幕安排自然碰面；一旦双方正式搭上话并结伴同行，立刻调用 `set_teammate_status(teammate_id=..., status='following')` 解锁其协同行动权限。"
            )
        if has_dispatched_overdue:
            lines.append(
                "- ⏰ 外派到点/超时提醒：已有外派搭档到达或超过预计汇合时间。请视当前场景与搭档性格自然处理（如其办完事主动寻来敲门、在门外/约定处久候，或玩家耽搁过久时先留字条/自行推进下一步），并在其归队汇报或碰面时务必调用 `resolve_teammate_errand` 按真实技能多步掷骰结算，不可口胡结果。"
            )
        if has_dispatched_early:
            lines.append(
                "- ⏳ 外派早到/中途碰面守则：尚有未到预计完成时间的外派搭档。若玩家提前赶到外派地点，说明搭档大概率仍在办事中途——可自然演出玩家撞见其中途进度（按已完成环节调用 `resolve_teammate_errand` 提前收束，或顺势让玩家直接介入后半段）；若玩家提前抵达约定汇合点而搭档未归，则如实说明尚需等待片刻（可由玩家选择等候推进时间或先办他事）。"
            )
        lines.append(
            "- 协同与自主唤醒守则：平时常规回合不必每轮替队友长篇抢戏（0 额外开销）；仅在以下 3 种时机调用 `consult_virtual_teammate(teammate_id, trigger_reason, scene_cue)` 唤醒同行队友自主临场决策台词与动作（每回合最多 1 次）：① 玩家在主剧情里明确把球传给队友（如指了指队友让他开口交涉/由他处理/问他意见）；② 在场 NPC 明确直接点名向队友发问或施压；③ 主调查员重伤/失能/疯狂发作需队友救场。唤醒后系统会自动在右侧插入队友发言气泡，你只需顺势演出 NPC 反应，若队友尝试了需检定的交涉/技能动作，调用 `request_player_roll` 时务必传入 `default_teammate_id='<队友id>'` 由玩家掷骰确认。若玩家安排其分头外派，调 `dispatch_teammate_errand` 与 `resolve_teammate_errand` 多步实骰推演；状态变化用 `update_teammate_vitals` 同步。"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 0-Token Local Clue / Notes / History Recall Engine
# ---------------------------------------------------------------------------

_CJK_STOPWORDS = {
    "我们", "你们", "他们", "这个", "那个", "一下", "可以", "什么", "怎么", "为什么",
    "如果", "但是", "还是", "觉得", "现在", "刚才", "待会", "一起", "过去", "看看",
    "问题", "办法", "打算", "直接", "一下", "或者", "没有", "已经", "就是", "不要",
    "知道", "应该", "可能", "需要", "帮忙", "问问", "说说", "聊聊", "交涉", "说服",
}


def _extract_search_terms(text: str) -> set[str]:
    """Extract CJK 2-4 char n-grams and Latin/numeric tokens for 0-token local keyword recall."""
    raw = str(text or "").strip()
    if not raw:
        return set()
    terms: set[str] = set()
    # Latin words & numbers (e.g., "916", "ICU", "0802", "Dr.Smith")
    for tok in re.findall(r"[A-Za-z0-9_]{2,20}", raw):
        terms.add(tok.lower())
    # CJK segments -> 2-grams and 3-grams
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", raw):
        n = len(seg)
        if n <= 4:
            if seg not in _CJK_STOPWORDS:
                terms.add(seg)
        for i in range(n - 1):
            bg = seg[i : i + 2]
            if bg not in _CJK_STOPWORDS:
                terms.add(bg)
        for i in range(n - 2):
            tg = seg[i : i + 3]
            if tg not in _CJK_STOPWORDS:
                terms.add(tg)
    return terms


def _score_text_overlap(text: str, query_terms: set[str], boost_entities: set[str]) -> float:
    if not text or not query_terms:
        return 0.0
    low = text.lower()
    score = 0.0
    for ent in boost_entities:
        if ent and len(ent) >= 2 and ent.lower() in low:
            score += 4.0
    hits = 0
    for term in query_terms:
        if term in low:
            hits += 1
            score += 2.0 if len(term) >= 3 else 1.0
    if hits == 0 and score == 0.0:
        return 0.0
    # Slight length normalization to favor focused clue chunks
    return score / (1.0 + math.log1p(max(1, len(text)) / 400.0))


def _is_seq_visible_to_teammate(tm: dict[str, Any], seq: int) -> bool:
    """Enforce Layer-3 perspective boundaries (`unmet` and `dispatchedWindows`)."""
    st = str(tm.get("status") or "following")
    if st == "unmet":
        return False
    met_seq = tm.get("metAtSeq")
    if isinstance(met_seq, int) and met_seq > 0 and seq < met_seq:
        return False
    for win in tm.get("dispatchedWindows") or []:
        if isinstance(win, dict):
            s0 = int(win.get("startSeq") or 0)
            s1 = win.get("endSeq")
            if s0 > 0 and seq > s0 and (s1 is None or seq < int(s1)):
                return False
    cur_disp = tm.get("dispatchedSinceSeq")
    if st == "dispatched" and isinstance(cur_disp, int) and cur_disp > 0 and seq > cur_disp:
        return False
    return True


def _format_public_ic_entry(entry: dict[str, Any], max_len: int = 240) -> str | None:
    et = entry.get("type")
    if et == "player_action":
        txt = str(entry.get("content") or "").strip()
        return f"主调查员：{txt[:max_len]}" if txt else None
    if et == "kp_narration":
        txt = str(entry.get("content") or "").strip()
        # Strip any accidental leaked thought tags just in case
        txt = re.sub(r"<thought>.*?</thought>", "", txt, flags=re.DOTALL | re.IGNORECASE).strip()
        return f"现场：{txt[:max_len]}" if txt else None
    if et == "npc_speech":
        name = str(entry.get("npcName") or "人物").strip()
        dlg = str(entry.get("dialogue") or "").strip()
        return f"{name}：「{dlg[:max_len]}」" if dlg else None
    if et == "teammate_speech":
        tname = str(entry.get("teammateName") or "同行队友").strip()
        act = str(entry.get("action") or "").strip()
        dlg = str(entry.get("dialogue") or "").strip()
        body = f"（{act}）「{dlg[:max_len]}」" if act and dlg else (f"「{dlg[:max_len]}」" if dlg else act[:max_len])
        return f"队友 {tname}：{body}" if body else None
    if et == "teammate_errand_report":
        tname = str(entry.get("teammateName") or "队友").strip()
        summ = str(entry.get("summary") or "").strip()
        return f"分头归队简报（{tname}）：{summ[:max_len]}" if summ else None
    if et == "dice_card" and entry.get("status") == "resolved":
        req = entry.get("request") or {}
        if req.get("secret"):
            return None
        rec = entry.get("resolvedRecord") or {}
        if rec.get("summary"):
            return f"公开检定：{str(rec['summary'])[:140]}"
    if et == "act_divider":
        title = str(entry.get("title") or "").strip()
        return f"--- {title} ---" if title else None
    return None


def _extract_handout_full_text(h: dict[str, Any]) -> str:
    """Extract all readable public text from a Keeper Desk handout (paragraphs, ledger rows, marginalia, summary)."""
    parts: list[str] = []
    summ = str(h.get("summary") or "").strip()
    if summ:
        parts.append(summ)
    content = str(h.get("content") or "").strip()
    if content and content != summ:
        parts.append(content)
    paras = h.get("paragraphs")
    if isinstance(paras, list) and paras:
        para_txt = "\n".join(str(p).strip() for p in paras if str(p).strip())
        if para_txt:
            parts.append(para_txt)
    marg = str(h.get("marginalia") or "").strip()
    if marg:
        parts.append(f"批注：{marg}")
    ledger = h.get("ledger")
    if isinstance(ledger, dict):
        cols = [str(c) for c in (ledger.get("columns") or [])]
        rows = ledger.get("rows") or []
        if cols:
            parts.append("表格列：" + " | ".join(cols))
        for r in rows[:20]:
            if isinstance(r, dict):
                cells = [str(c) for c in (r.get("cells") or [])]
                note = str(r.get("note") or "").strip()
                row_txt = " | ".join(cells) + (f" ({note})" if note else "")
                if row_txt.strip():
                    parts.append(row_txt)
    return "\n".join(parts).strip()


def recall_relevant_clues_and_notes(
    *,
    query_text: str,
    meta: dict[str, Any],
    handouts: list[dict[str, Any]],
    public_npcs: list[dict[str, Any]],
    investigator_notes: str,
    earlier_visible_ic: list[str],
    attached_handout_ids: list[str] | None = None,
    max_auto_items: int = 3,
) -> str:
    """0-token local keyword recall across ALL public handouts, player notes, and earlier visible IC turns."""
    attached_set = {str(h) for h in (attached_handout_ids or []) if str(h).strip()}
    boost_entities: set[str] = set()
    loc = str(meta.get("location") or "").strip()
    if loc and loc != "待定":
        boost_entities.add(loc)
    for npc in public_npcs:
        pname = str(npc.get("publicName") or npc.get("name") or "").strip()
        if pname:
            boost_entities.add(pname)

    query_blob = " ".join([query_text, loc] + sorted(boost_entities))
    query_terms = _extract_search_terms(query_blob)

    blocks: list[str] = []
    included_handout_ids: set[str] = set()

    # 1) Explicitly attached handouts always get full text priority
    for h in handouts:
        hid = str(h.get("id") or "")
        if hid and hid in attached_set:
            included_handout_ids.add(hid)
            body = _extract_handout_full_text(h)
            blocks.append(f"【玩家指定附带卷宗 · 《{h.get('title', '卷宗')}》】\n{body[:1600]}")

    # 2) Score remaining handouts, note sections, and earlier visible IC lines
    candidates: list[tuple[float, str]] = []
    for h in handouts:
        hid = str(h.get("id") or "")
        if hid in included_handout_ids:
            continue
        title = str(h.get("title") or "").strip()
        body = _extract_handout_full_text(h)
        if not body:
            continue
        sc = _score_text_overlap(f"{title}\n{body}", query_terms, boost_entities)
        if sc >= 2.0:
            candidates.append((sc + 0.5, f"【自动召回旧卷宗 · 《{title}》】\n{body[:1100]}"))

    # Split investigator_notes into paragraphs / heading sections if long
    if investigator_notes and len(investigator_notes.strip()) > 3000:
        sections = re.split(r"\n(?=#{1,3}\s|\n)", investigator_notes.strip())
        for sec in sections:
            sec_clean = sec.strip()
            if len(sec_clean) < 16:
                continue
            sc = _score_text_overlap(sec_clean, query_terms, boost_entities)
            if sc >= 2.0:
                candidates.append((sc + 0.3, f"【自动召回调查员笔记段落】\n{sec_clean[:900]}"))

    # Earlier visible IC lines outside the recent sliding window
    for idx, line in enumerate(earlier_visible_ic):
        sc = _score_text_overlap(line, query_terms, boost_entities)
        if sc >= 3.0:
            candidates.append((sc, f"【早期公开经过召回】{line[:320]}"))

    candidates.sort(key=lambda x: x[0], reverse=True)
    for _, blk in candidates[:max_auto_items]:
        blocks.append(blk)

    return "\n\n".join(blocks)


def build_five_layer_teammate_prompt(
    *,
    target_teammates: list[dict[str, Any]],
    all_teammates: list[dict[str, Any]],
    meta: dict[str, Any],
    handouts: list[dict[str, Any]],
    public_npcs: list[dict[str, Any]],
    stream_with_seq: list[tuple[int, dict[str, Any]]],
    ooc_messages: list[dict[str, Any]],
    investigator_notes: str = "",
    user_question: str = "",
    attached_handout_ids: list[str] | None = None,
    mode: str = "discuss",
) -> str:
    """Build the complete 5-layer strictly dark-vault-free teammate OOC prompt."""
    targets = [normalize_teammate(t) for t in target_teammates]
    all_tms = [normalize_teammate(t) for t in all_teammates]
    all_unmet = all(t.get("status") == "unmet" for t in targets)

    # ---- LAYER 1: Own Profile, Skills, Status & Party Roster ----
    l1_lines: list[str] = []
    for tm in targets:
        v = tm.get("vitals") or {}
        sk_list = sorted(
            [s for s in (tm.get("skills") or []) if isinstance(s, dict)],
            key=lambda x: int(x.get("value", 0) or 0),
            reverse=True,
        )
        sk_str = "、".join(f"{s['name']}({s['value']})" for s in sk_list[:10]) or "基础调查技能"
        gear_str = "、".join(tm.get("gear") or []) or "常规随身物品"
        id_parts = [f"{k}:{val}" for k, val in (tm.get("rulesetIdentity") or {}).items() if val]
        id_str = f"｜身份特征：{' / '.join(id_parts)}" if id_parts else ""
        st_map = {
            "unmet": "尚未与主调查员会合（陌生人，当前仅限桌下 PL 视角商量，切勿假设已亲眼见过主角独处时的现场）",
            "following": "正在主调查员身旁同行",
            "dispatched": f"分头外派中（任务：{(tm.get('dispatchedTask') or {}).get('goal', '外勤核查')}）",
            "incapacitated": "受伤/失去行动能力",
        }
        l1_lines.append(
            f"- id=`{tm['id']}` | 姓名：【{tm['name']}】｜职业：{tm.get('occupation', '调查员')}{id_str}\n"
            f"  关系：{tm.get('relationshipLabel')}（入局契机：{tm.get('entryHook') or '同行调查'}）｜当前状态：{st_map.get(tm['status'], '同行中')}\n"
            f"  状态值：HP {v.get('hp')}/{v.get('hpMax')}｜SAN {v.get('san')}/{v.get('sanMax')}｜MP {v.get('mp')}/{v.get('mpMax')}｜幸运 {v.get('luck')}\n"
            f"  性格与口吻：{tm.get('personality', '')}\n"
            f"  核心技能：{sk_str}\n"
            f"  随身物品：{gear_str}"
        )
    other_tms = [t for t in all_tms if t["id"] not in {x["id"] for x in targets}]
    for ot in other_tms:
        ot_top = sorted(
            [s for s in (ot.get("skills") or []) if isinstance(s, dict)],
            key=lambda x: int(x.get("value", 0) or 0),
            reverse=True,
        )[:4]
        ot_sk_str = "/".join(f"{s['name']}{s['value']}" for s in ot_top)
        l1_lines.append(
            f"- （另一位同行队友参考）{ot['name']}（{ot.get('occupation', '')} · {ot.get('status')}），擅长：{ot_sk_str}"
        )
    layer1 = "\n".join(l1_lines)

    # ---- LAYER 2: Full Public Clue Index, Revealed NPCs & Player Notes (Blind!) ----
    if all_unmet:
        layer2 = (
            f"舞台：{meta.get('title', '')} · {meta.get('era', '')} · {meta.get('location', '')}\n"
            "（你作为陌生人队友尚未在剧情中与主调查员正式会合，暂时看不到对方已拿到的卷宗与个人手记；你可以基于桌下玩家（PL）视角，讨论开场怎么自然碰面、你擅长哪些技能可互补。）"
        )
    else:
        handout_index = [
            f"- 《{h.get('title', '')}》：{str(h.get('summary') or h.get('content') or '')[:110].replace(chr(10), ' ')}"
            for h in handouts
            if isinstance(h, dict) and h.get("title")
        ]
        npc_index = [
            f"- {n.get('publicName') or n.get('name')}（{n.get('publicRole') or '相关人物'}｜{'在场' if n.get('presence') == 'present' else '不在场'}）"
            for n in public_npcs
            if isinstance(n, dict) and (n.get("publicName") or n.get("name"))
        ]
        notes_clean = str(investigator_notes or "").strip()
        if not notes_clean:
            notes_block = "（主调查员暂未记录额外笔记）"
        elif len(notes_clean) <= 3000:
            notes_block = notes_clean
        else:
            # Keep full headings/bullet outline + tail; matching paragraphs are recalled below
            outline_lines = [
                ln.strip()
                for ln in notes_clean.splitlines()
                if ln.strip().startswith(("#", "-", "*", "•", "1.", "2.", "3."))
            ]
            outline_txt = "\n".join(outline_lines[:40])
            notes_block = f"{outline_txt}\n\n[笔记最新片段]\n{notes_clean[-1200:]}"

        layer2 = (
            f"当前舞台：{meta.get('title', '')} · {meta.get('era', '')} · 地点：{meta.get('location', '')} · 时间：{meta.get('inGameTime', '')}\n\n"
            f"【全量已发现卷宗索引（共 {len(handout_index)} 份）】\n"
            + ("\n".join(handout_index) if handout_index else "（暂无公开卷宗）")
            + "\n\n【已接触人物（仅公开身份）】\n"
            + ("\n".join(npc_index) if npc_index else "（暂无已登记人物）")
            + f"\n\n【主调查员共享笔记（investigator_notes.md）】\n{notes_block}"
        )

    # ---- LAYER 3: Main IC Public History (Sliding Window + Perspective Boundaries) ----
    visible_lines: list[str] = []
    if not all_unmet:
        for seq, entry in stream_with_seq:
            # Visible if ANY target teammate could witness it
            if any(_is_seq_visible_to_teammate(t, seq) for t in targets):
                formatted = _format_public_ic_entry(entry)
                if formatted:
                    visible_lines.append(formatted)

    earlier_ic = visible_lines[:-16] if len(visible_lines) > 16 else []
    recent_ic = visible_lines[-16:]

    # Build compact earlier milestone digest from act dividers / dice / errands
    earlier_milestones = [
        ln for ln in earlier_ic
        if ln.startswith(("---", "分头归队简报", "公开检定"))
    ][-10:]
    if all_unmet:
        layer3 = "（你尚未与主调查员在主线汇合，不读取对方独处时的主对话流。）"
    else:
        parts3: list[str] = []
        if earlier_milestones:
            parts3.append("【更早阶段关键进展】\n" + "\n".join(earlier_milestones))
        parts3.append(
            "【最近公开现场经过】\n"
            + ("\n".join(recent_ic) if recent_ic else "（刚开始行动，尚无更多公开经过）")
        )
        if any(t.get("dispatchedWindows") or t.get("status") == "dispatched" for t in targets):
            parts3.append("（视角提醒：你分头外派期间主调查员单独经历的画面你并未亲眼看见，除非对方在对话或 OOC 中告知你。）")
        layer3 = "\n\n".join(parts3)

    # ---- LAYER 4: Dedicated OOC Channel Memory ----
    older_ooc = ooc_messages[:-14] if len(ooc_messages) > 14 else []
    recent_ooc = ooc_messages[-14:]
    older_directives = [
        f"- {m.get('content', '')[:100]}"
        for m in older_ooc
        if m.get("actionKind") in ("directive", "proposal") or m.get("executed")
    ][-6:]
    recent_ooc_lines: list[str] = []
    for m in recent_ooc:
        who = "主调查员(OOC)" if m.get("role") == "user" else f"{m.get('senderName') or '队友'}(OOC)"
        tag = "[已执行]" if m.get("executed") else ("[指令]" if m.get("actionKind") == "directive" else "")
        recent_ooc_lines.append(f"{who}{tag}：{str(m.get('content') or '')[:220]}")
    ooc_parts: list[str] = []
    if older_directives:
        ooc_parts.append("【更早 OOC 约定与已执行方案】\n" + "\n".join(older_directives))
    if recent_ooc_lines:
        ooc_parts.append("【最近 OOC 桌下讨论】\n" + "\n".join(recent_ooc_lines))
    layer4 = "\n\n".join(ooc_parts) if ooc_parts else "（这是你们第一次在 OOC 栏沟通）"

    # ---- LAYER 5: Personal Memory Notes (Auto-logged Experiences) ----
    l5_lines: list[str] = []
    for tm in targets:
        mnotes = tm.get("memoryNotes") or []
        if mnotes:
            l5_lines.append(f"【{tm['name']} 的亲历记忆】")
            for mn in mnotes[-8:]:
                ts = f"[{mn['time']}] " if mn.get("time") else ""
                l5_lines.append(f"- {ts}{mn.get('text', '')}")
    layer5 = "\n".join(l5_lines) if l5_lines else "（尚无独立亲历事件记录）"

    # ---- 0-Token Local Keyword Recall for Old Clues & Notes ----
    recall_block = ""
    if not all_unmet:
        recall_block = recall_relevant_clues_and_notes(
            query_text=user_question,
            meta=meta,
            handouts=handouts,
            public_npcs=public_npcs,
            investigator_notes=investigator_notes,
            earlier_visible_ic=earlier_ic,
            attached_handout_ids=attached_handout_ids,
        )

    q_line = user_question.strip() or "结合目前掌握的卷宗、笔记和现场情况，说说你的判断，或者如果由你来出面处理眼前的事，你打算怎么做？"
    style_hint = str(meta.get("dialogueStyle") or "自然流畅的日常口语")
    target_ids_hint = ", ".join(f'`{t["id"]}` ({t["name"]})' for t in targets)

    prompt_sections = [
        "你正在桌面跑团的【队友 OOC 桌下讨论频道】中扮演以下盲态同行队友（不是 KP，绝不知晓模组真相/暗库黑幕）：",
        f"=== 第一层：自身档案与状态 ===\n{layer1}",
        f"=== 第二层：全量公开卷宗索引、已接触人物与主调查员笔记 ===\n{layer2}",
        f"=== 第三层：主对话栏公开经过（已按视角裁剪） ===\n{layer3}",
        f"=== 第四层：OOC 桌下频道历史记忆 ===\n{layer4}",
        f"=== 第五层：队友个人经历小本本 ===\n{layer5}",
    ]
    if recall_block:
        prompt_sections.append(f"=== 自动召回：与当前话题/对象高度相关的历史卷宗与笔记全文 ===\n{recall_block}")

    prompt_sections.append(
        f"主调查员此刻在 OOC 栏对你们说：{q_line}\n\n"
        f"语境风格：{style_hint}\n"
        f"本次需要回复的队友：{target_ids_hint}\n\n"
        "请严格输出一个合法 JSON 对象（不要额外 markdown 解释），格式如下：\n"
        '{\n'
        '  "replies": [\n'
        '    {\n'
        '      "teammateId": "队友id",\n'
        '      "reply": "2~4句贴合性格的第一人称口语回复（约60~160字），可引用上面召回的具体卷宗/笔记细节作为依据；如果涉及面对面交涉或查证，说出你具体打算怎么开口/切入，并反问主调查员这样行不行。",\n'
        '      "actionProposal": "（可选！仅当你提出了具体可立即由你出面执行的主线动作/面对面交涉方案且当前状态为同行中时填写，用1句客观清晰的第三人称执行摘要描述：例如『由方致远以同行记者身份上前套问前台昨晚916病房值班记录，并借病历时间差施压，暂不提议员姓名』；若只是纯讨论/分析或尚未会合则留空字符串）"\n'
        '    }\n'
        '  ]\n'
        '}\n'
        "铁律：\n"
        "1. 严格基于上面 5 层公开信息盲态推理，严禁编造未出现的事实，更不要替主调查员擅自执行主线行动；\n"
        "2. 如有 2 位队友同时回复，两人观点可以互补甚至轻轻接对方一句茬，但每人都保持短小精悍。"
    )
    return "\n\n".join(prompt_sections)


def parse_ooc_teammate_replies(
    raw_text: str,
    target_teammates: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Parse structured JSON replies from blind OOC LLM output, with rock-solid plain-text fallback."""
    targets = [normalize_teammate(t) for t in target_teammates]
    by_id = {t["id"]: t for t in targets}
    by_name = {t["name"]: t for t in targets}

    cleaned = str(raw_text or "").strip()
    # Strip markdown code fences if present
    m_fence = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", cleaned, re.IGNORECASE)
    json_candidate = m_fence.group(1) if m_fence else cleaned
    if not m_fence:
        s_idx = cleaned.find("{")
        e_idx = cleaned.rfind("}")
        if s_idx != -1 and e_idx > s_idx:
            json_candidate = cleaned[s_idx : e_idx + 1]

    parsed_items: list[dict[str, str]] = []
    try:
        data = json.loads(json_candidate)
        raw_list = data.get("replies") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        if isinstance(raw_list, list):
            for item in raw_list:
                if not isinstance(item, dict):
                    continue
                tid = str(item.get("teammateId") or item.get("id") or "").strip()
                tname = str(item.get("name") or item.get("teammateName") or "").strip()
                tm = by_id.get(tid) or by_name.get(tname) or (targets[0] if len(targets) == 1 else None)
                if not tm:
                    continue
                rep = str(item.get("reply") or item.get("content") or "").strip()
                if not rep:
                    continue
                prop = str(item.get("actionProposal") or "").strip()
                if tm.get("status") != "following":
                    prop = ""
                parsed_items.append(
                    {
                        "teammateId": tm["id"],
                        "reply": rep[:600],
                        "actionProposal": prop[:260],
                    }
                )
    except Exception:
        pass

    if parsed_items:
        return parsed_items

    # Graceful plain-text fallback
    fallback_text = re.sub(r"^```[a-z]*\s*|\s*```$", "", cleaned, flags=re.IGNORECASE).strip()
    if not fallback_text:
        fallback_text = "我觉得先稳一手，看看手里记下的线索再决定怎么开口。"
    tm0 = targets[0]
    return [
        {
            "teammateId": tm0["id"],
            "reply": fallback_text[:600],
            "actionProposal": "",
        }
    ]


def build_ic_wake_teammate_prompt(
    *,
    teammate: dict[str, Any],
    all_teammates: list[dict[str, Any]],
    meta: dict[str, Any],
    handouts: list[dict[str, Any]],
    public_npcs: list[dict[str, Any]],
    stream_with_seq: list[tuple[int, dict[str, Any]]],
    ooc_messages: list[dict[str, Any]],
    investigator_notes: str = "",
    trigger_reason: str = "",
    scene_cue: str = "",
) -> str:
    """Build a strictly dark-vault-free 5-layer prompt when KP wakes a virtual teammate to act & speak in-character."""
    tm = normalize_teammate(teammate)
    query_for_recall = f"{trigger_reason} {scene_cue}".strip()
    base_ooc_prompt = build_five_layer_teammate_prompt(
        target_teammates=[tm],
        all_teammates=all_teammates,
        meta=meta,
        handouts=handouts,
        public_npcs=public_npcs,
        stream_with_seq=stream_with_seq,
        ooc_messages=ooc_messages,
        investigator_notes=investigator_notes,
        user_question=query_for_recall,
        attached_handout_ids=[],
        mode="ic_wake",
    )
    # Replace the OOC footer with a crisp IC live-decision instruction while preserving ALL 5 memory layers + recall
    marker = "主调查员此刻在 OOC 栏对你们说："
    idx = base_ooc_prompt.rfind(marker)
    memory_prefix = base_ooc_prompt[:idx].rstrip() if idx != -1 else base_ooc_prompt
    style_hint = str(meta.get("dialogueStyle") or "自然流畅的日常口语")

    return (
        f"{memory_prefix}\n\n"
        "=== 现场实时唤醒（主剧情 IC 接戏） ===\n"
        f"- 唤醒缘由：{trigger_reason.strip() or '主调查员示意你上前接话或处理眼前状况'}\n"
        f"- 眼前客观实况：{scene_cue.strip() or '你正站在主调查员身旁面对眼前局势'}\n"
        f"- 语境与口吻要求：{style_hint}\n\n"
        f"现在轮到你（【{tm['name']}】）当场自主开口并决定你的即时小动作！请严格输出一个合法 JSON 对象（不要额外 markdown 说明）：\n"
        "{\n"
        '  "action": "一句简短克制的神态或动作描写（10~28字，如：往前迈半步，笑着递上名片；不需要动作可留空）",\n'
        '  "dialogue": "2~4句贴合你性格、职业、已知公开线索及 OOC 约定的第一人称临场台词（50~150字）；若你们在 OOC 栏约定过话术或禁忌（如别提某人名字），务必严格遵守！",\n'
        '  "intendedSkill": "（可选）若你的行动明显涉及需要检定的交涉/技能尝试，填最贴切的一个技能名（如 话术 / 说服 / 魅惑 / 恐吓 / 医学 / 急救 / 侦查 / 锁匠 / 斗殴）；纯日常应答无需检定则留空字符串",\n'
        '  "intendedGoal": "（可选）1句话说明你这步动作想达成的客观意图，方便 KP 裁定与发检定卡"\n'
        "}\n"
        "铁律：\n"
        "1. 严格盲态扮演，只能基于上面 5 层公开信息、主调查员笔记、OOC 约定和召回的旧卷宗发挥，绝不编造未出现事实；\n"
        "2. 只演你自己的动作和台词，绝不替 NPC 写反应，也绝不声称检定已经成功；\n"
        "3. 克制稳重，严禁未经主调查员同意擅自做出不可逆的激进行为（如无故致命攻击、毁坏关键证据或背刺队友），遇高风险抉择先口头提醒或征询主调查员。"
    )


def parse_ic_wake_teammate_reply(raw_text: str) -> dict[str, str]:
    """Parse structured IC wake JSON from blind teammate response, with clean plain-text fallback."""
    cleaned = str(raw_text or "").strip()
    m_fence = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", cleaned, re.IGNORECASE)
    json_candidate = m_fence.group(1) if m_fence else cleaned
    if not m_fence:
        s_idx = cleaned.find("{")
        e_idx = cleaned.rfind("}")
        if s_idx != -1 and e_idx > s_idx:
            json_candidate = cleaned[s_idx : e_idx + 1]
    try:
        data = json.loads(json_candidate)
        if isinstance(data, dict):
            dlg = str(data.get("dialogue") or data.get("reply") or data.get("content") or "").strip()
            act = str(data.get("action") or "").strip()
            sk = str(data.get("intendedSkill") or data.get("intended_skill") or "").strip()
            goal = str(data.get("intendedGoal") or data.get("intended_goal") or "").strip()
            if dlg or act:
                return {
                    "action": act[:120],
                    "dialogue": dlg[:600],
                    "intendedSkill": sk[:40],
                    "intendedGoal": goal[:180],
                }
    except Exception:
        pass

    fallback = re.sub(r"^```[a-z]*\s*|\s*```$", "", cleaned, flags=re.IGNORECASE).strip()
    return {
        "action": "",
        "dialogue": (fallback or "我先替你把话接过来，看看对方怎么解释。")[:600],
        "intendedSkill": "",
        "intendedGoal": "",
    }


def build_blind_teammate_advice_prompt(
    teammate: dict[str, Any],
    meta: dict[str, Any],
    handouts: list[dict[str, Any]],
    stream_entries: list[dict[str, Any]],
    question: str = "",
) -> str:
    """Backward-compatible wrapper around the 5-layer builder for legacy `/ask` callers."""
    stream_with_seq = [(idx + 1, e) for idx, e in enumerate(stream_entries)]
    return build_five_layer_teammate_prompt(
        target_teammates=[teammate],
        all_teammates=[teammate],
        meta=meta,
        handouts=handouts,
        public_npcs=[],
        stream_with_seq=stream_with_seq,
        ooc_messages=[],
        investigator_notes="",
        user_question=question,
    )
