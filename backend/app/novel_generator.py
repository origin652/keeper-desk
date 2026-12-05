"""Post-campaign literary novel compiler & Markdown storage for archived CoC 7e campaigns.

Strictly gated behind `status == "archived"` at the API layer so dark-vault secrets and
Core NPC hidden diaries can never spoil an ongoing campaign.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from mcp_server.db import CampaignDB

POV_LABELS: dict[str, str] = {
    "investigator_first": "调查员第一人称手记",
    "investigator_third": "第三人称限知（紧随调查员）",
    "omniscient": "全知多视角群像",
    "npc": "核心人物视角",
    "custom": "自定义视角",
}


def _trim(text: str, limit: int) -> str:
    s = str(text or "").strip()
    if len(s) <= limit:
        return s
    return s[: max(0, limit - 1)].rstrip() + "…"


def _safe_slug(text: str, fallback: str = "novel") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f\s]+', "_", str(text or "").strip())
    cleaned = cleaned.strip("._")[:40]
    return cleaned or fallback


def _count_cjk_and_words(markdown: str) -> int:
    cjk = len(re.findall(r"[\u4e00-\u9fff]", markdown))
    latin_words = len(re.findall(r"[A-Za-z0-9]+", markdown))
    return cjk + latin_words


def _format_chronicle(
    entries: list[dict[str, Any]],
    max_total_chars: int = 28000,
) -> str:
    """Distill the full campaign stream into a rich, faithful narrative chronicle."""
    lines: list[str] = []
    for e in entries:
        t = e.get("type")
        ts = str(e.get("timestamp") or "").strip()
        if t == "act_divider":
            label = str(e.get("label") or "").strip()
            title = str(e.get("title") or "").strip()
            loc = str(e.get("location") or "").strip()
            meta = " · ".join(p for p in (ts, loc) if p)
            lines.append(f"\n=== {label}：{title}（{meta}） ===")
        elif t == "player_action":
            content = str(e.get("content") or "").strip()
            if not content:
                continue
            mm = e.get("madnessMeta") if isinstance(e.get("madnessMeta"), dict) else None
            tag = ""
            if mm:
                tag = f"【疯狂发作·{mm.get('symptomName') or '冲动'}】"
            lines.append(f"[调查员 {ts}]{tag} {content}")
        elif t == "npc_speech":
            name = str(e.get("npcName") or "人物").strip()
            dlg = str(e.get("dialogue") or "").strip()
            cue = str(e.get("kpCue") or "").strip()
            if dlg:
                cue_txt = f"（{cue}）" if cue else ""
                lines.append(f"[{name} {ts}]{cue_txt}「{dlg}」")
        elif t == "kp_narration":
            content = str(e.get("content") or "").strip()
            if content:
                lines.append(f"[场景与叙述 {ts}] {_trim(content, 700)}")
        elif t == "dice_card":
            rec = e.get("record") if isinstance(e.get("record"), dict) else None
            if rec:
                skill = str(rec.get("skillName") or "")
                outcome = str(rec.get("outcome") or rec.get("summary") or "")
                spent = int(rec.get("luckSpent") or 0)
                pushed = bool(rec.get("pushed"))
                extras: list[str] = []
                if pushed:
                    extras.append("孤注一掷")
                if spent > 0:
                    extras.append(f"惊险挽回(烧幸运{spent})")
                extra_s = f"（{'、'.join(extras)}）" if extras else ""
                lines.append(f"[关键事件结果] {skill} → {outcome}{extra_s}")
        elif t == "handout_delivered":
            title = str(e.get("title") or "").strip()
            summary = str(e.get("summary") or "").strip()
            if title:
                lines.append(f"[获得案卷] 《{title}》：{summary}")

    full = "\n".join(lines).strip()
    if len(full) <= max_total_chars:
        return full

    # Preserve opening (~25%), key middle beats (~35%), and climax/ending (~40%)
    head_budget = int(max_total_chars * 0.25)
    tail_budget = int(max_total_chars * 0.40)
    mid_budget = max_total_chars - head_budget - tail_budget
    mid_start = max(head_budget, (len(full) - mid_budget) // 2)
    return (
        full[:head_budget].rstrip()
        + "\n\n……（中段部分过渡过程略）……\n\n"
        + full[mid_start : mid_start + mid_budget].strip()
        + "\n\n……（衔接至后程高潮与结局）……\n\n"
        + full[-tail_budget:].lstrip()
    )


def compile_campaign_novel_dossier(
    db: CampaignDB,
    *,
    include_truth: bool = True,
    focus_npc_id: str = "",
) -> dict[str, Any]:
    """Assemble all campaign materials needed to adapt the playthrough into a novel."""
    meta = db.ensure_legacy_act_backfilled()
    sheet = db.get_kv("investigator_sheet") or {}
    handouts = db.list_handouts()
    entries = db.list_stream_entries()
    acts = meta.get("acts") if isinstance(meta.get("acts"), list) else []

    inv_name = str(sheet.get("name") or meta.get("investigatorName") or "调查员")
    inv_occ = str(sheet.get("occupation") or "")
    inv_age = sheet.get("age") or ""
    vitals = sheet.get("vitals") if isinstance(sheet.get("vitals"), dict) else {}
    backstory_items = [
        f"- {b.get('label', '')}：{b.get('value', '')}"
        for b in (sheet.get("backstory") or [])
        if isinstance(b, dict) and str(b.get("value") or "").strip()
    ]
    gear_items = [str(g).strip() for g in (sheet.get("gear") or []) if str(g).strip()]

    sections: list[str] = [
        f"# 跑团素材档案：{meta.get('title', '未命名调查团')}",
        f"- 时代与舞台：{meta.get('era', '')} · {meta.get('location', '')}",
        f"- 历史背景种子：{meta.get('realEventSeed', '无')}",
        f"- 本局语感基调：{meta.get('dialogueStyle', '贴合所处年代与地域的克制写实风格')}",
        f"- 调查员：{inv_name}（{inv_occ}，{inv_age}岁；结团状态：HP {vitals.get('hp', '?')}/{vitals.get('hpMax', '?')}，SAN {vitals.get('san', '?')}，精神状态：{sheet.get('madnessState', '清醒')}）",
    ]
    if backstory_items:
        sections.append("## 调查员背景\n" + "\n".join(backstory_items))
    if gear_items:
        sections.append("## 调查员关键随身物件\n" + "、".join(gear_items[:20]))

    if acts:
        act_lines = [
            f"- {a.get('label', '')}《{a.get('title', '')}》（{a.get('inGameTime', '')} · {a.get('location', '')}）"
            for a in acts
            if isinstance(a, dict)
        ]
        sections.append("## 本局实际经历的分幕脉络\n" + "\n".join(act_lines))

    if handouts:
        ho_lines = [
            f"- 《{h.get('title', '')}》（{h.get('category', '')}）：{_trim(str(h.get('summary') or ''), 180)}"
            for h in handouts[:20]
        ]
        sections.append("## 调查过程中获得的纸质案卷\n" + "\n".join(ho_lines))

    chronicle = _format_chronicle(entries, max_total_chars=26000)
    sections.append("## 实际跑团实录（按时间顺序）\n" + chronicle)

    focus_npc_info: dict[str, Any] | None = None
    core_npcs = db.list_core_npcs()
    if focus_npc_id:
        focus_npc_info = next(
            (n for n in core_npcs if (n.get("npc_id") or n.get("id")) == focus_npc_id),
            None,
        )

    if include_truth:
        truth_md = str(db.get_kv("truth_archive", "") or "").strip()
        kp_memo = str(db.get_kv("kp_memo", "") or "").strip()
        if truth_md:
            sections.append("## 幕后双层真相档案（仅供参考底色与伏笔呼应）\n" + _trim(truth_md, 4500))
        if kp_memo:
            sections.append("## 守秘人暗仓现状备忘\n" + _trim(kp_memo, 3200))

        if core_npcs:
            npc_blocks: list[str] = []
            for n in core_npcs:
                nid = str(n.get("npc_id") or n.get("id") or "")
                is_focus = bool(focus_npc_id and nid == focus_npc_id)
                mem_limit = 2200 if is_focus else 900
                turn_limit = 10 if is_focus else 4
                block = [
                    f"### {n.get('name', nid)}（{n.get('role', '')}）",
                    f"- 语态与性格：{n.get('voice_profile') or '未详述'}",
                    f"- 个人计划：{n.get('current_plan') or '无'}",
                    f"- 第一人称私密记忆：{_trim(str(n.get('memory_md') or ''), mem_limit)}",
                ]
                turns = db.list_npc_turns(nid, limit=turn_limit)
                if turns:
                    t_lines: list[str] = []
                    for t in turns:
                        raw = _trim(str(t.get("raw_response") or ""), 240 if is_focus else 140)
                        pol = _trim(str(t.get("polished_dialogue") or ""), 180 if is_focus else 120)
                        mode = t.get("mode", "dialogue")
                        ts = t.get("in_game_time", "")
                        t_lines.append(f"  - [{ts} · {mode}] 内心真实想法：{raw}" + (f" ｜ 实际说出口：「{pol}」" if pol else ""))
                    block.append("- 关键内心独白与暗线记录：\n" + "\n".join(t_lines))
                npc_blocks.append("\n".join(block))
            sections.append("## 核心人物幕后档案与内心暗线\n" + "\n\n".join(npc_blocks))

    return {
        "dossierText": "\n\n".join(sections),
        "campaignTitle": str(meta.get("title") or "未命名调查团"),
        "era": str(meta.get("era") or ""),
        "investigatorName": inv_name,
        "acts": acts,
        "focusNpc": focus_npc_info,
    }


def _pov_instruction(
    pov_mode: str,
    investigator_name: str,
    focus_npc: dict[str, Any] | None,
    custom_pov: str,
) -> tuple[str, str]:
    """Return (pov_display_label, detailed_writer_instruction)."""
    if pov_mode == "investigator_first":
        return (
            f"调查员第一人称（{investigator_name}）",
            f"请采用调查员「{investigator_name}」的第一人称回忆录/手记视角（“我”）来撰写全篇，呈现经典克苏鲁文学的克制、沉郁与亲历感；若结合了幕后真相，只能通过事后回望的蛛丝马迹、对方微表情或结局揭晓来自然折射，绝不凭空拥有全知上帝视角。",
        )
    if pov_mode == "investigator_third":
        return (
            f"第三人称限知（紧随{investigator_name}）",
            f"请采用紧随调查员「{investigator_name}」的第三人称限知视角来撰写，像一部冷峻的近代悬疑小说，贴身跟随他的观察、怀疑、实验与抉择，逐步撕开表层世俗隐瞒与底层异象。",
        )
    if pov_mode == "omniscient":
        return (
            "全知多视角群像",
            "请采用全知多视角群像叙事，将调查员的明线调查与各核心人物在暗处的私心、惊恐、隐瞒与暗线行动自然交叉剪辑，让读者既感受到调查员步步逼近真相的紧张，也能看见各方人物的真实内心暗流。",
        )
    if pov_mode == "npc" and focus_npc:
        nname = str(focus_npc.get("name") or "核心人物")
        nrole = str(focus_npc.get("role") or "")
        return (
            f"人物视角（{nname}）",
            f"请以核心人物「{nname}」（{nrole}）为唯一核心视角（第一人称或紧贴其内心的第三人称限知均可，优先贴合其时代身份与语态）来重写整起事件：从 TA 的私密处境、盘算与恐惧出发，描写那位外来调查员「{investigator_name}」如何一步步闯入并撼动了 TA 原本维持的局面。对于 TA 当时不在场的调查员行动，仅通过传闻、书信、撞见的结果或事后得知自然带过。",
        )
    if pov_mode == "custom" and custom_pov.strip():
        return (
            f"自定义视角（{_trim(custom_pov.strip(), 18)}）",
            f"请严格按读者指定的视角与叙事形式撰写：{custom_pov.strip()}",
        )
    return (
        POV_LABELS.get(pov_mode, "第三人称限知"),
        f"请以第三人称限知视角紧随调查员「{investigator_name}」忠实改编本局跑团经历。",
    )


_CRAFT_RULES = """【文学改编硬性准则】
1. 彻底洗去桌游与规则痕迹：全篇严禁出现“检定、掷骰、大成功、大失败、烧幸运、理智值、SAN、HP、KP、守秘人、玩家、车卡、NPC、线索点、支线”等任何游戏术语；把跑团中惊险过关、手滑失误、疯狂发作或灵光一现，全部自然化为人物的生理反应、冷汗、偶然细节与心理震颤。
2. 高度忠于本局真实经历：严格保留玩家实际做出的关键决策、重要实验/对质/交涉、已发生的名场面、人物关系与最终结局，绝不魔改结局或抹杀调查员的高光时刻。
3. 贴合时代肌理与克制文风：使用与本局年代、地域与人物身份高度契合的文学语言；写实白描、细节考据扎实、对超自然异常保持冷峻而不可归约的寒意；禁止现代网感词、禁止报告体项目符号清单、禁止烂俗网文爽点腔。
4. 直接输出干净的 Markdown 小说正文，不要输出任何“好的，我来为您创作”之类的寒暄或解释性前言后语。"""


def build_short_novel_prompt(
    dossier: dict[str, Any],
    *,
    pov_mode: str,
    custom_pov: str = "",
    style_note: str = "",
    include_truth: bool = True,
) -> tuple[str, str]:
    pov_label, pov_inst = _pov_instruction(
        pov_mode,
        dossier["investigatorName"],
        dossier.get("focusNpc"),
        custom_pov,
    )
    truth_line = (
        "你已获得本局完整的幕后真相档案与核心人物暗线记忆，请将其自然化作草蛇灰线的伏笔、潜台词与暗流张力。"
        if include_truth
        else "本次读者选择不引入未揭露的幕后真相，请严格停留在调查员亲眼所见、亲耳所闻的边界内，保留克苏鲁式的未知留白。"
    )
    style_line = f"\n补充文风/侧重要求：{style_note.strip()}" if style_note.strip() else ""
    prompt = (
        "你是一位擅长近代写实悬疑与洛夫克拉夫特式宇宙恐怖的文学作家。请将下面这场已结团的跑团实录改编为一篇独立完整、耐读的**中短篇小说（约 4,000～6,500 字）**。\n\n"
        f"【叙事视角】\n{pov_inst}\n\n"
        f"【真相尺度】\n{truth_line}{style_line}\n\n"
        f"{_CRAFT_RULES}\n\n"
        "【排版格式】\n"
        "第一行请用 `# 书名` 拟定极具文学质感的标题（可沿用或化用本局标题），随后可根据剧情节奏用 `## 小节名` 分 3～5 个自然小节展开，一气呵成写至尾声。\n\n"
        "---\n\n"
        f"{dossier['dossierText']}"
    )
    return pov_label, prompt


def build_chapter_outline_prompt(
    dossier: dict[str, Any],
    *,
    pov_mode: str,
    custom_pov: str = "",
    style_note: str = "",
    include_truth: bool = True,
) -> tuple[str, str]:
    pov_label, pov_inst = _pov_instruction(
        pov_mode,
        dossier["investigatorName"],
        dossier.get("focusNpc"),
        custom_pov,
    )
    truth_line = (
        "已提供完整幕后真相与人物暗线，请在章节安排中合理埋设草蛇灰线的伏笔。"
        if include_truth
        else "仅基于调查员已知经历编排章节，保留未知留白。"
    )
    style_line = f"\n补充文风/侧重要求：{style_note.strip()}" if style_note.strip() else ""
    prompt = (
        "你是一位擅长近代写实悬疑与克苏鲁文学的小说家。现在我们要把下面这场已结团的跑团实录改编为一部**分章中篇小说**。\n"
        "第一步，请先阅读全套素材，拟定一份紧凑扎实的**分章写作提纲（3～6 章，尽量顺应本局实际的分幕与时间阶段，包含结局尾声）**。\n\n"
        f"【叙事视角】\n{pov_inst}\n"
        f"【真相尺度】\n{truth_line}{style_line}\n\n"
        "【输出格式要求】\n"
        "请只输出一个合法 JSON 对象（不要加任何前后说明文字），格式如下：\n"
        '{"bookTitle": "小说书名", "epigraph": "简短一句话题记（可选）", "chapters": [{"index": 1, "title": "章名", "timeframe": "时间地点", "beats": "本章须忠实覆盖的跑团关键事件、名场面与人物暗流（80-150字）"}]}\n\n'
        "---\n\n"
        f"{dossier['dossierText']}"
    )
    return pov_label, prompt


def build_single_chapter_prompt(
    chapter: dict[str, Any],
    total_chapters: int,
    book_title: str,
    *,
    pov_inst: str,
    style_note: str = "",
) -> str:
    idx = int(chapter.get("index") or 1)
    title = str(chapter.get("title") or f"第{idx}章")
    timeframe = str(chapter.get("timeframe") or "")
    beats = str(chapter.get("beats") or "")
    style_line = f"\n补充文风要求：{style_note.strip()}" if style_note.strip() else ""
    ending_hint = (
        "这是全书最终章，请写出沉静而有余韵的尾声收束，与开篇遥相呼应。"
        if idx == total_chapters
        else f"本章后还有后续章节（共 {total_chapters} 章），请在本章结尾留出自然的悬念或转场，切勿提前把后面章节的剧情写完。"
    )
    return (
        f"请紧接着上面的全套素材与提纲，正式撰写《{book_title}》的 **第 {idx}/{total_chapters} 章：《{title}》**（约 2,000～3,200 字）。\n"
        f"- 时间与舞台：{timeframe}\n"
        f"- 本章必写脉络：{beats}\n"
        f"- 叙事视角：{pov_inst}{style_line}\n"
        f"- 节奏衔接：{ending_hint}\n\n"
        f"{_CRAFT_RULES}\n\n"
        f"请直接以 `## 第{idx}章 · {title}` 开头输出本章正文，不要输出任何额外说明。"
    )


def parse_outline_json(raw_text: str, fallback_title: str, acts: list[dict[str, Any]]) -> dict[str, Any]:
    """Robustly parse the JSON outline returned by the writer session, with graceful fallback."""
    txt = str(raw_text or "").strip()
    m = re.search(r"\{[\s\S]*\}", txt)
    if m:
        try:
            obj = json.loads(m.group(0))
            chapters = obj.get("chapters")
            if isinstance(chapters, list) and len(chapters) >= 2:
                cleaned = []
                for i, ch in enumerate(chapters[:6], start=1):
                    if not isinstance(ch, dict):
                        continue
                    cleaned.append(
                        {
                            "index": i,
                            "title": str(ch.get("title") or f"第{i}章").strip(),
                            "timeframe": str(ch.get("timeframe") or "").strip(),
                            "beats": str(ch.get("beats") or "").strip(),
                        }
                    )
                if cleaned:
                    return {
                        "bookTitle": str(obj.get("bookTitle") or fallback_title).strip(),
                        "epigraph": str(obj.get("epigraph") or "").strip(),
                        "chapters": cleaned,
                    }
        except Exception:
            pass

    # Fallback outline derived from campaign acts or a clean 3-chapter arc
    if acts and len(acts) >= 2:
        chs = [
            {
                "index": i,
                "title": str(a.get("title") or f"第{i}幕"),
                "timeframe": str(a.get("inGameTime") or ""),
                "beats": f"忠实展开{a.get('label', '')}《{a.get('title', '')}》期间的全部调查、人物交锋与伏笔。",
            }
            for i, a in enumerate(acts[:6], start=1)
        ]
    else:
        chs = [
            {"index": 1, "title": "入局与初探", "timeframe": "前期", "beats": "调查员抵达现场、结识关键人物并发现第一批反常蛛丝马迹。"},
            {"index": 2, "title": "裂隙与暗流", "timeframe": "中段", "beats": "深入交叉调查、拆穿表层世俗隐瞒并直面难以用常理解释的异象。"},
            {"index": 3, "title": "深渊与余波", "timeframe": "终局与尾声", "beats": "高潮对决、艰难抉择与尘埃落定后的克制尾声。"},
        ]
    return {"bookTitle": fallback_title, "epigraph": "", "chapters": chs}


def extract_markdown_title(markdown: str, fallback: str) -> str:
    for line in str(markdown or "").splitlines():
        s = line.strip()
        if s.startswith("# "):
            return s[2:].strip().strip("《》") or fallback
    return fallback


def save_generated_novel(
    db: CampaignDB,
    campaign_dir: Path,
    *,
    title: str,
    markdown_content: str,
    pov_mode: str,
    pov_label: str,
    length_mode: str,
    include_truth: bool,
    npc_id: str = "",
    npc_name: str = "",
    custom_style: str = "",
    chapter_count: int = 1,
) -> dict[str, Any]:
    """Persist generated novel markdown to `<campaign_dir>/novels/` and record metadata in SQLite."""
    novels_dir = campaign_dir / "novels"
    novels_dir.mkdir(parents=True, exist_ok=True)

    novel_id = f"novel-{uuid.uuid4().hex[:8]}"
    slug = _safe_slug(title, fallback=novel_id)
    file_name = f"{slug}_{novel_id[-4:]}.md"
    file_path = novels_dir / file_name
    clean_md = str(markdown_content or "").strip() + "\n"
    file_path.write_text(clean_md, encoding="utf-8")

    record: dict[str, Any] = {
        "id": novel_id,
        "title": title,
        "fileName": file_name,
        "relativePath": f"novels/{file_name}",
        "povMode": pov_mode,
        "povLabel": pov_label,
        "lengthMode": length_mode,
        "includeTruth": bool(include_truth),
        "npcId": npc_id,
        "npcName": npc_name,
        "customStyle": custom_style,
        "wordCount": _count_cjk_and_words(clean_md),
        "chapterCount": max(1, int(chapter_count)),
        "createdAt": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "createdTs": time.time(),
    }

    existing: list[dict[str, Any]] = list(db.get_kv("generated_novels", []) or [])
    existing.insert(0, record)
    db.set_kv("generated_novels", existing)
    return record


def list_generated_novels(db: CampaignDB, campaign_dir: Path) -> list[dict[str, Any]]:
    raw = db.get_kv("generated_novels", []) or []
    valid: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        rel = str(item.get("relativePath") or "")
        if rel and (campaign_dir / rel).is_file():
            valid.append(item)
    return valid


def read_generated_novel(db: CampaignDB, campaign_dir: Path, novel_id: str) -> tuple[dict[str, Any], str]:
    novels = list_generated_novels(db, campaign_dir)
    found = next((n for n in novels if n.get("id") == novel_id), None)
    if not found:
        raise FileNotFoundError(f"未找到小说记录：{novel_id}")
    path = (campaign_dir / str(found["relativePath"])).resolve()
    if not str(path).startswith(str(campaign_dir.resolve())) or not path.is_file():
        raise FileNotFoundError("小说文件不存在")
    return found, path.read_text(encoding="utf-8")


def delete_generated_novel(db: CampaignDB, campaign_dir: Path, novel_id: str) -> bool:
    raw: list[dict[str, Any]] = list(db.get_kv("generated_novels", []) or [])
    target = next((n for n in raw if isinstance(n, dict) and n.get("id") == novel_id), None)
    if not target:
        return False
    rel = str(target.get("relativePath") or "")
    if rel:
        p = (campaign_dir / rel).resolve()
        if str(p).startswith(str(campaign_dir.resolve())) and p.is_file():
            try:
                p.unlink()
            except Exception:
                pass
    remaining = [n for n in raw if not (isinstance(n, dict) and n.get("id") == novel_id)]
    db.set_kv("generated_novels", remaining)
    return True
