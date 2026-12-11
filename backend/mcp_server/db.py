"""Dark-vault SQLite state store (.internal/state.db) for coc7-keeper-mcp.

Strictly isolated from player-visible handouts/ and from Core NPC Subagents.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any


ACT_REMINDER_THRESHOLDS: dict[str, int] = {
    "short": 20,
    "standard": 50,
    "long": 100,
}

_CN_DIGITS = ("零", "一", "二", "三", "四", "五", "六", "七", "八", "九")
_LEGACY_ACT1_RE = re.compile(r"第\s*[一1]\s*幕\s*[：:·\-—\s]+\s*([^\n#*`]{1,40})")


def format_act_label(number: int, kind: str = "act") -> str:
    if kind == "epilogue":
        return "尾声"
    n = max(1, int(number))
    if n < 10:
        return f"第{_CN_DIGITS[n]}幕"
    if n == 10:
        return "第十幕"
    if n < 20:
        return f"第十{_CN_DIGITS[n - 10]}幕"
    return f"第{n}幕"


class CampaignDB:
    def __init__(self, campaign_dir: str | Path) -> None:
        self.campaign_dir = Path(campaign_dir)
        self.internal_dir = self.campaign_dir / ".internal"
        self.handouts_dir = self.campaign_dir / "handouts"
        self.internal_dir.mkdir(parents=True, exist_ok=True)
        self.handouts_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.internal_dir / "state.db"
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS kv_state (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS core_npcs (
                    npc_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    role TEXT NOT NULL,
                    avatar_initials TEXT NOT NULL,
                    avatar_tone TEXT NOT NULL DEFAULT 'slate',
                    subagent_id TEXT,
                    voice_profile TEXT NOT NULL DEFAULT '',
                    memory_md TEXT NOT NULL DEFAULT '',
                    current_plan TEXT NOT NULL DEFAULT '',
                    active INTEGER NOT NULL DEFAULT 1,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS delayed_intel (
                    intel_id TEXT PRIMARY KEY,
                    target_npc_id TEXT NOT NULL,
                    messenger TEXT NOT NULL,
                    distorted_content TEXT NOT NULL,
                    created_at_min INTEGER NOT NULL,
                    deliver_at_min INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    cancel_reason TEXT,
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS handouts (
                    handout_id TEXT PRIMARY KEY,
                    file_name TEXT NOT NULL,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL,
                    acquired_at TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS pending_rolls (
                    roll_id TEXT PRIMARY KEY,
                    request_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    result_json TEXT,
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS stream_entries (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    entry_id TEXT UNIQUE NOT NULL,
                    entry_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS entity_san_losses (
                    source_key TEXT PRIMARY KEY,
                    total_lost INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS npc_turns (
                    turn_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    npc_id TEXT NOT NULL,
                    in_game_time TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'dialogue',
                    scene_input TEXT NOT NULL DEFAULT '',
                    raw_response TEXT NOT NULL DEFAULT '',
                    polished_dialogue TEXT NOT NULL DEFAULT '',
                    kp_cue TEXT NOT NULL DEFAULT '',
                    polished_synced INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_npc_turns_npc
                ON npc_turns (npc_id, turn_id);

                CREATE TABLE IF NOT EXISTS npc_alarms (
                    alarm_id TEXT PRIMARY KEY,
                    npc_id TEXT NOT NULL,
                    trigger_min INTEGER NOT NULL,
                    trigger_time_label TEXT NOT NULL DEFAULT '',
                    intention TEXT NOT NULL,
                    urgency TEXT NOT NULL DEFAULT 'normal',
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at REAL NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_npc_alarms_status_min
                ON npc_alarms (status, trigger_min);

                CREATE TABLE IF NOT EXISTS teammate_ooc_messages (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_id TEXT UNIQUE NOT NULL,
                    role TEXT NOT NULL,
                    sender_id TEXT NOT NULL DEFAULT '',
                    sender_name TEXT NOT NULL DEFAULT '',
                    avatar_tone TEXT NOT NULL DEFAULT 'teal',
                    action_kind TEXT NOT NULL DEFAULT 'discuss',
                    content TEXT NOT NULL,
                    action_proposal TEXT NOT NULL DEFAULT '',
                    attached_handout_ids_json TEXT NOT NULL DEFAULT '[]',
                    executed INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                );
                """
            )
            # Lightweight schema migrations for existing campaigns
            cols = {r[1] for r in conn.execute("PRAGMA table_info(core_npcs)").fetchall()}
            if "voice_profile" not in cols:
                conn.execute("ALTER TABLE core_npcs ADD COLUMN voice_profile TEXT NOT NULL DEFAULT ''")
            if "presence" not in cols:
                conn.execute("ALTER TABLE core_npcs ADD COLUMN presence TEXT NOT NULL DEFAULT 'absent'")
            if "presence_unconfirmed" not in cols:
                conn.execute("ALTER TABLE core_npcs ADD COLUMN presence_unconfirmed INTEGER NOT NULL DEFAULT 0")
            if "entered_scene_seq" not in cols:
                conn.execute("ALTER TABLE core_npcs ADD COLUMN entered_scene_seq INTEGER NOT NULL DEFAULT 0")
            if "last_active_turn" not in cols:
                conn.execute("ALTER TABLE core_npcs ADD COLUMN last_active_turn INTEGER NOT NULL DEFAULT 0")
            if "proactive_cooldown_until" not in cols:
                conn.execute("ALTER TABLE core_npcs ADD COLUMN proactive_cooldown_until INTEGER NOT NULL DEFAULT 0")
            if "last_offstage_min" not in cols:
                conn.execute("ALTER TABLE core_npcs ADD COLUMN last_offstage_min INTEGER NOT NULL DEFAULT 0")
            if "public_name" not in cols:
                conn.execute("ALTER TABLE core_npcs ADD COLUMN public_name TEXT NOT NULL DEFAULT ''")
            if "public_role" not in cols:
                conn.execute("ALTER TABLE core_npcs ADD COLUMN public_role TEXT NOT NULL DEFAULT ''")

    # --- KV Helpers ---
    def get_kv(self, key: str, default: Any = None) -> Any:
        with self._connect() as conn:
            row = conn.execute("SELECT value_json FROM kv_state WHERE key = ?", (key,)).fetchone()
            if not row:
                return default
            return json.loads(row["value_json"])

    def set_kv(self, key: str, value: Any) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO kv_state (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
                """,
                (key, json.dumps(value, ensure_ascii=False), time.time()),
            )

    # --- Campaign Meta & Clock ---
    def get_meta(self) -> dict[str, Any]:
        return self.get_kv(
            "campaign_meta",
            {
                "id": self.campaign_dir.name,
                "title": "未命名调查团",
                "era": "待定",
                "location": "待定",
                "inGameTime": "Day 1 · 09:00",
                "weather": "阴",
                "clockMinutes": 9 * 60,
                "day": 1,
                "status": "prequel",
                "investigatorName": "待车卡",
                "acpSessionId": None,
            },
        )

    def update_meta(self, patch: dict[str, Any]) -> dict[str, Any]:
        meta = self.get_meta()
        clean_patch = {k: v for k, v in patch.items() if v is not None}
        meta.update(clean_patch)

        # Keep numeric `clockMinutes` and `day` strictly synchronized whenever KP sets `inGameTime`
        # (e.g. "四月十六日（星期四）09:30" or "11月11日 16:15"), preventing `advance_clock` from
        # jumping backwards to the default 09:00 (540 min) baseline on the first turn.
        if "inGameTime" in clean_patch and "clockMinutes" not in clean_patch:
            t_str = str(clean_patch["inGameTime"] or "")
            m_time = re.search(r"(?<!\d)([01]?\d|2[0-3])\s*[:：]\s*([0-5]\d)(?!\d)", t_str)
            if m_time:
                hh = int(m_time.group(1))
                mm = int(m_time.group(2))
                day_val = max(1, int(meta.get("day", 1) or 1))
                if "day" not in clean_patch:
                    m_day = re.search(r"(?:第\s*(\d+)\s*[日天]|Day\s*(\d+))", t_str, re.IGNORECASE)
                    if m_day:
                        day_val = max(1, int(m_day.group(1) or m_day.group(2)))
                synced_min = (day_val - 1) * 1440 + hh * 60 + mm
                meta["day"] = day_val
                meta["clockMinutes"] = synced_min
                if self.get_kv("last_offstage_tick_min", None) is None:
                    self.set_kv("last_offstage_tick_min", synced_min)

        self.set_kv("campaign_meta", meta)
        return meta

    def set_acp_session_id(self, session_id: str | None) -> dict[str, Any]:
        meta = self.get_meta()
        meta["acpSessionId"] = session_id
        self.set_kv("campaign_meta", meta)
        return meta

    def get_secret_roll_seq(self) -> int:
        return int(self.get_kv("secret_roll_seq", 0) or 0)

    def bump_secret_roll_seq(self) -> int:
        val = self.get_secret_roll_seq() + 1
        self.set_kv("secret_roll_seq", val)
        return val

    def count_npc_turns(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS c FROM npc_turns").fetchone()
            return int(row["c"]) if row else 0

    def advance_clock(self, minutes: int) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        meta = self.get_meta()
        prev_min = int(meta.get("clockMinutes", 540))
        new_min = prev_min + max(0, int(minutes))
        day = (new_min // 1440) + 1
        hh = (new_min % 1440) // 60
        mm = new_min % 60
        meta["clockMinutes"] = new_min
        meta["day"] = day
        meta["inGameTime"] = f"第 {day} 日 · {hh:02d}:{mm:02d}"
        self.set_kv("campaign_meta", meta)

        # Collect due delayed intel
        due: list[dict[str, Any]] = []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM delayed_intel
                WHERE status = 'pending' AND deliver_at_min <= ?
                ORDER BY deliver_at_min ASC
                """,
                (new_min,),
            ).fetchall()
            for r in rows:
                due.append(dict(r))
                conn.execute(
                    "UPDATE delayed_intel SET status = 'delivered' WHERE intel_id = ?",
                    (r["intel_id"],),
                )
        return meta, due

    # --- Delayed Distorted Intel Queue ---
    def schedule_intel(
        self,
        intel_id: str,
        target_npc_id: str,
        messenger: str,
        distorted_content: str,
        delay_minutes: int,
    ) -> dict[str, Any]:
        meta = self.get_meta()
        now_min = int(meta.get("clockMinutes", 540))
        deliver_min = now_min + max(1, int(delay_minutes))
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO delayed_intel
                (intel_id, target_npc_id, messenger, distorted_content, created_at_min, deliver_at_min, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (intel_id, target_npc_id, messenger, distorted_content, now_min, deliver_min, time.time()),
            )
        return {
            "intel_id": intel_id,
            "target_npc_id": target_npc_id,
            "messenger": messenger,
            "distorted_content": distorted_content,
            "created_at_min": now_min,
            "deliver_at_min": deliver_min,
            "status": "pending",
        }

    def cancel_intel(self, intel_id: str, reason: str = "被调查员拦截") -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE delayed_intel
                SET status = 'cancelled', cancel_reason = ?
                WHERE intel_id = ? AND status = 'pending'
                """,
                (reason, intel_id),
            )
            return cur.rowcount > 0

    def list_pending_intel(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM delayed_intel WHERE status = 'pending' ORDER BY deliver_at_min ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Core NPC Isolated Memory Store ---
    def upsert_core_npc(
        self,
        npc_id: str,
        name: str,
        role: str,
        avatar_initials: str | None = None,
        avatar_tone: str = "slate",
        subagent_id: str | None = None,
        memory_md: str | None = None,
        current_plan: str | None = None,
        voice_profile: str | None = None,
        presence: str | None = None,
        public_name: str | None = None,
        public_role: str | None = None,
    ) -> dict[str, Any]:
        existing = self.get_core_npc(npc_id)
        final_pub_name = (
            public_name.strip()
            if public_name is not None
            else (str(existing.get("public_name") or "") if existing else "")
        )
        final_pub_role = (
            public_role.strip()
            if public_role is not None
            else (str(existing.get("public_role") or "") if existing else "")
        )
        display_for_initial = final_pub_name or name
        initials = avatar_initials or (display_for_initial[0] if display_for_initial else "角")
        final_mem = memory_md if memory_md is not None else (existing["memory_md"] if existing else "")
        final_plan = current_plan if current_plan is not None else (existing["current_plan"] if existing else "")
        final_sub = subagent_id if subagent_id is not None else (existing["subagent_id"] if existing else None)
        final_voice = (
            voice_profile
            if voice_profile is not None
            else (existing.get("voice_profile", "") if existing else "")
        )
        valid_presence = presence if presence in ("present", "companion", "absent") else None
        final_presence = (
            valid_presence
            if valid_presence is not None
            else (existing.get("presence", "present") if existing else "present")
        )
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO core_npcs (npc_id, name, role, public_name, public_role, avatar_initials, avatar_tone, subagent_id, voice_profile, memory_md, current_plan, presence, active, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(npc_id) DO UPDATE SET
                    name = excluded.name,
                    role = excluded.role,
                    public_name = excluded.public_name,
                    public_role = excluded.public_role,
                    avatar_initials = excluded.avatar_initials,
                    avatar_tone = excluded.avatar_tone,
                    subagent_id = excluded.subagent_id,
                    voice_profile = excluded.voice_profile,
                    memory_md = excluded.memory_md,
                    current_plan = excluded.current_plan,
                    presence = excluded.presence,
                    updated_at = excluded.updated_at
                """,
                (
                    npc_id,
                    name,
                    role,
                    final_pub_name,
                    final_pub_role,
                    initials,
                    avatar_tone,
                    final_sub,
                    final_voice,
                    final_mem,
                    final_plan,
                    final_presence,
                    time.time(),
                ),
            )
        return self.get_core_npc(npc_id)  # type: ignore[return-value]

    def update_npc_public_identity(
        self,
        npc_id: str,
        public_name: str | None = None,
        public_role: str | None = None,
        avatar_initials: str | None = None,
    ) -> dict[str, Any] | None:
        existing = self.get_core_npc(npc_id)
        if not existing:
            return None
        next_pub_name = (
            public_name.strip()
            if public_name is not None
            else str(existing.get("public_name") or "")
        )
        next_pub_role = (
            public_role.strip()
            if public_role is not None
            else str(existing.get("public_role") or "")
        )
        if avatar_initials is not None and avatar_initials.strip():
            next_initials = avatar_initials.strip()[:2]
        elif public_name is not None and next_pub_name:
            next_initials = next_pub_name[0]
        else:
            next_initials = str(existing.get("avatar_initials") or "") or (
                (next_pub_name or existing["name"])[:1] or "角"
            )
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE core_npcs
                SET public_name = ?, public_role = ?, avatar_initials = ?, updated_at = ?
                WHERE npc_id = ?
                """,
                (next_pub_name, next_pub_role, next_initials, time.time(), npc_id),
            )
        return self.get_core_npc(npc_id)

    def get_core_npc(self, npc_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM core_npcs WHERE npc_id = ?", (npc_id,)).fetchone()
            return dict(row) if row else None

    def list_core_npcs(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM core_npcs WHERE active = 1 ORDER BY updated_at ASC").fetchall()
            return [dict(r) for r in rows]

    def list_core_npcs_slim(self) -> list[dict[str, Any]]:
        """Return lightweight roster WITHOUT memory_md so KP never wastes tokens reading NPC diaries."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT npc_id, name, role, public_name, public_role, avatar_initials, avatar_tone, voice_profile,
                       current_plan, presence, presence_unconfirmed, last_active_turn, updated_at
                FROM core_npcs
                WHERE active = 1
                ORDER BY rowid ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Scene Presence & Proactive Agency State ---
    def latest_stream_seq(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS s FROM stream_entries").fetchone()
            return int(row["s"]) if row else 0

    def list_public_stream_since(self, min_seq: int, limit: int = 8) -> list[dict[str, Any]]:
        """Return strictly player-visible stream entries with `seq >= min_seq` for isolated NPC slicing.

        Excludes hidden rolls, dark-vault notes, or unresolved private prompts.
        """
        allowed_types = {"player_action", "kp_narration", "npc_speech", "dice_card"}
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT seq, entry_json FROM stream_entries WHERE seq >= ? ORDER BY seq DESC LIMIT ?",
                (max(0, int(min_seq)), max(1, int(limit) * 2)),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in reversed(rows):
            try:
                entry = json.loads(r["entry_json"])
            except Exception:
                continue
            etype = entry.get("type")
            if etype not in allowed_types:
                continue
            if etype == "dice_card" and entry.get("status") != "resolved":
                continue
            entry["_seq"] = int(r["seq"])
            out.append(entry)
        return out[-limit:]

    def set_scene_presence(
        self,
        present_npc_ids: list[str] | None = None,
        companion_npc_ids: list[str] | None = None,
        current_seq: int | None = None,
    ) -> dict[str, Any]:
        """Explicitly confirm who is currently in the scene (`present` / `companion`) vs `absent`."""
        cur_seq = self.latest_stream_seq() if current_seq is None else int(current_seq)
        present_set = {str(x).strip() for x in (present_npc_ids or []) if str(x).strip()}
        companion_set = {str(x).strip() for x in (companion_npc_ids or []) if str(x).strip()}
        # Companion implies present
        present_set -= companion_set

        npcs = self.list_core_npcs()
        updated_present: list[dict[str, Any]] = []
        updated_companions: list[dict[str, Any]] = []
        updated_absent: list[str] = []

        with self._connect() as conn:
            for npc in npcs:
                nid = npc["npc_id"]
                old_presence = str(npc.get("presence") or "absent")
                if nid in companion_set:
                    new_presence = "companion"
                elif nid in present_set:
                    new_presence = "present"
                else:
                    new_presence = "absent"

                # Set entered_scene_seq ONLY when transitioning from absent -> in-scene
                if new_presence in ("present", "companion"):
                    entered_seq = int(npc.get("entered_scene_seq") or 0)
                    if old_presence == "absent" or entered_seq <= 0:
                        entered_seq = cur_seq
                else:
                    entered_seq = 0

                conn.execute(
                    """
                    UPDATE core_npcs
                    SET presence = ?, presence_unconfirmed = 0, entered_scene_seq = ?
                    WHERE npc_id = ?
                    """,
                    (new_presence, entered_seq, nid),
                )
                if new_presence == "companion":
                    updated_companions.append({"npc_id": nid, "name": npc["name"]})
                elif new_presence == "present":
                    updated_present.append({"npc_id": nid, "name": npc["name"]})
                else:
                    updated_absent.append(nid)

        return {
            "confirmed": True,
            "present": updated_present,
            "companions": updated_companions,
            "absent_count": len(updated_absent),
            "entered_scene_seq": cur_seq,
        }

    def touch_npc_present(
        self,
        npc_id: str,
        player_turn: int,
        current_seq: int | None = None,
        mark_present: bool = True,
    ) -> None:
        """Record that `npc_id` actively participated in dialogue this turn; optionally promote absent -> present."""
        npc = self.get_core_npc(npc_id)
        if not npc:
            return
        cur_seq = self.latest_stream_seq() if current_seq is None else int(current_seq)
        old_presence = str(npc.get("presence") or "absent")
        new_presence = old_presence
        entered_seq = int(npc.get("entered_scene_seq") or 0)
        unconfirmed = int(npc.get("presence_unconfirmed") or 0)
        if mark_present and old_presence == "absent":
            new_presence = "present"
            entered_seq = cur_seq
            unconfirmed = 0
        elif mark_present and old_presence in ("present", "companion"):
            unconfirmed = 0
            if entered_seq <= 0:
                entered_seq = cur_seq

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE core_npcs
                SET presence = ?, presence_unconfirmed = ?, entered_scene_seq = ?, last_active_turn = ?
                WHERE npc_id = ?
                """,
                (new_presence, unconfirmed, entered_seq, int(player_turn), npc_id),
            )

    def flag_presence_unconfirmed_on_location_change(self) -> list[dict[str, Any]]:
        """When location changes without explicit presence update, freeze C bidding on previously in-scene NPCs."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT npc_id, name, role, presence
                FROM core_npcs
                WHERE active = 1 AND presence IN ('present', 'companion')
                ORDER BY rowid ASC
                """
            ).fetchall()
            flagged = [dict(r) for r in rows]
            if flagged:
                conn.execute(
                    """
                    UPDATE core_npcs
                    SET presence_unconfirmed = 1
                    WHERE active = 1 AND presence IN ('present', 'companion')
                    """
                )
            return flagged

    def list_unconfirmed_presence_npcs(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT npc_id, name, role, presence
                FROM core_npcs
                WHERE active = 1 AND presence_unconfirmed = 1
                ORDER BY rowid ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def list_confirmed_in_scene_npcs(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM core_npcs
                WHERE active = 1
                  AND presence IN ('present', 'companion')
                  AND presence_unconfirmed = 0
                ORDER BY rowid ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def list_absent_core_npcs(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM core_npcs
                WHERE active = 1 AND presence = 'absent'
                ORDER BY rowid ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def set_npc_proactive_cooldown(self, npc_id: str, until_turn: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE core_npcs SET proactive_cooldown_until = ? WHERE npc_id = ?",
                (int(until_turn), npc_id),
            )

    def update_npc_last_offstage_min(self, npc_id: str, minute: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE core_npcs SET last_offstage_min = ? WHERE npc_id = ?",
                (int(minute), npc_id),
            )

    # --- NPC Personal Action Alarms (Scheme B) ---
    def schedule_npc_alarm(
        self,
        npc_id: str,
        trigger_min: int,
        trigger_time_label: str,
        intention: str,
        urgency: str = "normal",
    ) -> dict[str, Any]:
        alarm_id = f"alm-{uuid.uuid4().hex[:8]}"
        urg = "high" if str(urgency or "").strip().lower() == "high" else "normal"
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO npc_alarms
                    (alarm_id, npc_id, trigger_min, trigger_time_label, intention, urgency, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (alarm_id, npc_id, int(trigger_min), trigger_time_label, intention.strip(), urg, now),
            )
        return {
            "alarm_id": alarm_id,
            "npc_id": npc_id,
            "trigger_min": int(trigger_min),
            "trigger_time_label": trigger_time_label,
            "intention": intention.strip(),
            "urgency": urg,
            "status": "pending",
        }

    def cancel_npc_alarms(self, npc_id: str, alarm_id: str | None = None) -> int:
        with self._connect() as conn:
            if alarm_id:
                cur = conn.execute(
                    "UPDATE npc_alarms SET status = 'cancelled' WHERE npc_id = ? AND alarm_id = ? AND status = 'pending'",
                    (npc_id, alarm_id),
                )
            else:
                cur = conn.execute(
                    "UPDATE npc_alarms SET status = 'cancelled' WHERE npc_id = ? AND status = 'pending'",
                    (npc_id,),
                )
            return int(cur.rowcount)

    def list_npc_alarms(self, npc_id: str | None = None, status: str = "pending") -> list[dict[str, Any]]:
        with self._connect() as conn:
            if npc_id:
                rows = conn.execute(
                    "SELECT * FROM npc_alarms WHERE npc_id = ? AND status = ? ORDER BY trigger_min ASC",
                    (npc_id, status),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM npc_alarms WHERE status = ? ORDER BY trigger_min ASC",
                    (status,),
                ).fetchall()
            return [dict(r) for r in rows]

    def pop_due_npc_alarms(self, now_min: int) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT a.*, n.name AS npc_name, n.role AS npc_role, n.presence AS npc_presence
                FROM npc_alarms a
                LEFT JOIN core_npcs n ON a.npc_id = n.npc_id
                WHERE a.status = 'pending' AND a.trigger_min <= ?
                ORDER BY a.trigger_min ASC
                """,
                (int(now_min),),
            ).fetchall()
            due = [dict(r) for r in rows]
            if due:
                ids = [d["alarm_id"] for d in due]
                placeholders = ",".join("?" for _ in ids)
                conn.execute(
                    f"UPDATE npc_alarms SET status = 'triggered' WHERE alarm_id IN ({placeholders})",
                    ids,
                )
                npc_ids = list({d["npc_id"] for d in due})
                for nid in npc_ids:
                    conn.execute(
                        "UPDATE core_npcs SET last_offstage_min = ? WHERE npc_id = ?",
                        (int(now_min), nid),
                    )
            return due

    def append_npc_turn(
        self,
        npc_id: str,
        in_game_time: str,
        mode: str,
        scene_input: str,
        raw_response: str,
        polished_dialogue: str = "",
        kp_cue: str = "",
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO npc_turns
                (npc_id, in_game_time, mode, scene_input, raw_response, polished_dialogue, kp_cue, polished_synced, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    npc_id,
                    in_game_time,
                    mode,
                    scene_input,
                    raw_response,
                    polished_dialogue,
                    kp_cue,
                    1 if not polished_dialogue else 0,
                    time.time(),
                ),
            )
            return int(cur.lastrowid or 0)

    def attach_polished_to_latest_npc_turn(
        self,
        npc_id: str,
        in_game_time: str,
        polished_dialogue: str,
        kp_cue: str = "",
    ) -> int:
        """Pair KP's actual spoken line with the NPC's latest raw thought turn (dual-track log)."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT turn_id FROM npc_turns
                WHERE npc_id = ? AND mode = 'dialogue' AND polished_dialogue = ''
                ORDER BY turn_id DESC LIMIT 1
                """,
                (npc_id,),
            ).fetchone()
            if row:
                tid = int(row["turn_id"])
                conn.execute(
                    """
                    UPDATE npc_turns
                    SET polished_dialogue = ?, kp_cue = ?, polished_synced = 0
                    WHERE turn_id = ?
                    """,
                    (polished_dialogue, kp_cue, tid),
                )
                return tid
            cur = conn.execute(
                """
                INSERT INTO npc_turns
                (npc_id, in_game_time, mode, scene_input, raw_response, polished_dialogue, kp_cue, polished_synced, created_at)
                VALUES (?, ?, 'dialogue', '', '', ?, ?, 0, ?)
                """,
                (npc_id, in_game_time, polished_dialogue, kp_cue, time.time()),
            )
            return int(cur.lastrowid or 0)

    def pop_unsynced_polished_lines(self, npc_id: str) -> list[dict[str, Any]]:
        """Fetch and mark synced any KP-polished spoken lines this NPC hasn't seen echoed back yet."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT turn_id, in_game_time, polished_dialogue, kp_cue
                FROM npc_turns
                WHERE npc_id = ? AND polished_dialogue != '' AND polished_synced = 0
                ORDER BY turn_id ASC
                """,
                (npc_id,),
            ).fetchall()
            if rows:
                ids = [int(r["turn_id"]) for r in rows]
                placeholders = ",".join("?" for _ in ids)
                conn.execute(
                    f"UPDATE npc_turns SET polished_synced = 1 WHERE turn_id IN ({placeholders})",
                    ids,
                )
            return [dict(r) for r in rows]

    def list_npc_turns(self, npc_id: str, limit: int | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if limit is not None and limit > 0:
                rows = conn.execute(
                    """
                    SELECT * FROM (
                        SELECT * FROM npc_turns WHERE npc_id = ? ORDER BY turn_id DESC LIMIT ?
                    ) ORDER BY turn_id ASC
                    """,
                    (npc_id, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM npc_turns WHERE npc_id = ? ORDER BY turn_id ASC",
                    (npc_id,),
                ).fetchall()
            return [dict(r) for r in rows]

    def list_met_characters_slim(self) -> list[dict[str, str]]:
        """Lightweight roster of already-met key characters (strictly excluding private `playerNote`)."""
        board = self.get_kv("character_board", {"characters": [], "relations": []})
        met_chars: list[dict[str, str]] = []
        for c in board.get("characters") or []:
            if not isinstance(c, dict) or not c.get("name"):
                continue
            met_chars.append(
                {
                    "id": str(c.get("id") or ""),
                    "name": str(c.get("name") or ""),
                    "role": str(c.get("role") or ""),
                    "metAt": str(c.get("metAt") or ""),
                    "stance": str(c.get("stance") or ""),
                    "summary": str(c.get("summary") or "")[:200],
                }
            )
        return met_chars

    def search_npc_turns(
        self,
        npc_id: str,
        keywords: list[str] | str,
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        """Keyword search strictly scoped to a single NPC's own past turns (clamped to 1..3 turns)."""
        nid = str(npc_id or "").strip()
        if not nid:
            return []
        cap = max(1, min(int(limit or 3), 3))

        if isinstance(keywords, str):
            raw_tokens = [t.strip() for t in keywords.replace("，", " ").replace(",", " ").replace("、", " ").split()]
        else:
            raw_tokens = [str(t).strip() for t in keywords]
        terms: list[str] = []
        for t in raw_tokens:
            low = t.lower()
            if low and low not in terms:
                terms.append(low)
        if not terms:
            return []

        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM npc_turns WHERE npc_id = ? ORDER BY turn_id ASC",
                (nid,),
            ).fetchall()

        scored: list[tuple[int, int, int, list[str], dict[str, Any]]] = []
        for r in rows:
            d = dict(r)
            haystack = "\n".join(
                str(d.get(k) or "")
                for k in ("in_game_time", "scene_input", "raw_response", "polished_dialogue", "kp_cue")
            ).lower()
            matched = [term for term in terms if term in haystack]
            if not matched:
                continue
            occ = sum(haystack.count(term) for term in matched)
            scored.append((len(matched), occ, int(d["turn_id"]), matched, d))

        if not scored:
            return []

        scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        top = scored[:cap]
        top.sort(key=lambda item: item[2])  # return in natural chronological order
        out: list[dict[str, Any]] = []
        for _, _, _, matched, d in top:
            d["matched_keywords"] = matched
            out.append(d)
        return out

    def get_npc_history_bundle(
        self,
        npc_id: str,
        *,
        include_offstage: bool = True,
        max_dialogue_turns: int = 8,
        max_offstage_turns: int = 8,
        max_chars: int = 2400,
    ) -> dict[str, Any]:
        """On-demand per-character history bundle for KP: spoken dialogue timeline + offstage dark-line + delayed intel.

        Each character has its own independent character budget (`max_chars`) so multi-NPC scenes never crowd out
        other characters, and private player notes (`playerNote`) are strictly excluded.
        """
        nid = str(npc_id or "").strip()
        npc = self.get_core_npc(nid)
        met_list = self.list_met_characters_slim()
        met_entry = next((m for m in met_list if m["id"] == nid), None)

        name = str((npc or {}).get("name") or (met_entry or {}).get("name") or nid)
        role = str((npc or {}).get("role") or (met_entry or {}).get("role") or "")
        current_plan = str((npc or {}).get("current_plan") or "")

        used = len(name) + len(role) + len(current_plan) + len((met_entry or {}).get("summary", ""))
        dialogue_lines: list[str] = []
        offstage_lines: list[str] = []
        intel_items: list[dict[str, Any]] = []

        with self._connect() as conn:
            # 1. Chronological spoken encounters with the investigator
            d_rows = conn.execute(
                """
                SELECT in_game_time, polished_dialogue, kp_cue
                FROM (
                    SELECT turn_id, in_game_time, polished_dialogue, kp_cue
                    FROM npc_turns
                    WHERE npc_id = ? AND mode = 'dialogue' AND polished_dialogue != ''
                    ORDER BY turn_id DESC
                    LIMIT ?
                )
                ORDER BY turn_id ASC
                """,
                (nid, int(max_dialogue_turns)),
            ).fetchall()

            # Reserve half budget for offstage dark-line if requested
            dialogue_budget = max_chars if not include_offstage else int(max_chars * 0.55)
            # Prioritize most recent turns if budget is tight, keeping chronological order
            d_formatted: list[str] = []
            for r in d_rows:
                ts = str(r["in_game_time"] or "").strip()
                line = str(r["polished_dialogue"] or "").strip().replace("\n", " ")
                if len(line) > 150:
                    line = line[:147] + "…"
                d_formatted.append(f"[{ts}] 「{line}」")

            kept_d: list[str] = []
            for entry in reversed(d_formatted):
                if used + len(entry) > dialogue_budget and kept_d:
                    break
                kept_d.append(entry)
                used += len(entry)
            dialogue_lines = list(reversed(kept_d))

            # 2. Offstage dark-line actions & delayed intel (only for KP!)
            if include_offstage:
                o_rows = conn.execute(
                    """
                    SELECT in_game_time, mode, raw_response
                    FROM (
                        SELECT turn_id, in_game_time, mode, raw_response
                        FROM npc_turns
                        WHERE npc_id = ? AND mode IN ('offstage', 'prequel') AND raw_response != ''
                        ORDER BY turn_id DESC
                        LIMIT ?
                    )
                    ORDER BY turn_id ASC
                    """,
                    (nid, int(max_offstage_turns)),
                ).fetchall()
                o_formatted: list[str] = []
                for r in o_rows:
                    ts = str(r["in_game_time"] or "").strip()
                    raw = str(r["raw_response"] or "").strip().replace("\n", " ")
                    if len(raw) > 200:
                        raw = raw[:197] + "…"
                    o_formatted.append(f"[{ts} · 暗线] {raw}")

                kept_o: list[str] = []
                for entry in reversed(o_formatted):
                    if used + len(entry) > max_chars and kept_o:
                        break
                    kept_o.append(entry)
                    used += len(entry)
                offstage_lines = list(reversed(kept_o))

                i_rows = conn.execute(
                    """
                    SELECT intel_id, messenger, distorted_content, status, deliver_at_min
                    FROM delayed_intel
                    WHERE target_npc_id = ? AND status IN ('pending', 'delivered')
                    ORDER BY created_at DESC
                    LIMIT 5
                    """,
                    (nid,),
                ).fetchall()
                for r in i_rows:
                    intel_items.append(dict(r))

        result: dict[str, Any] = {
            "npc_id": nid,
            "name": name,
            "role": role,
            "met_at": (met_entry or {}).get("metAt", ""),
            "stance": (met_entry or {}).get("stance", ""),
            "public_summary": (met_entry or {}).get("summary", ""),
            "current_plan": current_plan,
            "dialogue_history": dialogue_lines,
        }
        if include_offstage:
            result["offstage_darkline"] = offstage_lines
            result["delayed_intels"] = intel_items
        return result

    def build_key_character_encounters_digest(
        self,
        max_per_npc: int = 8,
        max_total_chars: int = 4000,
    ) -> dict[str, Any]:
        """Backward-compatible lightweight met-character roster helper."""
        return {
            "met_characters": self.list_met_characters_slim(),
        }

    def format_key_character_encounters_md(
        self,
        max_per_npc: int = 8,
        max_total_chars: int = 1600,
    ) -> str:
        """Render a thin met-characters index for fresh KP sessions; detailed history loads on-demand per NPC."""
        met = self.list_met_characters_slim()
        if not met:
            return ""
        lines: list[str] = [
            "【调查员已正式见过面的重要人物初见名录（严禁把已见面者误写成陌生人）】"
        ]
        for c in met:
            lines.append(
                f"- {c['name']}（{c['role']} · id:`{c['id']}`）｜初见：{c['metAt']}｜外显态度：{c['stance']}"
            )
        lines.append(
            "提示：当与上述某位（或多位）人物交谈、或某角色幕后暗线触发时，可调用 `get_npc_history(npc_ids=[...])` 按需调阅其完整交谈脉络与暗线经过（首次调用 `consult_core_npc` 也会自动附带该角色脉络）。"
        )
        text = "\n".join(lines)
        if len(text) > max_total_chars:
            text = text[: max_total_chars - 12] + "\n…（已按上限截断）"
        return text

    # --- Entity Sanity Loss Cap Tracking ---
    def get_entity_san_loss(self, source_key: str) -> int:
        if not source_key:
            return 0
        with self._connect() as conn:
            row = conn.execute(
                "SELECT total_lost FROM entity_san_losses WHERE source_key = ?", (source_key,)
            ).fetchone()
            return int(row["total_lost"]) if row else 0

    def add_entity_san_loss(self, source_key: str, delta: int) -> int:
        if not source_key or delta <= 0:
            return self.get_entity_san_loss(source_key)
        prev = self.get_entity_san_loss(source_key)
        new_total = prev + delta
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO entity_san_losses (source_key, total_lost)
                VALUES (?, ?)
                ON CONFLICT(source_key) DO UPDATE SET total_lost = excluded.total_lost
                """,
                (source_key, new_total),
            )
        return new_total

    # --- Handouts ---
    def save_handout(self, item: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO handouts (handout_id, file_name, title, category, acquired_at, summary, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(handout_id) DO UPDATE SET
                    file_name = excluded.file_name,
                    title = excluded.title,
                    category = excluded.category,
                    acquired_at = excluded.acquired_at,
                    summary = excluded.summary,
                    payload_json = excluded.payload_json
                """,
                (
                    item["id"],
                    item["fileName"],
                    item["title"],
                    item["category"],
                    item["acquiredAt"],
                    item["summary"],
                    json.dumps(item, ensure_ascii=False),
                    time.time(),
                ),
            )

    def list_handouts(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT payload_json FROM handouts ORDER BY created_at DESC").fetchall()
            return [json.loads(r["payload_json"]) for r in rows]

    def get_handout(self, handout_key: str) -> dict[str, Any] | None:
        key = handout_key.strip()
        if not key:
            return None
        for h in self.list_handouts():
            if key in (h.get("id"), h.get("fileName"), h.get("title")):
                return h
        return None

    def update_handout_possession(
        self,
        handout_key: str,
        possession: str,
        possession_note: str = "",
    ) -> dict[str, Any] | None:
        """Mark whether the investigator physically holds an original/copy (`held`) or returned/memory-only (`returned`)."""
        key = handout_key.strip()
        status = "returned" if str(possession).strip().lower() == "returned" else "held"
        note = str(possession_note or "").strip()
        if not key:
            return None
        with self._connect() as conn:
            rows = conn.execute("SELECT handout_id, payload_json FROM handouts").fetchall()
            for r in rows:
                item = json.loads(r["payload_json"])
                if key in (item.get("id"), item.get("fileName"), item.get("title")):
                    item["possession"] = status
                    if note:
                        item["possessionNote"] = note
                    elif "possessionNote" in item and status == "held":
                        item.pop("possessionNote", None)
                    conn.execute(
                        "UPDATE handouts SET payload_json = ? WHERE handout_id = ?",
                        (json.dumps(item, ensure_ascii=False), r["handout_id"]),
                    )
                    return item
        return None

    def grant_handout_to_npcs(self, handout_key: str, npc_ids: list[str]) -> dict[str, Any] | None:
        """Add `npc_ids` to a handout's `knownToNpcs` whitelist (matched by id, fileName, or title)."""
        key = handout_key.strip()
        clean_ids = [str(n).strip() for n in (npc_ids or []) if str(n).strip()]
        if not key or not clean_ids:
            return None
        with self._connect() as conn:
            rows = conn.execute("SELECT handout_id, payload_json FROM handouts").fetchall()
            for r in rows:
                item = json.loads(r["payload_json"])
                if key in (item.get("id"), item.get("fileName"), item.get("title")):
                    existing = list(item.get("knownToNpcs") or [])
                    for nid in clean_ids:
                        if nid not in existing:
                            existing.append(nid)
                    item["knownToNpcs"] = existing
                    conn.execute(
                        "UPDATE handouts SET payload_json = ? WHERE handout_id = ?",
                        (json.dumps(item, ensure_ascii=False), r["handout_id"]),
                    )
                    return item
        return None

    def list_npc_handouts(self, npc_id: str) -> list[dict[str, Any]]:
        """Return ONLY handouts explicitly in this NPC's possession / seen whitelist."""
        nid = npc_id.strip()
        if not nid:
            return []
        return [
            h for h in self.list_handouts()
            if nid in (h.get("knownToNpcs") or [])
        ]

    # --- Pending Rolls ---
    def create_pending_roll(self, roll_id: str, request: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO pending_rolls (roll_id, request_json, status, created_at)
                VALUES (?, ?, 'pending', ?)
                ON CONFLICT(roll_id) DO UPDATE SET request_json = excluded.request_json, status = 'pending'
                """,
                (roll_id, json.dumps(request, ensure_ascii=False), time.time()),
            )

    def get_pending_roll(self, roll_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM pending_rolls WHERE roll_id = ?", (roll_id,)).fetchone()
            if not row:
                return None
            return {
                "roll_id": row["roll_id"],
                "request": json.loads(row["request_json"]),
                "status": row["status"],
                "result": json.loads(row["result_json"]) if row["result_json"] else None,
            }

    def resolve_pending_roll(self, roll_id: str, status: str, result: dict[str, Any] | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE pending_rolls SET status = ?, result_json = ? WHERE roll_id = ?",
                (status, json.dumps(result, ensure_ascii=False) if result else None, roll_id),
            )

    # --- Stream History ---
    def append_stream_entry(self, entry: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO stream_entries (entry_id, entry_json, created_at)
                VALUES (?, ?, ?)
                """,
                (entry["id"], json.dumps(entry, ensure_ascii=False), time.time()),
            )

    def update_stream_entry(self, entry_id: str, updater: Any) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT entry_json FROM stream_entries WHERE entry_id = ?", (entry_id,)).fetchone()
            if not row:
                return None
            obj = json.loads(row["entry_json"])
            updated = updater(obj)
            conn.execute(
                "UPDATE stream_entries SET entry_json = ? WHERE entry_id = ?",
                (json.dumps(updated, ensure_ascii=False), entry_id),
            )
            return updated

    def list_stream_entries(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT entry_json FROM stream_entries ORDER BY seq ASC").fetchall()
            return [json.loads(r["entry_json"]) for r in rows]

    def delete_stream_entries(self, entry_ids: list[str]) -> int:
        ids = [str(eid).strip() for eid in entry_ids if str(eid).strip()]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self._connect() as conn:
            cur = conn.execute(
                f"DELETE FROM stream_entries WHERE entry_id IN ({placeholders})",
                ids,
            )
            return int(cur.rowcount or 0)

    def delete_pending_rolls(self, roll_ids: list[str]) -> int:
        ids = [str(rid).strip() for rid in roll_ids if str(rid).strip()]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self._connect() as conn:
            cur = conn.execute(
                f"DELETE FROM pending_rolls WHERE roll_id IN ({placeholders})",
                ids,
            )
            for rid in ids:
                conn.execute("DELETE FROM kv_state WHERE key = ?", (f"roll_preview:{rid}",))
            return int(cur.rowcount or 0)

    # --- Narrative Acts / Chapters & Soft Reminder State ---
    def count_player_turns(self) -> int:
        entries = self.list_stream_entries()
        return sum(1 for e in entries if e.get("type") == "player_action")

    def get_act_reminder_state(self) -> dict[str, Any]:
        return self.get_kv(
            "act_reminder_state",
            {
                "baseTurns": 0,
                "baseDay": 1,
                "lastActTurns": 0,
                "resetCount": 0,
            },
        )

    def set_act_reminder_state(self, state: dict[str, Any]) -> None:
        self.set_kv("act_reminder_state", state)

    def ensure_legacy_act_backfilled(self) -> dict[str, Any]:
        """For older active campaigns created before `start_new_act`, backfill Act 1 non-destructively."""
        meta = self.get_meta()
        existing_acts = meta.get("acts")
        if isinstance(existing_acts, list) and len(existing_acts) > 0:
            if not meta.get("currentAct"):
                meta = self.update_meta({"currentAct": existing_acts[-1]})
            return meta
        if meta.get("status") != "active":
            return meta

        entries = self.list_stream_entries()
        act1_entry: dict[str, Any] | None = None
        act1_title = ""
        act1_turn_idx = 0
        player_turns_seen = 0

        for e in entries:
            etype = e.get("type")
            if etype == "player_action":
                player_turns_seen += 1
                continue
            if etype == "kp_narration":
                content = str(e.get("content") or "")
                m = _LEGACY_ACT1_RE.search(content)
                if m:
                    act1_entry = e
                    act1_title = m.group(1).strip().strip("《》「」\"' ")
                    act1_turn_idx = player_turns_seen
                    break

        # Only backfill when an explicit legacy Act 1 heading exists in the log;
        # never misclassify chargen KP messages on new campaigns as Act 1!
        if act1_entry is None:
            return meta

        act1 = {
            "id": str(act1_entry.get("id") or "act-legacy-1"),
            "number": 1,
            "kind": "act",
            "label": "第一幕",
            "title": act1_title or "序章启幕",
            "inGameTime": str(act1_entry.get("timestamp") or meta.get("inGameTime") or ""),
            "location": str(meta.get("location") or ""),
            "weather": str(meta.get("weather") or ""),
            "day": 1,
            "turnIndex": act1_turn_idx,
            "legacy": True,
        }
        meta = self.update_meta({"acts": [act1], "currentAct": act1})
        if self.get_kv("act_reminder_state") is None:
            self.set_act_reminder_state(
                {
                    "baseTurns": act1_turn_idx,
                    "baseDay": 1,
                    "lastActTurns": act1_turn_idx,
                    "resetCount": 0,
                }
            )
        return meta

    def build_act_reminder_note(self, current_turns: int | None = None) -> str:
        """Return a soft, scope-aware act-transition reminder only when thresholds or a new day are reached."""
        meta = self.ensure_legacy_act_backfilled()
        if meta.get("status") != "active":
            return ""
        cur_act = meta.get("currentAct") if isinstance(meta.get("currentAct"), dict) else None
        if cur_act and cur_act.get("kind") == "epilogue":
            return ""

        scope = str(meta.get("campaignScope") or "standard").strip().lower()
        threshold = ACT_REMINDER_THRESHOLDS.get(scope, 50)
        turns = self.count_player_turns() if current_turns is None else int(current_turns)
        cur_day = int(meta.get("day") or 1)
        state = self.get_act_reminder_state()
        base_turns = int(state.get("baseTurns") or 0)
        base_day = int(state.get("baseDay") or 1)

        turns_since = max(0, turns - base_turns)
        crossed_day = cur_day > base_day

        if turns_since < threshold and not crossed_day:
            return ""

        reasons: list[str] = []
        if turns_since >= threshold:
            reasons.append(f"距上次切幕/重置已过 {turns_since} 轮（本档参考阈值 {threshold} 轮）")
        if crossed_day:
            reasons.append(f"游戏内已跨入第 {cur_day} 日")
        cur_desc = (
            f"「{cur_act.get('label', '第一幕')} · {cur_act.get('title', '')}」"
            if cur_act
            else "尚未正式登记第一幕"
        )
        return (
            f"【幕次节奏软提醒 · 仅作参考，严禁硬切】当前处于{cur_desc}，{'，且'.join(reasons)}。"
            "若本轮正处于对话或同一事件中途，切勿打断，也暂不必急着重置，待这段场景/事件自然收尾并迎来明显叙事拐点时，"
            "在正文前调用 `start_new_act(title=...)` 顺势切入下一幕（标题严禁剧透未揭露真相）；"
            "若当前阶段已完整结束且剧情确实平稳无大转折，可调用 `reset_act_reminder(reason=...)` 重新开始计轮数。"
        )

    # ---------- Interactive Spatial Map Board (Public, Spoiler-Free, Zero AI Clue Tags) ----------
    def get_map_board(self) -> dict[str, Any]:
        raw = self.get_kv("map_board", None)
        if not isinstance(raw, dict):
            return {
                "currentLocationId": "",
                "currentRoomId": "",
                "nodes": [],
                "edges": [],
                "indoors": {},
            }
        return {
            "currentLocationId": str(raw.get("currentLocationId") or "").strip(),
            "currentRoomId": str(raw.get("currentRoomId") or "").strip(),
            "nodes": [n for n in (raw.get("nodes") or []) if isinstance(n, dict)],
            "edges": [e for e in (raw.get("edges") or []) if isinstance(e, dict)],
            "indoors": raw.get("indoors") if isinstance(raw.get("indoors"), dict) else {},
        }

    def save_map_board(self, board: dict[str, Any]) -> dict[str, Any]:
        """Persist full player-edited map board (coordinates & personal playerNote)."""
        cleaned = {
            "currentLocationId": str(board.get("currentLocationId") or "").strip(),
            "currentRoomId": str(board.get("currentRoomId") or "").strip(),
            "nodes": [n for n in (board.get("nodes") or []) if isinstance(n, dict) and n.get("id")],
            "edges": [e for e in (board.get("edges") or []) if isinstance(e, dict) and e.get("from") and e.get("to")],
            "indoors": board.get("indoors") if isinstance(board.get("indoors"), dict) else {},
        }
        self.set_kv("map_board", cleaned)
        return cleaned

    def merge_map_board(
        self,
        *,
        nodes_upsert: list[dict[str, Any]] | None = None,
        edges_upsert: list[dict[str, Any]] | None = None,
        indoors_upsert: list[dict[str, Any]] | None = None,
        current_location_id: str | None = None,
        current_room_id: str | None = None,
    ) -> dict[str, Any]:
        """Losslessly merge AI spatial updates into `map_board`.

        Guarantees:
        - NEVER overwrites player-dragged coordinates (`pos`) or player annotations (`playerNote`);
        - NEVER stores AI clue counts or clue lists;
        - Normalizes compass directions, status enums, and `current` location marker cleanly.
        """
        valid_kinds = {"hub", "building", "outdoor", "landmark", "hazard"}
        valid_statuses = {"current", "visited", "heard", "locked"}
        valid_dirs = {"N", "NE", "E", "SE", "S", "SW", "W", "NW"}
        valid_edge_kinds = {"road", "trail", "water", "locked", "passage"}
        valid_door_kinds = {"door", "locked", "stairs", "passage"}

        board = self.get_map_board()
        nodes: list[dict[str, Any]] = list(board["nodes"])
        edges: list[dict[str, Any]] = list(board["edges"])
        indoors: dict[str, Any] = dict(board["indoors"])
        cur_loc = board["currentLocationId"]
        cur_room = board["currentRoomId"]

        node_map = {str(n["id"]): n for n in nodes if n.get("id")}
        if nodes_upsert:
            for item in nodes_upsert:
                if not isinstance(item, dict):
                    continue
                nid = str(item.get("id") or "").strip()
                name = str(item.get("name") or "").strip()
                if not nid or not name:
                    continue
                prev = node_map.get(nid, {})
                kind = str(item.get("kind") or prev.get("kind") or "building").strip().lower()
                if kind not in valid_kinds:
                    kind = "building"
                status = str(item.get("status") or prev.get("status") or "visited").strip().lower()
                if status not in valid_statuses:
                    status = "visited"
                if status == "current" and not current_location_id:
                    cur_loc = nid
                merged_node: dict[str, Any] = {
                    "id": nid,
                    "name": name,
                    "kind": kind,
                    "status": status,
                    "summary": str(item.get("summary") or prev.get("summary") or "").strip(),
                    "playerNote": str(prev.get("playerNote") or ""),
                }
                if isinstance(prev.get("pos"), dict) and "x" in prev["pos"] and "y" in prev["pos"]:
                    merged_node["pos"] = prev["pos"]
                if nid in node_map:
                    nodes = [merged_node if str(n.get("id")) == nid else n for n in nodes]
                else:
                    nodes.append(merged_node)
                node_map[nid] = merged_node

        if edges_upsert:
            edge_map: dict[str, dict[str, Any]] = {}
            for e in edges:
                eid = str(e.get("id") or f"e-{e.get('from')}-{e.get('to')}")
                e["id"] = eid
                edge_map[eid] = e
            for item in edges_upsert:
                if not isinstance(item, dict):
                    continue
                frm = str(item.get("from") or item.get("fromId") or "").strip()
                to = str(item.get("to") or item.get("toId") or "").strip()
                if not frm or not to or frm == to:
                    continue
                direction = str(item.get("direction") or "E").strip().upper()
                if direction not in valid_dirs:
                    direction = "E"
                ekind = str(item.get("kind") or "road").strip().lower()
                if ekind not in valid_edge_kinds:
                    ekind = "road"
                eid = str(item.get("id") or f"e-{frm}-{to}").strip()
                # Also deduplicate reverse edge if same pair already exists
                rev_id = f"e-{to}-{frm}"
                if eid not in edge_map and rev_id in edge_map and not item.get("id"):
                    eid = rev_id
                    prev_e = edge_map[rev_id]
                    frm = str(prev_e.get("from") or frm)
                    to = str(prev_e.get("to") or to)
                    direction = str(prev_e.get("direction") or direction)
                merged_edge = {
                    "id": eid,
                    "from": frm,
                    "to": to,
                    "direction": direction,
                    "kind": ekind,
                    "label": str(item.get("label") or "").strip(),
                }
                if eid in edge_map:
                    edges = [merged_edge if str(e.get("id")) == eid else e for e in edges]
                else:
                    edges.append(merged_edge)
                edge_map[eid] = merged_edge

        if indoors_upsert:
            for b_item in indoors_upsert:
                if not isinstance(b_item, dict):
                    continue
                bid = str(b_item.get("buildingId") or b_item.get("id") or "").strip()
                if not bid:
                    continue
                prev_b = indoors.get(bid) if isinstance(indoors.get(bid), dict) else {}
                b_name = str(
                    b_item.get("buildingName")
                    or prev_b.get("buildingName")
                    or (node_map.get(bid, {}).get("name") if bid in node_map else bid)
                ).strip()
                prev_floors_list = [f for f in (prev_b.get("floors") or []) if isinstance(f, dict)]
                floor_map = {str(f.get("floor") or "1F"): f for f in prev_floors_list}

                for f_item in (b_item.get("floors") or []):
                    if not isinstance(f_item, dict):
                        continue
                    fl_key = str(f_item.get("floor") or "1F").strip()
                    if not fl_key:
                        continue
                    prev_f = floor_map.get(fl_key, {})
                    fl_title = str(f_item.get("title") or prev_f.get("title") or f"{b_name} · {fl_key}").strip()

                    prev_rooms = [r for r in (prev_f.get("rooms") or []) if isinstance(r, dict) and r.get("id")]
                    room_map = {str(r["id"]): r for r in prev_rooms}
                    rooms = list(prev_rooms)
                    for r_item in (f_item.get("rooms") or []):
                        if not isinstance(r_item, dict):
                            continue
                        rid = str(r_item.get("id") or "").strip()
                        rname = str(r_item.get("name") or "").strip()
                        if not rid or not rname:
                            continue
                        prev_r = room_map.get(rid, {})
                        rstatus = str(r_item.get("status") or prev_r.get("status") or "visited").strip().lower()
                        if rstatus not in valid_statuses:
                            rstatus = "visited"
                        if rstatus == "current" and not current_room_id:
                            cur_room = rid
                        merged_r = {
                            "id": rid,
                            "name": rname,
                            "col": max(0, int(r_item.get("col", prev_r.get("col", 0)))),
                            "row": max(0, int(r_item.get("row", prev_r.get("row", 0)))),
                            "w": max(1, min(4, int(r_item.get("w", prev_r.get("w", 1))))),
                            "h": max(1, min(4, int(r_item.get("h", prev_r.get("h", 1))))),
                            "status": rstatus,
                            "summary": str(r_item.get("summary") or prev_r.get("summary") or "").strip(),
                            "playerNote": str(prev_r.get("playerNote") or ""),
                        }
                        if rid in room_map:
                            rooms = [merged_r if str(r.get("id")) == rid else r for r in rooms]
                        else:
                            rooms.append(merged_r)
                        room_map[rid] = merged_r

                    prev_doors = [d for d in (prev_f.get("doors") or []) if isinstance(d, dict)]
                    door_map: dict[str, dict[str, Any]] = {}
                    for d in prev_doors:
                        did = str(d.get("id") or f"d-{d.get('from')}-{d.get('to')}")
                        d["id"] = did
                        door_map[did] = d
                    doors = list(prev_doors)
                    for d_item in (f_item.get("doors") or []):
                        if not isinstance(d_item, dict):
                            continue
                        df = str(d_item.get("from") or d_item.get("fromId") or "").strip()
                        dt = str(d_item.get("to") or d_item.get("toId") or "").strip()
                        if not df or not dt or df == dt:
                            continue
                        dkind = str(d_item.get("kind") or "door").strip().lower()
                        if dkind not in valid_door_kinds:
                            dkind = "door"
                        did = str(d_item.get("id") or f"d-{df}-{dt}").strip()
                        merged_d = {
                            "id": did,
                            "from": df,
                            "to": dt,
                            "kind": dkind,
                            "label": str(d_item.get("label") or "").strip(),
                        }
                        if did in door_map:
                            doors = [merged_d if str(d.get("id")) == did else d for d in doors]
                        else:
                            doors.append(merged_d)
                        door_map[did] = merged_d

                    merged_f = {
                        "floor": fl_key,
                        "title": fl_title,
                        "rooms": rooms,
                        "doors": doors,
                    }
                    floor_map[fl_key] = merged_f

                # Preserve sensible floor ordering (e.g. 3F, 2F, 1F, B1, B2)
                def _floor_sort_key(fl: dict[str, Any]) -> tuple[int, str]:
                    fk = str(fl.get("floor") or "").upper()
                    m_up = re.match(r"^(\d+)F$", fk)
                    if m_up:
                        return (-int(m_up.group(1)), fk)
                    m_dn = re.match(r"^B(\d+)$", fk)
                    if m_dn:
                        return (int(m_dn.group(1)), fk)
                    return (0, fk)

                sorted_floors = sorted(floor_map.values(), key=_floor_sort_key)
                indoors[bid] = {
                    "buildingId": bid,
                    "buildingName": b_name,
                    "floors": sorted_floors,
                }

        # Apply explicit current location / room markers cleanly
        if current_location_id is not None:
            cur_loc = str(current_location_id).strip()
        if cur_loc and cur_loc in node_map:
            for n in nodes:
                if str(n.get("id")) == cur_loc:
                    n["status"] = "current"
                elif n.get("status") == "current":
                    n["status"] = "visited"

        if current_room_id is not None:
            cur_room = str(current_room_id).strip()
        if cur_room:
            for b in indoors.values():
                if not isinstance(b, dict):
                    continue
                for fl in b.get("floors") or []:
                    for r in fl.get("rooms") or []:
                        if str(r.get("id")) == cur_room:
                            r["status"] = "current"
                        elif r.get("status") == "current":
                            r["status"] = "visited"

        updated = {
            "currentLocationId": cur_loc,
            "currentRoomId": cur_room,
            "nodes": nodes,
            "edges": edges,
            "indoors": indoors,
        }
        self.set_kv("map_board", updated)
        return updated

    # --- Stream Sequence & Virtual Teammate OOC Helpers ---
    def get_latest_stream_seq(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM stream_entries").fetchone()
            return int(row["m"]) if row else 0

    def list_stream_with_seq(self) -> list[tuple[int, dict[str, Any]]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT seq, entry_json FROM stream_entries ORDER BY seq ASC"
            ).fetchall()
            out: list[tuple[int, dict[str, Any]]] = []
            for r in rows:
                try:
                    out.append((int(r["seq"]), json.loads(r["entry_json"])))
                except Exception:
                    continue
            return out

    def add_ooc_message(
        self,
        *,
        role: str,
        content: str,
        sender_id: str = "",
        sender_name: str = "",
        avatar_tone: str = "teal",
        action_kind: str = "discuss",
        action_proposal: str = "",
        attached_handout_ids: list[str] | None = None,
        executed: bool = False,
    ) -> dict[str, Any]:
        mid = f"ooc-{uuid.uuid4().hex[:8]}"
        now = time.time()
        hids = [str(h) for h in (attached_handout_ids or []) if str(h).strip()]
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO teammate_ooc_messages (
                    message_id, role, sender_id, sender_name, avatar_tone,
                    action_kind, content, action_proposal, attached_handout_ids_json,
                    executed, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    str(role or "user"),
                    str(sender_id or ""),
                    str(sender_name or ""),
                    str(avatar_tone or "teal"),
                    str(action_kind or "discuss"),
                    str(content or ""),
                    str(action_proposal or ""),
                    json.dumps(hids, ensure_ascii=False),
                    1 if executed else 0,
                    now,
                ),
            )
            seq = int(cur.lastrowid or 0)
        return {
            "id": mid,
            "seq": seq,
            "role": str(role or "user"),
            "senderId": str(sender_id or ""),
            "senderName": str(sender_name or ""),
            "avatarTone": str(avatar_tone or "teal"),
            "actionKind": str(action_kind or "discuss"),
            "content": str(content or ""),
            "actionProposal": str(action_proposal or ""),
            "attachedHandoutIds": hids,
            "executed": bool(executed),
            "timestamp": time.strftime("%H:%M", time.localtime(now)),
        }

    def list_ooc_messages(self, limit: int = 80) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT seq, message_id, role, sender_id, sender_name, avatar_tone,
                       action_kind, content, action_proposal, attached_handout_ids_json,
                       executed, created_at
                FROM teammate_ooc_messages
                ORDER BY seq DESC
                LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in reversed(rows):
            try:
                hids = json.loads(r["attached_handout_ids_json"] or "[]")
            except Exception:
                hids = []
            out.append(
                {
                    "id": str(r["message_id"]),
                    "seq": int(r["seq"]),
                    "role": str(r["role"]),
                    "senderId": str(r["sender_id"] or ""),
                    "senderName": str(r["sender_name"] or ""),
                    "avatarTone": str(r["avatar_tone"] or "teal"),
                    "actionKind": str(r["action_kind"] or "discuss"),
                    "content": str(r["content"] or ""),
                    "actionProposal": str(r["action_proposal"] or ""),
                    "attachedHandoutIds": hids if isinstance(hids, list) else [],
                    "executed": bool(r["executed"]),
                    "timestamp": time.strftime("%H:%M", time.localtime(float(r["created_at"] or 0))),
                }
            )
        return out

    def mark_ooc_executed(self, message_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE teammate_ooc_messages SET executed = 1 WHERE message_id = ?",
                (str(message_id),),
            )
            r = conn.execute(
                """
                SELECT seq, message_id, role, sender_id, sender_name, avatar_tone,
                       action_kind, content, action_proposal, attached_handout_ids_json,
                       executed, created_at
                FROM teammate_ooc_messages
                WHERE message_id = ?
                """,
                (str(message_id),),
            ).fetchone()
        if not r:
            return None
        try:
            hids = json.loads(r["attached_handout_ids_json"] or "[]")
        except Exception:
            hids = []
        return {
            "id": str(r["message_id"]),
            "seq": int(r["seq"]),
            "role": str(r["role"]),
            "senderId": str(r["sender_id"] or ""),
            "senderName": str(r["sender_name"] or ""),
            "avatarTone": str(r["avatar_tone"] or "teal"),
            "actionKind": str(r["action_kind"] or "discuss"),
            "content": str(r["content"] or ""),
            "actionProposal": str(r["action_proposal"] or ""),
            "attachedHandoutIds": hids if isinstance(hids, list) else [],
            "executed": bool(r["executed"]),
            "timestamp": time.strftime("%H:%M", time.localtime(float(r["created_at"] or 0))),
        }
