"""Unit tests for CoC 7e rules engine, standard Excel formula preservation, and dark-vault DB."""

from __future__ import annotations

from pathlib import Path
import openpyxl

from mcp_server.db import CampaignDB
from mcp_server.excel_sheet import (
    create_handout_excel,
    create_standard_template,
    inspect_any_excel,
    read_standard_excel_to_state,
    sync_state_to_excel,
)
from mcp_server.rules.coc7_chargen import (
    age_modifier_guidance,
    compute_derived_stats,
    default_skills_for_chars,
    roll_characteristics_set,
)
from mcp_server.rules.coc7_combat import (
    apply_damage_calculation,
    resolve_melee_exchange,
    resolve_ranged_attack,
    sort_initiative,
)
from mcp_server.rules.coc7_dice import (
    calculate_luck_cost,
    combined_skill_roll,
    evaluate_roll,
    is_fumble,
    opposed_roll,
    roll_d100,
    roll_formula,
)
from mcp_server.rules.coc7_sanity import resolve_madness_check, resolve_sanity_check


def test_coc7_dice_thresholds_and_fumble():
    assert evaluate_roll(1, 30, "extreme") == "critical"
    assert evaluate_roll(10, 50, "extreme") == "extreme"
    assert evaluate_roll(25, 50, "hard") == "hard"
    assert evaluate_roll(26, 50, "hard") == "fail"
    assert evaluate_roll(50, 50, "regular") == "regular"

    # Official CoC 7e fumble rule
    assert is_fumble(96, 49) is True
    assert is_fumble(96, 50) is False
    assert is_fumble(100, 50) is True
    assert evaluate_roll(96, 40, "regular") == "fumble"
    assert calculate_luck_cost(96, 40, "regular") is None
    assert calculate_luck_cost(36, 65, "hard") == 4  # hard=32 -> 36-32=4

    # Bonus & penalty die sanity check
    for bp in (-2, -1, 0, 1, 2):
        r = roll_d100(bp)
        assert 1 <= r["rolled"] <= 100
        assert len(r["tens_candidates"]) == 1 + abs(bp)

    comb = combined_skill_roll("侦查", 60, "聆听", 40)
    assert comb["skill_a"]["name"] == "侦查"
    assert comb["skill_b"]["name"] == "聆听"
    opp = opposed_roll("甲", 60, "乙", 50)
    assert opp["winner"] in ("甲", "乙", "none", "tie")
    assert roll_formula("2d6+6")["total"] >= 8


def test_coc7_sanity_and_madness_rules():
    # Single loss >= 5 triggers INT check for temporary madness
    res = resolve_sanity_check(
        current_san=60,
        san_start_of_day=60,
        loss_on_success="1",
        loss_on_fail="6",
        source_key="deep_one",
        prior_loss_from_source=0,
        mythos_skill=0,
        is_mythos_source=True,
        first_mythos_exposure=True,
        forced_roll=80,
    )
    assert res["san_lost"] == 6
    assert res["new_san"] == 54
    assert res["mythos_gain"] == 5
    assert res["new_san_max"] == 94
    assert res["madness_trigger"] == "temporary_madness_int_check"
    assert res["next_required"] is not None

    # Entity familiarity cap prevents exceeding max possible fail loss
    res_capped = resolve_sanity_check(
        current_san=54,
        san_start_of_day=60,
        loss_on_success="1",
        loss_on_fail="1d6",
        source_key="deep_one",
        prior_loss_from_source=6,
        forced_roll=80,
    )
    assert res_capped["san_lost"] == 0
    assert res_capped["capped_by_familiarity"] is True

    # Indefinite madness (daily loss >= 20% of san_start_of_day = 12)
    res_indef = resolve_sanity_check(
        current_san=50,
        san_start_of_day=60,
        loss_on_success="1",
        loss_on_fail="5",
        forced_roll=90,
    )
    assert res_indef["daily_loss_total"] == 15
    assert res_indef["madness_trigger"] == "indefinite_madness"

    # Madness INT check: failing INT avoids temporary madness, succeeding INT triggers it
    safe_mad = resolve_madness_check(int_value=60, trigger_type="temporary", forced_int_roll=75)
    assert safe_mad["insane"] is False
    insane_mad = resolve_madness_check(int_value=60, trigger_type="temporary", forced_int_roll=40)
    assert insane_mad["insane"] is True
    assert insane_mad["madness_state"] == "临时疯狂"


def test_coc7_combat_asymmetry_and_wounds():
    order = sort_initiative(
        [
            {"name": "调查员", "dex": 65, "readied_firearm": False},
            {"name": "持枪打手", "dex": 50, "readied_firearm": True},
        ]
    )
    assert order[0]["name"] == "持枪打手"
    assert order[0]["effective_dex"] == 100

    # Dodge wins tie (both regular success)
    dodge_tie = resolve_melee_exchange(
        "打手", 50, "调查员", 50, "dodge", forced_attacker_roll=40, forced_defender_roll=45
    )
    assert dodge_tie["winner"] == "调查员"

    # Fight back loses tie (attacker wins tie)
    fb_tie = resolve_melee_exchange(
        "打手", 50, "调查员", 50, "fight_back", forced_attacker_roll=40, forced_defender_roll=45
    )
    assert fb_tie["winner"] == "打手"

    # Fight back wins strictly higher tier (hard vs regular)
    fb_win = resolve_melee_exchange(
        "打手", 50, "调查员", 50, "fight_back", forced_attacker_roll=40, forced_defender_roll=20
    )
    assert fb_win["winner"] == "调查员"

    # Ranged malfunction
    jam = resolve_ranged_attack("调查员", 60, malfunction_threshold=96, forced_roll=97)
    assert jam["malfunctioned"] is True
    assert jam["hit"] is False

    # Major wound & dying
    mw = apply_damage_calculation("1d6", "0", armor=0, current_hp=11, max_hp=11, forced_raw_damage=6)
    assert mw["major_wound"] is True
    assert mw["status"] == "重伤"

    dying = apply_damage_calculation(
        "1d6", "0", armor=0, current_hp=5, max_hp=11, already_major_wound=True, forced_raw_damage=6
    )
    assert dying["new_hp"] == 0
    assert dying["status"] == "濒死"

    dead = apply_damage_calculation("1d10", "0", armor=0, current_hp=11, max_hp=11, forced_raw_damage=12)
    assert dead["instant_death"] is True
    assert dead["status"] == "即死"


def test_excel_template_preserves_formulas_and_sync(tmp_path: Path):
    tpl = create_standard_template(tmp_path / "template.xlsx")
    assert tpl.exists()

    rolled = roll_characteristics_set()
    derived = compute_derived_stats(rolled["characteristics"], age=32)
    assert derived["hp_max"] >= 1
    assert age_modifier_guidance(45)["mov_penalty"] == -1

    sheet_state = {
        "name": "陆澄",
        "occupation": "调查记者",
        "age": 29,
        "era": "1928年 · 民国",
        "residence": "营口",
        "creditRating": 32,
        "cash": "银元 64 块",
        "madnessState": "清醒",
        "characteristics": {"STR": 50, "CON": 60, "SIZ": 55, "DEX": 65, "APP": 55, "INT": 75, "POW": 60, "EDU": 75},
        "vitals": {"hp": 11, "mp": 12, "san": 57, "luck": 52, "sanStartOfDay": 60, "majorWound": False},
        "skills": [
            {"name": "侦查", "category": "调查", "base": 25, "value": 65, "ticked": True},
            {"name": "克苏鲁神话", "category": "学术", "base": 0, "value": 5, "ticked": False},
        ],
        "backstory": [{"label": "思想信念", "value": "真相从不会凭空消失。"}],
        "gear": ["柯达相机", "黄铜手电"],
    }

    out_xlsx = sync_state_to_excel(sheet_state, tmp_path / "investigator.xlsx", template_path=tpl)
    wb = openpyxl.load_workbook(out_xlsx, data_only=False)
    ws = wb["调查员档案"]
    ws_sk = wb["技能表"]

    # Formulas MUST remain intact!
    assert str(ws["C8"].value).startswith("=INT(")
    assert str(ws["H8"].value).startswith("=INT(")
    assert str(ws["H10"].value) == "=99-F13"
    assert str(ws_sk["G3"].value).startswith("=MIN(99,")
    assert ws["B3"].value == "陆澄"
    wb.close()

    loaded = read_standard_excel_to_state(out_xlsx)
    assert loaded["name"] == "陆澄"
    assert loaded["vitals"]["sanMax"] == 94
    spot = next(s for s in loaded["skills"] if s["name"] == "侦查")
    assert spot["value"] == 65
    assert spot["ticked"] is True

    # Handout excel & generic inspector
    ledger_path = create_handout_excel(
        tmp_path / "ledger.xlsx",
        "油料账",
        ["日期", "品名", "数量"],
        [["11-09", "重油", "7桶"]],
    )
    inspected = inspect_any_excel(ledger_path)
    assert inspected["sheets"][0]["name"] == "油料账"


def test_dark_vault_db_delayed_intel_and_interception(tmp_path: Path):
    db = CampaignDB(tmp_path / "camp1")
    db.update_meta({"title": "测试团", "clockMinutes": 10 * 60})
    db.upsert_core_npc("npc-shen", "沈知微", "稽核员", memory_md="初始记忆")
    assert db.get_core_npc("npc-shen")["memory_md"] == "初始记忆"

    intel1 = db.schedule_intel("int-1", "npc-shen", "惊慌的门卫", "好像有两个黑衣人撬了仓库门", delay_minutes=45)
    intel2 = db.schedule_intel("int-2", "npc-shen", "码头线人", "有人在查三年前的旧账", delay_minutes=90)
    assert intel1["deliver_at_min"] == 645
    assert intel2["deliver_at_min"] == 690

    # Player intercepts messenger 1 before 45 minutes!
    assert db.cancel_intel("int-1", reason="玩家在半路拦住了门卫") is True

    # Advance 60 minutes -> neither delivered yet (int-1 cancelled, int-2 due at +90)
    _, due1 = db.advance_clock(60)
    assert len(due1) == 0

    # Advance another 40 minutes -> int-2 arrives!
    meta, due2 = db.advance_clock(40)
    assert len(due2) == 1
    assert due2[0]["intel_id"] == "int-2"
    assert meta["clockMinutes"] == 700
