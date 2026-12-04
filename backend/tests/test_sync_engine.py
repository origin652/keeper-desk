"""Comprehensive unit & integration tests for Tier-B E2EE Delta Sync."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from cryptography.exceptions import InvalidTag

from app.campaign_manager import CampaignManager
from app.sync_crypto import (
    decode_pairing_code,
    decrypt_bytes,
    decrypt_json,
    derive_sync_keys,
    encode_pairing_code,
    encrypt_bytes,
    encrypt_json,
    generate_sync_key,
)
from app.sync_engine import (
    apply_delta_to_snapshot,
    compute_delta,
    export_canonical_snapshot,
    is_delta_empty,
    merge_three_way,
    summarize_delta,
    write_snapshot_to_campaign,
)


def test_crypto_key_derivation_and_aead_tamper_rejection():
    key1 = generate_sync_key()
    key2 = generate_sync_key()
    assert key1.startswith("KD1-")
    assert key1 != key2

    d1 = derive_sync_keys(key1)
    d2 = derive_sync_keys(key2)
    assert len(d1.enc_key) == 32
    assert d1.auth_token != d2.auth_token
    assert d1.enc_key != d2.enc_key
    assert d1.auth_token.encode() != d1.enc_key

    # Case-insensitive & whitespace tolerant KD1 parsing
    d1_again = derive_sync_keys(key1.lower().replace("-", " "))
    assert d1_again == d1

    # JSON roundtrip with AAD binding
    payload = {"title": "普里克威洛的冬水", "clues": [1, 2, 3]}
    ct = encrypt_json(payload, d1.enc_key, aad="delta:camp-1:1")
    assert decrypt_json(ct, d1.enc_key, aad="delta:camp-1:1") == payload

    # Wrong key fails
    with pytest.raises(InvalidTag):
        decrypt_json(ct, d2.enc_key, aad="delta:camp-1:1")

    # Swapped AAD (e.g. server swapping delta between campaigns/revs) fails
    with pytest.raises(InvalidTag):
        decrypt_json(ct, d1.enc_key, aad="delta:camp-1:2")

    # Binary blob encryption roundtrip
    raw = b"\x89PNG\r\nfake-binary-handout-data" * 50
    blob_ct = encrypt_bytes(raw, d1.enc_key, aad="blob:abc")
    assert decrypt_bytes(blob_ct, d1.enc_key, aad="blob:abc") == raw

    # Pairing code roundtrip
    code = encode_pairing_code("https://keeper-desk-sync.example.workers.dev/", key1)
    url, parsed_key = decode_pairing_code(code)
    assert url == "https://keeper-desk-sync.example.workers.dev"
    assert parsed_key == key1


def test_canonical_export_strips_and_preserves_local_acp_sessions(tmp_path: Path):
    proj_root = Path(__file__).resolve().parents[2]
    cm = CampaignManager(proj_root, data_dir=tmp_path)
    meta = cm.create_campaign(preference="1920s 渔村")
    cid = meta["id"]
    cdir = cm.campaign_dir(cid)
    db = cm.get_db(cid)

    # Set machine-local ACP session keys
    db.update_meta({"acpSessionId": "win-kp-sid-111"})
    db.set_kv("map_acp_sid", "win-map-sid-222")
    db.set_kv("npc_acp_sid:dr_meredith", "win-npc-sid-333")
    db.upsert_core_npc("dr_meredith", "梅雷迪思", "医生", subagent_id="win-sub-444", memory_md="初始记忆")

    snap = export_canonical_snapshot(cdir)
    kv = snap["tables"]["kv_state"]
    assert "map_acp_sid" not in kv
    assert "npc_acp_sid:dr_meredith" not in kv
    exported_meta = json.loads(kv["campaign_meta"]["value_json"])
    assert "acpSessionId" not in exported_meta
    assert snap["tables"]["core_npcs"]["dr_meredith"]["subagent_id"] is None

    # Simulate receiving a remote snapshot on Machine B (which has its own macOS ACP session IDs)
    db.update_meta({"acpSessionId": "mac-kp-sid-999"})
    db.set_kv("map_acp_sid", "mac-map-sid-888")
    db.set_kv("npc_acp_sid:dr_meredith", "mac-npc-sid-777")
    db.upsert_core_npc("dr_meredith", "梅雷迪思", "医生", subagent_id="mac-sub-666")

    write_snapshot_to_campaign(cdir, snap)
    # Machine B's local ACP sessions MUST remain intact!
    assert db.get_meta().get("acpSessionId") == "mac-kp-sid-999"
    assert db.get_kv("map_acp_sid") == "mac-map-sid-888"
    assert db.get_kv("npc_acp_sid:dr_meredith") == "mac-npc-sid-777"
    assert db.get_core_npc("dr_meredith")["subagent_id"] == "mac-sub-666"


def test_tier_b_granular_delta_and_three_way_disjoint_auto_merge(tmp_path: Path):
    proj_root = Path(__file__).resolve().parents[2]
    cm = CampaignManager(proj_root, data_dir=tmp_path)
    meta = cm.create_campaign(preference="测试团")
    cid = meta["id"]
    cdir = cm.campaign_dir(cid)
    db = cm.get_db(cid)

    db.set_kv("player_notes", [{"id": "n-1", "quote": "旧线索", "comment": "初始", "source": "KP", "createdAt": "10:00"}])
    db.set_kv(
        "character_board",
        {
            "characters": [
                {"id": "npc_a", "name": "阿尔菲", "role": "技工", "knownFacts": "守闸人", "playerNote": ""}
            ],
            "relations": [],
        },
    )
    db.append_stream_entry({"id": "e-1", "type": "kp_narration", "timestamp": "10:00", "content": "开场"})

    base_snap = export_canonical_snapshot(cdir)

    # --- Device A (local): edits player_notes (adds n-2) AND edits npc_a's playerNote ---
    cm.save_player_notes(
        cid,
        [
            {"id": "n-1", "quote": "旧线索", "comment": "初始", "source": "KP", "createdAt": "10:00"},
            {"id": "n-2", "quote": "新笔记", "comment": "怀疑闸门", "source": "随记", "createdAt": "10:15"},
        ],
    )
    cb_a = db.get_kv("character_board")
    cb_a["characters"][0]["playerNote"] = "他看起来很紧张"
    db.set_kv("character_board", cb_a)
    local_snap = export_canonical_snapshot(cdir)
    local_delta = compute_delta(base_snap, local_snap)
    assert "player_notes" in local_delta["kvSubpatches"]
    assert "character_board" in local_delta["kvSubpatches"]
    assert "手记" in summarize_delta(local_delta)

    # Verify applying local_delta reproduces local_snap cleanly
    rebuilt_a = apply_delta_to_snapshot(base_snap, local_delta)
    assert json.loads(rebuilt_a["tables"]["kv_state"]["player_notes"]["value_json"])[1]["id"] == "n-2"

    # --- Device B (remote): starts from base_snap, advances a KP turn + KP updates npc_a's public knownFacts ---
    write_snapshot_to_campaign(cdir, base_snap)
    db.append_stream_entry({"id": "e-2", "type": "kp_narration", "timestamp": "10:20", "content": "窗外起雾了"})
    cb_b = db.get_kv("character_board")
    cb_b["characters"][0]["knownFacts"] = "守闸人；昨夜值班"
    db.set_kv("character_board", cb_b)
    remote_snap = export_canonical_snapshot(cdir)
    remote_delta = compute_delta(base_snap, remote_snap)

    # --- 3-Way Auto-Merge: MUST succeed with ZERO conflicts and keep BOTH edits! ---
    merged, conflicts = merge_three_way(base_snap, local_delta, remote_delta)
    assert conflicts == []
    assert merged is not None
    assert "e-2" in merged["tables"]["stream_entries"]
    merged_notes = json.loads(merged["tables"]["kv_state"]["player_notes"]["value_json"])
    assert [n["id"] for n in merged_notes] == ["n-1", "n-2"]
    merged_cb = json.loads(merged["tables"]["kv_state"]["character_board"]["value_json"])
    assert merged_cb["characters"][0]["knownFacts"] == "守闸人；昨夜值班"
    assert merged_cb["characters"][0]["playerNote"] == "他看起来很紧张"

    # --- True Conflict: both devices advance different KP turns (`stream_entries`) ---
    write_snapshot_to_campaign(cdir, base_snap)
    db.append_stream_entry({"id": "e-local-fork", "type": "player_action", "timestamp": "10:25", "content": "去东边"})
    fork_local_delta = compute_delta(base_snap, export_canonical_snapshot(cdir))
    merged2, conflicts2 = merge_three_way(base_snap, fork_local_delta, remote_delta)
    assert merged2 is None
    assert any("剧情进度" in c for c in conflicts2)
