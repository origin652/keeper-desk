"""Integration tests for Stealth Filter, CampaignManager, coc7-keeper-mcp tools, and FastAPI endpoints."""

from __future__ import annotations

from pathlib import Path
from fastapi.testclient import TestClient

from app.campaign_manager import CampaignManager
from app.stealth_filter import focus_label_for_tool, is_stealth_tool
from mcp_server import server as mcp_srv
from mcp_server.db import CampaignDB


def test_stealth_filter_hides_all_secret_tools():
    for secret in (
        "hidden_roll",
        "schedule_delayed_intel",
        "cancel_intel",
        "update_kp_memo",
        "read_kp_memo",
        "save_npc_memory",
        "invoke_subagent",
        "send_message",
    ):
        assert is_stealth_tool(secret) is True
        assert focus_label_for_tool(secret) == "KP 正在推演局势…"

    assert is_stealth_tool("deliver_handout") is False
    assert focus_label_for_tool("deliver_handout") == "KP 正在整理纸质资料…"
    assert focus_label_for_tool("search_web") == "KP 正在检索历史档案…"


def test_campaign_manager_bright_and_dark_vault_isolation(tmp_path: Path):
    project_root = tmp_path / "proj"
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp").mkdir(parents=True)
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp" / "SKILL.md").write_text(
        "# test skill", encoding="utf-8"
    )
    mgr = CampaignManager(project_root)
    meta = mgr.create_campaign(preference="1930年代铁路", use_real_event_search=True)
    cid = meta["id"]
    cdir = mgr.campaign_dir(cid)

    assert (cdir / "investigator.xlsx").exists()
    assert (cdir / "handouts").is_dir()
    assert (cdir / ".internal" / "state.db").exists()
    assert (cdir / ".agents" / "skills" / "coc7-kp" / "SKILL.md").exists()

    # Opening internal vault must be blocked
    try:
        mgr.open_bright_file(cid, ".internal/state.db")
        assert False, "Should have raised PermissionError"
    except PermissionError:
        pass

    # Player highlight notes persist to SQLite and compile to bright-vault investigator_notes.md
    saved_notes = mgr.save_player_notes(
        cid,
        [
            {
                "id": "n1",
                "quote": "11月13日夜大风刮断了两根电话木杆",
                "comment": "确认村里电话断线时间",
                "source": "KP · 简报",
                "createdAt": "11月15日 09:00",
            }
        ],
    )
    assert len(saved_notes) == 1
    notes_md = (cdir / "investigator_notes.md").read_text(encoding="utf-8")
    assert "电话木杆" in notes_md
    assert "确认村里电话断线时间" in notes_md
    assert len(mgr.get_campaign_snapshot(cid)["notes"]) == 1


def test_mcp_server_tools_end_to_end(tmp_path: Path, monkeypatch):
    cdir = tmp_path / "camp-mcp"
    cdir.mkdir()
    monkeypatch.setattr(mcp_srv, "_CAMPAIGN_DIR", cdir)
    monkeypatch.setattr(mcp_srv, "_HISTORY_FILE", tmp_path / "history.txt")
    monkeypatch.setattr(mcp_srv, "_BRIDGE_URL", "")
    monkeypatch.setattr(mcp_srv, "DB", CampaignDB(cdir))

    # History log roundtrip
    mcp_srv.append_play_history("1928年营口 / 潮汐回声 / 航运公署与信号台冲突")
    hist = mcp_srv.read_play_history()
    assert hist["count"] == 1
    assert "营口" in hist["history"]

    # Chargen & Excel sync
    rolled = mcp_srv.roll_characteristics(sets=2)
    assert len(rolled["sets"]) == 2
    upd = mcp_srv.update_investigator_sheet(
        name="陈知远",
        occupation="医生",
        age=31,
        characteristics={"STR": 50, "CON": 60, "SIZ": 55, "DEX": 55, "APP": 50, "INT": 75, "POW": 65, "EDU": 80},
        skill_updates={"医学": 70, "侦查": 55},
        backstory_updates={"思想信念": "先救人，再问是非。"},
        gear_add=["听诊器", "急救包"],
        stashed_add=[{"item": "手提行李箱", "location": "旅店二楼房间", "note": "上锁"}],
    )
    assert upd["saved"] is True
    assert upd["investigator"]["stashedGear"][0]["location"] == "旅店二楼房间"
    assert (cdir / "investigator.xlsx").exists()

    # Player roll card & hidden roll
    roll_req = mcp_srv.request_player_roll("侦查", "辨认门外木箱上的货号", difficulty="hard")
    assert roll_req["status"] == "pending_player_action"
    assert roll_req["threshold"] == 27

    secret = mcp_srv.hidden_roll("心理学", context_note="判断对方是否隐瞒")
    assert secret["secret"] is True

    # Handout delivery (newspaper + real .xlsx ledger)
    ho1 = mcp_srv.deliver_handout(
        file_name="01_旧报.md",
        title="商埠短讯",
        category="newspaper",
        summary="十一月货运延期公告",
        masthead="本埠商报",
        dateline="十一月十日",
        paragraphs=["本埠航道例行清淤，三号泊位暂停靠泊两日。"],
    )
    assert (cdir / ho1["path"]).exists()

    ho2 = mcp_srv.deliver_handout(
        file_name="02_货单.xlsx",
        title="月度出入库表",
        category="ledger",
        summary="十一月常规物料流水",
        ledger_sheet_name="明细",
        ledger_columns=["日期", "品名", "数量"],
        ledger_rows=[["11-08", "煤油", "10桶"], ["11-09", "重油", "7桶"]],
    )
    assert (cdir / ho2["path"]).exists()

    # Delayed distorted intel + time advance
    mcp_srv.register_core_npc("npc-1", "老周", "库房主管", avatar_tone="slate")
    mcp_srv.emit_npc_speech("npc-1", "账本都在柜台后头，要查先拿科里的条子。", kp_cue="他没抬头，继续低头拨算盘。")
    intel = mcp_srv.schedule_delayed_intel("npc-1", "门卫", "刚才有个生面孔在后门绕了一圈", delay_minutes=30)
    adv = mcp_srv.advance_time(45)
    assert len(adv["due_intels"]) == 1
    assert adv["due_intels"][0]["intel_id"] == intel["intel_id"]


def test_fastapi_health_and_auth_status():
    from app.main import app

    with TestClient(app) as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        assert r.json()["ok"] is True

        auth = client.get("/api/auth/status")
        assert auth.status_code == 200
        data = auth.json()
        assert data["installed"] is True


def test_dice_roll_idempotency_and_commit_no_keyerror(tmp_path: Path, monkeypatch):
    from app import main as app_main

    project_root = tmp_path / "proj"
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp").mkdir(parents=True)
    mgr = CampaignManager(project_root)
    meta = mgr.create_campaign(preference="测试防重刷", use_real_event_search=False)
    cid = meta["id"]
    db = mgr.get_db(cid)

    roll_id = "roll-antirefresh"
    req_obj = {
        "id": roll_id,
        "kind": "skill",
        "title": "医学检定",
        "skillName": "医学",
        "skillValue": 75,
        "difficulty": "regular",
        "bonusPenalty": 0,
        "reason": "临床诊断",
        "allowLuck": True,
        "allowPush": True,
    }
    db.create_pending_roll(roll_id, req_obj)
    db.append_stream_entry(
        {
            "id": f"card-{roll_id}",
            "type": "dice_card",
            "timestamp": "09:17",
            "status": "pending",
            "request": req_obj,
        }
    )

    monkeypatch.setattr(app_main, "campaign_mgr", mgr)

    async def _noop_turn(*args, **kwargs):
        return {"entry": None}

    monkeypatch.setattr(app_main, "_run_kp_turn", _noop_turn)

    with TestClient(app_main.app) as client:
        r1 = client.post(f"/api/campaigns/{cid}/dice/{roll_id}/roll", json={})
        assert r1.status_code == 200
        p1 = r1.json()

        # Second call MUST return the exact same roll (anti-reroll!)
        r2 = client.post(f"/api/campaigns/{cid}/dice/{roll_id}/roll", json={})
        assert r2.status_code == 200
        p2 = r2.json()
        assert p1["rolled"] == p2["rolled"]

        # Snapshot stream card MUST persist preview across reloads
        snap = client.get(f"/api/campaigns/{cid}").json()
        card = next(e for e in snap["entries"] if e["id"] == f"card-{roll_id}")
        assert card["preview"]["rolled"] == p1["rolled"]

        # Commit MUST succeed with zero KeyError
        c = client.post(f"/api/campaigns/{cid}/dice/{roll_id}/commit", json={"spendLuck": False})
        assert c.status_code == 200
        assert c.json()["record"]["rolled"] == p1["rolled"]


def test_sidebar_map_chat_isolated_from_main_stream(tmp_path: Path, monkeypatch):
    from app import main as app_main

    project_root = tmp_path / "proj"
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp").mkdir(parents=True)
    mgr = CampaignManager(project_root)
    meta = mgr.create_campaign(preference="测试侧栏地图隔离", use_real_event_search=False)
    cid = meta["id"]
    db = mgr.get_db(cid)
    db.append_stream_entry(
        {
            "id": "kp-1",
            "type": "kp_narration",
            "timestamp": "09:00",
            "content": "你站在石桥北岸，东侧是邮局，西侧是诊所。",
        }
    )

    monkeypatch.setattr(app_main, "campaign_mgr", mgr)

    async def _fake_map_turn(campaign_id: str, user_text: str):
        d = mgr.get_db(campaign_id)
        hist = d.get_kv("map_chat", [])
        hist.append(
            {
                "id": "map-kp-test",
                "role": "kp",
                "timestamp": "09:00",
                "content": "西[诊所] --- [石桥北岸] --- 东[邮局]",
            }
        )
        d.set_kv("map_chat", hist)
        d.set_kv("map_synced_count", 1)

    monkeypatch.setattr(app_main, "_run_map_chat_turn", _fake_map_turn)

    with TestClient(app_main.app) as client:
        res = client.post(f"/api/campaigns/{cid}/map-chat", json={"text": "总结一下目前探索过的区域"})
        assert res.status_code == 200
        assert res.json()["accepted"] is True

        snap = client.get(f"/api/campaigns/{cid}").json()
        # Main stream MUST stay completely untouched
        assert len(snap["entries"]) == 1
        assert snap["entries"][0]["id"] == "kp-1"
        # Map chat MUST persist user + kp messages separately
        assert len(snap["mapChat"]) == 2
        assert snap["mapChat"][0]["role"] == "user"
        assert snap["mapChat"][1]["role"] == "kp"
        assert "石桥北岸" in snap["mapChat"][1]["content"]

        # Clearing map chat resets mapChat and synced count without affecting main stream
        clr = client.delete(f"/api/campaigns/{cid}/map-chat")
        assert clr.status_code == 200
        assert clr.json()["cleared"] is True
        snap2 = client.get(f"/api/campaigns/{cid}").json()
        assert snap2["mapChat"] == []
        assert len(snap2["entries"]) == 1
        assert db.get_kv("map_synced_count") == 0


def test_advance_time_cumulative_90min_offstage_pulse(tmp_path: Path, monkeypatch):
    cdir = tmp_path / "camp-clock"
    cdir.mkdir()
    monkeypatch.setattr(mcp_srv, "_CAMPAIGN_DIR", cdir)
    monkeypatch.setattr(mcp_srv, "_HISTORY_FILE", tmp_path / "history.txt")
    monkeypatch.setattr(mcp_srv, "_BRIDGE_URL", "")
    monkeypatch.setattr(mcp_srv, "DB", CampaignDB(cdir))

    r1 = mcp_srv.advance_time(30)
    assert r1["offstage_pulse_triggered"] is False
    r2 = mcp_srv.advance_time(30)
    assert r2["offstage_pulse_triggered"] is False
    # Cumulative 90 minutes -> fires neutral schedule-sync pulse
    r3 = mcp_srv.advance_time(30)
    assert r3["offstage_pulse_triggered"] is True
    assert r3["elapsed_since_last_offstage_minutes"] == 90
    assert "consult_core_npc" in (r3["next_suggested_action"] or "")
    assert "交由角色自己" in (r3["next_suggested_action"] or "")
    # Immediately after reset, +20 min should NOT fire again
    r4 = mcp_srv.advance_time(20)
    assert r4["offstage_pulse_triggered"] is False


def test_lookup_skill_handles_parentheses_and_aliases():
    sample_sheet = {
        "characteristics": {"INT": 75, "POW": 65},
        "vitals": {"san": 65, "luck": 60},
        "creditRating": 50,
        "skills": [
            {"name": "科学", "value": 65},
            {"name": "侦查", "value": 60},
            {"name": "斗殴", "value": 35},
            {"name": "图书馆使用", "value": 55},
        ],
    }
    assert mcp_srv._lookup_skill_value(sample_sheet, "科学（化学）") == 65
    assert mcp_srv._lookup_skill_value(sample_sheet, "科学(生物学)") == 65
    assert mcp_srv._lookup_skill_value(sample_sheet, "侦察") == 60
    assert mcp_srv._lookup_skill_value(sample_sheet, "格斗（斗殴）") == 35
    assert mcp_srv._lookup_skill_value(sample_sheet, "图书馆") == 55
    assert mcp_srv._lookup_skill_value(sample_sheet, "信用") == 50


def test_madness_bout_lock_slip_and_recovery(tmp_path: Path, monkeypatch):
    from app import main as app_main
    from mcp_server.rules.coc7_sanity import resolve_madness_choice_slip, roll_madness_bout_rounds

    for _ in range(30):
        r = roll_madness_bout_rounds()
        assert 1 <= r <= 4

    # 100% slip must NEVER return chosen_index; 0% slip must ALWAYS return chosen_index
    for idx in (0, 1, 2):
        slipped = resolve_madness_choice_slip(idx, 3, slip_prob=1.0)
        assert slipped["slipped"] is True
        assert slipped["executed_index"] != idx
        kept = resolve_madness_choice_slip(idx, 3, slip_prob=0.0)
        assert kept["slipped"] is False
        assert kept["executed_index"] == idx

    project_root = tmp_path / "proj"
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp").mkdir(parents=True)
    mgr = CampaignManager(project_root)
    meta = mgr.create_campaign(preference="测试疯狂发作锁", use_real_event_search=False)
    cid = meta["id"]
    db = mgr.get_db(cid)
    sheet = db.get_kv("investigator_sheet")
    sheet["madnessState"] = "临时疯狂"
    db.set_kv("investigator_sheet", sheet)
    db.set_kv(
        "madness_bout",
        {
            "active": True,
            "madnessType": "临时疯狂",
            "symptomName": "急性逃避与恐慌",
            "totalRounds": 2,
            "remainingRounds": 2,
            "roundIndex": 1,
            "includeNearNormal": True,
            "choiceSetId": "mad-set-1",
            "choices": [
                {"id": "opt-0", "text": "选项A"},
                {"id": "opt-1", "text": "选项B"},
                {"id": "opt-2", "text": "选项C"},
            ],
        },
    )

    monkeypatch.setattr(app_main, "campaign_mgr", mgr)

    async def _noop_turn(*args, **kwargs):
        return {"entry": None}

    monkeypatch.setattr(app_main, "_run_kp_turn", _noop_turn)

    with TestClient(app_main.app) as client:
        # Freeform typing MUST be rejected with 409 while madness bout is active
        blocked = client.post(f"/api/campaigns/{cid}/message", json={"text": "我想冷静分析"})
        assert blocked.status_code == 409

        # Round 1 submission succeeds and decrements remainingRounds to 1
        r1 = client.post(
            f"/api/campaigns/{cid}/madness-choice",
            json={"choiceSetId": "mad-set-1", "choiceIndex": 0},
        )
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["accepted"] is True
        assert d1["madnessBout"]["remainingRounds"] == 1
        assert d1["madnessBout"]["roundIndex"] == 2

        # Replaying same choiceSetId MUST be rejected (anti-reroll!)
        dup = client.post(
            f"/api/campaigns/{cid}/madness-choice",
            json={"choiceSetId": "mad-set-1", "choiceIndex": 0},
        )
        assert dup.status_code == 409

        # Simulate KP presenting round 2 choices, then resolve final round -> unlocks typing & restores 清醒
        b2 = db.get_kv("madness_bout")
        b2["choiceSetId"] = "mad-set-2"
        b2["choices"] = [
            {"id": "opt-0", "text": "选项D"},
            {"id": "opt-1", "text": "选项E"},
            {"id": "opt-2", "text": "选项F"},
        ]
        db.set_kv("madness_bout", b2)

        r2 = client.post(
            f"/api/campaigns/{cid}/madness-choice",
            json={"choiceSetId": "mad-set-2", "choiceIndex": 1},
        )
        assert r2.status_code == 200
        assert r2.json()["madnessBout"] is None
        snap = client.get(f"/api/campaigns/{cid}").json()
        assert snap["madnessBout"] is None
        assert snap["investigator"]["madnessState"] == "清醒"


def test_isolated_npc_dual_track_memory_and_slim_kp_roster(tmp_path: Path, monkeypatch):
    from app.main import _format_npc_dual_turns_block
    from mcp_server import npc_memory_server as npc_mcp

    cdir = tmp_path / "camp-npc-iso"
    cdir.mkdir()
    db = CampaignDB(cdir)
    monkeypatch.setattr(mcp_srv, "_CAMPAIGN_DIR", cdir)
    monkeypatch.setattr(mcp_srv, "_BRIDGE_URL", "")
    monkeypatch.setattr(mcp_srv, "DB", db)

    mcp_srv.update_kp_memo("KP机密备忘", truth_archive_markdown="绝密真相底座")
    mcp_srv.register_core_npc(
        "npc-vance",
        "埃莉诺·万斯",
        "审计员",
        initial_memory_md="我长篇的私人第一人称记忆档案……",
        current_plan="在偏厅核对单据",
    )
    mcp_srv.register_core_npc(
        "npc-arthur",
        "亚瑟",
        "工程师",
        initial_memory_md="亚瑟私密记忆……",
        current_plan="守住泵房",
    )

    # 1. KP memo & roster MUST NOT include memory_md (saves KP tokens!)
    memo = mcp_srv.read_kp_memo()
    for item in memo["core_npcs"]:
        assert "memory_md" not in item
    for item in mcp_srv.list_core_npcs()["core_npcs"]:
        assert "memory_md" not in item

    # 2. Dual-track recording: consult_core_npc records raw thought -> emit_npc_speech pairs polished line
    c_res = mcp_srv.consult_core_npc("npc-vance", "调查员递过来一份医务手记")
    assert c_res["npc_id"] == "npc-vance"
    assert c_res["raw_response"]

    mcp_srv.emit_npc_speech("npc-vance", "这份记录跟我昨天看到的症状一致。", kp_cue="她推了推桌上的便笺。")
    turns = db.list_npc_turns("npc-vance")
    assert len(turns) == 1
    assert turns[0]["raw_response"] == c_res["raw_response"]
    assert turns[0]["polished_dialogue"] == "这份记录跟我昨天看到的症状一致。"

    # Unsynced polished echo pops once so NPC learns its exact spoken line on next turn
    unsynced = db.pop_unsynced_polished_lines("npc-vance")
    assert len(unsynced) == 1
    assert unsynced[0]["polished_dialogue"] == "这份记录跟我昨天看到的症状一致。"
    assert db.pop_unsynced_polished_lines("npc-vance") == []

    # Dual-track compaction block preserves BOTH raw thought and KP-polished spoken words
    dual_text = _format_npc_dual_turns_block(db.list_npc_turns("npc-vance", limit=6))
    assert c_res["raw_response"] in dual_text
    assert "这份记录跟我昨天看到的症状一致。" in dual_text

    # 3. Self-scoped npc_memory_server ONLY sees & updates its own bound NPC
    monkeypatch.setattr(npc_mcp, "DB", db)
    monkeypatch.setattr(npc_mcp, "_NPC_ID", "npc-vance")
    own = npc_mcp.read_my_memory()
    assert own["npc_id"] == "npc-vance"
    assert "亚瑟" not in str(own)
    assert "绝密真相底座" not in str(own)
    assert len(own["recent_turns"]) == 1
    assert own["recent_turns"][0]["my_actual_spoken_words"] == "这份记录跟我昨天看到的症状一致。"

    npc_mcp.save_my_memory("我刚刚看过了冯教授的手记，确认他对病症判断很准。", current_plan="下午一点同去泵站")
    assert "冯教授" in db.get_core_npc("npc-vance")["memory_md"]
    assert db.get_core_npc("npc-arthur")["memory_md"] == "亚瑟私密记忆……"

    # 4. Per-NPC document whitelist: NPC sees ONLY its own / shared documents, never private player letters!
    mcp_srv.deliver_handout(
        file_name="private_letter.md",
        title="私人密信",
        category="letter",
        summary="只给调查员看的信",
        paragraphs=["绝密私信正文"],
    )
    mcp_srv.deliver_handout(
        file_name="vance_ledger.xlsx",
        title="万斯的核账抄件",
        category="ledger",
        summary="万斯包里的账页",
        ledger_columns=["日期", "数量"],
        ledger_rows=[["11-10", "2吨水泥"]],
        known_to_npc_ids=["npc-vance"],
    )

    vance_docs = npc_mcp.read_my_documents()
    assert vance_docs["count"] == 1
    assert vance_docs["documents"][0]["title"] == "万斯的核账抄件"
    assert vance_docs["documents"][0]["rows"] == [["11-10", "2吨水泥"]]

    # Once player shows the private letter to Vance, grant_npc_document_access unlocks it ONLY for Vance
    mcp_srv.grant_npc_document_access("私人密信", ["npc-vance"])
    assert npc_mcp.read_my_documents()["count"] == 2

    monkeypatch.setattr(npc_mcp, "_NPC_ID", "npc-arthur")
    assert npc_mcp.read_my_documents()["count"] == 0


def test_player_message_with_multiple_attached_notes(tmp_path: Path, monkeypatch):
    from app import main as app_main

    project_root = tmp_path / "proj"
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp").mkdir(parents=True)
    mgr = CampaignManager(project_root)
    meta = mgr.create_campaign(preference="测试多条手记引用", use_real_event_search=False)
    cid = meta["id"]

    captured: list[str] = []
    monkeypatch.setattr(app_main, "campaign_mgr", mgr)

    async def _capture_turn(campaign_id: str, prompt: str, scene_tag=None):
        captured.append(prompt)
        return {"entry": None}

    monkeypatch.setattr(app_main, "_run_kp_turn", _capture_turn)

    notes_payload = [
        {"id": "n1", "quote": "11月10日领了2吨水泥", "comment": "和账本不符", "source": "泵站副本", "createdAt": "10:55"},
        {"id": "n2", "quote": "", "comment": "生石灰能溶解丝状物", "source": "随记", "createdAt": "12:10"},
    ]

    with TestClient(app_main.app) as client:
        res = client.post(
            f"/api/campaigns/{cid}/message",
            json={"text": "我把这两条笔记翻给万斯看", "attachedNotes": notes_payload},
        )
        assert res.status_code == 200
        entry = res.json()["playerEntry"]
        assert len(entry["attachedNotes"]) == 2
        assert captured
        assert "11月10日领了2吨水泥" in captured[0]
        assert "生石灰能溶解丝状物" in captured[0]
        assert "consult_core_npc" in captured[0]


def test_character_board_upsert_preserves_player_notes(tmp_path: Path, monkeypatch):
    cdir = tmp_path / "camp-chars"
    cdir.mkdir()
    db = CampaignDB(cdir)
    monkeypatch.setattr(mcp_srv, "_CAMPAIGN_DIR", cdir)
    monkeypatch.setattr(mcp_srv, "_BRIDGE_URL", "")
    monkeypatch.setattr(mcp_srv, "DB", db)

    res1 = mcp_srv.update_character_board(
        characters_upsert=[
            {
                "id": "eleanor_vance",
                "name": "埃莉诺·万斯",
                "role": "审计员",
                "avatarTone": "teal",
                "metAt": "第 1 日 · 10:37",
                "stance": "合作谨慎",
                "summary": "持总委员会停机复勘令前来核查泵站。",
            }
        ],
        relations_upsert=[
            {
                "id": "rel-inv-vance",
                "fromId": "investigator",
                "toId": "eleanor_vance",
                "label": "共同查访泵站",
                "tone": "ally",
            }
        ],
    )
    assert res1["charactersCount"] == 1
    assert res1["relationsCount"] == 1

    # Simulate player saving a personal note on Vance
    board = db.get_kv("character_board")
    board["characters"][0]["playerNote"] = "目前表现专业可信"
    db.set_kv("character_board", board)

    # Subsequent KP upsert MUST preserve the player's personal note
    mcp_srv.update_character_board(
        characters_upsert=[
            {
                "id": "eleanor_vance",
                "name": "埃莉诺·万斯",
                "stance": "信任合作",
                "summary": "已共同进入泵站封存原版账簿。",
            }
        ]
    )
    after = db.get_kv("character_board")
    assert after["characters"][0]["stance"] == "信任合作"
    assert after["characters"][0]["playerNote"] == "目前表现专业可信"


def test_on_demand_npc_history_with_offstage_darkline_and_first_touch_briefing(tmp_path: Path, monkeypatch):
    cdir = tmp_path / "camp-anti-amnesia"
    cdir.mkdir()
    db = CampaignDB(cdir)
    monkeypatch.setattr(mcp_srv, "_CAMPAIGN_DIR", cdir)
    monkeypatch.setattr(mcp_srv, "_BRIDGE_URL", "")
    monkeypatch.setattr(mcp_srv, "DB", db)
    mcp_srv._BRIEFED_NPCS_THIS_SESSION.clear()

    mcp_srv.register_core_npc("silas_finch", "塞拉斯·芬奇牧师", "教区牧师", initial_memory_md="私密记忆")
    mcp_srv.register_core_npc("eleanor_vance", "埃莉诺·万斯", "审计员", initial_memory_md="万斯记忆")
    mcp_srv.update_character_board(
        characters_upsert=[
            {
                "id": "silas_finch",
                "name": "塞拉斯·芬奇牧师",
                "role": "教区牧师",
                "metAt": "第 1 日 · 13:05 哈德威克纹章旅店",
                "stance": "礼貌试探",
                "summary": "在旅店吧台初见，自报医学专家冯医生。",
            }
        ]
    )
    # Add private playerNote (must NOT leak to KP!) and try overwriting metAt (must stay immutable!)
    board = db.get_kv("character_board")
    board["characters"][0]["playerNote"] = "玩家私密怀疑：这牧师绝对有问题"
    db.set_kv("character_board", board)

    mcp_srv.update_character_board(
        characters_upsert=[
            {
                "id": "silas_finch",
                "name": "塞拉斯·芬奇牧师",
                "metAt": "第 1 日 · 14:33 牧师住宅门廊",
                "stance": "温和克制",
            }
        ]
    )
    saved_finch = db.get_kv("character_board")["characters"][0]
    assert saved_finch["metAt"] == "第 1 日 · 13:05 哈德威克纹章旅店"
    assert saved_finch["playerNote"] == "玩家私密怀疑：这牧师绝对有问题"

    # Record spoken dialogue turns + offstage darkline + delayed intel
    db.append_npc_turn("silas_finch", "第 1 日 · 13:05", "dialogue", "旅店", "内心", "原来是冯医生，失敬。")
    db.append_npc_turn("silas_finch", "第 1 日 · 13:10", "dialogue", "告别", "内心", "往后去牧师住宅找我便是。")
    db.append_npc_turn("silas_finch", "第 1 日 · 13:30", "offstage", "幕后", "暗线：把短铁撬锁回杂物橱。", "")
    db.append_npc_turn("eleanor_vance", "第 1 日 · 13:00", "dialogue", "旅店", "内心", "先核对原簿再动身。")
    mcp_srv.schedule_delayed_intel("silas_finch", "泵站帮工", "外地医生和万斯刚去过泵站", 20)

    # 1. read_kp_memo returns ultra-thin met_characters only (zero bulk dump, zero private playerNote!)
    memo = mcp_srv.read_kp_memo()
    assert len(memo["met_characters"]) == 1
    assert memo["met_characters"][0]["metAt"] == "第 1 日 · 13:05 哈德威克纹章旅店"
    assert "玩家私密怀疑" not in str(memo["met_characters"])

    # 2. On-demand get_npc_history supports multiple NPCs & includes both dialogue + offstage darkline + delayed_intels
    hist = mcp_srv.get_npc_history(["silas_finch", "eleanor_vance"], include_offstage=True)
    assert hist["count"] == 2
    finch_bundle = hist["characters"][0]
    assert any("原来是冯医生" in line for line in finch_bundle["dialogue_history"])
    assert any("短铁撬" in line for line in finch_bundle["offstage_darkline"])
    assert len(finch_bundle["delayed_intels"]) == 1
    assert "玩家私密怀疑" not in str(finch_bundle)

    # 3. First-touch auto-briefing in consult_core_npc (attaches on 1st call, omits on 2nd!)
    mcp_srv._BRIEFED_NPCS_THIS_SESSION.clear()
    c1 = mcp_srv.consult_core_npc("silas_finch", "冯医生再次登门拜访", mode="dialogue")
    assert "kp_briefing_history" in c1
    assert any("原来是冯医生" in line for line in c1["kp_briefing_history"]["dialogue_history"])
    assert any("短铁撬" in line for line in c1["kp_briefing_history"]["offstage_darkline"])

    c2 = mcp_srv.consult_core_npc("silas_finch", "第二句寒暄", mode="dialogue")
    assert "kp_briefing_history" not in c2

    # 4. Dark-line trigger in advance_time auto-attaches affected_npc_histories when delayed intel arrives!
    adv = mcp_srv.advance_time(25)
    assert len(adv["due_intels"]) == 1
    assert len(adv["affected_npc_histories"]) == 1
    assert adv["affected_npc_histories"][0]["npc_id"] == "silas_finch"


def test_npc_default_8_turns_and_self_scoped_keyword_search(tmp_path: Path, monkeypatch):
    from mcp_server import npc_memory_server as npc_mcp

    cdir = tmp_path / "camp-npc-search"
    cdir.mkdir()
    db = CampaignDB(cdir)
    monkeypatch.setattr(npc_mcp, "DB", db)

    db.upsert_core_npc("silas_finch", "塞拉斯·芬奇牧师", "教区牧师", memory_md="核心记忆")
    db.upsert_core_npc("eleanor_vance", "埃莉诺·万斯", "审计员", memory_md="万斯记忆")

    # Add 12 turns for Finch: earliest turn mentions "旧钟楼钥匙", turns 2..12 are ordinary chatter
    db.append_npc_turn("silas_finch", "第 1 日 · 09:00", "dialogue", "早间偶遇", "想起旧钟楼钥匙", "旧钟楼钥匙在我书房抽屉里。")
    for i in range(2, 13):
        db.append_npc_turn("silas_finch", f"第 1 日 · {10 + i // 2:02d}:{i % 2 * 30:02d}", "dialogue", f"日常场景{i}", f"想法{i} 钥匙", f"普通对话第{i}轮")

    # Add another NPC's turn containing a secret keyword that Finch must NEVER see
    db.append_npc_turn("eleanor_vance", "第 1 日 · 11:00", "dialogue", "秘密会面", "暗藏的蓝皮账本", "蓝皮账本在公文包里。")

    monkeypatch.setattr(npc_mcp, "_NPC_ID", "silas_finch")

    # 1. Default read_my_memory returns exactly the latest 8 turns (so turn 1 is outside default window)
    mem = npc_mcp.read_my_memory()
    assert len(mem["recent_turns"]) == 8
    assert all("旧钟楼钥匙" not in t["my_actual_spoken_words"] for t in mem["recent_turns"])

    # 2. Keyword search finds the old turn (>8 turns ago) cleanly
    found = npc_mcp.search_my_past_turns("旧钟楼 钥匙", limit=3)
    assert found["count"] >= 1
    assert any("旧钟楼钥匙" in m["my_actual_spoken_words"] for m in found["matches"])

    # 3. Hard cap: even if NPC asks for limit=10 on a common keyword, strictly clamped to <= 3 turns!
    capped = npc_mcp.search_my_past_turns("钥匙", limit=10)
    assert capped["count"] <= 3

    # 4. Strict isolation: Finch CANNOT search Vance's turns!
    leaked = npc_mcp.search_my_past_turns("蓝皮账本", limit=3)
    assert leaked["count"] == 0


def test_silent_character_board_refresh_adds_zero_stream_entries(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main as app_main

    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(preference="静默人物刷新测试")
    cid = meta["id"]
    db = cm.get_db(cid)
    db.append_stream_entry({"id": "e-1", "type": "kp_narration", "timestamp": "14:00", "content": "你认识了新人物老汤姆。"})
    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    class _FakeHandle:
        session_id = "fake-sid"

    async def _fake_ensure(campaign_id: str):
        return _FakeHandle()

    async def _fake_send_prompt(handle, prompt: str, suppress_stream: bool = False, timeout: int = 150):
        assert suppress_stream is True
        assert "严禁输出任何剧情正文" in prompt
        # Simulate KP calling update_character_board silently
        db.set_kv(
            "character_board",
            {
                "characters": [
                    {
                        "id": "tom_claxton",
                        "name": "老汤姆·克拉克斯顿",
                        "role": "泵站司炉",
                        "avatarInitials": "汤",
                        "avatarTone": "slate",
                        "metAt": "第 1 日 · 14:00 泵站",
                        "stance": "警惕寡言",
                        "summary": "在泵站见过的老司炉。",
                        "playerNote": "",
                    }
                ],
                "relations": [],
            },
        )
        return "已整理"

    monkeypatch.setattr(app_main, "_ensure_campaign_session", _fake_ensure)
    monkeypatch.setattr(app_main.acp_mgr, "send_prompt", _fake_send_prompt)

    client = TestClient(app_main.app)
    before_count = len(db.list_stream_entries())
    resp = client.post(f"/api/campaigns/{cid}/characters/refresh")
    assert resp.status_code == 200
    data = resp.json()
    assert data["refreshed"] is True
    assert len(data["characterBoard"]["characters"]) == 1
    assert data["characterBoard"]["characters"][0]["id"] == "tom_claxton"
    # Critical guarantee: ZERO extra entries added to main chat stream!
    assert len(db.list_stream_entries()) == before_count


def test_mandatory_sanity_and_combat_dice_cannot_be_skipped(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main as app_main

    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(preference="强制检定锁测试")
    cid = meta["id"]
    db = cm.get_db(cid)
    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    async def _noop_kp(*args, **kwargs):
        return {"entry": None}

    monkeypatch.setattr(app_main, "_run_kp_turn", _noop_kp)
    client = TestClient(app_main.app)

    # 1. Pending sanity check MUST block freeform send with 409
    db.create_pending_roll("roll-sc", {"id": "roll-sc", "kind": "sanity", "title": "理智检定"})
    db.append_stream_entry(
        {
            "id": "card-roll-sc",
            "type": "dice_card",
            "timestamp": "15:00",
            "status": "pending",
            "request": {"id": "roll-sc", "kind": "sanity", "title": "理智检定"},
        }
    )
    r_sc = client.post(f"/api/campaigns/{cid}/message", json={"text": "我假装没看见转身走"})
    assert r_sc.status_code == 409
    assert "理智检定" in r_sc.json()["detail"]

    # Resolve SC, then insert combat_defense -> MUST also block with 409
    db.update_stream_entry("card-roll-sc", lambda e: {**e, "status": "resolved"})
    db.create_pending_roll("roll-cb", {"id": "roll-cb", "kind": "combat_defense", "title": "近战防御"})
    db.append_stream_entry(
        {
            "id": "card-roll-cb",
            "type": "dice_card",
            "timestamp": "15:01",
            "status": "pending",
            "request": {"id": "roll-cb", "kind": "combat_defense", "title": "近战防御"},
        }
    )
    r_cb = client.post(f"/api/campaigns/{cid}/message", json={"text": "我先聊两句"})
    assert r_cb.status_code == 409
    assert "近战受击应对" in r_cb.json()["detail"]

    # Resolve combat_defense, then insert voluntary skill check -> MUST stay skippable (200)
    db.update_stream_entry("card-roll-cb", lambda e: {**e, "status": "resolved"})
    db.create_pending_roll("roll-sk", {"id": "roll-sk", "kind": "skill", "title": "侦查"})
    db.append_stream_entry(
        {
            "id": "card-roll-sk",
            "type": "dice_card",
            "timestamp": "15:02",
            "status": "pending",
            "request": {"id": "roll-sk", "kind": "skill", "title": "侦查"},
        }
    )
    r_sk = client.post(f"/api/campaigns/{cid}/message", json={"text": "算了不查了，直接离开"})
    assert r_sk.status_code == 200
    entries = db.list_stream_entries()
    sk_card = next(e for e in entries if e["id"] == "card-roll-sk")
    assert sk_card["status"] == "skipped"


def test_handout_possession_and_present_to_npc(tmp_path: Path, monkeypatch):
    import json
    from fastapi.testclient import TestClient
    from app import main as app_main
    from mcp_server import server as mcp_srv

    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(preference="档案出示与收回测试")
    cid = meta["id"]
    cdir = cm.campaign_dir(cid)
    db = cm.get_db(cid)
    monkeypatch.setattr(app_main, "campaign_mgr", cm)
    monkeypatch.setattr(mcp_srv, "DB", db)
    monkeypatch.setattr(mcp_srv, "_CAMPAIGN_DIR", cdir)
    monkeypatch.setattr(mcp_srv, "_push_ui_event", lambda *a, **kw: None)

    captured_prompts: list[str] = []

    async def _capture_kp(campaign_id: str, prompt: str, *args, **kwargs):
        captured_prompts.append(prompt)
        return {"entry": None}

    monkeypatch.setattr(app_main, "_run_kp_turn", _capture_kp)
    client = TestClient(app_main.app)

    # 1. Deliver a held handout via MCP
    deliv = mcp_srv.deliver_handout(
        title="十一月泵站原簿",
        category="letter",
        file_name="sealed_ledger.md",
        summary="记录着 11 月 12 日夜间反常排水读数的原簿",
        sender="泵站值班房",
        dateline="1924-11-12",
        paragraphs=["23:15 主泵停机十五分钟，水压读数回落。"],
    )
    assert deliv["delivered"] is True
    ho_id = deliv["handout_id"]
    ho_created = db.get_handout(ho_id)
    assert ho_created is not None
    assert ho_created["possession"] == "held"

    # 2. Presenting a held handout succeeds (200) and forwards content + grant_npc_document_access reminder
    r_ok = client.post(
        f"/api/campaigns/{cid}/message",
        json={"text": "你看这一页的停机时间。", "attachedHandoutIds": [ho_id]},
    )
    assert r_ok.status_code == 200
    pe = r_ok.json()["playerEntry"]
    assert len(pe["attachedHandouts"]) == 1
    assert pe["attachedHandouts"][0]["id"] == ho_id
    assert len(captured_prompts) == 1
    assert "十一月泵站原簿" in captured_prompts[0]
    assert "23:15 主泵停机十五分钟" in captured_prompts[0]
    assert "grant_npc_document_access" in captured_prompts[0]

    # 3. KP marks handout as returned (single copy taken back; readable as memory only)
    upd = mcp_srv.update_handout_possession(
        ho_id, "returned", "原簿已被站长收走锁回铁柜，无副本"
    )
    assert upd["updated"] is True
    assert upd["possession"] == "returned"
    ho_after = db.get_handout(ho_id)
    assert ho_after is not None
    assert ho_after["possession"] == "returned"
    assert "铁柜" in ho_after["possessionNote"]

    # 4. Attempting to present a returned handout is strictly rejected with 400
    r_blocked = client.post(
        f"/api/campaigns/{cid}/message",
        json={"text": "我把原簿递给他看。", "attachedHandoutIds": [ho_id]},
    )
    assert r_blocked.status_code == 400
    assert "原件已收回" in r_blocked.json()["detail"]

    # 5. Player manually toggles possession back to held via REST API -> presenting works again
    r_toggle = client.put(
        f"/api/campaigns/{cid}/handouts/{ho_id}/possession",
        json={"possession": "held", "possessionNote": ""},
    )
    assert r_toggle.status_code == 200
    assert r_toggle.json()["handout"]["possession"] == "held"

    r_ok2 = client.post(
        f"/api/campaigns/{cid}/message",
        json={"text": "", "attachedHandoutIds": [ho_id]},
    )
    assert r_ok2.status_code == 200
    assert "随身档案" in r_ok2.json()["playerEntry"]["content"]


def test_http_mcp_keeper_and_npc_endpoints(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main as app_main

    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(preference="HTTP MCP 毫秒连接测试")
    cid = meta["id"]
    db = cm.get_db(cid)
    db.upsert_core_npc("silas_finch", "芬奇牧师", "教区牧师", memory_md="初始记忆")
    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    client = TestClient(app_main.app)

    # 1. Keeper HTTP MCP: initialize -> notifications/initialized -> tools/list -> tools/call
    r_init = client.post(
        f"/mcp/keeper/{cid}",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
    )
    assert r_init.status_code == 200
    assert r_init.json()["result"]["serverInfo"]["name"] == "coc7-keeper-mcp"

    r_notif = client.post(
        f"/mcp/keeper/{cid}",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert r_notif.status_code == 202

    r_list = client.post(
        f"/mcp/keeper/{cid}",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    )
    assert r_list.status_code == 200
    tool_names = [t["name"] for t in r_list.json()["result"]["tools"]]
    assert "request_player_roll" in tool_names
    assert "update_handout_possession" in tool_names
    assert len(tool_names) >= 35

    r_call = client.post(
        f"/mcp/keeper/{cid}",
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "update_kp_memo", "arguments": {"memo_markdown": "HTTP MCP 写入验证"}},
        },
    )
    assert r_call.status_code == 200
    assert r_call.json()["result"].get("isError") is False
    assert db.get_kv("kp_memo") == "HTTP MCP 写入验证"

    # 2. NPC HTTP MCP: strictly isolated to silas_finch
    r_npc_list = client.post(
        f"/mcp/npc/{cid}/silas_finch",
        json={"jsonrpc": "2.0", "id": 10, "method": "tools/list", "params": {}},
    )
    assert r_npc_list.status_code == 200
    npc_tools = [t["name"] for t in r_npc_list.json()["result"]["tools"]]
    assert set(npc_tools) == {
        "read_my_memory",
        "save_my_memory",
        "read_my_documents",
        "search_my_past_turns",
        "set_my_alarm",
        "cancel_my_alarm",
    }

    r_npc_read = client.post(
        f"/mcp/npc/{cid}/silas_finch",
        json={
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {"name": "read_my_memory", "arguments": {}},
        },
    )
    assert r_npc_read.status_code == 200
    assert "初始记忆" in str(r_npc_read.json()["result"])


def test_anti_cheat_undo_guards_and_safe_rollback(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main as app_main
    from mcp_server import server as mcp_srv

    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(preference="防作弊撤回测试")
    cid = meta["id"]
    cdir = cm.campaign_dir(cid)
    db = cm.get_db(cid)
    monkeypatch.setattr(app_main, "campaign_mgr", cm)
    monkeypatch.setattr(mcp_srv, "DB", db)
    monkeypatch.setattr(mcp_srv, "_CAMPAIGN_DIR", cdir)
    monkeypatch.setattr(mcp_srv, "_push_ui_event", lambda *a, **kw: None)

    async def _noop_kp(*args, **kwargs):
        return {"entry": None}

    monkeypatch.setattr(app_main, "_run_kp_turn", _noop_kp)
    client = TestClient(app_main.app)

    # 1. Pure narration / error turn -> ALLOWED, removes turn + clears acpSessionId + restores text
    db.set_acp_session_id("sid-before-undo")
    r_send = client.post(f"/api/campaigns/{cid}/message", json={"text": "我准备再去问问牧师"})
    assert r_send.status_code == 200
    db.append_stream_entry({"id": "kp-err-1", "type": "kp_narration", "timestamp": "15:02", "content": "【系统提示：MCP 工具连接中断】"})

    r_undo = client.post(f"/api/campaigns/{cid}/undo-last-turn")
    assert r_undo.status_code == 200
    udata = r_undo.json()
    assert udata["undone"] is True
    assert udata["restoredText"] == "我准备再去问问牧师"
    assert db.list_stream_entries() == []
    assert db.get_meta().get("acpSessionId") is None

    # 2. Turn with previewed (even unconfirmed!) dice -> BLOCKED (409)
    client.post(f"/api/campaigns/{cid}/message", json={"text": "我仔细检查桌脚"})
    db.create_pending_roll("r-prev", {"id": "r-prev", "kind": "skill", "title": "侦查", "skillName": "侦查", "skillValue": 60, "difficulty": "regular", "bonusPenalty": 0})
    db.append_stream_entry({
        "id": "card-r-prev",
        "type": "dice_card",
        "timestamp": "15:03",
        "status": "pending",
        "request": {"id": "r-prev", "kind": "skill", "title": "侦查"},
        "preview": {"rolled": 88, "outcome": "fail"},
    })
    assert client.post(f"/api/campaigns/{cid}/undo-last-turn").status_code == 409

    # 3. Turn with mandatory SC card -> BLOCKED (409)
    db.delete_stream_entries(["card-r-prev"])
    client.post(f"/api/campaigns/{cid}/message", json={"text": "我推开地下室铁门"})
    db.append_stream_entry({
        "id": "card-r-sc",
        "type": "dice_card",
        "timestamp": "15:04",
        "status": "pending",
        "request": {"id": "r-sc", "kind": "sanity", "title": "理智检定"},
    })
    assert client.post(f"/api/campaigns/{cid}/undo-last-turn").status_code == 409

    # 4. Turn with hidden roll -> BLOCKED (409) and NEVER leaks "暗骰" in error message!
    db.delete_stream_entries(["card-r-sc"])
    client.post(f"/api/campaigns/{cid}/message", json={"text": "我盯着他的眼睛观察神色"})
    mcp_srv.hidden_roll("心理学", difficulty="regular")
    r_hid = client.post(f"/api/campaigns/{cid}/undo-last-turn")
    assert r_hid.status_code == 409
    assert "暗骰" not in r_hid.json()["detail"]

    # 5. Turn with NPC speech -> BLOCKED (409)
    client.post(f"/api/campaigns/{cid}/message", json={"text": "你昨晚在哪儿？"})
    db.append_stream_entry({"id": "npc-1", "type": "npc_speech", "timestamp": "15:05", "npcId": "silas_finch", "npcName": "芬奇牧师", "dialogue": "一直在书房。"})
    assert client.post(f"/api/campaigns/{cid}/undo-last-turn").status_code == 409

    # 6. Turn with unrolled voluntary skill card -> ALLOWED and cleans pending_rolls
    client.post(f"/api/campaigns/{cid}/message", json={"text": "我打错字了想重说"})
    db.create_pending_roll("r-vol", {"id": "r-vol", "kind": "skill", "title": "侦查"})
    db.append_stream_entry({
        "id": "card-r-vol",
        "type": "dice_card",
        "timestamp": "15:06",
        "status": "pending",
        "request": {"id": "r-vol", "kind": "skill", "title": "侦查"},
    })
    r_vol_undo = client.post(f"/api/campaigns/{cid}/undo-last-turn")
    assert r_vol_undo.status_code == 200
    assert db.get_pending_roll("r-vol") is None


def test_inventory_transfer_routes_to_kp_without_silent_mutation(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main as app_main

    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(preference="物品多选切换由KP裁定测试")
    cid = meta["id"]
    db = cm.get_db(cid)
    sheet = db.get_kv("investigator_sheet")
    sheet["gear"] = ["手电筒", "医学出诊包", "玻璃样本瓶"]
    sheet["stashedGear"] = [
        {"item": "沉重皮箱", "location": "哈德威克纹章旅店二楼房间"},
        {"item": "备用煤油灯", "location": "默里迪斯诊所候诊室"},
    ]
    db.set_kv("investigator_sheet", sheet)
    db.update_meta({"location": "默里迪斯诊所化验室"})
    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    captured: list[str] = []

    async def _capture_kp(campaign_id: str, prompt: str, *args, **kwargs):
        captured.append(prompt)
        return {"entry": None}

    monkeypatch.setattr(app_main, "_run_kp_turn", _capture_kp)
    client = TestClient(app_main.app)

    # 1. Multi-item stash -> routes to KP with both items & target location, does NOT silently mutate sheet!
    r_stash = client.post(
        f"/api/campaigns/{cid}/inventory/transfer",
        json={"direction": "stash", "items": ["手电筒", "玻璃样本瓶"], "location": "诊所实验台抽屉"},
    )
    assert r_stash.status_code == 200
    assert "手电筒、玻璃样本瓶" in r_stash.json()["playerEntry"]["content"]
    assert len(captured) == 1
    assert "诊所实验台抽屉" in captured[0]
    assert "update_investigator_sheet" in captured[0]
    assert "无论能否切换" in captured[0]
    # Must NOT have mutated gear before KP judges!
    assert db.get_kv("investigator_sheet")["gear"] == ["手电筒", "医学出诊包", "玻璃样本瓶"]

    # 2. Multi-item retrieve -> includes exact stored locations of each item for KP judgment
    r_ret = client.post(
        f"/api/campaigns/{cid}/inventory/transfer",
        json={"direction": "retrieve", "items": ["沉重皮箱", "备用煤油灯"]},
    )
    assert r_ret.status_code == 200
    assert len(captured) == 2
    assert "哈德威克纹章旅店二楼房间" in captured[1]
    assert "默里迪斯诊所候诊室" in captured[1]
    assert len(db.get_kv("investigator_sheet")["stashedGear"]) == 2

    # 3. Blocked during mandatory sanity check (409)
    db.append_stream_entry(
        {
            "id": "card-sc-inv",
            "type": "dice_card",
            "timestamp": "16:45",
            "status": "pending",
            "request": {"id": "sc-inv", "kind": "sanity", "title": "理智检定"},
        }
    )
    r_locked = client.post(
        f"/api/campaigns/{cid}/inventory/transfer",
        json={"direction": "stash", "items": ["手电筒"], "location": "桌上"},
    )
    assert r_locked.status_code == 409


def test_parse_agy_usage_json_and_graceful_fallback():
    import json
    from app.acp_client import parse_agy_usage_json

    sample = json.dumps(
        {
            "status": "SUCCESS",
            "command": {
                "name": "usage",
                "data": {
                    "description": "Weekly and 5-hour limits.",
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "description": "Models within this group: Gemini 4 Hydrogen",
                            "buckets": [
                                {
                                    "id": "gemini-weekly",
                                    "name": "Weekly Limit Remaining",
                                    "window": "weekly",
                                    "remaining_fraction": 0.6149,
                                    "reset_time": "2026-12-09T08:53:33Z",
                                },
                                {
                                    "id": "gemini-5h",
                                    "name": "Five Hour Limit Remaining",
                                    "window": "5h",
                                    "remaining_fraction": 0.8642,
                                    "reset_time": "2026-12-05T09:00:17Z",
                                },
                            ],
                        }
                    ],
                },
            },
        }
    )
    parsed = parse_agy_usage_json(sample)
    assert parsed["supported"] is True
    assert len(parsed["groups"]) == 1
    buckets = parsed["groups"][0]["buckets"]
    # 5h sorted first, weekly second
    assert [b["label"] for b in buckets] == ["5h", "周"]
    assert [b["remainingPercent"] for b in buckets] == [86, 61]

    # Unsupported / error / garbage outputs gracefully hide quota UI
    assert parse_agy_usage_json("")["supported"] is False
    assert parse_agy_usage_json("unknown command: usage")["supported"] is False
    assert parse_agy_usage_json('{"status":"ERROR","command":{"data":{"groups":[]}}}')["supported"] is False


def test_silent_handout_refresh_and_targeted_backfill_adds_zero_stream_entries(
    tmp_path: Path, monkeypatch
):
    from fastapi.testclient import TestClient
    from app import main as app_main
    from mcp_server import server as mcp_srv

    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(preference="静默同步与指定补录档案测试")
    cid = meta["id"]
    db = cm.get_db(cid)
    db.append_stream_entry(
        {
            "id": "p-1",
            "type": "player_action",
            "timestamp": "17:30",
            "content": "我起草了一份知情同意书，请阿尔菲按了手印后收进随身文件夹。",
        }
    )
    db.append_stream_entry(
        {
            "id": "kp-1",
            "type": "kp_narration",
            "timestamp": "17:32",
            "content": "阿尔菲颤抖着在横线上按下了拇指印，默里迪斯医生作证签字，你将纸页叠好收进大衣内袋。",
        }
    )
    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    # Bind MCP context to this campaign
    cdir = cm.campaign_dir(cid)

    captured_prompts: list[tuple[str, bool]] = []
    mode = {"step": "silent_auto"}

    async def _fake_ensure(campaign_id: str):
        return object()

    async def _fake_send(handle, prompt: str, suppress_stream: bool = False, timeout: int = 150):
        captured_prompts.append((prompt, suppress_stream))
        with mcp_srv.use_campaign_context(db, cdir, cm.history_file, bridge_url=""):
            if mode["step"] == "silent_auto":
                mcp_srv.deliver_handout(
                    file_name="alfie_consent.md",
                    title="阿尔菲·格里芬的口头知情同意书",
                    category="letter",
                    summary="手写知情同意书",
                    paragraphs=["兹证明阿尔菲·格里芬自愿接受检查。"],
                    silent=True,
                )
            elif mode["step"] == "targeted_stray_fallback":
                # Deliberately omit silent=True to verify backend strips stray handout_delivered stream entry
                mcp_srv.deliver_handout(
                    file_name="clinic_lab_copy.md",
                    title="诊所化验单复写联",
                    category="ledger",
                    summary="复写化验联",
                    paragraphs=["样本编号 #04 · 浅绿絮状物"],
                    silent=False,
                )
        return "已核查"

    monkeypatch.setattr(app_main, "_ensure_campaign_session", _fake_ensure)
    monkeypatch.setattr(app_main.acp_mgr, "send_prompt", _fake_send)
    client = TestClient(app_main.app)

    before_stream_count = len(db.list_stream_entries())

    # 1. Auto-scan silent sync
    r1 = client.post(f"/api/campaigns/{cid}/handouts/refresh", json={"hint": ""})
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["refreshed"] is True
    assert d1["changed"] is True
    assert d1["addedCount"] == 1
    assert d1["addedTitles"] == ["阿尔菲·格里芬的口头知情同意书"]
    assert captured_prompts[-1][1] is True  # suppress_stream=True
    assert len(db.list_stream_entries()) == before_stream_count

    # 2. Targeted backfill (even if KP omits silent=True, zero stream pollution!)
    mode["step"] = "targeted_stray_fallback"
    r2 = client.post(
        f"/api/campaigns/{cid}/handouts/refresh",
        json={"hint": "诊所化验单复写联"},
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["changed"] is True
    assert d2["addedCount"] == 1
    assert "诊所化验单复写联" in captured_prompts[-1][0]
    assert "绝不可凭空编造或提前剧透" in captured_prompts[-1][0]
    assert len(db.list_stream_entries()) == before_stream_count
    assert len(db.list_handouts()) == 2

    # 3. No-op when KP decides document was not obtained
    mode["step"] = "noop"
    r3 = client.post(
        f"/api/campaigns/{cid}/handouts/refresh",
        json={"hint": "根本没拿到过的反派密信"},
    )
    assert r3.status_code == 200
    d3 = r3.json()
    assert d3["changed"] is False
    assert d3["addedCount"] == 0
    assert len(db.list_stream_entries()) == before_stream_count

    # 4. Guarded when KP turn is active -> 409
    app_main._active_kp_turns.add(cid)
    try:
        r4 = client.post(f"/api/campaigns/{cid}/handouts/refresh", json={"hint": ""})
        assert r4.status_code == 409
    finally:
        app_main._active_kp_turns.discard(cid)


def test_update_investigator_sheet_in_place_gear_and_stashed_updates(tmp_path: Path):
    from mcp_server import server as mcp_srv

    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(preference="物品原位改写与损耗数量变动测试")
    cid = meta["id"]
    db = cm.get_db(cid)
    cdir = cm.campaign_dir(cid)

    with mcp_srv.use_campaign_context(db, cdir, cm.history_file, bridge_url=""):
        # Seed initial gear & stashed gear
        mcp_srv.update_investigator_sheet(
            gear_add=[
                "厚橡胶防护手套 ×3 副（17:42 消毒拭干收好）",
                "沉木坑原始黑水样瓶（满瓶）",
                "煤油灯",
            ],
            stashed_add=[
                {"item": "石炭酸瓶（500ml）", "location": "马车长椅下", "note": "未开封"},
                {"item": "麻绳（10米）", "location": "马车长椅下"},
            ],
        )

        # 1. In-place gear_update via unique substring & exact match preserves order without duplicates
        res = mcp_srv.update_investigator_sheet(
            gear_update={
                "厚橡胶防护手套": "厚橡胶防护手套 ×2 副（1副已破损丢弃）",
                "沉木坑原始黑水样瓶（满瓶）": "沉木坑原始黑水样瓶（剩余约1/3）",
            },
            stashed_update=[
                {
                    "old_item": "石炭酸瓶",
                    "item": "石炭酸瓶（剩约200ml）",
                    "note": "已用去大半消毒",
                }
            ],
        )
        inv = res["investigator"]
        assert inv["gear"] == [
            "厚橡胶防护手套 ×2 副（1副已破损丢弃）",
            "沉木坑原始黑水样瓶（剩余约1/3）",
            "煤油灯",
        ]
        assert inv["stashedGear"][0] == {
            "item": "石炭酸瓶（剩约200ml）",
            "location": "马车长椅下",
            "note": "已用去大半消毒",
        }

        # 2. gear_remove supports unique substring and runs before gear_add (no stale duplicate)
        res2 = mcp_srv.update_investigator_sheet(
            gear_remove=["煤油灯"],
            gear_add=["煤油灯（玻璃罩裂纹，剩半壶油）"],
        )
        assert res2["investigator"]["gear"][-1] == "煤油灯（玻璃罩裂纹，剩半壶油）"
        assert len(res2["investigator"]["gear"]) == 3


def test_archive_noise_filter_and_structured_4d_anti_repeat(tmp_path: Path):
    from mcp_server.archives import (
        append_structured_history,
        is_noisy_snippet,
        pick_random_region_avoiding_recent,
        read_structured_history,
        reconstruct_openalex_abstract,
    )

    # Pure technical noise filter rejects classified ads, price lists, garbled OCR
    assert is_noisy_snippet("Local Classifieds", "For Sale: three mules, apply at office") is True
    assert is_noisy_snippet("Grain Prices", "Wheat $1.20 Corn $0.85 Oats $0.55 Rye $0.90 Hay $12.00") is True
    assert is_noisy_snippet("OCR", "###@@@!!!~~~^^^%%%***&&&((( )))===+++___---;;;:::") is True
    assert is_noisy_snippet("Point Lynas Lighthouse Log", "Thick coastal fog halted the mail packet for 48 hours.") is False

    # OpenAlex inverted-index abstract reconstruction
    abstract = reconstruct_openalex_abstract({"1931": [0], "flood": [1], "survey": [2], "in": [3], "Hubei": [4]})
    assert abstract == "1931 flood survey in Hubei"

    # Structured 4D anti-repeat history + region avoidance
    hfile = tmp_path / "history.txt"
    append_structured_history(
        hfile,
        summary_line="1924 英国乡村排水泵站 · 厌氧卤水寄生 · 审计掩盖",
        region="eu",
        decade="1920s",
        setting_type="乡村水利泵站",
        anomaly_type="生物寄生",
        conflict_structure="审计查账 vs 地方掩盖",
    )
    append_structured_history(
        hfile,
        summary_line="1933 美国矿镇 · 声学共振 · 工会冲突",
        region="us",
        decade="1930s",
        setting_type="煤矿铁路镇",
        anomaly_type="声学共振",
        conflict_structure="劳资冲突",
    )
    hist = read_structured_history(hfile)
    assert hist["count"] == 2
    assert hist["avoid_dimensions"]["recent_decades"] == ["1920s", "1930s"]
    assert hist["avoid_dimensions"]["recent_anomalies"] == ["生物寄生", "声学共振"]
    # With eu & us recently used, random picker avoids both and selects cn
    assert pick_random_region_avoiding_recent(hfile) == "cn"


def test_disposable_prequel_session_and_short_scope_soft_pacing(tmp_path: Path, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from app import main as app_main

    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(
        preference="",
        use_real_event_search=True,
        campaign_scope="long",
        archive_region="eu",
    )
    cid = meta["id"]
    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    # Verify short-campaign soft pacing only activates for short scope at >= 45 turns
    assert "紧凑短团软收束" not in app_main._build_style_anchor({"campaignScope": "short"}, player_turns=20)
    assert "紧凑短团软收束" in app_main._build_style_anchor({"campaignScope": "short"}, player_turns=45)
    assert "紧凑短团软收束" not in app_main._build_style_anchor({"campaignScope": "standard"}, player_turns=120)
    assert "紧凑短团软收束" not in app_main._build_style_anchor({"campaignScope": "long"}, player_turns=200)

    # Mock ACP sessions to verify disposable prequel session reset before opening briefing
    session_counter = {"n": 0}
    prompts: list[tuple[int, str]] = []
    resets: list[str] = []

    async def _fake_ensure(campaign_id: str):
        session_counter["n"] += 1
        return SimpleNamespace(
            session_id=f"sess-{session_counter['n']}",
            is_fresh_session=True,
            available_models=[],
            current_model_id="",
        )

    async def _fake_reset(campaign_id: str):
        resets.append(campaign_id)

    async def _fake_send(handle, prompt: str, suppress_stream: bool = False, timeout: int = 300):
        prompts.append((session_counter["n"], prompt))
        if session_counter["n"] == 1:
            return "前传归档完成"
        return "1927 年冬，浓雾笼罩着北海岸边的一座旧电报站……请告诉我你想扮演的调查员。"

    monkeypatch.setattr(app_main, "_ensure_campaign_session", _fake_ensure)
    monkeypatch.setattr(app_main.acp_mgr, "reset_campaign_session", _fake_reset)
    monkeypatch.setattr(app_main.acp_mgr, "send_prompt", _fake_send)

    asyncio.run(
        app_main._run_prequel_background(
            cid,
            preference="",
            use_real_event_search=True,
            campaign_scope="long",
            archive_region="eu",
        )
    )

    assert resets == [cid]
    assert len(prompts) == 3
    assert prompts[0][0] == 1  # Session #1a: fast blind-bait default idea
    assert "不要调用任何工具" in prompts[0][1]
    assert "300 字以内" in prompts[0][1]
    assert "随机意象词条" in prompts[0][1]
    assert prompts[1][0] == 1  # Session #1b: contrastive prequel evolution discarding decoy
    assert "反套路发散指令" in prompts[1][1]
    assert "5~6 名" in prompts[1][1]
    assert "不可归约的克苏鲁超自然核心" in prompts[1][1]
    assert "search_web" in prompts[1][1]
    assert prompts[2][0] == 2  # Session #2: clean fresh session for opening briefing!
    assert "read_kp_memo" in prompts[2][1]
    entries = cm.get_db(cid).list_stream_entries()
    assert any("浓雾笼罩" in str(e.get("content", "")) for e in entries)


def test_scifi_sparks_opt_in_custom_count_and_one_shot_lock(tmp_path: Path, monkeypatch):
    from mcp_server import server as mcp_srv
    from mcp_server.archives import _extract_plot_section, _is_valid_scifi_story

    # 0. Lead validator strictly rejects statistics, comics, westerns, and collections
    assert _is_valid_scifi_story("Kurtosis", "Kurtosis refers to the tailedness of a probability distribution in statistics.") is False
    assert _is_valid_scifi_story("Zero Hour", "Zero Hour is a comic book crossover storyline published by DC Comics.") is False
    assert _is_valid_scifi_story("Playgrounds of the Mind", "Playgrounds of the Mind is a 1991 short story collection by Larry Niven.") is False
    assert _is_valid_scifi_story("Think Like a Dinosaur", "Think Like a Dinosaur is a science fiction novelette by James Patrick Kelly.") is True

    # 1. Plot section extraction strips bibliographic intro
    sample_page = (
        "\"The GM Effect\" is a 1965 short story published in Analog.\n\n"
        "Plot summary\n\n"
        "A group of doctors testing a metabolic hormone accidentally unlock ancestral memory in patients.\n\n"
        "Reception\n\n"
        "Critics praised the premise."
    )
    plot = _extract_plot_section(sample_page)
    assert "ancestral memory" in plot
    assert "Critics praised" not in plot

    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)

    # 2. Disabled by default -> tool refuses cleanly without calling network
    m_off = cm.create_campaign(preference="纯经典团", use_scifi_sparks=False)
    db_off = cm.get_db(m_off["id"])
    with mcp_srv.use_campaign_context(db_off, cm.campaign_dir(m_off["id"]), cm.history_file, bridge_url=""):
        r_off = mcp_srv.sample_scifi_sparks(count=4)
        assert r_off["allowed"] is False
        assert r_off["sparks"] == []

    # 3. Enabled -> AI chooses custom count, allowed ONCE, second call hard-blocked!
    live_calls: list[int] = []

    def _fake_live(count=3, topic_hint="", exclude_titles=None, proxy_url=None):
        n = max(1, min(6, int(count)))
        live_calls.append(n)
        return {
            "allowed": True,
            "requestedCount": n,
            "count": n,
            "topicHint": topic_hint,
            "sparks": [
                {"title": f"Obscure Story {i+1}", "source": "EN Wikipedia", "url": "", "plot": f"Plot {i+1}"}
                for i in range(n)
            ],
            "error": "",
        }

    monkeypatch.setattr(mcp_srv, "sample_scifi_sparks_live", _fake_live)
    m_on = cm.create_campaign(preference="科幻缝合测试", use_scifi_sparks=True)
    db_on = cm.get_db(m_on["id"])
    with mcp_srv.use_campaign_context(db_on, cm.campaign_dir(m_on["id"]), cm.history_file, bridge_url=""):
        first = mcp_srv.sample_scifi_sparks(count=5, topic_hint="memory")
        assert first["allowed"] is True
        assert first["count"] == 5
        assert live_calls == [5]

        # Second draw in same campaign MUST be blocked (one-shot lock!)
        second = mcp_srv.sample_scifi_sparks(count=2)
        assert second["allowed"] is False
        assert second["already_drawn"] is True
        assert len(second["previous_sparks"]) == 5
        assert live_calls == [5]  # Never hit network a second time!

        # append_play_history automatically records drawn spark titles for future anti-repeat
        mcp_srv.append_play_history(
            summary_line="测试局",
            region="eu",
            decade="1930s",
            setting_type="诊所",
            anomaly_type="记忆唤醒",
            conflict_structure="隐瞒副作用",
        )
        hist = mcp_srv.read_play_history()
        assert "Obscure Story 1" in hist["avoid_dimensions"]["used_spark_titles"]


def test_start_new_act_numbering_cooldown_and_epilogue(tmp_path: Path):
    project_root = tmp_path / "proj"
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp").mkdir(parents=True)
    cm = CampaignManager(project_root)
    meta = cm.create_campaign(preference="测试切幕", campaign_scope="standard")
    cid = meta["id"]
    db = cm.get_db(cid)
    db.update_meta({"status": "active", "inGameTime": "1924-11-15 09:00", "location": "伊利车站", "weather": "冷雨"})

    with mcp_srv.use_campaign_context(db, cm.campaign_dir(cid), cm.history_file, bridge_url=""):
        r1 = mcp_srv.start_new_act("伊利站台的冷雨")
        assert r1["created"] is True
        assert r1["act"]["number"] == 1
        assert r1["act"]["label"] == "第一幕"
        assert r1["cooldownNote"] is None

        # Calling again immediately (<8 turns) still succeeds but returns soft cooldownNote
        r2 = mcp_srv.start_new_act("泥炭下的暗潮")
        assert r2["act"]["number"] == 2
        assert r2["act"]["label"] == "第二幕"
        assert r2["cooldownNote"] is not None

        # Epilogue does not increment act label and suppresses future act reminders
        rep = mcp_srv.start_new_act("冷雨初歇", kind="epilogue")
        assert rep["act"]["label"] == "尾声"
        assert rep["act"]["kind"] == "epilogue"
        assert db.build_act_reminder_note(current_turns=200) == ""

        entries = db.list_stream_entries()
        dividers = [e for e in entries if e.get("type") == "act_divider"]
        assert [d["label"] for d in dividers] == ["第一幕", "第二幕", "尾声"]
        assert db.get_meta()["currentAct"]["label"] == "尾声"


def test_legacy_act_backfill_and_scope_thresholds_20_50_100_with_reset(tmp_path: Path):
    project_root = tmp_path / "proj"
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp").mkdir(parents=True)
    cm = CampaignManager(project_root)

    # 1. Verify legacy active campaign backfill picks up Act 1 from markdown & increments to Act 2
    meta = cm.create_campaign(preference="老存档兼容", campaign_scope="standard")
    cid = meta["id"]
    db = cm.get_db(cid)
    db.update_meta({"status": "active", "day": 1})
    db.append_stream_entry({"id": "p-1", "type": "player_action", "content": "开始"})
    db.append_stream_entry(
        {
            "id": "kp-legacy-act1",
            "type": "kp_narration",
            "timestamp": "1924-11-15 09:00",
            "content": "### 第一幕：伊利站台的冷雨\n\n冷雨拍打着石板……",
        }
    )
    snap = cm.get_campaign_snapshot(cid)
    assert snap["meta"]["currentAct"]["id"] == "kp-legacy-act1"
    assert snap["meta"]["currentAct"]["label"] == "第一幕"
    assert snap["meta"]["currentAct"]["title"] == "伊利站台的冷雨"

    # Standard threshold = 50: 49 turns since Act 1 -> no reminder; 50 turns -> reminder fires!
    assert db.build_act_reminder_note(current_turns=50) == ""  # baseTurns=1, diff=49
    note_50 = db.build_act_reminder_note(current_turns=51)     # diff=50
    assert "50" in note_50 and "reset_act_reminder" in note_50 and "对话或同一事件中途" in note_50

    with mcp_srv.use_campaign_context(db, cm.campaign_dir(cid), cm.history_file, bridge_url=""):
        # Calling reset_act_reminder clears reminder until another 50 turns pass
        for i in range(51):
            db.append_stream_entry({"id": f"pt-{i}", "type": "player_action", "content": f"turn {i}"})
        res = mcp_srv.reset_act_reminder(reason="当前调查平稳推进，暂无大转折")
        assert res["reset"] is True
        assert res["nextThresholdTurns"] == 50
        assert db.build_act_reminder_note() == ""
        assert db.build_act_reminder_note(current_turns=res["baseTurns"] + 49) == ""
        assert db.build_act_reminder_note(current_turns=res["baseTurns"] + 50) != ""

        # Next start_new_act cleanly becomes 第二幕 (NOT 第一幕!)
        r2 = mcp_srv.start_new_act("周日清晨的薄雾")
        assert r2["act"]["number"] == 2
        assert r2["act"]["label"] == "第二幕"
        assert len(db.get_meta()["acts"]) == 2

    # 2. New campaign finishing chargen -> update_meta(status='active') -> start_new_act MUST start at 第一幕 (NOT 第二幕!)
    m_new = cm.create_campaign(preference="新团第一幕回归测试", campaign_scope="short")
    ndb = cm.get_db(m_new["id"])
    ndb.update_meta({"status": "chargen", "location": "门廊外"})
    ndb.append_stream_entry({"id": "cg-p1", "type": "player_action", "content": "我想当私家侦探"})
    ndb.append_stream_entry({"id": "cg-k1", "type": "kp_narration", "content": "好的，这是你的三组基础属性。"})
    ndb.append_stream_entry({"id": "cg-p2", "type": "player_action", "content": "选第三组，确定车卡"})
    ndb.update_meta({"status": "active"})
    with mcp_srv.use_campaign_context(ndb, cm.campaign_dir(m_new["id"]), cm.history_file, bridge_url=""):
        first_act = mcp_srv.start_new_act("风暴前夜的门廊")
        assert first_act["act"]["number"] == 1
        assert first_act["act"]["label"] == "第一幕"
        assert len(ndb.get_meta()["acts"]) == 1

    # 3. Verify short=20 and long=100 thresholds explicitly
    for scope, expected_thresh in (("short", 20), ("long", 100)):
        m = cm.create_campaign(preference=f"scope-{scope}", campaign_scope=scope)
        sdb = cm.get_db(m["id"])
        sdb.update_meta({"status": "active", "day": 1})
        with mcp_srv.use_campaign_context(sdb, cm.campaign_dir(m["id"]), cm.history_file, bridge_url=""):
            mcp_srv.start_new_act("启幕")
        assert sdb.build_act_reminder_note(current_turns=expected_thresh - 1) == ""
        note = sdb.build_act_reminder_note(current_turns=expected_thresh)
        assert f"{expected_thresh}" in note


def test_post_campaign_novel_generator_anti_spoiler_and_storage(tmp_path: Path, monkeypatch):
    from app import main as app_main
    from app.novel_generator import (
        build_short_novel_prompt,
        compile_campaign_novel_dossier,
        parse_outline_json,
        save_generated_novel,
    )

    project_root = tmp_path / "proj"
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp").mkdir(parents=True)
    cm = CampaignManager(project_root)
    meta = cm.create_campaign(preference="结团小说测试")
    cid = meta["id"]
    db = cm.get_db(cid)
    db.update_meta({"status": "active", "title": "雾夜灯塔", "era": "1927年 · 缅因海岸"})
    db.set_kv("truth_archive", "绝密核心真相：灯塔透镜下埋藏着非欧共鸣晶石。")
    db.upsert_core_npc(
        "npc-keeper",
        "老哈伦",
        "守塔人",
        memory_md="我十年前在礁石洞里藏了那块发光石片。",
        current_plan="绝不让外人上灯室",
    )
    db.append_stream_entry({"id": "p-1", "type": "player_action", "timestamp": "21:00", "content": "我冒雨敲响了灯塔铁门。"})
    db.append_stream_entry({"id": "k-1", "type": "kp_narration", "timestamp": "21:05", "content": "门缝里透出一股咸腥与臭氧味。"})

    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    with TestClient(app_main.app) as client:
        # While active, generating MUST be rejected (409) and coreNpcs MUST stay hidden
        list_active = client.get(f"/api/campaigns/{cid}/novels")
        assert list_active.status_code == 200
        d_active = list_active.json()
        assert d_active["canGenerate"] is False
        assert d_active["coreNpcs"] == []

        blocked = client.post(
            f"/api/campaigns/{cid}/novels/generate",
            json={"povMode": "omniscient", "lengthMode": "short", "includeTruth": True},
        )
        assert blocked.status_code == 409

        # Once archived, novels unlock and coreNpcs become selectable
        db.update_meta({"status": "archived"})
        list_arch = client.get(f"/api/campaigns/{cid}/novels")
        assert list_arch.status_code == 200
        d_arch = list_arch.json()
        assert d_arch["canGenerate"] is True
        assert len(d_arch["coreNpcs"]) == 1
        assert d_arch["coreNpcs"][0]["id"] == "npc-keeper"

        # Dossier respects include_truth flag cleanly
        dossier_no_truth = compile_campaign_novel_dossier(db, include_truth=False)
        assert "非欧共鸣晶石" not in dossier_no_truth["dossierText"]
        assert "发光石片" not in dossier_no_truth["dossierText"]

        dossier_with_truth = compile_campaign_novel_dossier(db, include_truth=True, focus_npc_id="npc-keeper")
        assert "非欧共鸣晶石" in dossier_with_truth["dossierText"]
        assert "发光石片" in dossier_with_truth["dossierText"]
        pov_label, prompt = build_short_novel_prompt(dossier_with_truth, pov_mode="npc", include_truth=True)
        assert "老哈伦" in pov_label and "老哈伦" in prompt

        # Outline parser handles both JSON and fallback
        parsed = parse_outline_json(
            '```json\n{"bookTitle":"雾夜灯塔","chapters":[{"index":1,"title":"铁门","timeframe":"初夜","beats":"敲门"},{"index":2,"title":"晶石","timeframe":"终夜","beats":"真相"}]}\n```',
            "默认名",
            [],
        )
        assert len(parsed["chapters"]) == 2
        assert parsed["bookTitle"] == "雾夜灯塔"

        # Save -> List -> Read -> Delete end-to-end
        rec = save_generated_novel(
            db,
            cm.campaign_dir(cid),
            title="雾夜灯塔",
            markdown_content="# 雾夜灯塔\n\n海风卷着咸腥拍打铁门。",
            pov_mode="npc",
            pov_label="人物视角（老哈伦）",
            length_mode="short",
            include_truth=True,
            npc_id="npc-keeper",
            npc_name="老哈伦",
        )
        assert (cm.campaign_dir(cid) / rec["relativePath"]).is_file()

        got = client.get(f"/api/campaigns/{cid}/novels/{rec['id']}")
        assert got.status_code == 200
        assert "海风卷着咸腥" in got.json()["content"]

        deleted = client.delete(f"/api/campaigns/{cid}/novels/{rec['id']}")
        assert deleted.status_code == 200
        assert not (cm.campaign_dir(cid) / rec["relativePath"]).exists()


def test_mid_turn_undo_cancels_inflight_kp_and_respects_deferred_guards(tmp_path: Path, monkeypatch):
    import asyncio
    from app import main as app_main

    project_root = tmp_path / "proj"
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp").mkdir(parents=True)
    cm = CampaignManager(project_root)
    meta = cm.create_campaign(preference="测试推演中撤回")
    cid = meta["id"]
    db = cm.get_db(cid)
    db.update_meta({"status": "active"})

    monkeypatch.setattr(app_main, "campaign_mgr", cm)
    reset_calls: list[str] = []

    async def _fake_reset(campaign_id: str):
        reset_calls.append(campaign_id)

    monkeypatch.setattr(app_main.acp_mgr, "reset_campaign_session", _fake_reset)

    # Seed a player typo message while KP is actively deducing (no output yet)
    p_entry = {"id": "player-typo-1", "type": "player_action", "timestamp": "09:00", "content": "我去剪弯丝"}
    db.append_stream_entry(p_entry)
    db.set_kv(
        "last_turn_guard",
        {
            "playerEntryId": p_entry["id"],
            "rawText": "我去剪弯丝",
            "day": 1,
            "clockMinutes": 540,
            "vitals": dict((db.get_kv("investigator_sheet") or {}).get("vitals") or {}),
            "madnessState": "清醒",
            "npcTurnCount": 0,
            "secretRollSeq": 0,
        },
    )

    app_main._active_kp_turns.add(cid)
    app_main._active_kp_stream_ids[cid] = "kp-inflight-1"
    try:
        with TestClient(app_main.app) as client:
            # 1. If a forced sanity roll is deferred mid-turn, undo MUST stay blocked (409)
            app_main._deferred_turn_entries[cid] = [
                {
                    "id": "card-sc-1",
                    "type": "dice_card",
                    "status": "pending",
                    "request": {"id": "sc-1", "kind": "sanity", "skillName": "理智检定"},
                }
            ]
            blocked = client.post(f"/api/campaigns/{cid}/undo-last-turn")
            assert blocked.status_code == 409

            # 2. Clear deferred forced SC -> pure thinking phase with no output MUST allow undo!
            app_main._deferred_turn_entries[cid] = []
            res = client.post(f"/api/campaigns/{cid}/undo-last-turn")
            assert res.status_code == 200
            data = res.json()
            assert data["restoredText"] == "我去剪弯丝"
            assert cid not in app_main._active_kp_turns
            assert "kp-inflight-1" in app_main._cancelled_turn_ids
            assert cid in reset_calls
            assert db.list_stream_entries() == []
    finally:
        app_main._active_kp_turns.discard(cid)
        app_main._active_kp_stream_ids.pop(cid, None)
        app_main._active_kp_tasks.pop(cid, None)
        app_main._deferred_turn_entries.pop(cid, None)
        app_main._deferred_madness_bout.pop(cid, None)
        app_main._cancelled_turn_ids.discard("kp-inflight-1")


def test_balanced_spark_splitting_even_and_odd_and_deshelling():
    from mcp_server.archives import _is_valid_scifi_story, _strip_anomaly_shell, split_balanced_counts

    # Even totals MUST split strictly 50/50
    for total in (2, 4, 6):
        for _ in range(20):
            a, b = split_balanced_counts(total)
            assert a == total // 2 and b == total // 2

    # Odd totals MUST satisfy a + b == total, |a - b| == 1, and be unbiased across trials
    for total in (1, 3, 5):
        a_bigger = 0
        b_bigger = 0
        for _ in range(120):
            a, b = split_balanced_counts(total)
            assert a + b == total
            assert abs(a - b) == 1
            if a > b:
                a_bigger += 1
            else:
                b_bigger += 1
        assert a_bigger > 20 and b_bigger > 20, f"Unbalanced odd split for {total}: {a_bigger} vs {b_bigger}"

    # Anomaly shell stripper MUST drop Item #, Object Class, Special Containment Procedures & SCP IDs
    sample_html = """
    <div id="page-content">
      <p>Item #: SCP-087 Object Class: Euclid</p>
      <p>Special Containment Procedures: SCP-087 is located on the campus of Site-19. The Foundation guards the door with MTF Alpha-1 and D-Class staff using Class-A amnestics.</p>
      <p>Description: SCP-087 is an unlit platform staircase descending at a 38-degree angle. Each flight descends approximately 3 meters before a semicircular landing, and no light source over 75 watts illuminates more than one and a half flights. Visitors hear crying from roughly 200 meters below [REDACTED] regardless of how far they descend into Site-19.</p>
      <p>Addendum: Experiment Log 087-I</p>
    </div><div class="page-tags"></div>
    """
    stripped = _strip_anomaly_shell(sample_html)
    assert len(stripped) >= 120
    assert "SCP-" not in stripped
    assert "Special Containment" not in stripped
    assert "Foundation" not in stripped
    assert "Site-19" not in stripped
    assert "D-Class" not in stripped
    assert "staircase" in stripped

    # Anthology filter rejects sci-fi collections/compilations
    assert _is_valid_scifi_story(
        "Standard Candles",
        "Standard Candles is a compilation of science fiction short stories by Jack McDevitt.",
    ) is False
    assert _is_valid_scifi_story(
        "Medicine Show",
        "Medicine Show (2008) is a science fiction and fantasy anthology edited by Card.",
    ) is False


def test_module_upload_staging_read_source_and_global_directive(tmp_path: Path, monkeypatch):
    import io
    import zipfile
    from app import main as app_main
    from mcp_server.archives import extract_module_file_text

    # 1. Verify .docx extraction via stdlib zipfile + XML
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:p><w:r><w:t>古堡谜案：1922年冬，浓雾封锁了黑石庄园。</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>地下酒窖深处传来规律的敲击声，庄园主在三天前离奇失踪。</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>调查员受托前往核对遗嘱并查明真相，所有访客都被困在庄园里。</w:t></w:r></w:p></w:body></w:document>',
        )
    docx_bytes = buf.getvalue()
    extracted = extract_module_file_text(docx_bytes, "castle_mystery.docx")
    assert "黑石庄园" in extracted and "地下酒窖" in extracted

    project_root = tmp_path / "proj"
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp").mkdir(parents=True)
    cm = CampaignManager(project_root)
    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    async def _noop_prequel(*args, **kwargs):
        return None

    monkeypatch.setattr(app_main, "_run_prequel_background", _noop_prequel)

    with TestClient(app_main.app) as client:
        # 2. Upload module -> staged server-side with ZERO spoiler echo in response
        up = client.post(
            "/api/modules/extract",
            files={"file": ("castle_mystery.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
        assert up.status_code == 200
        up_data = up.json()
        assert up_data["ok"] is True
        assert up_data["token"].startswith("mod-")
        assert "黑石庄园" not in str(up_data)  # Zero spoiler text echoed to browser!

        # 3. Create faithful module campaign with global KP directive
        cr = client.post(
            "/api/campaigns",
            json={
                "moduleOrigin": "upload",
                "moduleMode": "faithful",
                "stagedModuleToken": up_data["token"],
                "kpDirective": "本局严格追踪主角随身负重、寒冷失温与饥渴疲劳。",
            },
        )
        assert cr.status_code == 200
        cid = cr.json()["campaign"]["id"]
        db = cm.get_db(cid)
        meta = db.get_meta()
        assert meta["moduleOrigin"] == "upload"
        assert meta["moduleMode"] == "faithful"
        assert "随身负重" in meta["kpDirective"]

        # 4. read_source_module reads dark-vault module cleanly with pagination
        with mcp_srv.use_campaign_context(db, cm.campaign_dir(cid), cm.history_file, bridge_url=""):
            chunk1 = mcp_srv.read_source_module(offset=0, limit=500)
            assert chunk1["exists"] is True
            assert "黑石庄园" in chunk1["text"]

        # 5. Global KP directive appears in _build_style_anchor and updates via PUT /directive
        anchor = app_main._build_style_anchor(meta, player_turns=5)
        assert "随身负重" in anchor
        assert "read_source_module" in anchor

        upd = client.put(
            f"/api/campaigns/{cid}/directive",
            json={"kpDirective": "改用极度冷峻写实的生存基调。"},
        )
        assert upd.status_code == 200
        assert db.get_meta()["kpDirective"] == "改用极度冷峻写实的生存基调。"


def test_shelve_campaign_excludes_from_dedup_and_restores_cleanly(tmp_path: Path, monkeypatch):
    from app import main as app_main
    from mcp_server.archives import append_structured_history, read_structured_history

    project_root = tmp_path / "proj"
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp").mkdir(parents=True)
    cm = CampaignManager(project_root)
    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    m1 = cm.create_campaign(preference="俄勒冈海角测试")
    cid1 = m1["id"]
    db1 = cm.get_db(cid1)
    db1.update_meta(
        {
            "status": "chargen",
            "title": "海角松涛未亡夜",
            "era": "1981年11月 · 美国俄勒冈州",
            "sourceModuleKey": "mod:shotgun:/murry",
        }
    )
    append_structured_history(
        cm.history_file,
        summary_line="1981年11月 · 美国俄勒冈海角松涛康养院测试",
        region="美国俄勒冈",
        decade="1980年代",
        setting_type="康养院",
        anomaly_type="拟形顶替",
        conflict_structure="录像悖论",
        spark_titles=["mod:shotgun:/murry"],
        campaign_id=cid1,
    )

    m2 = cm.create_campaign(preference="保留存档")
    cid2 = m2["id"]
    cm.get_db(cid2).update_meta({"status": "active", "title": "普里克威洛的冬水", "era": "1924年11月 · 英国剑桥郡"})

    # Before shelving: both campaigns appear in dedup history
    h_before = read_structured_history(cm.history_file)
    assert any(c["campaignId"] == cid1 for c in h_before["existing_local_campaigns"])
    assert "mod:shotgun:/murry" in h_before["avoid_dimensions"]["used_spark_titles"]
    assert "海角松涛" in h_before["history"]

    with TestClient(app_main.app) as client:
        # Shelve cid1 -> NOT deleted, hidden from dedup
        r_sh = client.put(f"/api/campaigns/{cid1}/shelve", json={"shelved": True})
        assert r_sh.status_code == 200
        assert r_sh.json()["shelved"] is True
        assert (cm.campaign_dir(cid1) / ".internal" / "state.db").is_file()

        h_shelved = read_structured_history(cm.history_file)
        assert not any(c["campaignId"] == cid1 for c in h_shelved["existing_local_campaigns"])
        assert any(c["campaignId"] == cid2 for c in h_shelved["existing_local_campaigns"])
        assert "mod:shotgun:/murry" not in h_shelved["avoid_dimensions"]["used_spark_titles"]
        assert "海角松涛" not in h_shelved["history"]

        # Restore cid1 -> cleanly re-enters dedup
        r_un = client.put(f"/api/campaigns/{cid1}/shelve", json={"shelved": False})
        assert r_un.status_code == 200
        h_restored = read_structured_history(cm.history_file)
        assert any(c["campaignId"] == cid1 for c in h_restored["existing_local_campaigns"])
        assert "mod:shotgun:/murry" in h_restored["avoid_dimensions"]["used_spark_titles"]


def test_npc_proactive_agency_prompts_calibrated(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main as app_main

    anchor = app_main._build_style_anchor({"era": "1924年 · 英国", "location": "剑桥郡"})
    assert "玩家未新问到他时可安静在旁" not in anchor
    assert "真实能动性" in anchor
    assert "动辄硬唱反调" in anchor
    assert "绝不替玩家做决定" in anchor

    # Verify internal_npc_consult prompts carry proactive agency + calibration in dialogue & offstage modes
    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(preference="NPC主观能动性测试")
    cid = meta["id"]
    db = cm.get_db(cid)
    db.upsert_core_npc(
        npc_id="auditor_vance",
        name="埃莉诺·万斯",
        role="排水委员会稽查员",
        voice_profile="干练克制的英式职业口吻",
        memory_md="正在核查抽水站账目。",
        current_plan="弄清账目缺口与井下渗水原因。",
    )
    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    captured_prompts: list[str] = []

    async def _fake_ensure(campaign_id, cdir, npc_id, saved_session_id=None):
        return object(), f"sid-{npc_id}", len(captured_prompts) == 0

    async def _fake_prompt(host, sid, prompt, timeout=180):
        captured_prompts.append(prompt)
        return "我准备亲自去核对昨夜的值班单。", 120

    monkeypatch.setattr(app_main.acp_mgr, "ensure_npc_session", _fake_ensure)
    monkeypatch.setattr(app_main.acp_mgr, "prompt_npc_session", _fake_prompt)

    client = TestClient(app_main.app)
    r1 = client.post(
        "/internal/npc-consult",
        json={"campaign_id": cid, "npc_id": "auditor_vance", "scene_observation": "封井失败，众人退到院中。", "mode": "dialogue"},
    )
    assert r1.status_code == 200
    assert "展现真实主观能动性" in captured_prompts[0]
    assert "切忌为冲突而无端唱反调" in captured_prompts[0]
    assert "提议分头或自行先办" in captured_prompts[0]

    r2 = client.post(
        "/internal/npc-consult",
        json={"campaign_id": cid, "npc_id": "auditor_vance", "scene_observation": "过去了 90 分钟。", "mode": "offstage"},
    )
    assert r2.status_code == 200
    assert "主动推进了什么事" in captured_prompts[1]


def test_scheme_b_alarms_and_presence_freeze_state_machine(tmp_path: Path):
    from mcp_server import server as mcp_srv
    from mcp_server import npc_memory_server as npc_mem

    cdir = tmp_path / "camp-bc-state"
    cdir.mkdir(parents=True)
    db = CampaignDB(cdir)
    db.update_meta({"status": "active", "location": "抽水站外院", "inGameTime": "第1日 09:00", "clockMinutes": 540})

    db.upsert_core_npc("vance", "埃莉诺·万斯", "稽查员", current_plan="核对账本")
    db.upsert_core_npc("pendleton", "亚瑟·彭德尔顿", "总工程师", current_plan="盯着水泵")
    db.upsert_core_npc("bates", "哈罗德·贝茨", "警员", current_plan="看守村口")

    # Pre-entry private line (seq 1) before Pendleton enters
    db.append_stream_entry({"id": "p-1", "type": "player_action", "timestamp": "09:00", "content": "私密交谈内容"})

    with mcp_srv.use_campaign_context(db, cdir, tmp_path / "history.txt"):
        # Set Vance as companion, Pendleton as present, Bates absent
        res_p = mcp_srv.set_scene_presence(present_npc_ids=["pendleton"], companion_npc_ids=["vance"])
        assert res_p["confirmed"] is True
        assert db.get_core_npc("vance")["presence"] == "companion"
        assert db.get_core_npc("pendleton")["presence"] == "present"
        assert db.get_core_npc("bates")["presence"] == "absent"
        entered_seq = db.get_core_npc("pendleton")["entered_scene_seq"]
        assert entered_seq >= 1

        # Post-entry public speech (seq 2) IS visible; pre-entry private line (seq 1) if seq < entered_seq is excluded
        db.append_stream_entry({"id": "p-2", "type": "npc_speech", "timestamp": "09:05", "npcId": "vance", "npcName": "埃莉诺·万斯", "dialogue": "水泵压力不对。"})
        slice_after = db.list_public_stream_since(entered_seq + 1, limit=5)
        assert len(slice_after) == 1
        assert slice_after[0]["dialogue"] == "水泵压力不对。"

        # NPC schedules a personal alarm via coc7-npc-memory (Scheme B)
        with npc_mem.use_npc_context(db, "vance"):
            alm = npc_mem.set_my_alarm(after_minutes=45, intention="45分钟后若没眉目我就先去镇公所调档", urgency="high")
            assert alm["scheduled"] is True
            mem_view = npc_mem.read_my_memory()
            assert len(mem_view["my_pending_alarms"]) == 1
            assert "镇公所" in mem_view["my_pending_alarms"][0]["intention"]

        # Location change WITHOUT explicit presence update -> freezes in-scene NPCs & warns KP!
        adv1 = mcp_srv.advance_time(minutes=15, location="哈德威克旅店")
        assert len(adv1["unconfirmed_npcs"]) == 2
        assert "在场状态待确认" in (adv1["next_suggested_action"] or "")
        assert db.list_confirmed_in_scene_npcs() == []

        # Explicit set_scene_presence unfreezes Vance only (Pendleton left at pump station)
        mcp_srv.set_scene_presence(present_npc_ids=[], companion_npc_ids=["vance"])
        confirmed_ids = [n["npc_id"] for n in db.list_confirmed_in_scene_npcs()]
        assert confirmed_ids == ["vance"]

        # Advance 90 more minutes -> fires Vance's personal alarm AND excludes in-scene Vance from offstage_pulse!
        adv2 = mcp_srv.advance_time(minutes=90)
        assert len(adv2["due_npc_alarms"]) == 1
        assert adv2["due_npc_alarms"][0]["npc_id"] == "vance"
        assert "个人行动闹钟到期" in (adv2["next_suggested_action"] or "")
        assert "到期二次自检与可拦截窗口" in (adv2["next_suggested_action"] or "")
        assert adv2["offstage_pulse_triggered"] is True
        # Offstage pulse should list absent NPCs (pendleton/bates), NOT in-scene companion vance!
        assert "彭德尔顿" in (adv2["next_suggested_action"] or "")
        assert "贝茨" in (adv2["next_suggested_action"] or "")

        # KP-side silent cancellation of a pending NPC alarm (e.g. player physically stopped or persuaded them early)
        with npc_mem.use_npc_context(db, "vance"):
            alm2 = npc_mem.set_my_alarm(after_minutes=30, intention="半小时后偷偷出门", urgency="normal")
        memo_view = mcp_srv.read_kp_memo()
        assert any(a["alarm_id"] == alm2["alarm_id"] for a in memo_view["pending_npc_alarms"])
        canc = mcp_srv.cancel_npc_alarm("vance", alarm_id=alm2["alarm_id"], reason="被调查员说服并留了下来")
        assert canc["cancelled_count"] == 1
        adv3 = mcp_srv.advance_time(minutes=40)
        assert adv3["due_npc_alarms"] == []


def test_scheme_c_orthogonal_bid_competition_and_bounded_2beat_reactions(tmp_path: Path, monkeypatch):
    import asyncio
    from fastapi.testclient import TestClient
    from app import main as app_main

    # 1. Orthogonal bid parser: PASS, speak-only, act-only, and speak+act together!
    assert app_main._parse_npc_bid("PASS")["is_pass"] is True
    b_both = app_main._parse_npc_bid('{"urgency": 4, "speak": "不等了，我先去镇公所！", "act": "抓起公文包转身推门离开"}')
    assert b_both["is_pass"] is False
    assert b_both["has_speak"] is True and b_both["has_act"] is True
    assert b_both["urgency"] == 4
    b_act_only = app_main._parse_npc_bid('{"urgency": 3, "speak": "", "act": "悄悄把铁栓插上"}')
    assert b_act_only["has_speak"] is False and b_act_only["has_act"] is True

    # 2. Full Post-KP 2-beat mini-exchange + non-random highest-urgency competition + hard cap = 2
    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(preference="C双拍竞价测试")
    cid = meta["id"]
    db = cm.get_db(cid)
    db.update_meta({"status": "active", "location": "抽水站机房", "inGameTime": "第1日 10:00"})
    db.upsert_core_npc("vance", "埃莉诺·万斯", "稽查员")
    db.upsert_core_npc("pendleton", "亚瑟·彭德尔顿", "总工程师")
    db.upsert_core_npc("bates", "哈罗德·贝茨", "警员")
    db.set_scene_presence(present_npc_ids=["pendleton"], companion_npc_ids=["vance"])

    # Even after just 1 player turn (no artificial silence threshold!), eligible NPCs can immediately bid!
    db.append_stream_entry({"id": "pa-0", "type": "player_action", "timestamp": "10:00", "content": "行动 0"})

    # Soft absent mention detection (never auto-enters Bates!)
    mentions = app_main._detect_absent_npc_mentions(db, "万斯提到村口的贝茨昨晚也在值班。")
    assert [m["npc_id"] for m in mentions] == ["bates"]
    assert db.get_core_npc("bates")["presence"] == "absent"

    monkeypatch.setattr(app_main, "campaign_mgr", cm)
    bid_calls: list[tuple[str, int]] = []

    async def _fake_bid(campaign_id, npc, public_slice, beat_index=1, prev_speaker_name=""):
        nid = npc["npc_id"]
        bid_calls.append((nid, beat_index))
        if beat_index == 1:
            # Pendleton wants ACT+SPEAK urgency 4, Vance only SPEAK urgency 2 -> Pendleton MUST win (not random!)
            if nid == "pendleton":
                return {
                    **app_main._parse_npc_bid('{"urgency": 4, "speak": "再不灌灰井壁就塌了！", "act": "招呼工人搬水泥袋"}'),
                    "npc_id": nid, "name": npc["name"], "role": npc["role"], "voice_profile": "", "public_slice": public_slice,
                }
            return {
                **app_main._parse_npc_bid('{"urgency": 2, "speak": "我再看看记录", "act": ""}'),
                "npc_id": nid, "name": npc["name"], "role": npc["role"], "voice_profile": "", "public_slice": public_slice,
            }
        # Beat 2 (high bar >= 4): Vance strongly objects to Pendleton sealing the well!
        return {
            **app_main._parse_npc_bid('{"urgency": 5, "speak": "彭德尔顿先生，审计没完你无权封井！", "act": "跨步拦在井口前"}'),
            "npc_id": nid, "name": npc["name"], "role": npc["role"], "voice_profile": "", "public_slice": public_slice,
        }

    kp_beats: list[str] = []

    async def _fake_kp_turn(campaign_id, prompt, *args, **kwargs):
        kp_beats.append(prompt)
        return {"entry": {"id": f"kp-b-{len(kp_beats)}", "content": "演完一拍"}}

    monkeypatch.setattr(app_main, "_query_single_npc_bid", _fake_bid)
    monkeypatch.setattr(app_main, "_run_kp_turn", _fake_kp_turn)

    asyncio.run(app_main._run_post_kp_reaction_beats(cid, "抽水机突然发出一声沉闷金属撞击。", player_turns=1))

    # Exactly 2 reaction beats (Pendleton Beat 1 -> Vance high-urgency Beat 2 -> HARD STOP!)
    assert len(kp_beats) == 2
    assert "彭德尔顿" in kp_beats[0] and "搬水泥袋" in kp_beats[0]
    assert "第 2 拍" in kp_beats[1] and "万斯" in kp_beats[1] and "拦在井口前" in kp_beats[1]
    # Both winners received 2-turn proactive cooldown
    assert db.get_core_npc("pendleton")["proactive_cooldown_until"] == 3
    assert db.get_core_npc("vance")["proactive_cooldown_until"] == 3
    # Internal bid trace recorded every poll cleanly
    trace = db.get_kv("npc_bid_trace", [])
    assert len(trace) >= 3
    assert any(t["npc_id"] == "pendleton" and t["result"] == "BID" for t in trace)
    assert any(t["npc_id"] == "vance" and t["beat"] == 2 and t["result"] == "BID" for t in trace)

    # 3. Verify one-shot idempotent cache on internal_npc_consult (no duplicate ACP call!)
    app_main._turn_preconsulted_npc[cid] = {
        "npc_id": "pendleton",
        "payload": {"npc_id": "pendleton", "name": "亚瑟·彭德尔顿", "role": "总工程师", "raw_response": "缓存直觉", "preconsulted_by_scene_bid": True},
    }
    client = TestClient(app_main.app)
    r_cached = client.post("/internal/npc-consult", json={"campaign_id": cid, "npc_id": "pendleton", "scene_observation": "现场", "mode": "dialogue"})
    assert r_cached.status_code == 200
    assert r_cached.json().get("preconsulted_by_scene_bid") is True
    # Cache popped after 1 hit so subsequent calls run fresh!
    assert cid not in app_main._turn_preconsulted_npc


def test_stealth_filter_and_thought_leak_sanitizer():
    from app.stealth_filter import is_stealth_tool, sanitize_leaked_thought_text

    assert is_stealth_tool("set_scene_presence") is True
    assert is_stealth_tool("cancel_npc_alarm") is True

    # Normal narration with English proper nouns must be completely untouched
    normal = "你们走回 Hardwicke Arms 旅店，柜台后放着一份 Ouse Drainage Board 的公函。"
    assert sanitize_leaked_thought_text(normal) == normal

    # Real upstream thought leak with duplicated Chinese draft -> keeps clean final rewrite only
    leaked = (
        "你端起木格箱随万斯上了二楼，把药水搁在客房五斗柜旁，落锁后走回楼下偏厅。\n\n"
        "挂钟指针刚走过四点三刻。\n\n"
        'Wait—let\'s check `"四点三刻"` (`16:45`, whereas clock is `16:48`)! '
        "Even cleaner: `刚走过四点三刻`. Let's send it cleanly!"
        "你端起木格箱随万斯上了二楼，把药水搁在客房五斗柜旁，落锁妥当后走回楼下偏厅。\n\n"
        "门廊木梁上的挂钟摆针稳稳晃动，指针刚走过四点三刻。"
    )
    cleaned = sanitize_leaked_thought_text(leaked)
    assert "Wait" not in cleaned
    assert "Let's send it cleanly" not in cleaned
    assert cleaned.count("你端起木格箱") == 1
    assert "门廊木梁上的挂钟摆针稳稳晃动" in cleaned


def test_account_switch_drops_stale_acp_and_self_heals_quota_text(tmp_path: Path, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from app import main as app_main

    # 1. Quota inline error text must be detected and NEVER treated as a valid NPC SPEAK bid
    quota_err = "⚠ Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 2h8m53s."
    assert app_main._is_quota_or_auth_error_text(quota_err) is True
    bid = app_main._parse_npc_bid(quota_err)
    assert bid["is_pass"] is True
    assert bid["has_speak"] is False

    # 2. `/api/auth/quota?force=true` and `/api/auth/login` must drop stale ACP subprocesses
    closed_all = []

    async def _fake_close_all():
        closed_all.append(True)

    async def _fake_fetch_quota(force=False, ttl_seconds=60.0):
        return {
            "supported": True,
            "groups": [{"name": "Gemini Models", "buckets": [{"remaining_fraction": 1.0}]}],
        }

    monkeypatch.setattr(app_main.acp_mgr, "close_all", _fake_close_all)
    monkeypatch.setattr(app_main.acp_mgr, "fetch_quota_usage", _fake_fetch_quota)
    monkeypatch.setattr(app_main, "launch_official_login", lambda **kw: None)

    client = TestClient(app_main.app)
    assert client.get("/api/auth/quota?force=true").status_code == 200
    assert len(closed_all) == 1
    assert client.post("/api/auth/login").status_code == 200
    assert len(closed_all) == 2

    # 3. `_run_kp_turn` self-heals once transparently when stale subprocess returns quota text but disk account has 100% quota
    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(preference="切号自愈测试")
    cid = meta["id"]
    db = cm.get_db(cid)
    db.update_meta({"status": "active"})
    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    closed_sessions = []

    async def _fake_close_session(camp_id):
        closed_sessions.append(camp_id)

    async def _fake_ensure_session(camp_id):
        return SimpleNamespace(session_id="sid-new", is_fresh_session=False, context_used=0)

    calls = {"n": 0}

    async def _fake_send_prompt(handle, prompt, suppress_stream=False):
        calls["n"] += 1
        if calls["n"] == 1:
            return quota_err
        return "你推开书房木门，壁炉里的木柴正噼啪作响。"

    monkeypatch.setattr(app_main.acp_mgr, "close_session", _fake_close_session)
    monkeypatch.setattr(app_main, "_ensure_campaign_session", _fake_ensure_session)
    monkeypatch.setattr(app_main.acp_mgr, "send_prompt", _fake_send_prompt)

    res = asyncio.run(app_main._run_kp_turn(cid, "我推门进去", enable_post_reactions=False))
    assert calls["n"] == 2
    assert closed_sessions == [cid]
    assert res["entry"]["content"] == "你推开书房木门，壁炉里的木柴正噼啪作响。"


def test_list_and_link_existing_investigator_with_kp_fit_review(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main as app_main

    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    # 1. Completed veteran campaign with real investigator.xlsx
    m_vet = cm.create_campaign(preference="1924剑桥老团")
    vet_id = m_vet["id"]
    db_vet = cm.get_db(vet_id)
    db_vet.update_meta({"status": "archived", "title": "普里克威洛的冬水", "era": "1924年11月 · 英国剑桥郡"})
    vet_sheet = db_vet.get_kv("investigator_sheet")
    vet_sheet["name"] = "奥利·冯"
    vet_sheet["occupation"] = "医学院教授"
    vet_sheet["age"] = 35
    vet_sheet["vitals"]["san"] = 72
    vet_sheet["skills"] = [{"name": "克苏鲁神话", "value": 2}, {"name": "医学", "value": 75}]
    db_vet.set_kv("investigator_sheet", vet_sheet)
    vet_xlsx = cm.campaign_dir(vet_id) / "investigator.xlsx"
    vet_xlsx.write_bytes(b"PK-FAKE-XLSX-VETERAN-CONTENT")

    # 2. Target new campaign in chargen (placeholder name should be skipped by list endpoint)
    m_new = cm.create_campaign(preference="新开1926调查")
    new_id = m_new["id"]
    db_new = cm.get_db(new_id)
    db_new.update_meta({"status": "chargen", "title": "雾港旧案", "era": "1926年 · 苏格兰"})

    monkeypatch.setattr(app_main, "campaign_mgr", cm)
    captured: list[str] = []

    async def _capture_kp(campaign_id: str, prompt: str, *args, **kwargs):
        captured.append(prompt)
        return {"entry": None}

    monkeypatch.setattr(app_main, "_run_kp_turn", _capture_kp)
    client = TestClient(app_main.app)

    r_list = client.get(f"/api/investigators/existing?excludeCampaignId={new_id}")
    assert r_list.status_code == 200
    invs = r_list.json()["investigators"]
    assert len(invs) == 1
    assert invs[0]["campaignId"] == vet_id
    assert invs[0]["name"] == "奥利·冯"
    assert invs[0]["mythos"] == 2
    assert invs[0]["campaignStatus"] == "archived"

    # Link veteran card into new campaign -> non-destructive copy + KP suitability review prompt!
    r_link = client.post(
        f"/api/campaigns/{new_id}/link-investigator",
        json={"sourceCampaignId": vet_id},
    )
    assert r_link.status_code == 200
    ldata = r_link.json()
    assert ldata["linked"] is True
    copied_xlsx = cm.campaign_dir(new_id) / ldata["fileName"]
    assert copied_xlsx.is_file()
    assert copied_xlsx.read_bytes() == b"PK-FAKE-XLSX-VETERAN-CONTENT"
    # Source file completely untouched
    assert vet_xlsx.read_bytes() == b"PK-FAKE-XLSX-VETERAN-CONTENT"
    assert len(captured) == 1
    assert "inspect_excel_file" in captured[0]
    assert "是否适合本局跑团，切勿盲目覆盖导入" in captured[0]
    assert "奥利·冯" in captured[0]


def test_beginner_mode_and_solo_investigator_handoff(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main as app_main
    from mcp_server import server as mcp_srv

    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(preference="新手友好与接棒测试", difficulty_mode="beginner")
    cid = meta["id"]
    db = cm.get_db(cid)
    cdir = cm.campaign_dir(cid)
    assert db.get_meta()["difficultyMode"] == "beginner"

    # 1. Style anchor includes beginner mode clause without reducing plot tension
    anchor = app_main._build_style_anchor(db.get_meta())
    assert "新手友好模式" in anchor
    assert "绝不削弱故事矛盾" in anchor
    assert "关闭无预警一击即死" in anchor

    # 2. Mid-campaign toggle API classic <-> beginner
    monkeypatch.setattr(app_main, "campaign_mgr", cm)
    client = TestClient(app_main.app)
    r_cls = client.put(f"/api/campaigns/{cid}/difficulty", json={"difficultyMode": "classic"})
    assert r_cls.status_code == 200 and r_cls.json()["difficultyMode"] == "classic"
    r_beg = client.put(f"/api/campaigns/{cid}/difficulty", json={"difficultyMode": "beginner"})
    assert r_beg.status_code == 200 and r_beg.json()["difficultyMode"] == "beginner"

    with mcp_srv.use_campaign_context(db, cdir, tmp_path / "history.txt"):
        # 3. Beginner mode roll_characteristics enforces Luck >= 55 floor
        rolled = mcp_srv.roll_characteristics(sets=3)
        assert rolled["difficultyMode"] == "beginner"
        assert all(s["luck"] >= 55 for s in rolled["sets"])

        # 4. Act 2 in beginner mode grants +1d10 Luck recovery
        db.update_meta({"status": "active"})
        sheet = db.get_kv("investigator_sheet")
        sheet["name"] = "艾米丽·克拉克"
        sheet["occupation"] = "记者"
        sheet["vitals"]["luck"] = 40
        db.set_kv("investigator_sheet", sheet)
        act1 = mcp_srv.start_new_act("序幕试探")
        assert "beginnerLuckRecovery" not in act1
        act2 = mcp_srv.start_new_act("雨夜惊变")
        assert "beginnerLuckRecovery" in act2
        assert act2["beginnerLuckRecovery"]["gained"] >= 1
        assert db.get_kv("investigator_sheet")["vitals"]["luck"] > 40

        # 5. Solo investigator death/insanity handoff preserves handouts/NPCs & archives fallen .xlsx
        db.upsert_core_npc("vance", "埃莉诺·万斯", "稽查员")
        handoff = mcp_srv.retire_and_hand_off_investigator(
            fate="dead",
            epitaph="倒在钟楼暗道口，笔记本仍攥在怀中。",
            successor_hook="报社同事收到她昨夜寄出的加急信后赶赴小镇。",
        )
        assert handoff["handed_off"] is True
        assert handoff["status"] == "chargen"
        assert (cdir / handoff["fallen"]["archivedExcel"]).is_file()
        assert db.get_meta()["status"] == "chargen"
        assert len(db.get_meta()["fallenInvestigators"]) == 1
        assert db.get_meta()["fallenInvestigators"][0]["name"] == "艾米丽·克拉克"
        # Core NPC & world state preserved intact
        assert db.get_core_npc("vance") is not None


def test_universal_archive_and_document_extraction():
    import io
    import zipfile
    import openpyxl
    from mcp_server.archives import extract_module_file_text

    # 1. Build valid .docx bytes
    docx_buf = io.BytesIO()
    with zipfile.ZipFile(docx_buf, "w") as dz:
        dz.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>迷雾庄园主线剧本正文：1926年秋雨夜，调查员受邀前往老宅核查一份失踪的遗嘱。</w:t></w:r></w:p></w:body>"
            "</w:document>",
        )

    # 2. Build valid .xlsx bytes
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "人物表"
    ws.append(["姓名", "身份", "秘密"])
    ws.append(["沈老爷", "庄园主人", "在地下室藏着旧航海日志"])
    xlsx_buf = io.BytesIO()
    wb.save(xlsx_buf)

    # 3. Build valid .pptx bytes
    pptx_buf = io.BytesIO()
    with zipfile.ZipFile(pptx_buf, "w") as pz:
        pz.writestr(
            "ppt/slides/slide1.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            "<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>背景幻灯片：庄园建于1898年。</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld>"
            "</p:sld>",
        )

    # 4. Build .rtf with GB18030 hex escapes ("密室线索")
    gb_hex = "".join(f"\\'{b:02x}" for b in "密室线索：铁门后有潮湿海藻味。".encode("gb18030"))
    rtf_bytes = ("{\\rtf1\\ansi\\ansicpg936 " + gb_hex + "}").encode("ascii")

    # 5. Pack into an outer .zip with authentic legacy non-UTF-8 GB18030 Chinese member bytes
    outer_buf = io.BytesIO()
    gb_raw_name = "模组正文/迷雾庄园.docx".encode("gb18030")
    placeholder = "A" * (len(gb_raw_name) - 5) + ".docx"
    assert len(gb_raw_name) == len(placeholder.encode("ascii"))
    with zipfile.ZipFile(outer_buf, "w") as oz:
        oz.writestr(placeholder, docx_buf.getvalue())
        oz.writestr("辅助材料/手记.txt", "手记内容：灯塔守卫曾听见钟声，并在雾夜里见过岸边黑影。".encode("gbk"))
        oz.writestr("数据/NPC数据表.xlsx", xlsx_buf.getvalue())
        oz.writestr("展示/背景简报.pptx", pptx_buf.getvalue())
        oz.writestr("展示/秘密笔记.rtf", rtf_bytes)
        oz.writestr("地图.png", b"\x89PNG\r\n\x1a\nfakeimage")
        oz.writestr("__MACOSX/._迷雾庄园.docx", b"garbage")
    raw_zip_bytes = outer_buf.getvalue().replace(placeholder.encode("ascii"), gb_raw_name)

    extracted = extract_module_file_text(raw_zip_bytes, "迷雾庄园.zip")
    assert "迷雾庄园.docx" in extracted
    assert "迷雾庄园主线剧本正文" in extracted
    assert "沈老爷" in extracted and "旧航海日志" in extracted
    assert "庄园建于1898年" in extracted
    assert "密室线索：铁门后有潮湿海藻味" in extracted
    assert "灯塔守卫曾听见钟声" in extracted
    assert "__MACOSX" not in extracted
    # Main scenario doc should be prioritized before auxiliary handout
    assert extracted.index("迷雾庄园主线剧本正文") < extracted.index("灯塔守卫曾听见钟声")


def test_cnmods_coc_only_filter_and_browser_download_handoff(tmp_path: Path, monkeypatch):
    import asyncio
    import io
    import json
    import zipfile
    from fastapi.testclient import TestClient
    import app.main as app_main
    from mcp_server import archives as arch

    captured_calls: list[tuple[str, dict]] = []

    def fake_cnmods_get_json(path: str, params=None, proxy_url: str | None = None):
        captured_calls.append((path, dict(params or {})))
        return {
            "code": 0,
            "data": {
                "total": 2,
                "list": [
                    {
                        "keyId": 2001,
                        "title": "雾港黑影",
                        "article": "测试作者",
                        "moduleType": "COC",
                        "moduleVersion": "7版",
                        "moduleAge": "现代",
                        "occurrencePlace": "中国",
                        "url": "https://cnmods.lanzov.com/iTestCoc123",
                        "commandFlag": 1,
                    },
                    {
                        "keyId": 2002,
                        "title": "不该出现的龙与地下城模组",
                        "article": "某人",
                        "moduleType": "DND",
                        "moduleVersion": "5E",
                        "url": "https://www.jianguoyun.com/p/FakeDnd",
                        "commandFlag": 1,
                    },
                ],
            },
        }

    monkeypatch.setattr(arch, "_cnmods_get_json", fake_cnmods_get_json)

    # 1. Verify strict CoC-only query & post-filter
    res = arch.search_cnmods_coc_modules(query="雾港")
    assert res["ok"] is True
    assert any(p.get("parentId") == 1 and p.get("moduleType") == "COC" for _, p in captured_calls)
    assert len(res["items"]) == 1
    assert res["items"][0]["title"] == "雾港黑影"
    assert res["items"][0]["hostKind"] == "lanzou"
    assert res["items"][0]["directDownloadable"] is False

    # 2. Verify FastAPI /api/modules/cnmods/search & /api/modules/extract (.zip)
    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    monkeypatch.setattr(app_main, "campaign_mgr", cm)
    client = TestClient(app_main.app)

    r_search = client.get("/api/modules/cnmods/search", params={"q": "雾港"})
    assert r_search.status_code == 200
    assert len(r_search.json()["items"]) == 1

    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        zf.writestr("剧本正文.md", ("这是一段足够长的克苏鲁跑团测试模组正文，包含背景、场景与调查线索。" * 6).encode("utf-8"))
    r_up = client.post(
        "/api/modules/extract",
        files={"file": ("test_mod.zip", zbuf.getvalue(), "application/zip")},
    )
    assert r_up.status_code == 200
    assert r_up.json()["ok"] is True
    assert r_up.json()["charCount"] >= 80

    # 3. Verify Tauri popup download completion marker handoff (_download_done.json)
    meta = cm.create_campaign(preference="测试魔都弹窗下载", module_origin="cnmods")
    cid = meta["id"]
    cdir = cm.campaign_dir(cid)

    monkeypatch.setattr(
        app_main,
        "sample_cnmods_coc_module_live",
        lambda **kwargs: {
            "ok": True,
            "status": "needs_browser_download",
            "module_meta": {
                "keyId": 2001,
                "title": "雾港黑影",
                "article": "测试作者",
                "internalKey": "mod:cnmods:2001",
                "source": "魔都 TRPG (cnmods.net)",
                "url": "https://cnmods.lanzov.com/iTestCoc123",
                "hostKind": "lanzou",
            },
        },
    )

    events: list[tuple[str, dict]] = []

    async def fake_broadcast(camp_id: str, ev_type: str, payload: dict):
        events.append((ev_type, payload))
        if ev_type == "prequel_download_needed":
            target = Path(payload["targetDir"])
            dl_file = target / "雾港黑影.zip"
            dl_file.write_bytes(zbuf.getvalue())
            (target / "_download_done.json").write_text(
                json.dumps({"path": str(dl_file), "fileName": dl_file.name}, ensure_ascii=False),
                encoding="utf-8",
            )

    monkeypatch.setattr(app_main.hub, "broadcast", fake_broadcast)

    acquired = asyncio.run(
        app_main._acquire_cnmods_module_with_browser_wait(
            campaign_id=cid,
            cdir=cdir,
            exclude_titles=set(),
            proxy_url=None,
            specific_key_id=2001,
            preference_hint="",
        )
    )
    assert acquired["title"] == "雾港黑影"
    assert "克苏鲁跑团测试模组正文" in acquired["text"]
    ev_types = [t for t, _ in events]
    assert "prequel_download_needed" in ev_types
    assert "prequel_download_resolved" in ev_types
    # Staging directory cleaned up after acquisition
    assert not (cdir / ".internal" / "dl_staging").exists()

    # 4. Verify cancelling a pending CNMods download deletes the unfinished prequel campaign completely
    meta_c = cm.create_campaign(preference="测试取消删除", module_origin="cnmods")
    cid_c = meta_c["id"]
    cdir_c = cm.campaign_dir(cid_c)
    assert cdir_c.is_dir()

    cancel_events: list[str] = []

    async def fake_broadcast_cancel(camp_id: str, ev_type: str, payload: dict):
        cancel_events.append(ev_type)
        if ev_type == "prequel_download_needed":
            slot = app_main._pending_module_downloads[camp_id]
            slot["action"] = "cancel"
            slot["event"].set()

    monkeypatch.setattr(app_main.hub, "broadcast", fake_broadcast_cancel)
    asyncio.run(
        app_main._run_prequel_background(
            campaign_id=cid_c,
            preference="测试取消删除",
            use_real_event_search=False,
            module_origin="cnmods",
            module_mode="faithful",
            cnmods_key_id=2001,
        )
    )
    assert "prequel_cancelled" in cancel_events
    assert "prequel_error" not in cancel_events
    assert not cdir_c.exists()


def test_map_board_merge_preserves_player_state_and_targeted_supplement(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient
    import app.main as app_main

    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(preference="复古地图测试")
    cid = meta["id"]
    db = cm.get_db(cid)
    cdir = cm.campaign_dir(cid)

    # 1. AI incremental update via MCP tool (macro + multi-floor indoors)
    with mcp_srv.use_campaign_context(db, cdir, tmp_path / "history.txt"):
        r1 = mcp_srv.update_map_board(
            nodes_upsert=[
                {"id": "station", "name": "雾港车站", "kind": "hub", "status": "visited", "summary": "窄轨终点站。"},
                {"id": "manor", "name": "格雷老宅", "kind": "building", "status": "current", "summary": "南坡三层石宅。"},
            ],
            edges_upsert=[
                {"from": "station", "to": "manor", "direction": "S", "kind": "road", "label": "松林坡道 · 15分"},
            ],
            indoors_upsert=[
                {
                    "buildingId": "manor",
                    "buildingName": "格雷老宅",
                    "floors": [
                        {
                            "floor": "B1",
                            "title": "地下酒窖",
                            "rooms": [{"id": "r_cellar", "name": "酒窖", "col": 0, "row": 0, "w": 2, "h": 1, "status": "heard", "summary": "潮湿石砌地窖"}],
                            "doors": [],
                        },
                        {
                            "floor": "2F",
                            "title": "二楼",
                            "rooms": [{"id": "r_study", "name": "书房", "col": 0, "row": 0, "w": 1, "h": 1, "status": "visited", "summary": "红木书桌与壁炉"}],
                            "doors": [],
                        },
                        {
                            "floor": "1F",
                            "title": "一楼",
                            "rooms": [{"id": "r_foyer", "name": "门厅", "col": 0, "row": 0, "w": 1, "h": 1, "status": "current", "summary": "挑高石砌门厅"}],
                            "doors": [],
                        },
                    ],
                }
            ],
            current_location_id="manor",
            current_room_id="r_foyer",
        )
        assert r1["updated"] is True
        assert r1["nodesCount"] == 2
        assert r1["indoorsCount"] == 1

    # Floor sorting MUST be 2F -> 1F -> B1
    b = db.get_map_board()
    assert [fl["floor"] for fl in b["indoors"]["manor"]["floors"]] == ["2F", "1F", "B1"]
    assert "clues" not in b["nodes"][0]

    # 2. Player drags node & writes personal note via PUT API
    monkeypatch.setattr(app_main, "campaign_mgr", cm)
    client = TestClient(app_main.app)
    b["nodes"][1]["pos"] = {"x": 388, "y": 412}
    b["nodes"][1]["playerNote"] = "晚上涨潮后再来查铁门"
    b["indoors"]["manor"]["floors"][1]["rooms"][0]["playerNote"] = "地毯上有海盐"
    r_put = client.put(f"/api/campaigns/{cid}/map-board", json=b)
    assert r_put.status_code == 200
    assert r_put.json()["saved"] is True

    # 3. Subsequent AI update moves investigator to station -> MUST preserve manor's pos & playerNote AND flip manor to visited!
    with mcp_srv.use_campaign_context(db, cdir, tmp_path / "history.txt"):
        mcp_srv.update_map_board(
            nodes_upsert=[
                {"id": "manor", "name": "格雷老宅", "kind": "building", "status": "visited", "summary": "南坡三层石宅，铁门紧锁。"},
                {"id": "pier", "name": "三号码头", "kind": "outdoor", "status": "heard", "summary": "镇东货运栈桥。"},
            ],
            edges_upsert=[
                {"from": "station", "to": "pier", "direction": "E", "kind": "road", "label": "港湾大道 · 10分"},
            ],
            indoors_upsert=[
                {
                    "buildingId": "manor",
                    "floors": [
                        {
                            "floor": "1F",
                            "rooms": [{"id": "r_foyer", "name": "一楼门厅", "col": 0, "row": 0, "w": 1, "h": 1, "status": "visited", "summary": "挑高石砌门厅"}],
                            "doors": [],
                        }
                    ],
                }
            ],
            current_location_id="station",
            current_room_id="",
        )
    b2 = db.get_map_board()
    nodes_by_id = {n["id"]: n for n in b2["nodes"]}
    assert nodes_by_id["station"]["status"] == "current"
    assert nodes_by_id["manor"]["status"] == "visited"
    assert nodes_by_id["manor"]["pos"] == {"x": 388, "y": 412}
    assert nodes_by_id["manor"]["playerNote"] == "晚上涨潮后再来查铁门"
    foyer_after = b2["indoors"]["manor"]["floors"][1]["rooms"][0]
    assert foyer_after["playerNote"] == "地毯上有海盐"

    # 4. Targeted supplement API MUST reject empty instruction with 400 (no 1-click blind generate!)
    r_empty = client.post(f"/api/campaigns/{cid}/map-board/supplement", json={"instruction": "   "})
    assert r_empty.status_code == 400


def test_acp_read_loop_eof_fails_pending_futures_immediately():
    import asyncio
    from types import SimpleNamespace
    from app.acp_client import AcpSessionHandle, AcpSessionManager

    class _FakeStream:
        def __init__(self, data: bytes = b""):
            self._data = data

        async def readline(self) -> bytes:
            return b""

        async def read(self, n: int = -1) -> bytes:
            return self._data

    async def _run():
        mgr = AcpSessionManager(
            python_exe=Path("python"),
            mcp_server_script=Path("server.py"),
            history_file=Path("history.txt"),
            bridge_url="http://127.0.0.1:8765",
        )
        fake_proc = SimpleNamespace(
            stdout=_FakeStream(),
            stderr=_FakeStream(b"unexpected exit"),
            stdin=None,
            returncode=1,
            wait=lambda: asyncio.sleep(0, result=1),
        )
        handle = AcpSessionHandle(
            campaign_id="camp-eof-test",
            campaign_dir=Path("."),
            proc=fake_proc,  # type: ignore[arg-type]
            session_id="sid-1",
        )
        mgr.sessions["camp-eof-test"] = handle
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        handle.pending_futures[42] = fut

        await mgr._read_loop(handle)
        assert fut.done()
        try:
            fut.result()
            assert False, "Expected pending future to fail on EOF"
        except RuntimeError as exc:
            assert "意外中断退出" in str(exc)
            assert "code=1" in str(exc)
        assert "camp-eof-test" not in mgr.sessions

    asyncio.run(_run())


def test_prequel_live_activity_and_pause_discard(tmp_path: Path, monkeypatch):
    from app import main as app_main
    from app.stealth_filter import prequel_activity_label_for_tool

    assert "核心人物" in prequel_activity_label_for_tool("register_core_npc", npc_count=2)
    assert "2 位" in prequel_activity_label_for_tool("register_core_npc", npc_count=2)
    assert "前传暗流" in prequel_activity_label_for_tool("consult_core_npc", npc_turn_count=5)
    assert "5 轮" in prequel_activity_label_for_tool("consult_core_npc", npc_turn_count=5)

    project_root = tmp_path / "proj"
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp").mkdir(parents=True)
    mgr = CampaignManager(project_root)
    meta = mgr.create_campaign(preference="测试暂停与恢复", use_real_event_search=False)
    cid = meta["id"]
    db = mgr.get_db(cid)
    db.update_meta({"status": "prequel"})
    db.set_kv("prequel_error", {"message": "ACP 子进程意外中断退出（code=1）", "failedAt": "15:05:15"})

    monkeypatch.setattr(app_main, "campaign_mgr", mgr)
    app_main._prequel_inflight.discard(cid)

    with TestClient(app_main.app) as client:
        r_get = client.get(f"/api/campaigns/{cid}")
        assert r_get.status_code == 200
        ps = r_get.json()["prequelStatus"]
        assert ps["status"] == "paused"
        assert "意外中断退出" in ps["error"]
        assert ps["failedAt"] == "15:05:15"

        r_disc = client.post(f"/api/campaigns/{cid}/prequel/discard")
        assert r_disc.status_code == 200
        assert r_disc.json()["deleted"] is True
        assert not (mgr.campaigns_root / cid).exists()


def test_update_meta_syncs_clock_minutes_from_in_game_time(tmp_path: Path):
    cdir = tmp_path / "camp-clock"
    cdir.mkdir()
    db = CampaignDB(cdir)

    meta1 = db.update_meta({"inGameTime": "四月十六日（星期四）09:30"})
    assert meta1["clockMinutes"] == 9 * 60 + 30
    assert meta1["day"] == 1
    assert db.get_kv("last_offstage_tick_min") == 9 * 60 + 30

    meta_adv, _ = db.advance_clock(5)
    assert meta_adv["clockMinutes"] == 9 * 60 + 35
    assert meta_adv["inGameTime"] == "第 1 日 · 09:35"

    meta2 = db.update_meta({"inGameTime": "第 2 日 · 16:15"})
    assert meta2["day"] == 2
    assert meta2["clockMinutes"] == 1440 + 16 * 60 + 15
    meta_adv2, _ = db.advance_clock(10)
    assert meta_adv2["inGameTime"] == "第 2 日 · 16:25"


def test_sample_random_entropy_seeds_filters_noise_and_falls_back(monkeypatch):
    from mcp_server import archives

    class _FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "query": {
                    "random": [
                        {"title": "2024年足球联赛"},
                        {"title": "某市车站"},
                        {"title": "水银气压计"},
                        {"title": "玻璃吹制"},
                    ]
                }
            }

    class _FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, *args, **kwargs):
            return _FakeResp()

    monkeypatch.setattr(archives, "_make_client", lambda *a, **k: _FakeClient())
    res = archives.sample_random_entropy_seeds(count=3)
    assert len(res["seeds"]) == 3
    assert len(set(res["seeds"])) == 3
    assert "水银气压计" in res["seeds"]
    assert "玻璃吹制" in res["seeds"]
    assert all("足球" not in s and "车站" not in s for s in res["seeds"])
    assert res["source"] == "mixed"


def test_compact_play_history_strips_tagged_prose_and_preserves_untagged_legacy(tmp_path: Path, monkeypatch):
    import json
    from mcp_server.archives import append_structured_history, read_structured_history

    hfile = tmp_path / "history.txt"
    cdir = tmp_path / "camp-now"
    cdir.mkdir()
    monkeypatch.setattr(mcp_srv, "_CAMPAIGN_DIR", cdir)
    monkeypatch.setattr(mcp_srv, "_HISTORY_FILE", hfile)
    monkeypatch.setattr(mcp_srv, "DB", CampaignDB(cdir))

    # Untagged legacy entry must remain visible in compact history
    append_structured_history(hfile, summary_line="1921年阿卡姆 / 纯文本旧记录")
    # Tagged entry should have its verbose prose stripped in compact mode while keeping tags
    append_structured_history(
        hfile,
        summary_line="1933年港口 / 很长一段稽核员与站长查账对峙的剧情摘要",
        region="北美",
        decade="1930s",
        setting_type="货运码头",
        anomaly_type="时间错位",
        conflict_structure="外派核查与本地负责人隐瞒",
        campaign_id="camp-old",
    )

    # Sibling campaign with a stylized title must NOT leak its title or truth excerpt into compact read_play_history
    sib_dir = tmp_path / "camp-sibling"
    sib_dir.mkdir()
    sib_db = CampaignDB(sib_dir)
    sib_db.update_meta({
        "title": "晴窗无影",
        "era": "1927年 · 东北港城",
        "location": "旧码头灯塔",
        "status": "archived",
    })
    sib_db.set_kv("truth_archive", "# 暗仓真相档案 — 《晴窗无影》\n秘密正文")

    compact_hist = mcp_srv.read_play_history()
    assert compact_hist["count"] == 2
    assert "纯文本旧记录" in compact_hist["history"]
    assert "稽核员与站长查账对峙" not in compact_hist["history"]
    assert compact_hist["avoid_dimensions"]["recent_conflicts"] == ["外派核查与本地负责人隐瞒"]
    assert all("summary" not in rec for rec in compact_hist["structured_records"])
    assert "晴窗无影" not in json.dumps(compact_hist, ensure_ascii=False)
    assert "旧码头灯塔" in compact_hist["avoid_dimensions"]["recent_settings"]
    assert all("title" not in c and "truthExcerpt" not in c for c in compact_hist["existing_local_campaigns"])

    # Default non-compact reader preserves full legacy history text and titles
    full_hist = read_structured_history(hfile)
    assert "稽核员与站长查账对峙" in full_hist["history"]
    assert any(c.get("title") == "晴窗无影" for c in full_hist["existing_local_campaigns"])


def test_undo_refunds_attached_cast_mp_and_shutdown_closes_stdin(tmp_path: Path, monkeypatch):
    import asyncio
    import sys
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from app import main as app_main
    from app.acp_client import AcpSessionHandle, AcpSessionManager

    project_root = tmp_path / "proj"
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp").mkdir(parents=True)
    cm = CampaignManager(project_root)
    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    meta = cm.create_campaign(preference="施法撤回退蓝测试")
    cid = meta["id"]
    db = cm.get_db(cid)
    db.update_meta({"status": "active", "inGameTime": "第 1 日 · 09:00", "day": 1, "clockMinutes": 540})
    db.set_kv(
        "investigator_sheet",
        {
            "name": "测试员",
            "occupation": "学者",
            "vitals": {"hp": 11, "hpMax": 11, "mp": 14, "mpMax": 14, "san": 70, "sanMax": 99, "luck": 50},
            "madnessState": "清醒",
            "rulesetData": {"slotSwapUnlocked": {"spells": True}},
        },
    )

    async def _noop_kp_turn(*args, **kwargs):
        return {"entry": None}

    monkeypatch.setattr(app_main, "_run_kp_turn", _noop_kp_turn)
    monkeypatch.setattr(app_main, "sync_state_to_excel", lambda *a, **k: None)

    with TestClient(app_main.app) as client:
        r_send = client.post(
            f"/api/campaigns/{cid}/message",
            json={
                "text": "尝试施放法术",
                "attachedCast": {
                    "name": "生物感知",
                    "cost": 3,
                    "sectionId": "spells",
                    "components": "感知",
                },
            },
        )
        assert r_send.status_code == 200
        assert db.get_kv("investigator_sheet")["vitals"]["mp"] == 11
        assert db.get_kv("investigator_sheet")["rulesetData"]["slotSwapUnlocked"]["spells"] is False

        r_undo = client.post(f"/api/campaigns/{cid}/undo-last-turn")
        assert r_undo.status_code == 200
        data = r_undo.json()
        assert data["undone"] is True
        assert data["restoredCast"]["name"] == "生物感知"
        sheet_after = db.get_kv("investigator_sheet")
        assert sheet_after["vitals"]["mp"] == 14
        assert sheet_after["rulesetData"]["slotSwapUnlocked"]["spells"] is True

    # Verify reset_campaign_session writes session/cancel, closes stdin, and wakes pending futures
    mgr = AcpSessionManager(
        python_exe=sys.executable,
        mcp_server_script=tmp_path / "server.py",
        history_file=tmp_path / "history.txt",
        bridge_url="http://127.0.0.1:8765",
    )
    written: list[bytes] = []
    closed_flag = {"eof": False, "closed": False, "terminated": False}

    class _FakeStdin:
        def write(self, b: bytes):
            written.append(b)
        async def drain(self):
            return None
        def can_write_eof(self):
            return True
        def write_eof(self):
            closed_flag["eof"] = True
        def close(self):
            closed_flag["closed"] = True

    class _FakeProc:
        returncode = None
        stdin = _FakeStdin()
        async def wait(self):
            self.returncode = 0
            return 0
        def terminate(self):
            closed_flag["terminated"] = True
            self.returncode = 0
        def kill(self):
            self.returncode = -9

    async def _run_shutdown():
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        handle = AcpSessionHandle(
            campaign_id=cid,
            campaign_dir=tmp_path,
            proc=_FakeProc(),  # type: ignore[arg-type]
            session_id="sid-test-cancel",
            pending_futures={1: fut},
        )
        mgr.sessions[cid] = handle
        await mgr.reset_campaign_session(cid)
        assert closed_flag["closed"] is True
        assert closed_flag["eof"] is True
        assert any(b"session/cancel" in chunk for chunk in written)
        assert fut.done() and isinstance(fut.exception(), RuntimeError)

    asyncio.run(_run_shutdown())


def test_read_jsonrpc_line_handles_oversized_frame_without_limit_error():
    import asyncio
    import json
    from app.acp_client import _read_jsonrpc_line

    async def _run():
        # Deliberately tiny 1 KiB StreamReader buffer fed a 200 KiB JSON-RPC line
        reader = asyncio.StreamReader(limit=1024)
        huge_payload = json.dumps({"jsonrpc": "2.0", "method": "session/update", "blob": "甲" * 70000}).encode("utf-8") + b"\n"
        reader.feed_data(huge_payload)
        reader.feed_data(b'{"id":1}\n')
        reader.feed_eof()

        line1 = await _read_jsonrpc_line(reader)
        assert line1 == huge_payload
        assert json.loads(line1.decode("utf-8"))["blob"] == "甲" * 70000
        line2 = await _read_jsonrpc_line(reader)
        assert line2 == b'{"id":1}\n'
        assert await _read_jsonrpc_line(reader) == b""

    asyncio.run(_run())


def test_single_pool_spark_rotation_and_full_plot_extraction():
    from mcp_server.archives import _extract_plot_section, choose_spark_pool

    # Previous campaign drew anomaly -> MUST force literature (zero back-to-back anomaly draws)
    for _ in range(30):
        assert choose_spark_pool(recent_spark_titles=["anom:3160", "anom:4358"]) == "literature"

    # Without recent anomaly -> ~75% literature, ~25% anomaly across trials
    lit_hits = sum(1 for _ in range(400) if choose_spark_pool(recent_spark_titles=["Morella"]) == "literature")
    assert 240 <= lit_hits <= 360, f"Unexpected 75/25 distribution: {lit_hits}/400"

    # require_plot_section rejects bibliographic stubs and preserves full plot (> 420 chars)
    stub = "Example Story is a 1954 science fiction short story by John Doe published in Galaxy."
    assert _extract_plot_section(stub, max_len=1500, require_plot_section=True) == ""

    long_body = "A traveler visits an isolated valley where mirrors remember yesterday's weather. " * 14
    full_article = f"Example Story is a weird fiction short story by Jane Doe.\n\nPlot\n\n{long_body}\n\nReception\nCritics praised it."
    extracted = _extract_plot_section(full_article, max_len=1500, require_plot_section=True)
    assert len(extracted) > 600
    assert "Critics praised" not in extracted


def test_direct_voice_anchor_sanitizes_legacy_pink_elephant_phrases(tmp_path: Path):
    from app import main as app_main

    raw_legacy = "大都会日常口语，语速利落，绝不串出评书腔、茶馆套话或油滑客套。"
    cleaned = app_main._sanitize_legacy_voice_text(raw_legacy)
    assert "大都会日常口语" in cleaned
    assert "评书腔" not in cleaned
    assert "茶馆" not in cleaned

    anchor = app_main._build_style_anchor({"era": "1920s", "location": "港城", "dialogueStyle": raw_legacy})
    assert "尽量原样保留" in anchor
    assert "评书腔" not in anchor
    assert "茶馆" not in anchor
    assert "您耳朵倒尖" not in anchor


def test_archived_campaign_allows_debrief_chat_until_player_locks(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main as app_main

    project_root = tmp_path / "proj"
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp").mkdir(parents=True)
    cm = CampaignManager(project_root)
    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    meta = cm.create_campaign(preference="结团后日谈测试")
    cid = meta["id"]
    db = cm.get_db(cid)
    db.update_meta({"status": "archived"})

    seen_calls: list[tuple[str, bool]] = []

    async def _fake_kp_turn(campaign_id: str, prompt: str, **kwargs):
        seen_calls.append((prompt, bool(kwargs.get("enable_post_reactions", True))))
        return {"entry": None}

    monkeypatch.setattr(app_main, "_run_kp_turn", _fake_kp_turn)

    with TestClient(app_main.app) as client:
        # 1. Archived by KP without player lock -> player can still discuss aftermath/debrief!
        r1 = client.post(f"/api/campaigns/{cid}/message", json={"text": "我想听幕后真相，顺便商量下成长"})
        assert r1.status_code == 200
        assert len(seen_calls) == 1
        assert "结团后日谈与复盘商议" in seen_calls[0][0]
        assert seen_calls[0][1] is False

        # 2. Player clicks 确认封档 -> locked cleanly
        r_lock = client.put(f"/api/campaigns/{cid}/archive-lock", json={"locked": True})
        assert r_lock.status_code == 200
        assert r_lock.json()["locked"] is True
        r2 = client.post(f"/api/campaigns/{cid}/message", json={"text": "再问一句"})
        assert r2.status_code == 400

        # 3. Player clicks 解除封档 -> reopened cleanly
        r_unlock = client.put(f"/api/campaigns/{cid}/archive-lock", json={"locked": False})
        assert r_unlock.status_code == 200
        assert r_unlock.json()["locked"] is False
        r3 = client.post(f"/api/campaigns/{cid}/message", json={"text": "补问一个细节"})
        assert r3.status_code == 200


def test_spark_first_predraw_and_core_preservation(tmp_path: Path, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from app import main as app_main
    from mcp_server import server as mcp_srv
    from mcp_server.archives import _extract_plot_section

    # 1. Plot extraction threshold raised to 260 chars to skip thin stubs
    thin_body = "A scientist builds a tiny clock that skips five seconds every midnight and confuses his neighbor."
    thin_article = f"Clockwork Stub is a science fiction short story.\n\nPlot\n\n{thin_body}\n\nReception\nShort."
    assert len(thin_body) < 260
    assert _extract_plot_section(thin_article, max_len=1500, require_plot_section=True) == ""

    # 2. Pre-draw sparks BEFORE Session #1 and anchor contrastive pivot + core preservation
    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(
        preference="海边钟楼奇案",
        use_real_event_search=False,
        use_scifi_sparks=True,
        campaign_scope="standard",
    )
    cid = meta["id"]
    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    fake_sparks = [
        {
            "title": "灵感种子 #1",
            "internalKey": "The Counterfactual Tide",
            "source": "奇思灵感盲盒",
            "url": "",
            "plot": "Every time a lighthouse keeper logs a ship that never arrived, the vessel's drowned crew slowly overwrites living townsfolk who share their surnames, until the keeper realizes his own ledger entries are deciding who survives the storm.",
        },
        {
            "title": "灵感种子 #2",
            "internalKey": "Echoes of Glass",
            "source": "奇思灵感盲盒",
            "url": "",
            "plot": "A glassblower discovers his blown lenses capture thirty seconds of unspoken intent from whoever stands behind the furnace, revealing an impossible crime that has not yet happened.",
        },
    ]
    draw_calls: list[dict] = []

    def _fake_predraw(**kwargs):
        draw_calls.append(kwargs)
        return {
            "allowed": True,
            "pool": "literature",
            "requestedCount": 6,
            "count": len(fake_sparks),
            "splitSummary": {"pool": "literature", "literature": len(fake_sparks), "anomaly": 0},
            "sparks": fake_sparks,
        }

    monkeypatch.setattr(app_main, "sample_scifi_sparks_live", _fake_predraw)

    session_counter = {"n": 0}
    prompts: list[tuple[int, str]] = []

    async def _fake_ensure(campaign_id: str):
        session_counter["n"] += 1
        return SimpleNamespace(
            session_id=f"sess-{session_counter['n']}",
            is_fresh_session=True,
            available_models=[],
            current_model_id="",
        )

    async def _fake_reset(campaign_id: str):
        return None

    async def _fake_send(handle, prompt: str, suppress_stream: bool = False, timeout: int = 300):
        prompts.append((session_counter["n"], prompt))
        if session_counter["n"] == 1:
            return "默认套路初稿：码头失踪案" if len(prompts) == 1 else "前传归档完成"
        return "潮声拍打着海堤，请告诉我你想扮演的调查员。"

    monkeypatch.setattr(app_main, "_ensure_campaign_session", _fake_ensure)
    monkeypatch.setattr(app_main.acp_mgr, "reset_campaign_session", _fake_reset)
    monkeypatch.setattr(app_main.acp_mgr, "send_prompt", _fake_send)

    asyncio.run(
        app_main._run_prequel_background(
            cid,
            preference="海边钟楼奇案",
            use_real_event_search=False,
            use_scifi_sparks=True,
            campaign_scope="standard",
        )
    )

    assert len(draw_calls) == 1
    assert draw_calls[0]["count"] == 6
    assert len(prompts) == 3

    # Step 1a blind-bait stays blind to sparks
    assert "The Counterfactual Tide" not in prompts[0][1]
    assert "lighthouse keeper logs a ship" not in prompts[0][1]

    # Step 1b injects pre-drawn plots + 「剥壳不剥核」 + skips MCP re-draw + anchors anti-cliché pivot
    main_prequel = prompts[1][1]
    assert "无需再调用 `sample_scifi_sparks`" in main_prequel
    assert "剥壳不剥核" in main_prequel
    assert "【灵感种子 #1】" in main_prequel
    assert "lighthouse keeper logs a ship" in main_prequel
    assert "The Counterfactual Tide" not in main_prequel  # internalKey never leaked to KP
    assert "改以本次系统预抽的【奇思脑洞盲盒】种子为真正的第一起点" in main_prequel

    # Persisted in DB and enforces MCP 1-shot lock
    db = cm.get_db(cid)
    saved = db.get_kv("scifi_sparks_used")
    assert saved["called"] is True
    assert len(saved["sparks"]) == 2
    with mcp_srv.use_campaign_context(db, cm.campaign_dir(cid), tmp_path / "history.txt"):
        blocked = mcp_srv.sample_scifi_sparks(count=6)
        assert blocked["allowed"] is False
        assert blocked["already_drawn"] is True


def test_relay_host_e2ee_asgi_dispatch_and_virtual_ws_broadcast():
    import asyncio
    import base64
    import json
    from app import main as app_main
    from app.relay_client import RelayHostClient, decrypt_relay_json, encrypt_relay_json
    from app.sync_crypto import derive_sync_keys, generate_sync_key

    sync_key = generate_sync_key()
    keys = derive_sync_keys(sync_key)

    # Verify uncompressed wire envelope compatible with browser WebCrypto AES-GCM
    sample_cipher = encrypt_relay_json({"hello": "mobile"}, keys.enc_key)
    raw_env = base64.b64decode(sample_cipher)
    assert raw_env[0] == 0x01
    assert raw_env[1] == 0x00  # uncompressed flag for zero-dep browser WebCrypto
    assert decrypt_relay_json(sample_cipher, keys.enc_key) == {"hello": "mobile"}

    sent_frames: list[dict] = []

    class _FakeWs:
        async def send(self, text: str) -> None:
            sent_frames.append(json.loads(text))

        async def close(self) -> None:
            return None

    relay = RelayHostClient(
        app_getter=lambda: app_main.app,
        hub=app_main.hub,
        sync_config_getter=lambda: ("https://example.workers.dev", sync_key, "TestPC"),
    )
    relay._ws = _FakeWs()
    relay._enc_key = keys.enc_key
    relay.connected = True

    async def _exercise():
        # 1. Encrypted GET /api/health via chunked c2h frames
        req_cipher = encrypt_relay_json(
            {"kind": "http_req", "id": "req-1", "method": "GET", "path": "/api/health"},
            keys.enc_key,
        )
        mid = len(req_cipher) // 2
        await relay._handle_wire_frame(
            json.dumps(
                {
                    "type": "c2h_chunk",
                    "clientId": "phone-1",
                    "msgId": "m1",
                    "idx": 0,
                    "total": 2,
                    "data": req_cipher[:mid],
                }
            )
        )
        await relay._handle_wire_frame(
            json.dumps(
                {
                    "type": "c2h_chunk",
                    "clientId": "phone-1",
                    "msgId": "m1",
                    "idx": 1,
                    "total": 2,
                    "data": req_cipher[mid:],
                }
            )
        )

        # 2. Forbidden internal path must return 403
        bad_cipher = encrypt_relay_json(
            {"kind": "http_req", "id": "req-bad", "method": "POST", "path": "/internal/mcp-event"},
            keys.enc_key,
        )
        await relay._handle_wire_frame(
            json.dumps({"type": "c2h", "clientId": "phone-1", "cipher": bad_cipher})
        )

        if relay._inflight_tasks:
            await asyncio.gather(*list(relay._inflight_tasks))

        # 3. Subscribe virtual campaign WS listener & verify live broadcast delivery
        sub_cipher = encrypt_relay_json({"kind": "ws_sub", "campaignId": "camp-relay-test"}, keys.enc_key)
        await relay._handle_wire_frame(
            json.dumps({"type": "c2h", "clientId": "phone-1", "cipher": sub_cipher})
        )
        await app_main.hub.broadcast("camp-relay-test", "kp_chunk", {"text": "海雾漫过石阶"})

        # 4. Disconnect cleans up virtual listener
        await relay._handle_wire_frame(json.dumps({"type": "client_disconnected", "clientId": "phone-1"}))
        assert ("phone-1", "camp-relay-test") not in relay._virtual_subs

    asyncio.run(_exercise())

    decrypted_responses = [
        decrypt_relay_json(f["cipher"], keys.enc_key)
        for f in sent_frames
        if f.get("type") == "h2c" and f.get("clientId") == "phone-1"
    ]
    by_id = {d["id"]: d for d in decrypted_responses if d.get("kind") == "http_res"}
    assert by_id["req-1"]["status"] == 200
    health_body = json.loads(base64.b64decode(by_id["req-1"]["bodyBase64"]).decode("utf-8"))
    assert health_body["ok"] is True
    assert by_id["req-bad"]["status"] == 403

    ws_events = [d for d in decrypted_responses if d.get("kind") == "ws_event"]
    assert len(ws_events) == 1
    assert ws_events[0]["campaignId"] == "camp-relay-test"
    assert ws_events[0]["eventType"] == "kp_chunk"
    assert ws_events[0]["payload"]["text"] == "海雾漫过石阶"


def test_roll_modifier_upgrade_from_raw_tier_on_pushed_hard_check(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main as app_main

    project_root = tmp_path / "proj"
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp").mkdir(parents=True)
    cm = CampaignManager(project_root)
    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    meta = cm.create_campaign(preference="推骰升阶测试")
    cid = meta["id"]
    db = cm.get_db(cid)
    db.update_meta({"status": "active", "rulesetId": "custom_talent_test"})
    db.set_kv(
        "ruleset_snapshot",
        {
            "manifest": {
                "id": "custom_talent_test",
                "name": "测试规则包",
                "mechanics": {
                    "rollModifiers": [
                        {
                            "id": "talent_upgrade",
                            "label": "特长升阶（24h/次）",
                            "trigger": "after_roll",
                            "effect": "upgrade_success_level",
                            "maxOutcome": "extreme",
                            "cooldownGameHours": 24,
                            "whenSectionHas": {
                                "sectionId": "talents",
                                "category": "特长类",
                                "matchSkill": True,
                                "skillField": "boundSkill",
                            },
                        }
                    ]
                },
            }
        },
    )
    sheet = db.get_kv("investigator_sheet")
    sheet["skills"] = [{"name": "神秘学", "value": 89, "base": 5, "ticked": False}]
    sheet["rulesetData"] = {
        "sections": {
            "talents": [{"name": "秘印", "typeLabel": "特长类", "boundSkill": "神秘学"}]
        },
        "cooldowns": {},
    }
    db.set_kv("investigator_sheet", sheet)

    roll_id = "roll-push-hard-81"
    db.create_pending_roll(
        roll_id,
        {
            "id": roll_id,
            "kind": "push_confirm",
            "title": "神秘学 · 孤注一掷",
            "skillName": "神秘学",
            "skillValue": 89,
            "difficulty": "hard",
            "bonusPenalty": 1,
            "allowLuck": False,
            "allowPush": False,
        },
    )
    db.set_kv(
        f"roll_preview:{roll_id}",
        {
            "rollId": roll_id,
            "rolled": 81,
            "tensCandidates": [80, 90],
            "outcome": "fail",  # failed hard (<=44), though raw 81 <= 89 is natural 'regular'
            "skillName": "神秘学",
            "skillValue": 89,
            "difficulty": "hard",
            "threshold": 44,
            "luckCost": None,
        },
    )

    async def _noop_kp(*args, **kwargs):
        return {"entry": None}

    monkeypatch.setattr(app_main, "_run_kp_turn", _noop_kp)

    with TestClient(app_main.app) as client:
        res = client.post(
            f"/api/campaigns/{cid}/dice/{roll_id}/commit",
            json={"spendLuck": False, "modifierId": "talent_upgrade"},
        )
        assert res.status_code == 200
        rec = res.json()["record"]
        assert rec["outcome"] == "hard"
        assert "特长升阶" in rec["summary"]

    updated_sheet = db.get_kv("investigator_sheet")
    assert updated_sheet["skills"][0]["ticked"] is True
    assert "talent_upgrade" in updated_sheet["rulesetData"]["cooldowns"]


def test_prequel_time_gap_rotation_and_opening_antagonist_contrast(tmp_path: Path, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from app import main as app_main
    from mcp_server.archives import append_structured_history, sample_prequel_time_gap

    hfile = tmp_path / "history.txt"
    append_structured_history(
        hfile,
        summary_line="旧团一",
        conflict_structure="多方误判罗生门",
        opening_hook="刚到驿站即撞上全员当面对峙",
        antagonist_pattern="无蓄意黑手、全员各有苦衷",
        time_gap_tier="immediate",
        campaign_id="camp-prev",
    )

    # 1. Never repeats the immediately previous campaign's timeGapTier across many trials
    for _ in range(40):
        gap = sample_prequel_time_gap(hfile)
        assert gap["tier"] != "immediate"
        assert gap["tier"] in ("overnight", "days", "weeks")

    # 2. _run_prequel_background injects time gap + opening/antagonist bait & discard + history tags
    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(
        preference="",
        use_real_event_search=False,
        use_scifi_sparks=False,
        campaign_scope="standard",
    )
    cid = meta["id"]
    # Copy history into cm.history_file so _run_prequel_background sees it
    cm.history_file.parent.mkdir(parents=True, exist_ok=True)
    append_structured_history(
        cm.history_file,
        summary_line="旧团一",
        conflict_structure="多方误判罗生门",
        opening_hook="刚到驿站即撞上全员当面对峙",
        antagonist_pattern="无蓄意黑手、全员各有苦衷",
        time_gap_tier="immediate",
        campaign_id="camp-prev",
    )
    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    session_counter = {"n": 0}
    prompts: list[tuple[int, str]] = []

    async def _fake_ensure(campaign_id: str):
        session_counter["n"] += 1
        return SimpleNamespace(
            session_id=f"sess-{session_counter['n']}",
            is_fresh_session=True,
            available_models=[],
            current_model_id="",
        )

    async def _fake_reset(campaign_id: str):
        return None

    async def _fake_send(handle, prompt: str, suppress_stream: bool = False, timeout: int = 300):
        prompts.append((session_counter["n"], prompt))
        if session_counter["n"] == 1:
            return "初稿：刚进门撞见吵架，没有幕后黑手" if len(prompts) == 1 else "前传归档完成"
        return "雪后的小镇静悄悄的，请先车卡。"

    monkeypatch.setattr(app_main, "_ensure_campaign_session", _fake_ensure)
    monkeypatch.setattr(app_main.acp_mgr, "reset_campaign_session", _fake_reset)
    monkeypatch.setattr(app_main.acp_mgr, "send_prompt", _fake_send)

    asyncio.run(
        app_main._run_prequel_background(
            cid,
            preference="",
            use_real_event_search=False,
            use_scifi_sparks=False,
            campaign_scope="standard",
        )
    )

    assert len(prompts) == 3
    bait_p = prompts[0][1]
    assert "【调查切入方式】" in bait_p
    assert "【是否存在蓄意黑手/幕后反派】" in bait_p

    main_p = prompts[1][1]
    assert "本局前传与调查员登场的时间差为" in main_p
    assert "至少抛弃掉上述默认初稿里的「调查切入方式」或「是否存在蓄意黑手/反派」之一" in main_p
    assert "刚到驿站即撞上全员当面对峙" in main_p
    assert "无蓄意黑手、全员各有苦衷" in main_p

    saved_gap = cm.get_db(cid).get_kv("prequel_time_gap")
    assert isinstance(saved_gap, dict)
    assert saved_gap["tier"] in ("overnight", "days", "weeks")


def test_headless_linux_server_bootstrap_and_proxy_override(tmp_path: Path, monkeypatch):
    """Verify headless server CLI pairing bootstrap, relay enablement, and KEEPER_DESK_PROXY override."""
    import sidecar_entry
    from app import main as app_main
    from app.acp_client import detect_default_proxy
    from app.sync_crypto import encode_pairing_code, generate_sync_key
    from app.sync_engine import SyncManager

    # 1. Explicit KEEPER_DESK_PROXY="" overrides any ambient proxy or Windows default
    monkeypatch.setenv("KEEPER_DESK_PROXY", "")
    assert detect_default_proxy() == ""
    monkeypatch.setenv("KEEPER_DESK_PROXY", "http://127.0.0.1:9999")
    assert detect_default_proxy() == "http://127.0.0.1:9999"

    # 2. Headless bootstrap imports KDSYNC1:... pairing bundle and enables remote relay
    data_dir = tmp_path / "headless_data"
    cm = CampaignManager(tmp_path / "proj", data_dir=data_dir)
    sm = SyncManager(data_dir=data_dir, campaign_mgr=cm)
    rt_path = cm.campaigns_root / "runtime_config.json"

    monkeypatch.setattr(app_main, "DATA_DIR", data_dir)
    monkeypatch.setattr(app_main, "campaign_mgr", cm)
    monkeypatch.setattr(app_main, "sync_mgr", sm)
    monkeypatch.setattr(app_main, "RUNTIME_CONFIG_PATH", rt_path)

    key = generate_sync_key()
    pairing = encode_pairing_code("https://relay.example.workers.dev", key)
    info = sidecar_entry._apply_headless_bootstrap(
        pairing_code=pairing,
        enable_relay=True,
        device_name="Home-NAS-ARM64",
        proxy_url="",
    )

    assert info["relayEnabled"] is True
    assert info["workerUrl"] == "https://relay.example.workers.dev"
    assert info["deviceName"] == "Home-NAS-ARM64"
    assert info["proxyUrl"] == ""
    assert sm.config.enabled is True
    assert sm.config.worker_url == "https://relay.example.workers.dev"
    assert sm.config.sync_key == key
    assert sm.config.device_name == "Home-NAS-ARM64"
    assert (data_dir / "sync_config.json").exists()
    assert app_main._load_runtime_config()["remoteRelayEnabled"] == "true"
    assert app_main._load_runtime_config()["proxyUrl"] == ""

    # 3. Verify zero-exposed-port default for `keeper-server` vs explicit LAN opt-in & desktop sidecar
    monkeypatch.delenv("KEEPER_DESK_HOST", raising=False)
    monkeypatch.delenv("KEEPER_DESK_PORT", raising=False)
    monkeypatch.delenv("KEEPER_DESK_RELAY_ONLY", raising=False)

    headless_default = sidecar_entry._resolve_server_bind(
        cli_host=None,
        cli_port=None,
        cli_relay_only=False,
        cli_web=False,
        is_headless_binary=True,
    )
    assert headless_default["relayOnly"] is True
    assert headless_default["host"] == "127.0.0.1"
    assert headless_default["exposeWeb"] is False
    assert isinstance(headless_default["port"], int) and headless_default["port"] > 0

    lan_opt_in = sidecar_entry._resolve_server_bind(
        cli_host="0.0.0.0",
        cli_port=8765,
        cli_relay_only=False,
        cli_web=False,
        is_headless_binary=True,
    )
    assert lan_opt_in["relayOnly"] is False
    assert lan_opt_in["host"] == "0.0.0.0"
    assert lan_opt_in["port"] == 8765
    assert lan_opt_in["exposeWeb"] is True

    desktop_sidecar = sidecar_entry._resolve_server_bind(
        cli_host=None,
        cli_port=None,
        cli_relay_only=False,
        cli_web=False,
        is_headless_binary=False,
    )
    assert desktop_sidecar["relayOnly"] is False
    assert desktop_sidecar["host"] == "127.0.0.1"
    assert desktop_sidecar["port"] == 8765
    assert desktop_sidecar["exposeWeb"] is True


def test_poisoned_400_session_auto_heal_in_kp_turn_and_compaction(tmp_path: Path, monkeypatch):
    """When an existing ACP session returns HTTP 400 INVALID_ARGUMENT, KP turn and compaction
    must drop the poisoned acpSessionId, start a fresh session with lossless re-anchor, and retry."""
    import asyncio
    from types import SimpleNamespace
    from app import main as app_main

    assert app_main._is_poisoned_session_error_text(
        "⚠ INVALID_ARGUMENT (code 400): Request contains an invalid argument."
    )
    assert app_main._is_poisoned_session_error_text(
        "transport error (InvalidArgument, HTTP 400): Request contains an invalid argument."
    )
    assert not app_main._is_poisoned_session_error_text("你在400码外看到一盏昏黄路灯。")

    project_root = tmp_path / "proj"
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp").mkdir(parents=True)
    cm = CampaignManager(project_root)
    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    meta = cm.create_campaign(preference="坏会话自愈测试")
    cid = meta["id"]
    db = cm.get_db(cid)
    db.update_meta({"status": "active", "acpSessionId": "poisoned-sid-1", "inGameTime": "第 1 日 · 11:36"})
    db.append_stream_entry({"id": "p1", "type": "player_action", "timestamp": "11:11", "content": "沿着山路往前走"})
    db.append_stream_entry({"id": "k1", "type": "kp_narration", "timestamp": "11:15", "content": "山风吹过碎石坡。"})

    resets: list[str] = []
    prompts_seen: list[tuple[str, str]] = []
    session_counter = {"n": 0}

    async def _fake_ensure_session(campaign_id, campaign_dir, event_cb, saved_session_id=None):
        if saved_session_id:
            return SimpleNamespace(session_id=saved_session_id, is_fresh_session=False, context_used=50000, context_size=1048576)
        session_counter["n"] += 1
        return SimpleNamespace(
            session_id=f"fresh-sid-{session_counter['n']}",
            is_fresh_session=True,
            context_used=4000,
            context_size=1048576,
        )

    async def _fake_reset_campaign_session(campaign_id: str):
        resets.append(campaign_id)

    async def _fake_send_prompt(handle, prompt_text, suppress_stream=False, timeout=180):
        prompts_seen.append((handle.session_id, prompt_text))
        if handle.session_id == "poisoned-sid-1":
            return "⚠ INVALID_ARGUMENT (code 400): Request contains an invalid argument."
        return "你沿着山路转过弯道，前方雾气稍散。"

    async def _noop_quota(*args, **kwargs):
        return None

    monkeypatch.setattr(app_main.acp_mgr, "ensure_session", _fake_ensure_session)
    monkeypatch.setattr(app_main.acp_mgr, "reset_campaign_session", _fake_reset_campaign_session)
    monkeypatch.setattr(app_main.acp_mgr, "send_prompt", _fake_send_prompt)
    monkeypatch.setattr(app_main, "_refresh_quota_background", _noop_quota)
    monkeypatch.setattr(app_main.sync_mgr, "schedule_auto_push", lambda *a, **k: None)

    res = asyncio.run(app_main._run_kp_turn(cid, "继续往前查看", enable_post_reactions=False))
    assert resets == [cid]
    assert db.get_meta()["acpSessionId"] == "fresh-sid-1"
    assert res["entry"]["content"] == "你沿着山路转过弯道，前方雾气稍散。"
    assert len(prompts_seen) == 2
    assert prompts_seen[0][0] == "poisoned-sid-1"
    assert prompts_seen[1][0] == "fresh-sid-1"
    assert "系统读档续接" in prompts_seen[1][1]
    assert "read_kp_memo" in prompts_seen[1][1]
    # Error notice must never be persisted to stream_entries
    assert all("INVALID_ARGUMENT" not in str(e.get("content", "")) for e in db.list_stream_entries())

    # Now test compaction auto-heal when existing session is poisoned
    db.update_meta({"acpSessionId": "poisoned-sid-1"})
    resets.clear()
    prompts_seen.clear()
    comp_res = asyncio.run(app_main._run_lossless_compaction(cid, reason="manual"))
    assert comp_res["compacted"] is True
    assert resets == [cid]
    assert db.get_meta()["acpSessionId"] == "fresh-sid-2"
    assert prompts_seen[-1][0] == "fresh-sid-2"
    assert "read_kp_memo" in prompts_seen[-1][1]


def test_causal_depth_rotation_and_demanualized_depth_rules(tmp_path: Path):
    """Verify randomized causal-depth rotation (scope-aware + non-repeating), history persistence,
    NPC memory stratification, and de-manualized second-order truth rules."""
    from mcp_server.archives import (
        append_structured_history,
        read_structured_history,
        sample_causal_depth,
    )
    from mcp_server import server as mcp_srv

    hfile = tmp_path / "campaigns" / "history.txt"
    append_structured_history(
        hfile,
        summary_line="旧局：地方陈年暗层",
        region="欧洲",
        decade="1920s",
        causal_depth_tier="deep_history",
        campaign_id="camp-prev",
    )

    hist = read_structured_history(hfile, compact=False)
    assert hist["avoid_dimensions"]["recent_causal_depth_tiers"] == ["deep_history"]

    # 1. Standard/long campaigns must never repeat the immediately previous tier
    for _ in range(30):
        picked = sample_causal_depth(hfile, campaign_scope="standard")
        assert picked["tier"] in ("recent_intrusion", "mid_term_debt")
        assert "若玩家开局偏好已明确指定时间尺度" in picked["instruction"]

    # 2. Short campaigns must never draw deep_history
    append_structured_history(
        hfile,
        summary_line="短局：近期突发",
        causal_depth_tier="recent_intrusion",
        campaign_id="camp-prev-2",
    )
    for _ in range(30):
        picked_short = sample_causal_depth(hfile, campaign_scope="short")
        assert picked_short["tier"] == "mid_term_debt"

    # 3. Verify prequel_setup.md, register_core_npc docstring, and main.py spark linkage
    root = Path(__file__).resolve().parents[1]
    prequel_md = (
        root / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp" / "references" / "prequel_setup.md"
    ).read_text(encoding="utf-8")
    assert "去说明书化" in prequel_md
    assert "二阶隐藏边界" in prequel_md
    assert "不预设唯一标准通关流程" in prequel_md
    assert "三档守口边界" in prequel_md
    assert "既可以全员在场，也可以部分不在场" in prequel_md
    assert "initial_presence" in prequel_md
    assert "三档守口边界" in (mcp_srv.register_core_npc.__doc__ or "")
    assert "initial_presence" in (mcp_srv.register_core_npc.__doc__ or "")

    # 4. Verify register_core_npc supports neutral initial_presence="absent" and preserves it on update
    cdir = tmp_path / "camp-presence"
    cdir.mkdir()
    db = CampaignDB(cdir)
    with mcp_srv.use_campaign_context(db=db, campaign_dir=cdir, history_file=tmp_path / "h.txt"):
        r_abs = mcp_srv.register_core_npc(
            "shadow_1", "幕后人物", "远方资助人", initial_presence="absent"
        )
        assert r_abs["npc"]["presence"] == "absent"
        assert db.get_core_npc("shadow_1")["presence"] == "absent"
        # Updating plan without specifying initial_presence must NOT clobber absent back to present
        r_upd = mcp_srv.register_core_npc(
            "shadow_1", "幕后人物", "远方资助人", current_plan="静观其变"
        )
        assert r_upd["npc"]["presence"] == "absent"
        r_def = mcp_srv.register_core_npc("front_1", "前台人物", "旅店掌柜")
        assert r_def["npc"]["presence"] == "present"

    main_src = (root / "app" / "main.py").read_text(encoding="utf-8")
    assert "去说明书化与二阶真相" in main_src
    assert "sample_causal_depth" in main_src
    assert "prequel_causal_depth" in main_src


def test_openai_api_engine_runtime_config_and_tool_loop(tmp_path: Path, monkeypatch):
    """Verify OpenAI-compatible API engine mode: runtime config persistence without leaking keys,
    in-process MCP tool loop, isolated NPC tool scope, and /compact reset."""
    import asyncio
    import json
    from fastapi.testclient import TestClient
    from app import main as app_main
    from app.openai_engine import OpenAIApiSessionManager, mask_api_key, normalize_openai_base_url

    assert normalize_openai_base_url("https://api.example.com/v1/chat/completions") == "https://api.example.com/v1"
    assert normalize_openai_base_url("api.example.com/v1/") == "https://api.example.com/v1"
    assert mask_api_key("sk-test-1234567890abcdef") == "sk-tes…cdef"

    project_root = tmp_path / "proj"
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp").mkdir(parents=True)
    skill_md = project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp" / "SKILL.md"
    skill_md.write_text("# Test CoC 7e Skill\n", encoding="utf-8")

    cm = CampaignManager(project_root)
    rt_path = cm.campaigns_root / "runtime_config.json"
    monkeypatch.setattr(app_main, "campaign_mgr", cm)
    monkeypatch.setattr(app_main, "RUNTIME_CONFIG_PATH", rt_path)
    monkeypatch.setattr(app_main.acp_mgr, "engine_mode", "acp")
    monkeypatch.setattr(app_main.acp_mgr.openai_engine, "_db_getter", lambda cid: cm.get_db(cid))

    # Pre-seed remoteRelayEnabled to verify saving runtime config never clobbers it
    app_main._save_runtime_config({"remoteRelayEnabled": "true", "acpTarget": "windows", "wslDistro": "Ubuntu-24.04", "proxyUrl": ""})

    async def _fake_fetch_models(*args, **kwargs):
        return [{"modelId": "mock-model-1", "name": "mock-model-1"}]

    monkeypatch.setattr(app_main.acp_mgr.openai_engine, "fetch_models", _fake_fetch_models)

    with TestClient(app_main.app) as client:
        r = client.post(
            "/api/auth/runtime",
            json={
                "acpTarget": "windows",
                "wslDistro": "Ubuntu-24.04",
                "proxyUrl": "",
                "engineMode": "openai_api",
                "apiBaseUrl": "https://api.example.com/v1",
                "apiKey": "sk-dummy-secret-999999",
                "apiModel": "mock-model-1",
                "apiMaxContext": 65536,
                "apiMaxOutput": 4096,
            },
        )
        assert r.status_code == 200
        st = r.json()
        assert st["engineMode"] == "openai_api"
        assert st["connected"] is True
        assert st["apiHasKey"] is True
        assert "sk-dummy-secret-999999" not in json.dumps(st)
        assert st["apiMaxContext"] == 65536
        assert st["apiMaxOutput"] == 4096

        # Updating model without re-sending apiKey preserves saved key and remoteRelayEnabled
        r2 = client.post(
            "/api/auth/runtime",
            json={
                "acpTarget": "windows",
                "wslDistro": "Ubuntu-24.04",
                "proxyUrl": "",
                "engineMode": "openai_api",
                "apiBaseUrl": "https://api.example.com/v1",
                "apiModel": "mock-model-2",
                "apiMaxContext": 131072,
                "apiMaxOutput": 8192,
            },
        )
        assert r2.status_code == 200
        saved = app_main._load_runtime_config()
        assert saved["remoteRelayEnabled"] == "true"
        assert saved["apiKey"] == "sk-dummy-secret-999999"
        assert saved["apiModel"] == "mock-model-2"

        # Quota returns supported=False cleanly in API mode
        rq = client.get("/api/auth/quota")
        assert rq.status_code == 200
        assert rq.json()["supported"] is False

    # Now test in-process MCP tool loop + workspace file reading + NPC tool isolation + /compact
    meta = cm.create_campaign(preference="API引擎单测")
    cid = meta["id"]
    cdir = cm.campaign_dir(cid)
    engine = OpenAIApiSessionManager(
        history_file=cm.history_file,
        bridge_url="http://127.0.0.1:8765/internal/mcp-event",
        base_url="https://api.example.com/v1",
        api_key="sk-dummy-secret-999999",
        model="mock-model-1",
        max_context_tokens=65536,
        max_output_tokens=4096,
        db_getter=lambda c: cm.get_db(c),
    )

    step = {"i": 0}
    seen_tools_by_role: dict[str, list[str]] = {}

    async def _fake_stream(handle, tools, *, suppress_stream, timeout):
        names = [(t.get("function") or {}).get("name") for t in (tools or [])]
        seen_tools_by_role[handle.role_kind] = names
        if handle.role_kind == "kp":
            step["i"] += 1
            if step["i"] in (1, 3):
                return (
                    "",
                    "internal thought",
                    [
                        {
                            "id": f"call_1_{step['i']}",
                            "type": "function",
                            "function": {
                                "name": "update_campaign_meta",
                                "arguments": json.dumps({"title": "测试雨夜", "weather": "小雨"}, ensure_ascii=False),
                            },
                        },
                        {
                            "id": f"call_2_{step['i']}",
                            "type": "function",
                            "function": {
                                "name": "read_workspace_file",
                                "arguments": json.dumps({"path": ".agents/skills/coc7-kp/SKILL.md"}),
                            },
                        },
                    ],
                    {"prompt_tokens": 500, "completion_tokens": 40, "total_tokens": 540},
                )
            return ("雨点敲在窗玻璃上。", "", [], {"prompt_tokens": 620, "completion_tokens": 20, "total_tokens": 640})
        return ("「我只是路过的。」", "", [], {"prompt_tokens": 200, "completion_tokens": 15, "total_tokens": 215})

    monkeypatch.setattr(engine, "_stream_completion", _fake_stream)

    events: list[tuple[str, dict]] = []

    async def _cb(ev_t: str, payload: dict):
        events.append((ev_t, payload))

    async def _run_all():
        kp_h = await engine.ensure_session(cid, cdir, _cb)
        out = await engine.send_prompt(kp_h, "开始测试")
        assert "雨点敲在窗玻璃上" in out
        assert kp_h.context_used == 640
        assert cm.get_db(cid).get_meta()["title"] == "测试雨夜"
        assert "update_campaign_meta" in seen_tools_by_role["kp"]
        assert "read_workspace_file" in seen_tools_by_role["kp"]
        assert any(t == "usage_update" and p.get("used") == 640 for t, p in events)
        assert events[-1] == ("focus", {"text": None})
        assert "交代清楚事实与因果" in kp_h.messages[0]["content"]
        assert "开局落点放在抵达当地或目标地点外围" in kp_h.messages[0]["content"]
        assert "车卡确认缓冲" in kp_h.messages[0]["content"]
        assert "哪怕调查员是带着委托或信件来的" not in kp_h.messages[0]["content"]
        assert "kp_cue" in kp_h.messages[0]["content"]
        assert "initial_presence" in kp_h.messages[0]["content"]
        assert "【守口边界】" in kp_h.messages[0]["content"]

        # Verify API-mode schema requires `kp_cue` on `emit_npc_speech`
        kp_tools = await engine._get_kp_tools()
        speech_spec = next((t for t in kp_tools if (t.get("function") or {}).get("name") == "emit_npc_speech"), None)
        assert speech_spec is not None
        assert "kp_cue" in ((speech_spec["function"].get("parameters") or {}).get("required") or [])

        # Verify OOC detector catches parenthesized pauses without catching normal IC actions
        assert app_main._is_ooc_player_message("（kp下一轮先别继续，你忘了给我发东西了）") is True
        assert app_main._is_ooc_player_message("(OOC: 等一下)") is True
        assert app_main._is_ooc_player_message("「你好，请问这里是陶场吗？」") is False

        # Verify API-mode hard guard blocks `emit_npc_speech` in the same turn as `start_new_act`
        act_step = {"i": 0}
        orig_stream = engine._stream_completion

        async def _fake_act_open_stream(handle, tools, *, suppress_stream, timeout):
            act_step["i"] += 1
            if act_step["i"] == 1:
                return (
                    "",
                    "",
                    [
                        {
                            "id": "call_act_1",
                            "type": "function",
                            "function": {
                                "name": "start_new_act",
                                "arguments": json.dumps({"act_title": "第一幕 · 初抵镇口"}, ensure_ascii=False),
                            },
                        },
                        {
                            "id": "call_speech_blocked",
                            "type": "function",
                            "function": {
                                "name": "emit_npc_speech",
                                "arguments": json.dumps(
                                    {
                                        "npc_id": "npc_a",
                                        "dialogue": "快把凭证交出来！",
                                        "kp_cue": "老板娘堵在门前。",
                                    },
                                    ensure_ascii=False,
                                ),
                            },
                        },
                    ],
                    {"prompt_tokens": 300, "completion_tokens": 30, "total_tokens": 330},
                )
            return ("你刚在镇口下车，冷风拂过青石街。", "", [], {"prompt_tokens": 360, "completion_tokens": 20, "total_tokens": 380})

        monkeypatch.setattr(engine, "_stream_completion", _fake_act_open_stream)
        act_out = await engine.send_prompt(kp_h, "确认车卡，开始吧")
        assert "冷风拂过青石街" in act_out
        tool_msgs = [m for m in kp_h.messages if m.get("role") == "tool" and m.get("tool_call_id") == "call_speech_blocked"]
        assert tool_msgs and '"blocked": true' in tool_msgs[-1]["content"]
        assert not any(e.get("type") == "npc_speech" for e in cm.get_db(cid).list_stream_entries())
        monkeypatch.setattr(engine, "_stream_completion", orig_stream)

        # Silent background turn (suppress_stream=True, e.g. prequel or handout audit) must emit prequel_tool
        # and NEVER leak a sticky focus event that locks the frontend composer.
        events.clear()
        await engine.send_prompt(kp_h, "静默补录资料检查", suppress_stream=True)
        assert ("prequel_tool", {"toolName": "update_campaign_meta"}) in events
        assert not any(t == "focus" for t, _ in events)

        # Verify /compact resets history cleanly
        comp = await engine.send_prompt(kp_h, "/compact", suppress_stream=True)
        assert comp == "压缩完成"
        assert len(kp_h.messages) == 1 and kp_h.messages[0]["role"] == "system"

        # Verify Core NPC session is strictly isolated to coc7-npc-memory tools only
        cm.get_db(cid).upsert_core_npc(npc_id="npc_a", name="老张", role="守门人")
        npc_h, sid, is_fresh = await engine.ensure_npc_session(cid, cdir, "npc_a")
        assert is_fresh is True
        reply, used = await engine.prompt_npc_session(npc_h, sid, "你好")
        assert "路过" in reply and used == 215
        assert "活人语感" in npc_h.messages[0]["content"]
        assert "current_plan" in npc_h.messages[0]["content"]
        assert "save_my_memory" in seen_tools_by_role["npc"]
        assert "update_kp_memo" not in seen_tools_by_role["npc"]
        assert "read_workspace_file" not in seen_tools_by_role["npc"]

    asyncio.run(_run_all())


def test_headless_init_pairing_generates_key_and_prints_bundle(tmp_path: Path, monkeypatch, capsys):
    """Verify Linux headless `--init-pairing --worker-url` generates a random KD1 key,
    saves sync config, enables relay, initializes Worker vault, and prints a valid KDSYNC1 bundle."""
    import sidecar_entry
    from app import main as app_main
    from app.sync_crypto import decode_pairing_code
    from app.sync_engine import SyncManager

    project_root = tmp_path / "proj"
    (project_root / "backend" / "templates" / "workspace_skill" / ".agents" / "skills" / "coc7-kp").mkdir(parents=True)
    cm = CampaignManager(project_root)
    sm = SyncManager(data_dir=tmp_path, campaign_mgr=cm)
    monkeypatch.setattr(app_main, "DATA_DIR", tmp_path)
    monkeypatch.setattr(app_main, "campaign_mgr", cm)
    monkeypatch.setattr(app_main, "sync_mgr", sm)

    async def _fake_init():
        return {"ok": True, "created": True}

    monkeypatch.setattr(sm, "test_and_init_vault", _fake_init)

    rc = sidecar_entry._run_init_pairing(
        worker_url="https://keeper-desk-sync.example.workers.dev/",
        device_name="Test-Linux-Core",
    )
    assert rc == 0
    out = capsys.readouterr().out
    bundle_line = next((ln.strip() for ln in out.splitlines() if ln.strip().startswith("KDSYNC1:")), "")
    assert bundle_line.startswith("KDSYNC1:")
    w_url, s_key = decode_pairing_code(bundle_line)
    assert w_url == "https://keeper-desk-sync.example.workers.dev"
    assert s_key.startswith("KD1-")
    assert app_main._load_runtime_config().get("remoteRelayEnabled") == "true"
    assert sm.config.device_name == "Test-Linux-Core"


def test_ruleset_force_world_adapt_core_sources_locks_reskin_mode(tmp_path: Path, monkeypatch):
    import json
    from fastapi.testclient import TestClient
    from app import main as app_main
    from app.ruleset_manager import RulesetManager

    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    # Create a generic custom ruleset that inherits core sources with forced world adaptation
    rm = RulesetManager(builtin_root=cm.backend_root / "templates" / "rulesets", data_dir=tmp_path)
    pack_dir = tmp_path / "rulesets" / "clockwork_realm"
    pack_dir.mkdir(parents=True, exist_ok=True)
    (pack_dir / "manifest.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "id": "clockwork_realm",
                "name": "发条纪元测试规则包",
                "shortName": "发条纪元",
                "version": "1.0.0",
                "moduleSources": {
                    "inheritCoreSources": True,
                    "allowFreeGenerate": True,
                    "allowLocalUpload": True,
                    "forceWorldAdaptCoreSources": True,
                    "worldAdaptPrompt": "必须全部转译为蒸汽发条世界观。",
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(app_main, "campaign_mgr", cm)
    monkeypatch.setattr(app_main, "ruleset_mgr", rm)

    scheduled: list[dict] = []

    async def _fake_prequel(*args, **kwargs):
        scheduled.append({"args": args, "kwargs": kwargs})

    monkeypatch.setattr(app_main, "_run_prequel_background", _fake_prequel)

    client = TestClient(app_main.app)
    # 1. cnmods with client trying to send 'faithful' MUST be forced to 'reskin'
    res_cn = client.post(
        "/api/campaigns",
        json={
            "rulesetId": "clockwork_realm",
            "moduleOrigin": "cnmods",
            "moduleMode": "faithful",
            "rulesetEraId": "steam_age",
        },
    )
    assert res_cn.status_code == 200, res_cn.text
    meta_cn = res_cn.json()["campaign"]
    assert meta_cn["moduleOrigin"] == "cnmods"
    assert meta_cn["moduleMode"] == "reskin"
    assert meta_cn["rulesetEraId"] == "steam_age"

    # 2. online_free with client trying to send 'evolve' MUST also be forced to 'reskin'
    res_free = client.post(
        "/api/campaigns",
        json={
            "rulesetId": "clockwork_realm",
            "moduleOrigin": "online_free",
            "moduleMode": "evolve",
        },
    )
    assert res_free.status_code == 200, res_free.text
    meta_free = res_free.json()["campaign"]
    assert meta_free["moduleOrigin"] == "online_free"
    assert meta_free["moduleMode"] == "reskin"

    # 3. Local upload remains unconstrained (e.g. 'faithful' allowed for native local scenarios)
    tok = "tok_test_native_mod"
    app_main._staged_modules[tok] = {
        "title": "本地原生短团",
        "fileName": "native.md",
        "text": "一段足够长的本地原生模组正文内容。" * 10,
    }
    res_up = client.post(
        "/api/campaigns",
        json={
            "rulesetId": "clockwork_realm",
            "moduleOrigin": "upload",
            "moduleMode": "faithful",
            "stagedModuleToken": tok,
        },
    )
    assert res_up.status_code == 200, res_up.text
    meta_up = res_up.json()["campaign"]
    assert meta_up["moduleOrigin"] == "upload"
    assert meta_up["moduleMode"] == "faithful"


def test_emit_npc_speech_sanitizes_spoiler_role_and_prefers_public_role(tmp_path: Path):
    from mcp_server import server as mcp_srv

    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(preference="防剧透角色标签测试")
    cid = meta["id"]
    db = cm.get_db(cid)
    cdir = cm.campaign_dir(cid)

    with mcp_srv.use_campaign_context(db, cdir, cm.history_file, bridge_url=""):
        mcp_srv.register_core_npc(
            npc_id="boss_1",
            name="阿尔伯特",
            role="旧码头商行东家 / 秘社幕后首脑",
        )
        # 1. Without explicit npc_role or character board, spoiler segment is stripped
        mcp_srv.emit_npc_speech(npc_id="boss_1", dialogue="欢迎光临。")
        entries = db.list_stream_entries()
        assert entries[-1]["npcRole"] == "旧码头商行东家"
        assert "幕后" not in entries[-1]["npcRole"]
        assert "首脑" not in entries[-1]["npcRole"]

        # 2. Explicit clean npc_role overrides dark-vault role
        mcp_srv.emit_npc_speech(npc_id="boss_1", dialogue="请进。", npc_role="一楼门房老者")
        entries = db.list_stream_entries()
        assert entries[-1]["npcRole"] == "一楼门房老者"

        # 3. Pure spoiler role falls back cleanly to generic label
        mcp_srv.register_core_npc(npc_id="killer_1", name="无名客", role="真凶与邪教主谋")
        mcp_srv.emit_npc_speech(npc_id="killer_1", dialogue="晚上好。")
        entries = db.list_stream_entries()
        assert entries[-1]["npcRole"] == "在场人物"

        # 4. Mysterious unknown figure starts masked via public_name/public_role,
        #    then progressively updates via update_npc_public_identity as player learns clues
        mcp_srv.register_core_npc(
            npc_id="shadow_1",
            name="霍尔·克莱恩",
            role="失踪矿务督察 / 幕后操盘手",
            public_name="黑斗篷陌生人",
            public_role="身份不明的来客",
        )
        mcp_srv.emit_npc_speech(npc_id="shadow_1", dialogue="别再往下查了。")
        entries = db.list_stream_entries()
        assert entries[-1]["npcName"] == "黑斗篷陌生人"
        assert entries[-1]["npcRole"] == "身份不明的来客"
        assert entries[-1]["avatarInitials"] == "黑"

        # Seed public character board entry and verify update_npc_public_identity syncs it
        mcp_srv.update_character_board(
            characters_upsert=[
                {
                    "id": "shadow_1",
                    "name": "黑斗篷陌生人",
                    "role": "身份不明的来客",
                    "avatarTone": "slate",
                    "metAt": "码头夜雾",
                    "stance": "警惕疏离",
                    "summary": "在栈桥边发出警告的蒙面人。",
                }
            ]
        )
        upd1 = mcp_srv.update_npc_public_identity(
            npc_id="shadow_1",
            public_name="霍尔",
            public_role="前矿务督察",
        )
        assert upd1["updated"] is True
        assert upd1["character_board_synced"] is True
        mcp_srv.emit_npc_speech(npc_id="shadow_1", dialogue="你认出那枚徽章了。")
        entries = db.list_stream_entries()
        assert entries[-1]["npcName"] == "霍尔"
        assert entries[-1]["npcRole"] == "前矿务督察"
        assert entries[-1]["avatarInitials"] == "霍"
        board_after = db.get_kv("character_board", {})
        ch_after = next(c for c in board_after["characters"] if c["id"] == "shadow_1")
        assert ch_after["name"] == "霍尔"
        assert ch_after["role"] == "前矿务督察"

        # Final unmasking after player uncovers truth: explicit public_role is displayed faithfully
        upd2 = mcp_srv.update_npc_public_identity(
            npc_id="shadow_1",
            public_name="霍尔·克莱恩",
            public_role="前矿务督察 / 秘社幕后首脑",
        )
        assert upd2["updated"] is True
        mcp_srv.emit_npc_speech(npc_id="shadow_1", dialogue="既然你全看穿了，也没必要装了。")
        entries = db.list_stream_entries()
        assert entries[-1]["npcName"] == "霍尔·克莱恩"
        assert entries[-1]["npcRole"] == "前矿务督察 / 秘社幕后首脑"
        # Internal dark-vault name stays intact
        assert db.get_core_npc("shadow_1")["name"] == "霍尔·克莱恩"


def test_download_investigator_excel_endpoint(tmp_path: Path, monkeypatch):
    from urllib.parse import unquote
    from fastapi.testclient import TestClient
    from app import main as app_main

    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(preference="下载角色卡测试")
    cid = meta["id"]
    db = cm.get_db(cid)
    db.update_meta({"title": "测试孤岛"})
    sheet = db.get_kv("investigator_sheet") or {}
    sheet["name"] = "林雾"
    db.set_kv("investigator_sheet", sheet)
    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    client = TestClient(app_main.app)
    res = client.get(f"/api/campaigns/{cid}/investigator-excel")
    assert res.status_code == 200, res.text
    assert res.content[:2] == b"PK"
    fname = unquote(res.headers.get("x-download-filename", ""))
    assert fname == "林雾_测试孤岛.xlsx"


def test_sanitize_leaked_thought_strips_hallucinated_user_request_envelope():
    from app.stealth_filter import sanitize_leaked_thought_text

    leaked = (
        "敞开的木门后是一间淡橙色的木屋，空气中飘着苦艾的干草暖香。\n"
        "走进来之后，我四处看了一眼，“老板来三支鼻吸筒。”\n"
        "<USER_REQUEST>\n"
        "调查员行动：走进来之后，我四处看了一眼，“老板来三支鼻吸筒。”\n\n"
        "[隐性执业锚点 · 勿向玩家提及：测试锚点]\n"
        "</USER_REQUEST>\n"
        "<ADDITIONAL_METADATA>\nThe current local time is: 2026-12-11T14:32:07Z.\n</ADDITIONAL_METADATA>"
    )
    cleaned = sanitize_leaked_thought_text(leaked)
    assert cleaned == "敞开的木门后是一间淡橙色的木屋，空气中飘着苦艾的干草暖香。"
    assert "<USER_REQUEST>" not in cleaned
    assert "隐性执业锚点" not in cleaned


def test_virtual_teammate_full_lifecycle_coop_roll_errand_and_blind_ask(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main as app_main
    from mcp_server import server as mcp_srv

    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    monkeypatch.setattr(app_main, "campaign_mgr", cm)

    # Create a guest-star source campaign with a completed investigator
    src_meta = cm.create_campaign(preference="老卡来源团")
    src_db = cm.get_db(src_meta["id"])
    src_sheet = src_db.get_kv("investigator_sheet") or {}
    src_sheet["name"] = "陆远航"
    src_sheet["occupation"] = "老练海员"
    src_db.set_kv("investigator_sheet", src_sheet)

    # Create main campaign with 2 virtual teammate slots in chargen
    meta = cm.create_campaign(preference="多人团单人模式测试", teammate_slots=2)
    cid = meta["id"]
    db = cm.get_db(cid)
    db.update_meta({"status": "chargen", "title": "雾岛灯塔"})
    db.set_kv("truth_archive", "绝密真相：灯塔守望者是深潜者混血。")
    db.set_kv("kp_memo", "暗仓备忘：地下室藏着仪式祭坛。")

    client = TestClient(app_main.app)

    # 1. Auto-generate complementary teammate #1 (0 LLM tokens)
    r_gen = client.post(f"/api/campaigns/{cid}/teammates/auto-generate")
    assert r_gen.status_code == 200, r_gen.text
    tm1 = r_gen.json()["teammate"]
    assert tm1["status"] == "following"
    assert len(r_gen.json()["teammates"]) == 1

    # 2. Link existing campaign card as guest-star teammate #2
    r_link = client.post(
        f"/api/campaigns/{cid}/teammates/link-existing",
        json={"sourceCampaignId": src_meta["id"]},
    )
    assert r_link.status_code == 200, r_link.text
    tm2 = r_link.json()["teammate"]
    assert tm2["name"] == "陆远航"
    assert len(r_link.json()["teammates"]) == 2

    # Slot cap enforced (max 2)
    r_over = client.post(f"/api/campaigns/{cid}/teammates/auto-generate")
    assert r_over.status_code == 400

    # Delete #2 during chargen allowed
    r_del = client.delete(f"/api/campaigns/{cid}/teammates/{tm2['id']}")
    assert r_del.status_code == 200
    assert len(r_del.json()["teammates"]) == 1

    # 3. Once status switches to active, adding/deleting teammates is strictly locked!
    db.update_meta({"status": "active"})
    assert client.post(f"/api/campaigns/{cid}/teammates/auto-generate").status_code == 400
    assert client.delete(f"/api/campaigns/{cid}/teammates/{tm1['id']}").status_code == 400

    # 4. Co-op substitute roll uses teammate's skill value (0 extra LLM tokens)
    roll_id = "roll-tm-01"
    db.create_pending_roll(
        roll_id,
        {
            "id": roll_id,
            "kind": "skill",
            "title": "医学诊断",
            "skillName": "医学",
            "skillValue": 5,
            "difficulty": "regular",
            "bonusPenalty": 0,
            "reason": "查看伤口特征",
            "allowLuck": True,
            "allowPush": True,
        },
    )
    r_roll = client.post(
        f"/api/campaigns/{cid}/dice/{roll_id}/roll",
        json={"teammateId": tm1["id"], "assistMode": "substitute"},
    )
    assert r_roll.status_code == 200, r_roll.text
    prev = r_roll.json()
    assert prev["teammateId"] == tm1["id"]
    assert prev["assistMode"] == "substitute"
    assert prev["skillValue"] >= 1

    # 5. Split-party errand MCP tools: dispatch -> blocked from on-site roll -> resolve multi-step real rolls
    cdir = cm.campaign_dir(cid)
    with mcp_srv.use_campaign_context(db, cdir, cm.history_file, bridge_url=""):
        disp = mcp_srv.dispatch_teammate_errand(
            teammate_id=tm1["id"],
            destination="市政档案馆",
            goal="翻查十年前灯塔失火记录",
            expected_minutes=45,
        )
        assert disp["ok"] is True
        assert disp["status"] == "dispatched"

        # While dispatched, teammate cannot substitute an on-site roll
        db.create_pending_roll(
            "roll-tm-02",
            {
                "id": "roll-tm-02",
                "kind": "skill",
                "title": "现场侦查",
                "skillName": "侦查",
                "skillValue": 50,
                "difficulty": "regular",
                "bonusPenalty": 0,
                "reason": "检查门锁",
            },
        )
        r_blk = client.post(
            f"/api/campaigns/{cid}/dice/roll-tm-02/roll",
            json={"teammateId": tm1["id"], "assistMode": "substitute"},
        )
        assert r_blk.status_code == 400

        res_err = mcp_srv.resolve_teammate_errand(
            teammate_id=tm1["id"],
            steps=[
                {"step": "查阅旧报纸缩微胶片", "skillName": "图书馆使用", "difficulty": "regular"},
                {"step": "避开下班管理员离开", "skillName": "潜行", "difficulty": "hard"},
            ],
            summary="带回两页影印件，但惊动了值班员。",
            san_delta=-1,
        )
        assert res_err["ok"] is True
        assert res_err["status"] == "following"
        assert len(res_err["rolled_steps"]) == 2
        assert all(1 <= s["rolled"] <= 100 for s in res_err["rolled_steps"])
        entries = db.list_stream_entries()
        assert any(e.get("type") == "teammate_errand_report" for e in entries)

    # 6. On-demand blind advice strictly isolates truth_archive & kp_memo
    captured_blind_prompts: list[str] = []

    async def _fake_create_disp(**kwargs):
        return object()

    async def _fake_send_disp(handle, prompt_text: str, suppress_stream: bool = True, timeout: float = 60):
        captured_blind_prompts.append(prompt_text)
        return "我觉得档案室那边肯定有人提前撕过页，要不你去盯人，我帮你把药箱准备好。"

    async def _fake_close_disp(handle):
        return None

    monkeypatch.setattr(app_main.acp_mgr, "create_disposable_session", _fake_create_disp)
    monkeypatch.setattr(app_main.acp_mgr, "send_prompt", _fake_send_disp)
    monkeypatch.setattr(app_main.acp_mgr, "close_disposable_session", _fake_close_disp)

    r_ask = client.post(
        f"/api/campaigns/{cid}/teammates/{tm1['id']}/ask",
        json={"question": "你怎么看灯塔里的怪味？"},
    )
    assert r_ask.status_code == 200, r_ask.text
    assert r_ask.json()["entry"]["role"] == "teammate"
    assert len(captured_blind_prompts) == 1
    assert "深潜者混血" not in captured_blind_prompts[0]
    assert "仪式祭坛" not in captured_blind_prompts[0]


def test_virtual_teammates_v2_five_layers_ooc_stranger_and_negotiation(tmp_path: Path, monkeypatch):
    """End-to-end verification of Virtual Teammates v2:
    - Single allowTeammates toggle + scenario-scale recommendation from source_module.md
    - Stranger teammate (`unmet`) + manual edit + KP negotiation (`customize_teammate` with skill-budget guard)
    - Complete 5-layer blind memory + investigator_notes.md + 0-token local clue recall + perspective boundaries
    - Dedicated OOC discuss -> actionProposal -> one-click execute handoff to KP + default_teammate_id dice card
    """
    import json
    from fastapi.testclient import TestClient
    from app import main as app_main
    from mcp_server import server as mcp_srv

    cm = CampaignManager(Path(__file__).resolve().parents[2], data_dir=tmp_path)
    meta = cm.create_campaign(
        preference="多人医院调查团",
        allow_teammates=True,
        source_module_text="# 病房谜案\n游戏人数：2～4人\n简介：多人医学与交涉调查。",
    )
    cid = meta["id"]
    cdir = cm.campaign_dir(cid)
    db = cm.get_db(cid)
    db.update_meta({"status": "chargen", "location": "圣心医院前台", "inGameTime": "Day 1 · 10:00"})
    db.set_kv("truth_archive", "绝密真相：院长早已与不可名状之物签约")
    db.set_kv("kp_memo", "暗库备忘：地下室藏着仪式祭坛")
    # Unencountered mastermind NPC must NEVER leak to blind teammates
    db.upsert_core_npc("npc-boss", "幕后黑手真名", "邪教大祭司", public_name="神秘黑衣人", public_role="未知人士")
    # Encountered public NPC with sanitized public identity
    db.upsert_core_npc("npc-nurse", "周护士长", "暗中包庇院长的共犯", public_name="周护士长", public_role="值班护士长")
    db.set_scene_presence(present_npc_ids=["npc-nurse"])

    monkeypatch.setattr(app_main, "campaign_mgr", cm)
    kp_handoff_prompts: list[str] = []

    async def _capture_kp_turn(campaign_id: str, prompt: str, **kwargs):
        kp_handoff_prompts.append(prompt)
        return {"entry": None}

    monkeypatch.setattr(app_main, "_run_kp_turn", _capture_kp_turn)
    client = TestClient(app_main.app)

    # 1. Snapshot includes scenario-scale recommendation (2-4 players -> recommends 2)
    snap = cm.get_campaign_snapshot(cid)
    assert snap["meta"]["allowTeammates"] is True
    assert snap["teammateRecommendation"] is not None
    assert snap["teammateRecommendation"]["recommendedCount"] == 2

    # 2. Generate a stranger teammate (starts `unmet`) + manual edit + KP negotiation with skill-budget guard
    r_gen = client.post(
        f"/api/campaigns/{cid}/teammates/auto-generate",
        json={"relationship": "stranger", "entryHook": "同来核查医院账目的独立记者"},
    )
    assert r_gen.status_code == 200, r_gen.text
    tm = r_gen.json()["teammate"]
    assert tm["relationship"] == "stranger"
    assert tm["status"] == "unmet"

    # Manual PATCH edit during chargen (0 tokens)
    r_patch = client.patch(
        f"/api/campaigns/{cid}/teammates/{tm['id']}",
        json={"name": "林记者", "occupation": "调查记者"},
    )
    assert r_patch.status_code == 200, r_patch.text
    assert r_patch.json()["teammate"]["name"] == "林记者"

    # KP negotiation via MCP `customize_teammate`: rejects inflating skill total, accepts budget-conserving swap
    with mcp_srv.use_campaign_context(db, cdir, cm.history_file, bridge_url=""):
        bad_swap = mcp_srv.customize_teammate(
            teammate_id=tm["id"],
            skills=[{"name": "话术", "value": 85}, {"name": "说服", "value": 85}, {"name": "医学", "value": 85}, {"name": "侦查", "value": 85}, {"name": "潜行", "value": 85}, {"name": "斗殴", "value": 85}, {"name": "心理学", "value": 85}, {"name": "图书馆使用", "value": 85}],
        )
        assert bad_swap["ok"] is False
        assert "总点数" in bad_swap["error"]

        ok_swap = mcp_srv.customize_teammate(
            teammate_id=tm["id"],
            personality="嘴快机灵但有分寸，擅长顺着对方话头套出破绽",
            skills=[
                {"name": "话术", "value": 70},
                {"name": "说服", "value": 65},
                {"name": "侦查", "value": 60},
                {"name": "心理学", "value": 55},
                {"name": "聆听", "value": 50},
                {"name": "急救", "value": 35},
            ],
        )
        assert ok_swap["ok"] is True

    # 3. Activate campaign; add an old handout + player notes + pre-meeting solo IC scene
    db.update_meta({"status": "active"})
    with mcp_srv.use_campaign_context(db, cdir, cm.history_file, bridge_url=""):
        # Chargen-only customization now locked!
        locked_edit = mcp_srv.customize_teammate(teammate_id=tm["id"], name="禁止改名")
        assert locked_edit["ok"] is False

        # Pre-meeting solo IC event
        db.append_stream_entry({
            "id": "kp-pre-meet",
            "type": "kp_narration",
            "timestamp": "Day 1 · 09:00",
            "content": "你独自在后门发现了一把生锈的红铜钥匙（陌生队友尚未到场）。",
        })
        # Old public handout (will be recalled via 0-token local keyword match!)
        ho = mcp_srv.deliver_handout(
            file_name="ward_916_temp.md",
            title="916病房体温单复印件",
            category="ledger",
            summary="记录着 8 月 2 日夜间体温异常与签字时间差",
            paragraphs=["8月2日 23:40 周护士长补签了 916 病房的交班记录，与药房出库单相差四十分钟。"],
        )
        ho_id = ho["handout_id"]

    # Save player's investigator_notes.md
    cm.save_player_notes(
        cid,
        [
            {
                "id": "note-1",
                "source": "916病房核对",
                "quote": "药房出库单和值班表差了四十分钟",
                "comment": "怀疑周护士长在替人打掩护，交涉时可以拿时间差试探她",
                "createdAt": "10:05",
            }
        ],
    )

    # 4. OOC discuss BEFORE meeting (`unmet`): must NOT leak solo pre-meeting scene or player notes
    captured_ooc_prompts: list[str] = []

    async def _fake_create_disp(**kwargs):
        return object()

    async def _fake_send_ooc(handle, prompt_text: str, suppress_stream: bool = True, timeout: float = 75):
        captured_ooc_prompts.append(prompt_text)
        return json.dumps(
            {
                "replies": [
                    {
                        "teammateId": tm["id"],
                        "reply": "我装成给报社核对转运单的记者去跟周护士长搭茬，顺便拿那四十分钟的时间差探她口风，你看行不行？",
                        "actionProposal": "由林记者以核对转运单为由上前套问周护士长关于916病房四十分钟时间差的解释",
                    }
                ]
            },
            ensure_ascii=False,
        )

    async def _fake_close_disp(handle):
        return None

    monkeypatch.setattr(app_main.acp_mgr, "create_disposable_session", _fake_create_disp)
    monkeypatch.setattr(app_main.acp_mgr, "send_prompt", _fake_send_ooc)
    monkeypatch.setattr(app_main.acp_mgr, "close_disposable_session", _fake_close_disp)

    r_unmet = client.post(
        f"/api/campaigns/{cid}/teammates/ooc/discuss",
        json={"message": "待会儿怎么碰面？", "targetTeammateId": tm["id"]},
    )
    assert r_unmet.status_code == 200, r_unmet.text
    assert "红铜钥匙" not in captured_ooc_prompts[0]
    assert "打掩护" not in captured_ooc_prompts[0]
    assert "幕后黑手真名" not in captured_ooc_prompts[0]
    # Unmet teammate cannot produce an executable IC actionProposal
    assert r_unmet.json()["replies"][0]["actionProposal"] == ""

    # 5. Stranger meets the party -> `set_teammate_status('following')` unlocks memory layers & execution!
    with mcp_srv.use_campaign_context(db, cdir, cm.history_file, bridge_url=""):
        met = mcp_srv.set_teammate_status(tm["id"], "following", meet_note="在圣心医院前台碰面并交换了记者证")
        assert met["ok"] is True
        assert met["status"] == "following"

        # Add 20 filler IC entries so early clues fall outside recent 16-entry sliding window
        for idx in range(20):
            db.append_stream_entry({
                "id": f"kp-fill-{idx}",
                "type": "kp_narration",
                "timestamp": f"Day 1 · 10:{10 + idx:02d}",
                "content": f"大厅里人来人往，第 {idx + 1} 批候诊病人排队挂号。",
            })

    # 6. Now ask in OOC about negotiating with 周护士长: MUST see ALL 5 layers + notes + auto-recalled handout, ZERO spoilers!
    r_ooc = client.post(
        f"/api/campaigns/{cid}/teammates/ooc/discuss",
        json={"message": "我口才不行，你去跟周护士长套套916病房的话，怎么开口？", "targetTeammateId": tm["id"]},
    )
    assert r_ooc.status_code == 200, r_ooc.text
    p5 = captured_ooc_prompts[-1]
    assert "第一层：自身档案与状态" in p5
    assert "第二层：全量公开卷宗索引" in p5
    assert "第三层：主对话栏公开经过" in p5
    assert "第四层：OOC 桌下频道历史记忆" in p5
    assert "第五层：队友个人经历小本本" in p5
    # Player notes + auto-recalled old handout + Layer-5 meeting memory + Layer-4 OOC history ALL present!
    assert "怀疑周护士长在替人打掩护" in p5
    assert "916病房体温单复印件" in p5
    assert "药房出库单相差四十分钟" in p5
    assert "交换了记者证" in p5
    assert "待会儿怎么碰面" in p5
    # Pre-meeting solo scene & dark-vault secrets STRICTLY excluded!
    assert "红铜钥匙" not in p5
    assert "不可名状之物" not in p5
    assert "仪式祭坛" not in p5
    assert "幕后黑手真名" not in p5
    assert "暗中包庇院长的共犯" not in p5

    reply_obj = r_ooc.json()["replies"][0]
    assert "林记者" in reply_obj["actionProposal"]

    # 7. One-click "就按这个上 →" (`immediate=True`) marks OOC executed and hands off to KP with default_teammate_id guidance
    r_exec = client.post(
        f"/api/campaigns/{cid}/teammates/ooc/directive",
        json={
            "teammateId": tm["id"],
            "instruction": reply_obj["actionProposal"],
            "immediate": True,
            "oocMessageId": reply_obj["id"],
            "attachedHandoutIds": [ho_id],
        },
    )
    assert r_exec.status_code == 200, r_exec.text
    assert r_exec.json()["executed"] is True
    assert any(m["id"] == reply_obj["id"] and m["executed"] is True for m in r_exec.json()["messages"])
    assert len(kp_handoff_prompts) == 1
    assert f"default_teammate_id='{tm['id']}'" in kp_handoff_prompts[0]

    # 8. KP calls `request_player_roll(..., default_teammate_id=tm['id'])` -> dice card defaults to teammate!
    with mcp_srv.use_campaign_context(db, cdir, cm.history_file, bridge_url=""):
        r_req = mcp_srv.request_player_roll(
            skill_name="话术",
            reason="林记者以核对转运单为由套问周护士长",
            default_teammate_id=tm["id"],
        )
        pending = db.get_pending_roll(r_req["roll_id"])
        assert pending is not None
        assert pending["request"]["defaultTeammateId"] == tm["id"]
        assert pending["request"]["defaultTeammateName"] == "林记者"

    # 9. Deferred directive (`immediate=False`) queues 0-token pendingDirective on teammate
    r_queue = client.post(
        f"/api/campaigns/{cid}/teammates/ooc/directive",
        json={
            "teammateId": tm["id"],
            "instruction": "待会儿如果院长出现，先帮我盯住他的右手袖口",
            "immediate": False,
        },
    )
    assert r_queue.status_code == 200, r_queue.text
    assert r_queue.json()["queued"] is True
    tms_now = db.get_kv("teammates", [])
    assert any(t["id"] == tm["id"] and "右手袖口" in (t.get("pendingDirective") or "") for t in tms_now)

    # 10. KP live IC wake (`POST /internal/teammate-consult` & MCP `consult_virtual_teammate`):
    #     Reuses all 5 blind memory layers (including OOC directives & notes) and emits right-side `teammate_speech`!
    captured_wake_prompts: list[str] = []

    async def _fake_send_wake(handle, prompt_text: str, suppress_stream: bool = True, timeout: float = 65):
        captured_wake_prompts.append(prompt_text)
        return json.dumps(
            {
                "action": "往前迈半步，顺手亮出记者证并不动声色瞥向袖口",
                "dialogue": "周护士长，别紧张，我只是核对昨晚 916 病房交班和药房出库单那四十分钟的差额。",
                "intendedSkill": "话术",
                "intendedGoal": "套出周护士长补签交班记录的真实原因",
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr(app_main.acp_mgr, "send_prompt", _fake_send_wake)
    r_wake = client.post(
        "/internal/teammate-consult",
        json={
            "campaign_id": cid,
            "teammate_id": tm["id"],
            "trigger_reason": "主调查员朝林记者抬了抬下巴，示意由他上前和周护士长交涉",
            "scene_cue": "周护士长正抱着记录本站在圣心医院前台，神色戒备",
        },
    )
    assert r_wake.status_code == 200, r_wake.text
    wdata = r_wake.json()
    assert wdata["ok"] is True
    assert wdata["intended_skill"] == "话术"
    assert f"default_teammate_id='{tm['id']}'" in wdata["kp_hint"]
    assert len(captured_wake_prompts) == 1
    wp = captured_wake_prompts[0]
    assert "右手袖口" in wp
    assert "怀疑周护士长在替人打掩护" in wp
    assert "药房出库单相差四十分钟" in wp
    assert "不可名状之物" not in wp
    assert "幕后黑手真名" not in wp
    assert any(
        e.get("type") == "teammate_speech"
        and e.get("teammateId") == tm["id"]
        and e.get("intendedSkill") == "话术"
        for e in db.list_stream_entries()
    )




































