"""Tier-B End-to-End Encrypted Transaction Delta Sync Engine for Keeper Desk.

Features:
- Row-level and sub-field delta diffing across all 8 SQLite tables (`state.db`) plus
  content-addressed attachment files (`handouts/*`, `investigator.xlsx`, `investigator_notes.md`).
- Strictly excludes machine-local ACP session IDs (`acpSessionId`, `map_acp_sid`,
  `npc_acp_sid:*`, `core_npcs.subagent_id`) so macOS and Windows never overwrite each other's sessions.
- Smart 3-way disjoint auto-merge: concurrent edits to different domains (e.g. Device A edits
  notes/character remarks/inventory while Device B advances a KP turn) merge cleanly without conflict.
- True narrative/field conflicts never silently overwrite: surfaced as structured conflict choices
  (`use_remote`, `use_local`, `fork_remote`).
- Periodic baseline compaction (every 20 deltas) + point-in-time R2 snapshot restore.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import tempfile
import time
import uuid
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

from app.sync_crypto import (
    DerivedSyncKeys,
    decrypt_bytes,
    decrypt_json,
    derive_sync_keys,
    encrypt_bytes,
    encrypt_json,
    sha256_bytes,
)

SYNC_SCHEMA_VERSION = 1
COMPACT_EVERY_DELTAS = 20

LOCAL_ONLY_KV_PREFIXES = ("npc_acp_sid:", "_local_")
LOCAL_ONLY_KV_EXACT = {"map_acp_sid"}

TABLE_PK: dict[str, str] = {
    "kv_state": "key",
    "core_npcs": "npc_id",
    "delayed_intel": "intel_id",
    "handouts": "handout_id",
    "pending_rolls": "roll_id",
    "stream_entries": "entry_id",
    "entity_san_losses": "source_key",
    "npc_turns": "turn_id",
}

TABLE_COLUMNS: dict[str, list[str]] = {
    "kv_state": ["key", "value_json", "updated_at"],
    "core_npcs": [
        "npc_id", "name", "role", "avatar_initials", "avatar_tone",
        "subagent_id", "voice_profile", "memory_md", "current_plan", "active", "updated_at",
    ],
    "delayed_intel": [
        "intel_id", "target_npc_id", "messenger", "distorted_content",
        "created_at_min", "deliver_at_min", "status", "cancel_reason", "created_at",
    ],
    "handouts": [
        "handout_id", "file_name", "title", "category", "acquired_at",
        "summary", "payload_json", "created_at",
    ],
    "pending_rolls": ["roll_id", "request_json", "status", "result_json", "created_at"],
    "stream_entries": ["seq", "entry_id", "entry_json", "created_at"],
    "entity_san_losses": ["source_key", "total_lost"],
    "npc_turns": [
        "turn_id", "npc_id", "in_game_time", "mode", "scene_input",
        "raw_response", "polished_dialogue", "kp_cue", "polished_synced", "created_at",
    ],
}


def _is_local_only_kv(key: str) -> bool:
    if key in LOCAL_ONLY_KV_EXACT:
        return True
    return any(key.startswith(p) for p in LOCAL_ONLY_KV_PREFIXES)


def _strip_local_fields_from_kv(key: str, value_json: str) -> str:
    if key == "campaign_meta":
        try:
            obj = json.loads(value_json)
            if isinstance(obj, dict) and "acpSessionId" in obj:
                obj = dict(obj)
                obj.pop("acpSessionId", None)
                return json.dumps(obj, ensure_ascii=False, sort_keys=True)
        except Exception:
            pass
    return value_json


def _iter_synced_bright_files(campaign_dir: Path) -> dict[str, dict[str, Any]]:
    """Collect synced player-visible files (excluding .internal/, .agents/, temp lock files)."""
    files: dict[str, dict[str, Any]] = {}
    candidates: list[Path] = []
    for name in ("investigator.xlsx", "investigator_notes.md"):
        p = campaign_dir / name
        if p.is_file():
            candidates.append(p)
    handouts_dir = campaign_dir / "handouts"
    if handouts_dir.is_dir():
        for p in sorted(handouts_dir.rglob("*")):
            if not p.is_file():
                continue
            if p.name.startswith("~$") or p.name.startswith("."):
                continue
            candidates.append(p)

    for p in candidates:
        rel = p.relative_to(campaign_dir).as_posix()
        data = p.read_bytes()
        files[rel] = {
            "sha256": sha256_bytes(data),
            "size": len(data),
        }
    return files


def export_canonical_snapshot(campaign_dir: Path) -> dict[str, Any]:
    """Atomically snapshot `state.db` (via SQLite backup API) and bright-file manifest."""
    db_path = campaign_dir / ".internal" / "state.db"
    if not db_path.exists():
        raise FileNotFoundError(f"Campaign DB not found: {db_path}")

    # Use SQLite backup API into an in-memory DB so WAL/concurrent writes never corrupt export
    src_conn = sqlite3.connect(db_path)
    mem_conn = sqlite3.connect(":memory:")
    try:
        src_conn.backup(mem_conn)
    finally:
        src_conn.close()

    mem_conn.row_factory = sqlite3.Row
    tables: dict[str, dict[str, dict[str, Any]]] = {}
    try:
        for table, pk in TABLE_PK.items():
            rows_map: dict[str, dict[str, Any]] = {}
            cur = mem_conn.execute(f"SELECT * FROM {table}")
            for r in cur.fetchall():
                d = dict(r)
                if table == "kv_state":
                    k = str(d["key"])
                    if _is_local_only_kv(k):
                        continue
                    d["value_json"] = _strip_local_fields_from_kv(k, str(d["value_json"]))
                elif table == "core_npcs":
                    d["subagent_id"] = None
                rows_map[str(d[pk])] = d
            tables[table] = rows_map
    finally:
        mem_conn.close()

    return {
        "schemaVersion": SYNC_SCHEMA_VERSION,
        "campaignId": campaign_dir.name,
        "tables": tables,
        "files": _iter_synced_bright_files(campaign_dir),
    }


# ---------------------------------------------------------------------------
# Granular Sub-Field Diff / Patch Helpers (player_notes, character_board, investigator_sheet)
# ---------------------------------------------------------------------------

def _diff_kv_json_item_list(old_list: list[dict[str, Any]], new_list: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Diff a list of dicts keyed by `id` (e.g. `player_notes`)."""
    old_map = {str(x.get("id", f"idx:{i}")): x for i, x in enumerate(old_list)}
    new_map = {str(x.get("id", f"idx:{i}")): x for i, x in enumerate(new_list)}
    upsert = {k: v for k, v in new_map.items() if old_map.get(k) != v}
    delete = [k for k in old_map if k not in new_map]
    old_order = list(old_map.keys())
    new_order = list(new_map.keys())
    if not upsert and not delete and old_order == new_order:
        return None
    return {"kind": "id_list", "upsert": upsert, "delete": delete, "order": new_order}


def _apply_kv_json_item_list(base_list: list[dict[str, Any]], patch: dict[str, Any]) -> list[dict[str, Any]]:
    cur = {str(x.get("id", f"idx:{i}")): copy.deepcopy(x) for i, x in enumerate(base_list)}
    for k in patch.get("delete", []):
        cur.pop(k, None)
    for k, v in patch.get("upsert", {}).items():
        cur[k] = copy.deepcopy(v)
    order: list[str] = patch.get("order", [])
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for k in order:
        if k in cur and k not in seen:
            out.append(cur[k])
            seen.add(k)
    for k, v in cur.items():
        if k not in seen:
            out.append(v)
    return out


def _diff_character_board(old_board: dict[str, Any], new_board: dict[str, Any]) -> dict[str, Any] | None:
    """Separate `playerNote` changes from KP-authored fields so user edits never clash with KP updates."""
    old_chars = {str(c.get("id")): c for c in old_board.get("characters", []) if c.get("id")}
    new_chars = {str(c.get("id")): c for c in new_board.get("characters", []) if c.get("id")}
    char_upsert: dict[str, dict[str, Any]] = {}
    char_delete: list[str] = [cid for cid in old_chars if cid not in new_chars]
    player_notes_upsert: dict[str, str] = {}

    for cid, nc in new_chars.items():
        oc = old_chars.get(cid)
        nc_public = {k: v for k, v in nc.items() if k != "playerNote"}
        oc_public = {k: v for k, v in oc.items() if k != "playerNote"} if oc else None
        if oc_public != nc_public:
            char_upsert[cid] = nc_public
        if (oc.get("playerNote", "") if oc else "") != nc.get("playerNote", ""):
            player_notes_upsert[cid] = str(nc.get("playerNote", ""))

    old_rels = {str(r.get("id")): r for r in old_board.get("relations", []) if r.get("id")}
    new_rels = {str(r.get("id")): r for r in new_board.get("relations", []) if r.get("id")}
    rel_upsert = {rid: r for rid, r in new_rels.items() if old_rels.get(rid) != r}
    rel_delete = [rid for rid in old_rels if rid not in new_rels]

    if not any((char_upsert, char_delete, player_notes_upsert, rel_upsert, rel_delete)):
        return None
    return {
        "kind": "character_board",
        "charUpsert": char_upsert,
        "charDelete": char_delete,
        "playerNotes": player_notes_upsert,
        "relUpsert": rel_upsert,
        "relDelete": rel_delete,
    }


def _apply_character_board(base_board: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    chars = {str(c.get("id")): copy.deepcopy(c) for c in base_board.get("characters", []) if c.get("id")}
    for cid in patch.get("charDelete", []):
        chars.pop(cid, None)
    for cid, pub in patch.get("charUpsert", {}).items():
        existing_note = chars.get(cid, {}).get("playerNote", "")
        merged = copy.deepcopy(pub)
        merged["playerNote"] = existing_note
        chars[cid] = merged
    for cid, note_val in patch.get("playerNotes", {}).items():
        if cid in chars:
            chars[cid]["playerNote"] = note_val

    rels = {str(r.get("id")): copy.deepcopy(r) for r in base_board.get("relations", []) if r.get("id")}
    for rid in patch.get("relDelete", []):
        rels.pop(rid, None)
    for rid, r in patch.get("relUpsert", {}).items():
        rels[rid] = copy.deepcopy(r)

    return {"characters": list(chars.values()), "relations": list(rels.values())}


def _diff_dict_fields(old_obj: dict[str, Any], new_obj: dict[str, Any]) -> dict[str, Any] | None:
    upsert = {k: v for k, v in new_obj.items() if old_obj.get(k) != v}
    delete = [k for k in old_obj if k not in new_obj]
    if not upsert and not delete:
        return None
    return {"kind": "dict_fields", "upsert": upsert, "delete": delete}


def _apply_dict_fields(base_obj: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base_obj)
    for k in patch.get("delete", []):
        out.pop(k, None)
    for k, v in patch.get("upsert", {}).items():
        out[k] = copy.deepcopy(v)
    return out


# ---------------------------------------------------------------------------
# Tier-B Delta Computation & Application
# ---------------------------------------------------------------------------

def compute_delta(old_snap: dict[str, Any] | None, new_snap: dict[str, Any]) -> dict[str, Any]:
    """Compute a minimal Tier-B transaction delta between two canonical snapshots."""
    old_tables = (old_snap or {}).get("tables", {})
    new_tables = new_snap.get("tables", {})
    old_files = (old_snap or {}).get("files", {})
    new_files = new_snap.get("files", {})

    table_ops: dict[str, dict[str, Any]] = {}
    kv_subpatches: dict[str, dict[str, Any]] = {}
    kv_updated_at: dict[str, float] = {}

    for table in TABLE_PK:
        o_rows = old_tables.get(table, {})
        n_rows = new_tables.get(table, {})
        upsert: dict[str, dict[str, Any]] = {}
        delete: list[str] = [pk for pk in o_rows if pk not in n_rows]

        for pk, n_row in n_rows.items():
            o_row = o_rows.get(pk)
            if o_row == n_row:
                continue

            # Fine-grained sub-object patching for hot player-editable kv_state keys
            if table == "kv_state" and o_row is not None and pk in ("player_notes", "character_board", "investigator_sheet"):
                try:
                    o_val = json.loads(o_row["value_json"])
                    n_val = json.loads(n_row["value_json"])
                    sub: dict[str, Any] | None = None
                    if pk == "player_notes" and isinstance(o_val, list) and isinstance(n_val, list):
                        sub = _diff_kv_json_item_list(o_val, n_val)
                    elif pk == "character_board" and isinstance(o_val, dict) and isinstance(n_val, dict):
                        sub = _diff_character_board(o_val, n_val)
                    elif pk == "investigator_sheet" and isinstance(o_val, dict) and isinstance(n_val, dict):
                        sub = _diff_dict_fields(o_val, n_val)
                    if sub is not None:
                        kv_subpatches[pk] = sub
                        kv_updated_at[pk] = float(n_row.get("updated_at", time.time()))
                        continue
                    # Only timestamp changed, logical JSON identical -> skip!
                    continue
                except Exception:
                    pass

            # Ignore no-op kv_state writes where value_json didn't actually change
            if table == "kv_state" and o_row is not None and o_row.get("value_json") == n_row.get("value_json"):
                continue

            upsert[pk] = n_row

        if upsert or delete:
            table_ops[table] = {"upsert": upsert, "delete": delete}

    file_upsert = {p: meta for p, meta in new_files.items() if old_files.get(p) != meta}
    file_delete = [p for p in old_files if p not in new_files]
    file_ops: dict[str, Any] = {}
    if file_upsert or file_delete:
        file_ops = {"upsert": file_upsert, "delete": file_delete}

    return {
        "schemaVersion": SYNC_SCHEMA_VERSION,
        "campaignId": new_snap["campaignId"],
        "tables": table_ops,
        "kvSubpatches": kv_subpatches,
        "kvUpdatedAt": kv_updated_at,
        "files": file_ops,
    }


def is_delta_empty(delta: dict[str, Any]) -> bool:
    return not (delta.get("tables") or delta.get("kvSubpatches") or delta.get("files"))


def summarize_delta(delta: dict[str, Any]) -> str:
    parts: list[str] = []
    tables = delta.get("tables", {})
    subs = delta.get("kvSubpatches", {})
    files = delta.get("files", {})

    se = tables.get("stream_entries", {})
    if se.get("upsert"):
        parts.append(f"新增/更新 {len(se['upsert'])} 条剧情")
    if se.get("delete"):
        parts.append(f"撤回 {len(se['delete'])} 条剧情")

    if "player_notes" in subs:
        pn = subs["player_notes"]
        n_cnt = len(pn.get("upsert", {})) + len(pn.get("delete", []))
        parts.append(f"更新 {max(1, n_cnt)} 条手记")
    elif "player_notes" in tables.get("kv_state", {}).get("upsert", {}):
        parts.append("更新手记")

    if "character_board" in subs:
        cb = subs["character_board"]
        if cb.get("playerNotes") and not cb.get("charUpsert"):
            parts.append(f"更新 {len(cb['playerNotes'])} 条人物备注")
        else:
            parts.append("更新人物关系")
    elif "character_board" in tables.get("kv_state", {}).get("upsert", {}):
        parts.append("更新人物关系")

    if "investigator_sheet" in subs or "investigator_sheet" in tables.get("kv_state", {}).get("upsert", {}):
        parts.append("更新角色状态/物品")

    if tables.get("handouts", {}).get("upsert"):
        parts.append(f"线索 +{len(tables['handouts']['upsert'])}")
    if tables.get("npc_turns", {}).get("upsert") or tables.get("core_npcs", {}).get("upsert"):
        parts.append("同步 NPC 记忆")
    if files.get("upsert"):
        parts.append(f"同步 {len(files['upsert'])} 个附件")

    return " · ".join(parts) if parts else "状态同步"


def apply_delta_to_snapshot(base_snap: dict[str, Any], delta: dict[str, Any]) -> dict[str, Any]:
    """Pure functional application of a Tier-B delta onto a canonical snapshot."""
    snap = copy.deepcopy(base_snap)
    tables = snap.setdefault("tables", {})

    for table, ops in delta.get("tables", {}).items():
        tmap = tables.setdefault(table, {})
        for pk in ops.get("delete", []):
            tmap.pop(pk, None)
        for pk, row in ops.get("upsert", {}).items():
            tmap[pk] = copy.deepcopy(row)

    kv_map = tables.setdefault("kv_state", {})
    kv_ts = delta.get("kvUpdatedAt", {})
    for key, sub in delta.get("kvSubpatches", {}).items():
        cur_row = kv_map.get(key)
        base_val = json.loads(cur_row["value_json"]) if cur_row else ({} if sub["kind"] != "id_list" else [])
        if sub["kind"] == "id_list":
            merged_val = _apply_kv_json_item_list(base_val, sub)
        elif sub["kind"] == "character_board":
            merged_val = _apply_character_board(base_val, sub)
        elif sub["kind"] == "dict_fields":
            merged_val = _apply_dict_fields(base_val, sub)
        else:
            continue
        kv_map[key] = {
            "key": key,
            "value_json": json.dumps(merged_val, ensure_ascii=False),
            "updated_at": float(kv_ts.get(key, time.time())),
        }

    files = snap.setdefault("files", {})
    fops = delta.get("files", {})
    for p in fops.get("delete", []):
        files.pop(p, None)
    for p, meta in fops.get("upsert", {}).items():
        files[p] = copy.deepcopy(meta)

    return snap


# ---------------------------------------------------------------------------
# Smart 3-Way Disjoint Auto-Merge (Tier-B Crown Jewel)
# ---------------------------------------------------------------------------

def merge_three_way(
    base_snap: dict[str, Any],
    local_delta: dict[str, Any],
    remote_delta: dict[str, Any],
) -> tuple[dict[str, Any] | None, list[str]]:
    """Attempt an automatic 3-way merge of `local_delta` and `remote_delta` on top of `base_snap`.

    Returns `(merged_snapshot, [])` if cleanly mergeable, or `(None, conflict_reasons)` on true conflict.
    """
    conflicts: list[str] = []

    # 1. Dual narrative timeline edits (`stream_entries`) are ALWAYS a true conflict
    l_stream = local_delta.get("tables", {}).get("stream_entries")
    r_stream = remote_delta.get("tables", {}).get("stream_entries")
    if l_stream and r_stream:
        if l_stream != r_stream:
            conflicts.append("剧情进度（两台设备各自推进或撤回了对话）")

    # 2. Check table-level PK collisions
    l_tables = local_delta.get("tables", {})
    r_tables = remote_delta.get("tables", {})
    all_tables = set(l_tables) | set(r_tables)

    for table in all_tables:
        if table == "stream_entries":
            continue
        lo = l_tables.get(table, {})
        ro = r_tables.get(table, {})
        l_pks = set(lo.get("upsert", {})) | set(lo.get("delete", []))
        r_pks = set(ro.get("upsert", {})) | set(ro.get("delete", []))
        overlap = l_pks & r_pks
        for pk in overlap:
            if lo.get("upsert", {}).get(pk) == ro.get("upsert", {}).get(pk) and (
                (pk in lo.get("delete", [])) == (pk in ro.get("delete", []))
            ):
                continue
            conflicts.append(f"{table}:{pk}")

    # 3. Check if one side full-upserted a kv_state key that the other side subpatched
    l_subs = local_delta.get("kvSubpatches", {})
    r_subs = remote_delta.get("kvSubpatches", {})
    l_kv_full = set(l_tables.get("kv_state", {}).get("upsert", {})) | set(l_tables.get("kv_state", {}).get("delete", []))
    r_kv_full = set(r_tables.get("kv_state", {}).get("upsert", {})) | set(r_tables.get("kv_state", {}).get("delete", []))
    for key in (l_kv_full & set(r_subs)) | (r_kv_full & set(l_subs)):
        conflicts.append(f"kv_state:{key}")

    # 4. Check granular subpatch collisions (player_notes, character_board, investigator_sheet)
    for key in set(l_subs) & set(r_subs):
        ls, rs = l_subs[key], r_subs[key]
        if ls["kind"] == "id_list":
            l_ids = set(ls.get("upsert", {})) | set(ls.get("delete", []))
            r_ids = set(rs.get("upsert", {})) | set(rs.get("delete", []))
            for nid in l_ids & r_ids:
                if ls.get("upsert", {}).get(nid) != rs.get("upsert", {}).get(nid):
                    conflicts.append(f"手记条目:{nid}")
        elif ls["kind"] == "character_board":
            l_cp = set(ls.get("charUpsert", {})) | set(ls.get("charDelete", []))
            r_cp = set(rs.get("charUpsert", {})) | set(rs.get("charDelete", []))
            for cid in l_cp & r_cp:
                if ls.get("charUpsert", {}).get(cid) != rs.get("charUpsert", {}).get(cid):
                    conflicts.append(f"人物公开档案:{cid}")
            l_pn = set(ls.get("playerNotes", {}))
            r_pn = set(rs.get("playerNotes", {}))
            for cid in l_pn & r_pn:
                if ls["playerNotes"][cid] != rs["playerNotes"][cid]:
                    conflicts.append(f"人物备注:{cid}")
            l_rp = set(ls.get("relUpsert", {})) | set(ls.get("relDelete", []))
            r_rp = set(rs.get("relUpsert", {})) | set(rs.get("relDelete", []))
            for rid in l_rp & r_rp:
                if ls.get("relUpsert", {}).get(rid) != rs.get("relUpsert", {}).get(rid):
                    conflicts.append(f"人物关系:{rid}")
        elif ls["kind"] == "dict_fields":
            l_f = set(ls.get("upsert", {})) | set(ls.get("delete", []))
            r_f = set(rs.get("upsert", {})) | set(rs.get("delete", []))
            for fld in l_f & r_f:
                if ls.get("upsert", {}).get(fld) != rs.get("upsert", {}).get(fld):
                    conflicts.append(f"角色卡字段:{fld}")

    # 5. Check file collisions (ignore investigator_notes.md because it is derived from player_notes!)
    l_files = local_delta.get("files", {})
    r_files = remote_delta.get("files", {})
    l_fkeys = (set(l_files.get("upsert", {})) | set(l_files.get("delete", []))) - {"investigator_notes.md"}
    r_fkeys = (set(r_files.get("upsert", {})) | set(r_files.get("delete", []))) - {"investigator_notes.md"}
    for fp in l_fkeys & r_fkeys:
        if l_files.get("upsert", {}).get(fp) != r_files.get("upsert", {}).get(fp):
            conflicts.append(f"附件文件:{fp}")

    if conflicts:
        return None, conflicts

    # Clean disjoint merge: apply remote onto base, then apply local on top!
    after_remote = apply_delta_to_snapshot(base_snap, remote_delta)
    merged = apply_delta_to_snapshot(after_remote, local_delta)
    return merged, []


# ---------------------------------------------------------------------------
# Atomic Write Snapshot -> Local SQLite & Bright Files
# ---------------------------------------------------------------------------

def write_snapshot_to_campaign(
    campaign_dir: Path,
    snapshot: dict[str, Any],
    blob_bytes_map: dict[str, bytes] | None = None,
    *,
    regenerate_notes_md: bool = False,
) -> None:
    """Atomically apply a canonical snapshot into `state.db` while preserving local-only ACP state."""
    from mcp_server.db import CampaignDB

    campaign_dir.mkdir(parents=True, exist_ok=True)
    (campaign_dir / ".internal").mkdir(exist_ok=True)
    (campaign_dir / "handouts").mkdir(exist_ok=True)

    # Ensure schema exists
    db = CampaignDB(campaign_dir)
    db_path = db.db_path

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        # Preserve strictly local ACP session keys & core_npc subagent IDs
        local_kv: dict[str, tuple[str, float]] = {}
        local_acp_sid: str | None = None
        for r in conn.execute("SELECT key, value_json, updated_at FROM kv_state").fetchall():
            k = str(r["key"])
            if _is_local_only_kv(k):
                local_kv[k] = (str(r["value_json"]), float(r["updated_at"]))
            elif k == "campaign_meta":
                try:
                    m = json.loads(r["value_json"])
                    local_acp_sid = m.get("acpSessionId")
                except Exception:
                    pass

        local_subagents: dict[str, str | None] = {
            str(r["npc_id"]): r["subagent_id"]
            for r in conn.execute("SELECT npc_id, subagent_id FROM core_npcs").fetchall()
        }

        tables = snapshot.get("tables", {})
        conn.execute("BEGIN IMMEDIATE")
        for table, cols in TABLE_COLUMNS.items():
            conn.execute(f"DELETE FROM {table}")
            rows_map = tables.get(table, {})
            placeholders = ", ".join("?" for _ in cols)
            col_list = ", ".join(cols)
            sql = f"INSERT INTO {table} ({col_list}) VALUES ({placeholders})"

            # Sort stream_entries by seq and npc_turns by turn_id for clean rowid order
            items = list(rows_map.values())
            if table == "stream_entries":
                items.sort(key=lambda x: int(x.get("seq", 0)))
            elif table == "npc_turns":
                items.sort(key=lambda x: int(x.get("turn_id", 0)))

            for row in items:
                r_copy = dict(row)
                if table == "kv_state" and r_copy.get("key") == "campaign_meta" and local_acp_sid:
                    try:
                        m = json.loads(r_copy["value_json"])
                        m["acpSessionId"] = local_acp_sid
                        r_copy["value_json"] = json.dumps(m, ensure_ascii=False)
                    except Exception:
                        pass
                elif table == "core_npcs":
                    nid = str(r_copy.get("npc_id", ""))
                    r_copy["subagent_id"] = local_subagents.get(nid)
                    if r_copy.get("voice_profile") is None:
                        r_copy["voice_profile"] = ""
                conn.execute(sql, [r_copy.get(c) for c in cols])

        # Restore preserved local-only kv rows
        for k, (val_json, upd) in local_kv.items():
            conn.execute(
                "INSERT OR REPLACE INTO kv_state (key, value_json, updated_at) VALUES (?, ?, ?)",
                (k, val_json, upd),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    # Sync bright files
    target_files = snapshot.get("files", {})
    existing_files = _iter_synced_bright_files(campaign_dir)

    # Delete files removed in snapshot
    for rel in existing_files:
        if rel not in target_files:
            p = campaign_dir / rel
            if p.is_file():
                p.unlink(missing_ok=True)

    # Write new/changed files from fetched blobs
    blob_bytes_map = blob_bytes_map or {}
    for rel, meta in target_files.items():
        h = meta["sha256"]
        if existing_files.get(rel, {}).get("sha256") == h:
            continue
        if h not in blob_bytes_map:
            continue
        dest = (campaign_dir / rel).resolve()
        if not str(dest).startswith(str(campaign_dir.resolve())):
            raise PermissionError(f"Unsafe sync path: {rel}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(blob_bytes_map[h])

    # Keep investigator_notes.md regenerated from player_notes ONLY after 3-way auto-merge
    if regenerate_notes_md:
        try:
            notes = db.get_kv("player_notes", [])
            meta = db.get_meta()
            lines = [f"# 调查员手记 — {meta.get('title', '未命名档案')}", ""]
            if not notes:
                lines.append("（暂无记录）")
            else:
                for idx, n in enumerate(notes, start=1):
                    source = n.get("source") or "随记"
                    ts = n.get("createdAt") or ""
                    lines.append(f"## {idx}. {source}" + (f" · {ts}" if ts else ""))
                    quote = str(n.get("quote") or "").strip()
                    if quote:
                        for qline in quote.splitlines():
                            lines.append(f"> {qline}")
                        lines.append("")
                    comment = str(n.get("comment") or "").strip()
                    if comment:
                        lines.append(comment)
                        lines.append("")
            (campaign_dir / "investigator_notes.md").write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Sync Config & Per-Campaign Local Sync State Persistence
# ---------------------------------------------------------------------------

def _default_device_name() -> str:
    node = platform.node().strip()
    sys_name = platform.system()
    if node:
        return f"{node} ({sys_name})"
    return f"KeeperDesk-{sys_name}"


@dataclass
class SyncConfig:
    enabled: bool = False
    worker_url: str = ""
    sync_key: str = ""
    auto_sync: bool = True
    device_id: str = field(default_factory=lambda: f"dev-{uuid.uuid4().hex[:10]}")
    device_name: str = field(default_factory=_default_device_name)

    def to_public_dict(self) -> dict[str, Any]:
        masked = ""
        if self.sync_key:
            masked = f"{self.sync_key[:8]}…{self.sync_key[-4:]}" if len(self.sync_key) > 14 else "****"
        return {
            "enabled": self.enabled,
            "configured": bool(self.worker_url and self.sync_key),
            "workerUrl": self.worker_url,
            "hasKey": bool(self.sync_key),
            "keyPreview": masked,
            "autoSync": self.auto_sync,
            "deviceId": self.device_id,
            "deviceName": self.device_name,
        }


class SyncManager:
    """Orchestrates automatic & manual Tier-B E2EE sync against Cloudflare Workers + R2."""

    def __init__(
        self,
        data_dir: Path,
        campaign_mgr: Any,
        on_campaign_updated: Callable[[str, dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.campaign_mgr = campaign_mgr
        self.on_campaign_updated = on_campaign_updated
        self.config_path = self.data_dir / "sync_config.json"
        self.config = self._load_config()

        self._locks: dict[str, asyncio.Lock] = {}
        self._debounce_tasks: dict[str, asyncio.Task[None]] = {}
        self._dirty_campaigns: set[str] = set()
        self._conflicts: dict[str, dict[str, Any]] = {}
        self._status: dict[str, Any] = {
            "state": "idle" if self.is_ready else "unconfigured",
            "lastSyncAt": None,
            "lastError": None,
            "remoteUpdates": {},  # campaign_id -> { rev, updatedAt }
            "pendingCount": 0,
        }

    @property
    def is_ready(self) -> bool:
        return bool(self.config.enabled and self.config.worker_url and self.config.sync_key)

    def _get_lock(self, cid: str) -> asyncio.Lock:
        if cid not in self._locks:
            self._locks[cid] = asyncio.Lock()
        return self._locks[cid]

    def _load_config(self) -> SyncConfig:
        if self.config_path.exists():
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                return SyncConfig(
                    enabled=bool(raw.get("enabled", False)),
                    worker_url=str(raw.get("workerUrl", "")).strip().rstrip("/"),
                    sync_key=str(raw.get("syncKey", "")).strip(),
                    auto_sync=bool(raw.get("autoSync", True)),
                    device_id=str(raw.get("deviceId") or f"dev-{uuid.uuid4().hex[:10]}"),
                    device_name=str(raw.get("deviceName") or _default_device_name()),
                )
            except Exception:
                pass
        cfg = SyncConfig()
        return cfg

    def _save_config(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "enabled": self.config.enabled,
            "workerUrl": self.config.worker_url,
            "syncKey": self.config.sync_key,
            "autoSync": self.config.auto_sync,
            "deviceId": self.config.device_id,
            "deviceName": self.config.device_name,
        }
        self.config_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            if os.name != "nt":
                os.chmod(self.config_path, 0o600)
        except Exception:
            pass

    def update_config(
        self,
        *,
        worker_url: str | None = None,
        sync_key: str | None = None,
        enabled: bool | None = None,
        auto_sync: bool | None = None,
        device_name: str | None = None,
    ) -> dict[str, Any]:
        if worker_url is not None:
            self.config.worker_url = worker_url.strip().rstrip("/")
        if sync_key is not None and sync_key.strip():
            # Validate key format right away
            derive_sync_keys(sync_key.strip())
            self.config.sync_key = sync_key.strip()
        if enabled is not None:
            self.config.enabled = bool(enabled)
        if auto_sync is not None:
            self.config.auto_sync = bool(auto_sync)
        if device_name is not None and device_name.strip():
            self.config.device_name = device_name.strip()
        self._save_config()
        self._status["state"] = "idle" if self.is_ready else "unconfigured"
        self._status["lastError"] = None
        return self.get_status()

    def _derived(self) -> DerivedSyncKeys:
        if not self.config.sync_key:
            raise ValueError("尚未配置同步密钥")
        return derive_sync_keys(self.config.sync_key)

    def _headers(self, keys: DerivedSyncKeys) -> dict[str, str]:
        return {"Authorization": f"Bearer {keys.auth_token}"}

    def _resolve_proxy(self) -> str | None:
        # Check runtime_config.json first, then standard env vars (avoid httpx trust_env crashing on Windows `NO_PROXY=::1`)
        for cfg_path in (
            self.campaign_mgr.campaigns_root / "runtime_config.json",
            self.data_dir / "runtime_config.json",
        ):
            if cfg_path.exists():
                try:
                    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
                    p = str(raw.get("proxyUrl") or "").strip()
                    if p:
                        return p
                except Exception:
                    pass
        for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
            v = os.environ.get(k, "").strip()
            if v:
                return v
        return None

    def _client(self) -> httpx.AsyncClient:
        proxy = self._resolve_proxy()
        kwargs: dict[str, Any] = {
            "base_url": self.config.worker_url,
            "timeout": httpx.Timeout(30.0, connect=10.0),
            "follow_redirects": True,
            "trust_env": False,
        }
        if proxy:
            kwargs["proxy"] = proxy
        return httpx.AsyncClient(**kwargs)

    def _mark_campaign_converged(self, campaign_id: str) -> None:
        self._conflicts.pop(campaign_id, None)
        self._status["remoteUpdates"].pop(campaign_id, None)
        self._dirty_campaigns.discard(campaign_id)
        self._status["lastSyncAt"] = int(time.time() * 1000)
        self._status["lastError"] = None
        if not self._conflicts and self._status["state"] in ("conflict", "offline", "syncing"):
            self._status["state"] = "idle"

    def get_status(self) -> dict[str, Any]:
        effective_state = (
            "conflict"
            if self._conflicts
            else ("idle" if self._status["state"] == "conflict" else self._status["state"])
        )
        return {
            "config": self.config.to_public_dict(),
            "state": effective_state,
            "lastSyncAt": self._status["lastSyncAt"],
            "lastError": self._status["lastError"],
            "pendingCampaigns": sorted(self._dirty_campaigns),
            "remoteUpdates": dict(self._status["remoteUpdates"]),
            "conflicts": list(self._conflicts.values()),
        }

    # --- Per-Campaign Sync State Files ---

    def _sync_meta_path(self, cid: str) -> Path:
        return self.campaign_mgr.campaign_dir(cid) / ".internal" / "sync_state.json"

    def _last_snap_path(self, cid: str) -> Path:
        return self.campaign_mgr.campaign_dir(cid) / ".internal" / "last_synced_snapshot.zlib"

    def _load_campaign_sync_state(self, cid: str) -> dict[str, Any]:
        p = self._sync_meta_path(cid)
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"syncedRev": 0, "baseRev": 0, "deltaCount": 0, "lastSyncedAt": None}

    def _save_campaign_sync_state(self, cid: str, state: dict[str, Any], snapshot: dict[str, Any]) -> None:
        cdir = self.campaign_mgr.campaign_dir(cid)
        (cdir / ".internal").mkdir(parents=True, exist_ok=True)
        self._sync_meta_path(cid).write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        raw = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._last_snap_path(cid).write_bytes(zlib.compress(raw, level=6))

    def _load_last_synced_snapshot(self, cid: str) -> dict[str, Any] | None:
        p = self._last_snap_path(cid)
        if not p.exists():
            return None
        try:
            return json.loads(zlib.decompress(p.read_bytes()).decode("utf-8"))
        except Exception:
            return None

    # --- Connection & Vault Init ---

    async def test_and_init_vault(self) -> dict[str, Any]:
        if not self.config.worker_url or not self.config.sync_key:
            raise ValueError("请先填写 Cloudflare Worker 地址与同步密钥")
        keys = self._derived()
        async with self._client() as client:
            h_res = await client.get("/v1/health")
            h_res.raise_for_status()
            health = h_res.json()

            init_res = await client.post("/v1/init", headers=self._headers(keys))
            if init_res.status_code == 403:
                raise PermissionError("密钥与该云端保险库不匹配，请检查密钥是否填写正确。")
            init_res.raise_for_status()
            init_data = init_res.json()

            # Verify authenticated list call succeeds
            list_res = await client.get("/v1/campaigns", headers=self._headers(keys))
            list_res.raise_for_status()
            return {
                "ok": True,
                "health": health,
                "vault": init_data,
                "remoteCampaignCount": len(list_res.json().get("campaigns", [])),
            }

    # --- Blob Upload / Download ---

    async def _upload_missing_blobs(
        self,
        client: httpx.AsyncClient,
        keys: DerivedSyncKeys,
        cdir: Path,
        files_manifest: dict[str, dict[str, Any]],
    ) -> int:
        if not files_manifest:
            return 0
        hash_to_path: dict[str, Path] = {}
        for rel, meta in files_manifest.items():
            h = meta["sha256"]
            if h not in hash_to_path:
                hash_to_path[h] = cdir / rel

        check_res = await client.post(
            "/v1/blobs/check",
            headers=self._headers(keys),
            json={"hashes": list(hash_to_path.keys())},
        )
        check_res.raise_for_status()
        missing: list[str] = check_res.json().get("missing", [])
        uploaded = 0
        for h in missing:
            raw = hash_to_path[h].read_bytes()
            # Compress text/svg/json/xlsx; attachments are small-to-medium, encrypt with AAD bound to hash
            enc = encrypt_bytes(raw, keys.enc_key, aad=f"blob:{h}", compress=True)
            put_res = await client.put(
                f"/v1/blobs/{h}",
                headers={**self._headers(keys), "Content-Type": "application/octet-stream"},
                content=enc,
            )
            put_res.raise_for_status()
            uploaded += 1
        return uploaded

    async def _download_needed_blobs(
        self,
        client: httpx.AsyncClient,
        keys: DerivedSyncKeys,
        cdir: Path,
        files_manifest: dict[str, dict[str, Any]],
    ) -> dict[str, bytes]:
        existing = _iter_synced_bright_files(cdir) if cdir.exists() else {}
        needed_hashes: set[str] = set()
        for rel, meta in files_manifest.items():
            h = meta["sha256"]
            if existing.get(rel, {}).get("sha256") != h:
                needed_hashes.add(h)

        result: dict[str, bytes] = {}
        for h in needed_hashes:
            res = await client.get(f"/v1/blobs/{h}", headers=self._headers(keys))
            res.raise_for_status()
            raw = decrypt_bytes(res.content, keys.enc_key, aad=f"blob:{h}")
            if sha256_bytes(raw) != h:
                raise ValueError(f"云端附件校验失败 (SHA-256 mismatch): {h}")
            result[h] = raw
        return result

    # --- Encrypted Campaign Index ---

    async def _build_encrypted_index(
        self,
        client: httpx.AsyncClient,
        keys: DerivedSyncKeys,
        extra_entry: dict[str, Any] | None = None,
    ) -> str:
        # Merge existing remote index with local campaigns so other remote-only campaigns stay listed
        index_map: dict[str, dict[str, Any]] = {}
        try:
            res = await client.get("/v1/campaigns", headers=self._headers(keys))
            if res.status_code == 200:
                ic = res.json().get("indexCipher")
                if ic:
                    dec = decrypt_json(ic, keys.enc_key, aad="campaigns:index")
                    if isinstance(dec, dict):
                        index_map.update(dec)
        except Exception:
            pass

        for m in self.campaign_mgr.list_campaigns():
            cid = m["id"]
            st = self._load_campaign_sync_state(cid)
            index_map[cid] = {
                "id": cid,
                "title": m.get("title", "未命名档案"),
                "era": m.get("era", ""),
                "location": m.get("location", ""),
                "inGameTime": m.get("inGameTime", ""),
                "investigatorName": m.get("investigatorName", ""),
                "status": m.get("status", ""),
                "rev": st.get("syncedRev", 0),
                "updatedAt": int(time.time() * 1000),
                "deviceName": self.config.device_name,
            }
        if extra_entry:
            index_map[extra_entry["id"]] = extra_entry
        return encrypt_json(index_map, keys.enc_key, aad="campaigns:index")

    # --- List Remote Campaigns ---

    async def list_remote_campaigns(self) -> list[dict[str, Any]]:
        if not self.is_ready:
            return []
        keys = self._derived()
        async with self._client() as client:
            res = await client.get("/v1/campaigns", headers=self._headers(keys))
            res.raise_for_status()
            data = res.json()

        index_map: dict[str, dict[str, Any]] = {}
        if data.get("indexCipher"):
            try:
                index_map = decrypt_json(data["indexCipher"], keys.enc_key, aad="campaigns:index")
            except Exception:
                pass

        local_ids = {m["id"] for m in self.campaign_mgr.list_campaigns()}
        out: list[dict[str, Any]] = []
        for h in data.get("campaigns", []):
            cid = h["campaignId"]
            info = index_map.get(cid, {})
            local_rev = self._load_campaign_sync_state(cid).get("syncedRev", 0) if cid in local_ids else 0
            out.append({
                "campaignId": cid,
                "title": info.get("title", cid),
                "era": info.get("era", ""),
                "location": info.get("location", ""),
                "inGameTime": info.get("inGameTime", ""),
                "investigatorName": info.get("investigatorName", ""),
                "remoteRev": h["rev"],
                "localRev": local_rev,
                "hasLocal": cid in local_ids,
                "needsPull": h["rev"] > local_rev,
                "updatedAt": h["updatedAt"],
                "deviceName": info.get("deviceName", ""),
                "historyRevs": h.get("historyRevs", []),
            })
        return out

    # --- Core Tier-B Sync (Pull + Smart 3-Way Auto-Merge + Incremental Delta Push) ---

    async def sync_campaign(
        self,
        campaign_id: str,
        *,
        force_base: bool = False,
        allow_auto_merge: bool = True,
    ) -> dict[str, Any]:
        """Synchronize one campaign: pull missing deltas, 3-way auto-merge if concurrent, push local delta."""
        if not self.is_ready:
            return {"ok": False, "skipped": True, "reason": "unconfigured"}

        lock = self._get_lock(campaign_id)
        async with lock:
            self._status["state"] = "syncing"
            self._status["lastError"] = None
            try:
                res = await self._sync_campaign_locked(
                    campaign_id,
                    force_base=force_base,
                    allow_auto_merge=allow_auto_merge,
                )
                if res.get("action") == "retry_needed":
                    res = await self._sync_campaign_locked(
                        campaign_id,
                        force_base=force_base,
                        allow_auto_merge=allow_auto_merge,
                    )
                if res.get("ok"):
                    self._dirty_campaigns.discard(campaign_id)
                self._status["lastSyncAt"] = int(time.time() * 1000)
                self._status["state"] = "conflict" if self._conflicts else "idle"
                self._status["remoteUpdates"].pop(campaign_id, None)
                return res
            except Exception as exc:
                self._status["lastError"] = str(exc)
                self._status["state"] = "offline"
                self._dirty_campaigns.add(campaign_id)
                return {"ok": False, "error": str(exc)}

    async def _reconstruct_remote_snapshot(
        self,
        campaign_id: str,
        pull_data: dict[str, Any],
        local_base_snap: dict[str, Any] | None,
        keys: DerivedSyncKeys,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Decrypt pulled deltas (or base + deltas) into `(remote_snapshot, last_delta_meta)`."""
        mode = pull_data["mode"]
        if mode == "deltas_only":
            if local_base_snap is None:
                raise RuntimeError("Missing local base snapshot for deltas_only pull")
            snap = copy.deepcopy(local_base_snap)
        elif mode == "base_plus_deltas":
            base_rev = pull_data["baseRev"]
            snap = decrypt_json(
                pull_data["baseCipher"],
                keys.enc_key,
                aad=f"base:{campaign_id}:{base_rev}",
            )
        else:
            raise RuntimeError(f"Unexpected pull mode: {mode}")

        last_meta: dict[str, Any] = {}
        for item in pull_data.get("deltas", []):
            rev = item["rev"]
            envelope = decrypt_json(
                item["cipher"],
                keys.enc_key,
                aad=f"delta:{campaign_id}:{rev}",
            )
            delta = envelope["delta"]
            last_meta = envelope.get("meta", {})
            snap = apply_delta_to_snapshot(snap, delta)
        return snap, last_meta

    async def _sync_campaign_locked(
        self,
        campaign_id: str,
        *,
        force_base: bool = False,
        allow_auto_merge: bool = True,
    ) -> dict[str, Any]:
        keys = self._derived()
        cdir = self.campaign_mgr.campaign_dir(campaign_id)
        local_exists = (cdir / ".internal" / "state.db").exists()
        st = self._load_campaign_sync_state(campaign_id) if local_exists else {"syncedRev": 0, "baseRev": 0, "deltaCount": 0}
        local_rev = int(st.get("syncedRev", 0))
        last_synced_snap = self._load_last_synced_snapshot(campaign_id) if local_exists else None

        async with self._client() as client:
            # 1. Check remote head
            head_res = await client.get(f"/v1/campaigns/{campaign_id}/head", headers=self._headers(keys))
            if head_res.status_code == 404:
                remote_head = None
                remote_rev = 0
            else:
                head_res.raise_for_status()
                remote_head = head_res.json()
                remote_rev = int(remote_head["rev"])

            # Case A: Campaign exists ONLY remotely -> full initial pull to this machine!
            if not local_exists:
                if remote_rev == 0:
                    raise FileNotFoundError(f"Campaign not found locally or remotely: {campaign_id}")
                pull_res = await client.get(
                    f"/v1/campaigns/{campaign_id}/pull",
                    params={"fromRev": 0},
                    headers=self._headers(keys),
                )
                pull_res.raise_for_status()
                pull_data = pull_res.json()
                remote_snap, _ = await self._reconstruct_remote_snapshot(campaign_id, pull_data, None, keys)
                blobs = await self._download_needed_blobs(client, keys, cdir, remote_snap.get("files", {}))
                # Ensure workspace skill template exists for local KP
                if self.campaign_mgr.skill_src.exists():
                    shutil.copytree(self.campaign_mgr.skill_src, cdir / ".agents", dirs_exist_ok=True)
                write_snapshot_to_campaign(cdir, remote_snap, blobs)
                self._save_campaign_sync_state(
                    campaign_id,
                    {
                        "syncedRev": remote_rev,
                        "baseRev": remote_head["baseRev"],
                        "deltaCount": remote_head["deltaCount"],
                        "lastSyncedAt": int(time.time() * 1000),
                    },
                    remote_snap,
                )
                if self.on_campaign_updated:
                    await self.on_campaign_updated(campaign_id, {"action": "pulled", "rev": remote_rev})
                return {"ok": True, "action": "pulled_new", "rev": remote_rev}

            # Local exists: compute local snapshot & local delta since last_synced_snap
            local_snap = export_canonical_snapshot(cdir)
            local_delta = compute_delta(last_synced_snap, local_snap) if last_synced_snap else None
            has_local_changes = True if last_synced_snap is None else not is_delta_empty(local_delta)

            # Case B: Remote has newer revisions than local_rev
            if remote_rev > local_rev:
                pull_from = local_rev if (local_rev > 0 and last_synced_snap is not None) else 0
                pull_res = await client.get(
                    f"/v1/campaigns/{campaign_id}/pull",
                    params={"fromRev": pull_from},
                    headers=self._headers(keys),
                )
                pull_res.raise_for_status()
                pull_data = pull_res.json()
                remote_snap, remote_meta = await self._reconstruct_remote_snapshot(
                    campaign_id, pull_data, last_synced_snap, keys
                )

                if not has_local_changes or (local_rev == 0 and last_synced_snap is None and len(local_snap["tables"].get("stream_entries", {})) == 0):
                    # Clean fast-forward pull (Tier-B deltas_only when possible!)
                    blobs = await self._download_needed_blobs(client, keys, cdir, remote_snap.get("files", {}))
                    write_snapshot_to_campaign(cdir, remote_snap, blobs)
                    self._save_campaign_sync_state(
                        campaign_id,
                        {
                            "syncedRev": remote_rev,
                            "baseRev": remote_head["baseRev"],
                            "deltaCount": remote_head["deltaCount"],
                            "lastSyncedAt": int(time.time() * 1000),
                        },
                        remote_snap,
                    )
                    self._conflicts.pop(campaign_id, None)
                    if self.on_campaign_updated:
                        await self.on_campaign_updated(campaign_id, {"action": "pulled", "rev": remote_rev, "mode": pull_data["mode"]})
                    return {
                        "ok": True,
                        "action": "pulled",
                        "mode": pull_data["mode"],
                        "rev": remote_rev,
                        "deltasApplied": len(pull_data.get("deltas", [])),
                    }

                # Both local and remote changed! Try smart Tier-B 3-way disjoint auto-merge
                if allow_auto_merge and last_synced_snap is not None and local_delta is not None:
                    remote_combined_delta = compute_delta(last_synced_snap, remote_snap)
                    merged_snap, conflict_reasons = merge_three_way(last_synced_snap, local_delta, remote_combined_delta)
                    if merged_snap is not None:
                        blobs = await self._download_needed_blobs(client, keys, cdir, merged_snap.get("files", {}))
                        write_snapshot_to_campaign(cdir, merged_snap, blobs, regenerate_notes_md=True)
                        # Refresh merged_snap files manifest after regenerating investigator_notes.md
                        merged_snap["files"] = _iter_synced_bright_files(cdir)
                        # Push merged delta on top of remote_rev
                        push_res = await self._push_delta_locked(
                            client,
                            keys,
                            campaign_id,
                            cdir,
                            base_snap=remote_snap,
                            target_snap=merged_snap,
                            expected_rev=remote_rev,
                            remote_head=remote_head,
                            force_base=force_base,
                        )
                        self._conflicts.pop(campaign_id, None)
                        if self.on_campaign_updated:
                            await self.on_campaign_updated(campaign_id, {"action": "auto_merged", "rev": push_res["rev"]})
                        return {**push_res, "action": "auto_merged"}
                else:
                    conflict_reasons = ["两台设备各自存在未同步的独立修改"]

                # True conflict: do NOT silently overwrite! Record conflict for user decision.
                conflict_info = {
                    "campaignId": campaign_id,
                    "localRev": local_rev,
                    "remoteRev": remote_rev,
                    "localSummary": summarize_delta(local_delta) if local_delta else "本机存在本地存档",
                    "remoteSummary": remote_meta.get("summary", "云端有新进度"),
                    "remoteDevice": remote_meta.get("deviceName", "其他设备"),
                    "remoteUpdatedAt": remote_head["updatedAt"],
                    "reasons": conflict_reasons,
                }
                self._conflicts[campaign_id] = conflict_info
                if self.on_campaign_updated:
                    await self.on_campaign_updated(campaign_id, {"action": "conflict", "conflict": conflict_info})
                return {"ok": False, "action": "conflict", "conflict": conflict_info}

            # Case C: Up-to-date with remote, push local changes if any!
            if not has_local_changes and not force_base:
                self._conflicts.pop(campaign_id, None)
                return {"ok": True, "action": "up_to_date", "rev": local_rev}

            return await self._push_delta_locked(
                client,
                keys,
                campaign_id,
                cdir,
                base_snap=last_synced_snap,
                target_snap=local_snap,
                expected_rev=remote_rev,
                remote_head=remote_head,
                force_base=force_base,
            )

    async def _push_delta_locked(
        self,
        client: httpx.AsyncClient,
        keys: DerivedSyncKeys,
        campaign_id: str,
        cdir: Path,
        *,
        base_snap: dict[str, Any] | None,
        target_snap: dict[str, Any],
        expected_rev: int,
        remote_head: dict[str, Any] | None,
        force_base: bool = False,
    ) -> dict[str, Any]:
        delta = compute_delta(base_snap, target_snap)
        if is_delta_empty(delta) and not force_base and expected_rev > 0:
            return {"ok": True, "action": "up_to_date", "rev": expected_rev}

        new_rev = expected_rev + 1
        uploaded_blobs = await self._upload_missing_blobs(client, keys, cdir, target_snap.get("files", {}))

        summary = summarize_delta(delta)
        delta_envelope = {
            "meta": {
                "rev": new_rev,
                "deviceId": self.config.device_id,
                "deviceName": self.config.device_name,
                "timestamp": int(time.time() * 1000),
                "summary": summary,
            },
            "delta": delta,
        }
        delta_cipher = encrypt_json(delta_envelope, keys.enc_key, aad=f"delta:{campaign_id}:{new_rev}")

        need_base = (
            new_rev == 1
            or force_base
            or base_snap is None
            or ((remote_head or {}).get("deltaCount", 0) + 1 >= COMPACT_EVERY_DELTAS)
        )
        base_cipher: str | None = None
        if need_base:
            base_cipher = encrypt_json(target_snap, keys.enc_key, aad=f"base:{campaign_id}:{new_rev}")

        meta = self.campaign_mgr.get_db(campaign_id).get_meta()
        index_cipher = await self._build_encrypted_index(
            client,
            keys,
            extra_entry={
                "id": campaign_id,
                "title": meta.get("title", "未命名档案"),
                "era": meta.get("era", ""),
                "location": meta.get("location", ""),
                "inGameTime": meta.get("inGameTime", ""),
                "investigatorName": meta.get("investigatorName", ""),
                "status": meta.get("status", ""),
                "rev": new_rev,
                "updatedAt": int(time.time() * 1000),
                "deviceName": self.config.device_name,
            },
        )

        push_res = await client.post(
            f"/v1/campaigns/{campaign_id}/push",
            headers=self._headers(keys),
            json={
                "expectedRev": expected_rev,
                "deltaCipher": delta_cipher,
                "baseCipher": base_cipher,
                "indexCipher": index_cipher,
            },
        )
        if push_res.status_code == 409:
            # Concurrent race right during push: retry once through full sync_campaign
            return {"ok": False, "action": "retry_needed", "serverHead": push_res.json().get("serverHead")}

        push_res.raise_for_status()
        new_head = push_res.json()["head"]

        self._save_campaign_sync_state(
            campaign_id,
            {
                "syncedRev": new_head["rev"],
                "baseRev": new_head["baseRev"],
                "deltaCount": new_head["deltaCount"],
                "lastSyncedAt": int(time.time() * 1000),
            },
            target_snap,
        )
        return {
            "ok": True,
            "action": "pushed",
            "rev": new_head["rev"],
            "compacted": need_base,
            "deltaBytes": len(delta_cipher),
            "uploadedBlobs": uploaded_blobs,
            "summary": summary,
        }

    # --- Conflict Resolution ---

    async def resolve_conflict(self, campaign_id: str, strategy: str) -> dict[str, Any]:
        """Resolve a conflict with `use_remote`, `use_local`, or `fork_remote`."""
        if strategy not in ("use_remote", "use_local", "fork_remote"):
            raise ValueError(f"Unsupported strategy: {strategy}")

        lock = self._get_lock(campaign_id)
        async with lock:
            keys = self._derived()
            cdir = self.campaign_mgr.campaign_dir(campaign_id)

            async with self._client() as client:
                pull_res = await client.get(
                    f"/v1/campaigns/{campaign_id}/pull",
                    params={"fromRev": 0},
                    headers=self._headers(keys),
                )
                pull_res.raise_for_status()
                pull_data = pull_res.json()
                remote_head = pull_data["head"]
                remote_rev = int(remote_head["rev"])
                remote_snap, _ = await self._reconstruct_remote_snapshot(campaign_id, pull_data, None, keys)

                if strategy == "use_remote":
                    # Safety local backup before overwriting
                    db_file = cdir / ".internal" / "state.db"
                    if db_file.exists():
                        shutil.copy2(db_file, cdir / ".internal" / f"backup_before_remote_{int(time.time())}.db")
                    blobs = await self._download_needed_blobs(client, keys, cdir, remote_snap.get("files", {}))
                    write_snapshot_to_campaign(cdir, remote_snap, blobs)
                    self._save_campaign_sync_state(
                        campaign_id,
                        {
                            "syncedRev": remote_rev,
                            "baseRev": remote_head["baseRev"],
                            "deltaCount": remote_head["deltaCount"],
                            "lastSyncedAt": int(time.time() * 1000),
                        },
                        remote_snap,
                    )
                    self._mark_campaign_converged(campaign_id)
                    if self.on_campaign_updated:
                        await self.on_campaign_updated(campaign_id, {"action": "resolved_use_remote", "rev": remote_rev})
                    return {"ok": True, "strategy": strategy, "rev": remote_rev}

                if strategy == "use_local":
                    local_snap = export_canonical_snapshot(cdir)
                    res = await self._push_delta_locked(
                        client,
                        keys,
                        campaign_id,
                        cdir,
                        base_snap=remote_snap,
                        target_snap=local_snap,
                        expected_rev=remote_rev,
                        remote_head=remote_head,
                        force_base=True,
                    )
                    if not res.get("ok"):
                        raise RuntimeError("云端版本刚刚发生变化，请重试一次冲突处理")
                    self._mark_campaign_converged(campaign_id)
                    return {"ok": True, "strategy": strategy, **res}

                # fork_remote: save remote as a brand new campaign ID, and force-push local to current ID
                new_cid = f"camp-{uuid.uuid4().hex[:8]}"
                fork_dir = self.campaign_mgr.campaign_dir(new_cid)
                fork_dir.mkdir(parents=True, exist_ok=True)
                if self.campaign_mgr.skill_src.exists():
                    shutil.copytree(self.campaign_mgr.skill_src, fork_dir / ".agents", dirs_exist_ok=True)
                fork_snap = copy.deepcopy(remote_snap)
                fork_snap["campaignId"] = new_cid
                # Update campaign_meta.id & title in fork
                cm = fork_snap.get("tables", {}).get("kv_state", {}).get("campaign_meta")
                if cm:
                    m = json.loads(cm["value_json"])
                    m["id"] = new_cid
                    m["title"] = f"{m.get('title', '档案')} (云端副本)"
                    cm["value_json"] = json.dumps(m, ensure_ascii=False)
                blobs = await self._download_needed_blobs(client, keys, fork_dir, fork_snap.get("files", {}))
                write_snapshot_to_campaign(fork_dir, fork_snap, blobs)

                # Now push local onto original campaignId as remote_rev + 1
                local_snap = export_canonical_snapshot(cdir)
                res = await self._push_delta_locked(
                    client,
                    keys,
                    campaign_id,
                    cdir,
                    base_snap=remote_snap,
                    target_snap=local_snap,
                    expected_rev=remote_rev,
                    remote_head=remote_head,
                    force_base=True,
                )
                if not res.get("ok"):
                    raise RuntimeError("云端版本刚刚发生变化，请重试一次冲突处理")
                self._mark_campaign_converged(campaign_id)
                return {"ok": True, "strategy": strategy, "forkedCampaignId": new_cid, **res}

    # --- Point-in-Time Snapshot Recovery ---

    async def list_snapshots(self, campaign_id: str) -> dict[str, Any]:
        keys = self._derived()
        async with self._client() as client:
            res = await client.get(f"/v1/campaigns/{campaign_id}/snapshots", headers=self._headers(keys))
            if res.status_code == 404:
                return {"campaignId": campaign_id, "historyRevs": [], "head": None}
            res.raise_for_status()
            return res.json()

    async def restore_snapshot(self, campaign_id: str, target_rev: int) -> dict[str, Any]:
        lock = self._get_lock(campaign_id)
        async with lock:
            keys = self._derived()
            cdir = self.campaign_mgr.campaign_dir(campaign_id)
            async with self._client() as client:
                snap_res = await client.get(
                    f"/v1/campaigns/{campaign_id}/snapshots/{target_rev}",
                    headers=self._headers(keys),
                )
                snap_res.raise_for_status()
                snap = decrypt_json(
                    snap_res.json()["baseCipher"],
                    keys.enc_key,
                    aad=f"base:{campaign_id}:{target_rev}",
                )
                head_res = await client.get(f"/v1/campaigns/{campaign_id}/head", headers=self._headers(keys))
                head_res.raise_for_status()
                remote_head = head_res.json()

                db_file = cdir / ".internal" / "state.db"
                if db_file.exists():
                    shutil.copy2(db_file, cdir / ".internal" / f"backup_before_restore_{int(time.time())}.db")
                blobs = await self._download_needed_blobs(client, keys, cdir, snap.get("files", {}))
                write_snapshot_to_campaign(cdir, snap, blobs)

                # Push restored snapshot as the new latest revision so other devices converge cleanly
                push_res = await self._push_delta_locked(
                    client,
                    keys,
                    campaign_id,
                    cdir,
                    base_snap=None,
                    target_snap=snap,
                    expected_rev=int(remote_head["rev"]),
                    remote_head=remote_head,
                    force_base=True,
                )
                self._mark_campaign_converged(campaign_id)
                if self.on_campaign_updated:
                    await self.on_campaign_updated(campaign_id, {"action": "restored", "restoredFromRev": target_rev, "rev": push_res["rev"]})
                return {"ok": True, "restoredFromRev": target_rev, **push_res}

    # --- Lightweight Remote Polling & Auto-Sync Scheduling ---

    async def check_remote_updates(self) -> dict[str, Any]:
        if not self.is_ready:
            return {"updates": {}}
        try:
            remotes = await self.list_remote_campaigns()
            updates: dict[str, Any] = {}
            for r in remotes:
                cid = r["campaignId"]
                lock = self._locks.get(cid)
                if lock and lock.locked():
                    continue
                # Re-read local syncedRev after the network roundtrip so a concurrent
                # sync/resolve_conflict cannot be clobbered by a stale poll response.
                current_local_rev = (
                    int(self._load_campaign_sync_state(cid).get("syncedRev", 0))
                    if r.get("hasLocal")
                    else 0
                )
                if int(r["remoteRev"]) > current_local_rev and cid not in self._conflicts:
                    updates[cid] = {
                        "remoteRev": r["remoteRev"],
                        "localRev": current_local_rev,
                        "updatedAt": r["updatedAt"],
                        "deviceName": r["deviceName"],
                        "title": r["title"],
                    }
            self._status["remoteUpdates"] = updates
            return {"ok": True, "updates": updates, "remoteCampaigns": remotes}
        except Exception as exc:
            self._status["lastError"] = str(exc)
            return {"ok": False, "error": str(exc), "updates": {}}

    def schedule_auto_push(self, campaign_id: str, debounce_seconds: float = 0.0) -> None:
        """Schedule an asynchronous Tier-B delta push (immediate or debounced)."""
        if not self.is_ready or not self.config.auto_sync:
            return
        self._dirty_campaigns.add(campaign_id)
        existing = self._debounce_tasks.get(campaign_id)
        if existing and not existing.done():
            existing.cancel()

        async def _runner() -> None:
            try:
                if debounce_seconds > 0:
                    await asyncio.sleep(debounce_seconds)
                await self.sync_campaign(campaign_id)
            except asyncio.CancelledError:
                return
            except Exception:
                return

        try:
            loop = asyncio.get_running_loop()
            self._debounce_tasks[campaign_id] = loop.create_task(_runner())
        except RuntimeError:
            pass

    async def flush_pending(self, timeout_seconds: float = 4.0) -> None:
        """Flush any debounced/dirty campaigns gracefully before shutdown."""
        if not self.is_ready:
            return
        for task in list(self._debounce_tasks.values()):
            if not task.done():
                task.cancel()
        self._debounce_tasks.clear()
        if not self._dirty_campaigns:
            return
        try:
            await asyncio.wait_for(
                asyncio.gather(*(self.sync_campaign(cid) for cid in list(self._dirty_campaigns))),
                timeout=timeout_seconds,
            )
        except Exception:
            pass
