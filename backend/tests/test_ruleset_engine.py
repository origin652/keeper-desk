"""Comprehensive tests for the declarative Ruleset Pack Engine, FTS5 KB, Tutorial Locks & Excel Mapping."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import openpyxl
import pytest

from app.campaign_manager import CampaignManager
from app.ruleset_manager import (
    BUILTIN_COC7E_ID,
    RulesetManager,
    apply_ruleset_sheet_overrides,
    extract_public_https_domain,
    safe_eval_condition,
    safe_eval_expr,
)
from mcp_server import server as keeper_mcp
from mcp_server.excel_sheet import read_mapped_excel_to_state


def _make_zip(files: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content.encode("utf-8") if isinstance(content, str) else content)
    return buf.getvalue()


def test_builtin_coc7e_locked_and_external_zip_security(tmp_path: Path):
    proj_root = Path(__file__).resolve().parents[2]
    rm = RulesetManager(builtin_root=proj_root / "backend" / "templates" / "rulesets", data_dir=tmp_path)

    packs = rm.list_rulesets()
    assert len(packs) == 1
    coc = packs[0]
    assert coc["id"] == BUILTIN_COC7E_ID
    assert coc["builtin"] is True
    assert coc["locked"] is True
    assert coc["tutorial"]["enabled"] is True

    # Built-in coc7e cannot be deleted
    with pytest.raises(PermissionError):
        rm.delete_ruleset(BUILTIN_COC7E_ID)

    # Reject executable scripts inside uploaded ruleset zip
    evil_zip = _make_zip(
        {
            "bad/manifest.json": json.dumps({"id": "bad_pack", "name": "Bad", "version": "1.0.0"}),
            "bad/exploit.py": "import os; os.system('echo hi')",
        }
    )
    with pytest.raises(ValueError, match="可执行脚本"):
        rm.import_ruleset_zip(evil_zip)

    # Reject SSRF localhost URLs
    with pytest.raises(ValueError, match="内网|本机"):
        extract_public_https_domain("https://127.0.0.1/api.php")
    with pytest.raises(ValueError, match="HTTPS"):
        extract_public_https_domain("http://example.org/api.php")

    # Reject overwriting builtin coc7e
    overwrite_zip = _make_zip(
        {"manifest.json": json.dumps({"id": "coc7e", "name": "Fake", "version": "9.9.9"})}
    )
    with pytest.raises(ValueError, match="coc7e"):
        rm.import_ruleset_zip(overwrite_zip)


def test_external_ruleset_import_fts5_kb_snapshot_and_formulas(tmp_path: Path):
    proj_root = Path(__file__).resolve().parents[2]
    rm = RulesetManager(builtin_root=proj_root / "backend" / "templates" / "rulesets", data_dir=tmp_path)

    manifest = {
        "schemaVersion": 1,
        "id": "arcane_test",
        "name": "奥秘测试规则包",
        "shortName": "奥秘测试",
        "version": "1.0.0",
        "extends": "coc7e",
        "prompts": {"rules": "prompts/rules.md"},
        "knowledge": {
            "dir": "knowledge",
            "categories": [
                {"id": "species", "label": "血脉"},
                {"id": "spells", "label": "符文法术"},
            ],
        },
        "worldgen": {
            "realEventMode": "adapt_to_setting",
            "wikiSources": [
                {
                    "id": "demo_wiki",
                    "name": "示例百科",
                    "type": "mediawiki",
                    "apiUrl": "https://en.wikipedia.org/w/api.php",
                }
            ],
        },
        "sheet": {
            "identityFields": [{"key": "lineage", "label": "血脉", "options": ["秘术师", "翼行者"]}],
            "skillPatches": {
                "rename": {"人类学": "异界行为学"},
                "add": [
                    {"name": "御风", "base": 0, "baseFormula": "DEX", "when": "identity.lineage == '翼行者'"},
                    {"name": "符文技艺", "base": 5, "when": "identity.lineage == '秘术师'"},
                ],
            },
            "derivedOverrides": [
                {"target": "maxMp", "formula": "floor(skill['符文技艺'] / 5)", "when": "identity.lineage == '秘术师'"}
            ],
            "extraResources": [
                {"key": "runeSlots", "label": "符文槽", "formula": "floor(skill['符文技艺'] / 20)", "when": "identity.lineage == '秘术师'"}
            ],
            "customSections": [
                {"id": "traits", "title": "印记", "kind": "traits"},
                {"id": "spells", "title": "符文", "kind": "abilities"},
            ],
        },
    }

    zbytes = _make_zip(
        {
            "arcane_test/manifest.json": json.dumps(manifest, ensure_ascii=False),
            "arcane_test/prompts/rules.md": "# 奥秘核心规则\n符文施法消耗魔力值。",
            "arcane_test/knowledge/species.json": json.dumps(
                [{"name": "秘术师", "category": "species", "content": "秘术师可使用符文构筑术。"}],
                ensure_ascii=False,
            ),
            "arcane_test/knowledge/lore.md": "# 世界背景总览\n\n## 苍穹浮岛\n漂浮于云海之上的古老学院。\n## 幽暗地窟\n埋藏失落遗物的地下迷宫。",
        }
    )

    installed = rm.import_ruleset_zip(zbytes)
    assert installed["id"] == "arcane_test"
    assert installed["hasKnowledgeBase"] is True
    assert installed["externalConsentGranted"] is False

    # Grant external domain consent
    rm.grant_external_consent("arcane_test")
    assert rm.has_external_consent("arcane_test") is True

    # Query FTS5 knowledge base (verify heading deduplication & no bare title stubs)
    hits = rm.query_kb("arcane_test", "苍穹浮岛")
    assert any("苍穹浮岛" in h["title"] for h in hits)
    assert all(not h["content"].lstrip().startswith("#") for h in hits)
    all_kb = rm.query_kb("arcane_test", "", limit=50)
    assert not any(h["title"] == "世界背景总览" for h in all_kb)
    assert all(h["content"].strip() and not h["content"].lstrip().startswith("#") for h in all_kb)
    sp_hits = rm.query_kb("arcane_test", "符文", category="species")
    assert len(sp_hits) == 1 and sp_hits[0]["title"] == "秘术师"

    # Safe expression & derived formula overrides
    base_sheet = {
        "name": "测试者",
        "age": 24,
        "characteristics": {"STR": 50, "CON": 50, "SIZ": 55, "DEX": 70, "APP": 50, "INT": 60, "POW": 50, "EDU": 60},
        "vitals": {"hp": 10, "hpMax": 10, "mp": 10, "mpMax": 10, "san": 50, "sanMax": 99, "luck": 50, "mov": 8},
        "skills": [
            {"name": "人类学", "category": "学术", "base": 1, "value": 10},
            {"name": "符文技艺", "category": "学术", "base": 5, "value": 65},
        ],
        "rulesetData": {"identity": {"lineage": "秘术师"}, "extraResources": {}, "sections": {}, "cooldowns": {}},
    }
    assert safe_eval_condition("identity.lineage == '秘术师'", base_sheet) is True
    assert safe_eval_expr("floor(skill['符文技艺'] / 5)", base_sheet) == 13

    patched = apply_ruleset_sheet_overrides(base_sheet, installed)
    skill_names = {s["name"] for s in patched["skills"]}
    assert "异界行为学" in skill_names and "人类学" not in skill_names
    assert patched["vitals"]["mpMax"] == 13
    assert patched["rulesetData"]["extraResources"]["runeSlots"] == 3

    # Build snapshot -> delete external pack -> verify cross-device R2 snapshot portability!
    snap = rm.build_campaign_ruleset_snapshot("arcane_test")
    rm.delete_ruleset("arcane_test")
    assert len(rm.list_rulesets()) == 1

    fallback_manifest = rm.get_manifest("arcane_test", snapshot=snap)
    assert fallback_manifest is not None and fallback_manifest["id"] == "arcane_test"
    fallback_kb = rm.query_kb("arcane_test", "苍穹浮岛", snapshot=snap)
    assert any("苍穹浮岛" in h["title"] for h in fallback_kb)


def test_tutorial_mode_one_time_hidden_roll_tip_and_custom_excel_mapping(tmp_path: Path):
    proj_root = Path(__file__).resolve().parents[2]
    cm = CampaignManager(proj_root, data_dir=tmp_path)
    rm = RulesetManager(builtin_root=proj_root / "backend" / "templates" / "rulesets", data_dir=tmp_path)
    snap = rm.build_campaign_ruleset_snapshot(BUILTIN_COC7E_ID)

    meta = cm.create_campaign(
        ruleset_id=BUILTIN_COC7E_ID,
        tutorial_mode=True,
        difficulty_mode="classic",  # Must be forced to beginner!
        ruleset_snapshot=snap,
    )
    assert meta["tutorialMode"] is True
    assert meta["difficultyMode"] == "beginner"

    cid = meta["id"]
    cdir = cm.campaign_dir(cid)
    db = cm.get_db(cid)

    # First hidden_roll in tutorial mode emits ONE tutorial_rule_tip; second does NOT repeat!
    with keeper_mcp.use_campaign_context(db, cdir, cm.history_file, bridge_url="", ruleset_mgr=rm):
        r1 = keeper_mcp.hidden_roll("侦查", "regular")
        r2 = keeper_mcp.hidden_roll("聆听", "regular")
    assert r1["secret"] is True and r2["secret"] is True
    tips = [e for e in db.list_stream_entries() if e.get("type") == "tutorial_rule_tip"]
    assert len(tips) == 1
    assert "暗骰" in tips[0]["content"]
    assert str(r1["rolled"]) not in tips[0]["content"]  # Never leaks actual roll number!

    # Custom Excel mapping test
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "CustomSheet"
    ws["C3"] = "云旅者"
    ws["C4"] = "翼行者"
    ws["C7"] = "探险家"
    ws["F5"] = 22
    ws["J3"] = 55
    ws["K3"] = 10
    ws["M3"] = 70
    ws["P7"] = 65
    ws["C20"] = "侦查"
    ws["E20"] = 25
    ws["I20"] = 68
    ws["P87"] = "星罗盘"
    xlsx_path = tmp_path / "custom_mapped.xlsx"
    wb.save(xlsx_path)
    wb.close()

    mapping = {
        "sheetName": "CustomSheet",
        "basicCells": {"name": "C3", "occupation": "C7", "age": "F5"},
        "identityCells": {"lineage": "C4"},
        "characteristicCells": {"STR": {"base": "J3", "mod": "K3"}, "DEX": "M3"},
        "vitalCells": {"luck": "P7"},
        "skillRanges": [{"startRow": 20, "endRow": 20, "nameCol": "C", "baseCol": "E", "valueCol": "I"}],
        "sectionRanges": {"traits": {"singleCell": "P87"}},
    }
    parsed = read_mapped_excel_to_state(xlsx_path, mapping)
    assert parsed["name"] == "云旅者"
    assert parsed["characteristics"]["STR"] == 65
    assert parsed["characteristics"]["DEX"] == 70
    assert parsed["rulesetData"]["identity"]["lineage"] == "翼行者"
    assert parsed["rulesetData"]["sections"]["traits"][0]["name"] == "星罗盘"
    assert any(s["name"] == "侦查" and s["value"] == 68 for s in parsed["skills"])


def test_multi_track_tutorial_preset_hydration_and_auto_mp_recovery(tmp_path: Path):
    proj_root = Path(__file__).resolve().parents[2]
    rm = RulesetManager(builtin_root=proj_root / "backend" / "templates" / "rulesets", data_dir=tmp_path)
    cm = CampaignManager(proj_root, data_dir=tmp_path)

    manifest = {
        "schemaVersion": 1,
        "id": "workshop_test",
        "name": "符文工坊测试包",
        "shortName": "符文测试",
        "version": "1.0.0",
        "engine": "coc7e_d100",
        "extends": "coc7e",
        "sheet": {
            "identityFields": [{"key": "lineage", "label": "血脉", "options": ["符文师", "影行者"]}],
            "derivedOverrides": [
                {"target": "maxMp", "formula": "floor(skill['符文技艺'] / 5)", "when": "identity.lineage == '符文师'"}
            ],
            "extraResources": [
                {"key": "runeSlots", "label": "符文槽", "formula": "floor(skill['符文技艺'] / 20)", "when": "identity.lineage == '符文师'"}
            ],
            "customSections": [
                {
                    "id": "runes",
                    "title": "已刻印符文",
                    "kind": "abilities",
                    "slotResourceKey": "runeSlots",
                    "swapRestHours": 8,
                }
            ],
        },
        "mechanics": {
            "mpRecovery": {
                "perHour": 2,
                "fullAfterHours": 8,
                "rules": [
                    {"when": "identity.lineage == '影行者'", "perHour": 0, "fullAfterHours": 0},
                ],
            }
        },
        "tutorial": {
            "enabled": True,
            "title": "主引导",
            "summary": "主入门引导",
            "tracks": [
                {
                    "id": "main_intro",
                    "kind": "main",
                    "title": "主入门引导",
                    "summary": "手把手车卡",
                    "chargenMode": "guided",
                    "scenarioFile": "prompts/main.md",
                },
                {
                    "id": "rune_lab",
                    "kind": "addon",
                    "title": "专项演练：符文工坊",
                    "summary": "预设角色直进",
                    "chargenMode": "preset",
                    "presetInvestigatorFile": "presets/apprentice.json",
                    "scenarioFile": "prompts/lab.md",
                },
            ],
        },
    }
    preset_json = {
        "name": "学徒零号",
        "occupation": "符文学徒",
        "age": 21,
        "characteristics": {"STR": 45, "CON": 55, "SIZ": 50, "DEX": 60, "APP": 50, "INT": 70, "POW": 50, "EDU": 65},
        "skills": {"符文技艺": 60, "侦查": 55},
        "rulesetData": {"identity": {"lineage": "符文师"}, "sections": {}},
    }
    zbytes = _make_zip(
        {
            "workshop_test/manifest.json": json.dumps(manifest, ensure_ascii=False),
            "workshop_test/prompts/main.md": "# 主引导剧本",
            "workshop_test/prompts/lab.md": "# 符文工坊专项剧本",
            "workshop_test/presets/apprentice.json": json.dumps(preset_json, ensure_ascii=False),
        }
    )
    rm.import_ruleset_zip(zbytes)
    snap = rm.build_campaign_ruleset_snapshot("workshop_test")
    assert "rune_lab" in snap["tutorialPresets"]

    meta = cm.create_campaign(
        ruleset_id="workshop_test",
        tutorial_mode=True,
        tutorial_track_id="rune_lab",
        ruleset_snapshot=snap,
    )
    assert meta["tutorialTrackId"] == "rune_lab"
    assert meta["title"] == "专项演练：符文工坊"
    assert meta["investigatorName"] == "学徒零号"

    cid = meta["id"]
    db = cm.get_db(cid)
    cdir = cm.campaign_dir(cid)
    sheet = db.get_kv("investigator_sheet")
    assert sheet["name"] == "学徒零号"
    assert sheet["vitals"]["mpMax"] == 12
    assert sheet["vitals"]["mp"] == 12
    assert sheet["rulesetData"]["extraResources"]["runeSlots"] == 3

    # Prompt overlay picks the addon workshop scenario
    overlay = rm.compile_prompt_overlay("workshop_test", snapshot=snap, tutorial_mode=True, tutorial_track_id="rune_lab", phase="play")
    assert "符文工坊专项剧本" in overlay
    assert "无需重新车卡" in overlay

    # Spend MP down to 4 -> test automatic MP recovery on advance_time (30m + 30m = +2 MP, then 8h = full 12 MP)
    sheet["vitals"]["mp"] = 4
    db.set_kv("investigator_sheet", sheet)
    with keeper_mcp.use_campaign_context(db, cdir, cm.history_file, bridge_url="", ruleset_mgr=rm):
        t1 = keeper_mcp.advance_time(30)
        assert t1["mp_recovered"] == 0 and t1["mp_current"] == 4
        t2 = keeper_mcp.advance_time(30)
        assert t2["mp_recovered"] == 2 and t2["mp_current"] == 6
        t3 = keeper_mcp.advance_time(480)
        assert t3["mp_recovered"] == 6 and t3["mp_current"] == 12
        assert "已刻印符文" in t3["slot_swap_unlocked"]
        assert db.get_kv("investigator_sheet")["rulesetData"]["slotSwapUnlocked"]["runes"] is True

        # Subsequent short advance_time auto re-locks the rest-swap window
        t3b = keeper_mcp.advance_time(30)
        assert db.get_kv("investigator_sheet")["rulesetData"]["slotSwapUnlocked"]["runes"] is False

        # Switch lineage to 影行者 (perHour=0) -> verify no natural MP recovery
        s2 = db.get_kv("investigator_sheet")
        s2["rulesetData"]["identity"]["lineage"] = "影行者"
        s2["vitals"]["mp"] = 3
        db.set_kv("investigator_sheet", s2)
        t4 = keeper_mcp.advance_time(120)
        assert t4["mp_recovered"] == 0 and t4["mp_current"] == 3


def test_attached_cast_atomic_deduct_and_composer_auto_enroll(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main as app_main

    proj_root = Path(__file__).resolve().parents[2]
    rm = RulesetManager(builtin_root=proj_root / "backend" / "templates" / "rulesets", data_dir=tmp_path)
    cm = CampaignManager(proj_root, data_dir=tmp_path)

    manifest = {
        "schemaVersion": 1,
        "id": "cast_flow_test",
        "name": "施法构筑测试包",
        "shortName": "施法测试",
        "version": "1.0.0",
        "engine": "coc7e_d100",
        "extends": "coc7e",
        "sheet": {
            "identityFields": [{"key": "lineage", "label": "血脉", "options": ["符文师"]}],
            "derivedOverrides": [
                {"target": "maxMp", "formula": "floor(skill['符文技艺'] / 5)", "when": "identity.lineage == '符文师'"}
            ],
            "extraResources": [
                {"key": "runeSlots", "label": "符文槽", "formula": "floor(skill['符文技艺'] / 20)", "when": "identity.lineage == '符文师'"}
            ],
            "customSections": [
                {"id": "runes", "title": "已刻印符文", "kind": "abilities", "slotResourceKey": "runeSlots", "swapRestHours": 8}
            ],
        },
    }
    zbytes = _make_zip({"cast_flow_test/manifest.json": json.dumps(manifest, ensure_ascii=False)})
    rm.import_ruleset_zip(zbytes)
    snap = rm.build_campaign_ruleset_snapshot("cast_flow_test")
    meta = cm.create_campaign(ruleset_id="cast_flow_test", ruleset_snapshot=snap)
    cid = meta["id"]
    db = cm.get_db(cid)
    db.update_meta({"status": "active"})
    sheet = db.get_kv("investigator_sheet")
    sheet["skills"].append({"name": "符文技艺", "category": "学术", "base": 5, "value": 60})
    sheet["rulesetData"]["identity"]["lineage"] = "符文师"
    sheet = apply_ruleset_sheet_overrides(sheet, manifest)
    sheet["vitals"]["mp"] = sheet["vitals"]["mpMax"]  # 12
    db.set_kv("investigator_sheet", sheet)

    captured: list[str] = []
    monkeypatch.setattr(app_main, "campaign_mgr", cm)
    monkeypatch.setattr(app_main, "ruleset_mgr", rm)

    async def _cap_turn(campaign_id: str, prompt: str, *args, **kwargs):
        captured.append(prompt)
        return {"entry": None}

    monkeypatch.setattr(app_main, "_run_kp_turn", _cap_turn)
    monkeypatch.setattr(app_main, "_run_roll_commit_turn", _cap_turn)

    client = TestClient(app_main.app)

    # 1. Attached cast atomically deducts MP and tells KP not to double-deduct
    r_cast = client.post(
        f"/api/campaigns/{cid}/message",
        json={
            "text": "朝前方靶心释放！",
            "attachedCast": {"name": "星光冲击", "cost": 4, "sectionId": "runes", "components": "伤害I+10m"},
        },
    )
    assert r_cast.status_code == 200
    assert r_cast.json()["playerEntry"]["attachedCast"]["resourceAfter"] == 8
    assert db.get_kv("investigator_sheet")["vitals"]["mp"] == 8
    assert any("请勿重复扣蓝" in p for p in captured)

    # 2. Attached compose stores pending draft WITHOUT prematurely adding to sheet
    r_comp = client.post(
        f"/api/campaigns/{cid}/message",
        json={
            "text": "尝试现场构筑护盾",
            "attachedCompose": {
                "sectionId": "runes",
                "name": "微光壁垒",
                "components": "凝实I+触及+1回合",
                "cost": 2,
                "effect": "4HP 护盾",
                "checkSkill": "符文技艺",
                "difficulty": "regular",
            },
        },
    )
    assert r_comp.status_code == 200
    assert db.get_kv("pending_ability_draft")["item"]["name"] == "微光壁垒"
    assert not (db.get_kv("investigator_sheet")["rulesetData"]["sections"].get("runes") or [])

    # 3. Successful matching dice commit auto-enrolls 微光壁垒 into prepared slot and clears draft
    db.create_pending_roll("roll-comp", {"id": "roll-comp", "kind": "skill", "skillName": "符文技艺", "difficulty": "regular"})
    db.set_kv(
        "roll_preview:roll-comp",
        {"skillName": "符文技艺", "skillValue": 60, "difficulty": "regular", "threshold": 60, "rolled": 25, "outcome": "hard"},
    )
    r_commit = client.post(f"/api/campaigns/{cid}/dice/roll-comp/commit", json={"spendLuck": False})
    assert r_commit.status_code == 200
    assert "微光壁垒" in r_commit.json().get("autoEnrolledNote", "")
    assert db.get_kv("pending_ability_draft") is None
    enrolled = db.get_kv("investigator_sheet")["rulesetData"]["sections"]["runes"]
    assert len(enrolled) == 1 and enrolled[0]["name"] == "微光壁垒" and enrolled[0]["prepared"] is True


def test_roll_modifier_bound_skill_matching():
    from app.ruleset_manager import is_roll_modifier_available

    mod = {
        "id": "specialty_upgrade",
        "label": "专精升阶（24h/次）",
        "trigger": "after_roll",
        "effect": "upgrade_success_level",
        "maxOutcome": "extreme",
        "cooldownGameHours": 24,
        "whenSectionHas": {
            "sectionId": "marks",
            "category": "特长类",
            "matchSkill": True,
            "skillField": "boundSkill",
        },
    }

    sheet_explicit = {
        "skills": [
            {"name": "艺术与手艺：炼金", "value": 65},
            {"name": "侦查", "value": 55},
        ],
        "rulesetData": {
            "sections": {
                "marks": [
                    {
                        "name": "星辰坩埚",
                        "category": "特长类",
                        "boundSkill": "艺术与手艺：炼金",
                        "effect": "绑定「艺术与手艺：炼金」",
                    }
                ]
            },
            "cooldowns": {},
        },
    }
    assert is_roll_modifier_available(mod, sheet_explicit, skill_name="艺术与手艺：炼金") is True
    assert is_roll_modifier_available(mod, sheet_explicit, skill_name="艺术与手艺:炼金") is True
    assert is_roll_modifier_available(mod, sheet_explicit, skill_name="意志") is False
    assert is_roll_modifier_available(mod, sheet_explicit, skill_name="POW") is False
    assert is_roll_modifier_available(mod, sheet_explicit, skill_name="意志检定") is False
    assert is_roll_modifier_available(mod, sheet_explicit, skill_name="侦查") is False

    # Legacy sheet without explicit boundSkill falls back to effect text match for real skills only
    sheet_legacy = {
        "skills": [
            {"name": "艺术与手艺：炼金", "value": 65},
            {"name": "侦查", "value": 55},
        ],
        "rulesetData": {
            "sections": {
                "marks": [
                    {
                        "name": "星辰坩埚",
                        "category": "特长类",
                        "effect": "绑定「艺术与手艺：炼金」：每24小时升阶一次",
                    }
                ]
            },
            "cooldowns": {},
        },
    }
    assert is_roll_modifier_available(mod, sheet_legacy, skill_name="艺术与手艺：炼金") is True
    assert is_roll_modifier_available(mod, sheet_legacy, skill_name="意志") is False
    assert is_roll_modifier_available(mod, sheet_legacy, skill_name="侦查") is False

    # Cooldown blocks activation
    sheet_explicit["rulesetData"]["cooldowns"]["specialty_upgrade"] = "已使用"
    assert is_roll_modifier_available(mod, sheet_explicit, skill_name="艺术与手艺：炼金") is False


def test_link_existing_investigator_preserves_ruleset_extensions(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main as app_main
    from mcp_server import server as keeper_mcp

    proj_root = Path(__file__).resolve().parents[2]
    rm = RulesetManager(builtin_root=proj_root / "backend" / "templates" / "rulesets", data_dir=tmp_path)
    cm = CampaignManager(proj_root, data_dir=tmp_path)

    manifest = {
        "schemaVersion": 1,
        "id": "link_rs_test",
        "name": "联动继承测试包",
        "shortName": "联动测试",
        "version": "1.0.0",
        "engine": "coc7e_d100",
        "extends": "coc7e",
        "sheet": {
            "identityFields": [{"key": "lineage", "label": "血脉", "options": ["秘术师"]}],
            "derivedOverrides": [
                {"target": "maxMp", "formula": "floor(skill['艺术与手艺：秘术'] / 5)", "when": "identity.lineage == '秘术师'"}
            ],
            "extraResources": [
                {"key": "runeSlots", "label": "秘术槽", "formula": "floor(skill['艺术与手艺：秘术'] / 20)", "when": "identity.lineage == '秘术师'"}
            ],
            "customSections": [
                {"id": "marks", "title": "印记", "kind": "traits"},
                {"id": "spells", "title": "已记忆秘术", "kind": "abilities", "slotResourceKey": "runeSlots"},
            ],
        },
    }
    zbytes = _make_zip({"link_rs_test/manifest.json": json.dumps(manifest, ensure_ascii=False)})
    rm.import_ruleset_zip(zbytes)
    snap = rm.build_campaign_ruleset_snapshot("link_rs_test")

    src_meta = cm.create_campaign(ruleset_id="link_rs_test", ruleset_snapshot=snap)
    src_cid = src_meta["id"]
    src_db = cm.get_db(src_cid)
    src_sheet = src_db.get_kv("investigator_sheet")
    src_sheet["name"] = "星辰旅者"
    src_sheet["occupation"] = "秘术学者"
    src_sheet["skills"].append({"name": "艺术与手艺：秘术", "category": "学术", "base": 5, "value": 71})
    src_sheet["skills"].append({"name": "射击：秘术", "category": "战斗", "base": 1, "value": 62})
    src_sheet["rulesetData"] = {
        "identity": {"lineage": "秘术师"},
        "extraResources": {"runeSlots": 3},
        "sections": {
            "marks": [{"name": "星环印记", "typeLabel": "特长类", "boundSkill": "艺术与手艺：秘术"}],
            "spells": [{"name": "星辉飞弹", "cost": 5, "effect": "造成 3d4 伤害"}],
        },
        "cooldowns": {"some_cd": "已使用"},
    }
    src_db.set_kv("investigator_sheet", src_sheet)

    dst_meta = cm.create_campaign(ruleset_id="link_rs_test", ruleset_snapshot=snap)
    dst_cid = dst_meta["id"]
    dst_db = cm.get_db(dst_cid)
    dst_cdir = cm.campaign_dir(dst_cid)

    captured_prompts: list[str] = []
    monkeypatch.setattr(app_main, "campaign_mgr", cm)
    monkeypatch.setattr(app_main, "ruleset_mgr", rm)

    async def _cap_kp(campaign_id: str, prompt: str, *args, **kwargs):
        captured_prompts.append(prompt)
        return {"entry": None}

    monkeypatch.setattr(app_main, "_run_kp_turn", _cap_kp)

    client = TestClient(app_main.app)
    res = client.post(f"/api/campaigns/{dst_cid}/link-investigator", json={"sourceCampaignId": src_cid})
    assert res.status_code == 200
    assert captured_prompts
    assert "星环印记" in captured_prompts[0]
    assert "星辉飞弹" in captured_prompts[0]
    assert "艺术与手艺：秘术=71" in captured_prompts[0]

    # When KP confirms and calls update_investigator_sheet, rulesetData + custom skills auto-inherit cleanly
    with keeper_mcp.use_campaign_context(dst_db, dst_cdir, cm.history_file, bridge_url="", ruleset_mgr=rm):
        upd = keeper_mcp.update_investigator_sheet(name="星辰旅者", occupation="秘术学者")
    saved = upd["investigator"]
    assert saved["rulesetData"]["identity"]["lineage"] == "秘术师"
    assert saved["rulesetData"]["cooldowns"] == {}
    assert len(saved["rulesetData"]["sections"]["spells"]) == 1
    assert saved["rulesetData"]["sections"]["spells"][0]["name"] == "星辉飞弹"
    assert saved["vitals"]["mpMax"] == 14
    assert saved["vitals"]["mp"] == 14
    assert saved["rulesetData"]["extraResources"]["runeSlots"] == 3
    sk_map = {s["name"]: s["value"] for s in saved["skills"]}
    assert sk_map["艺术与手艺：秘术"] == 71
    assert sk_map["射击：秘术"] == 62
    assert dst_db.get_kv("linked_investigator_ruleset_draft") is None




