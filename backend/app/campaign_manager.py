"""Campaign workspace lifecycle, bright/dark vault layout, and local Excel/handout helpers."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

from mcp_server.db import CampaignDB
from mcp_server.excel_sheet import (
    create_standard_template,
    read_standard_excel_to_state,
)
from mcp_server.rules.coc7_chargen import compute_derived_stats, default_skills_for_chars


def get_standard_data_dir() -> Path:
    """Return the OS-standard persistent application data directory for Keeper Desk."""
    sys_name = platform.system()
    if sys_name == "Windows":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "KeeperDesk"
    if sys_name == "Darwin":
        return Path.home() / "Library" / "Application Support" / "KeeperDesk"
    xdg = os.environ.get("XDG_DATA_HOME")
    return (Path(xdg) if xdg else Path.home() / ".local" / "share") / "keeper-desk"


def resolve_resource_root(project_root: Path) -> Path:
    """Resolve bundled templates root in both dev mode and PyInstaller frozen sidecar mode."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return project_root / "backend"


class CampaignManager:
    def __init__(self, project_root: str | Path, data_dir: str | Path | None = None) -> None:
        self.project_root = Path(project_root).resolve()
        self.backend_root = resolve_resource_root(self.project_root)
        self.data_dir = Path(data_dir).resolve() if data_dir else self.project_root
        self.campaigns_root = self.data_dir / "campaigns"
        self.history_file = self.campaigns_root / "history.txt"
        self.template_xlsx = self.backend_root / "templates" / "coc7_investigator_template.xlsx"
        self.skill_src = self.backend_root / "templates" / "workspace_skill" / ".agents"

        self.campaigns_root.mkdir(parents=True, exist_ok=True)
        if not self.template_xlsx.exists():
            self.template_xlsx.parent.mkdir(parents=True, exist_ok=True)
            create_standard_template(self.template_xlsx)

    def campaign_dir(self, campaign_id: str) -> Path:
        safe = re.sub(r"[^a-zA-Z0-9_\-]", "", campaign_id)
        if not safe:
            raise ValueError("Invalid campaign_id")
        return self.campaigns_root / safe

    def get_db(self, campaign_id: str) -> CampaignDB:
        cdir = self.campaign_dir(campaign_id)
        if not cdir.exists():
            raise FileNotFoundError(f"Campaign not found: {campaign_id}")
        return CampaignDB(cdir)

    def sync_workspace_skill(self, campaign_id: str) -> None:
        """Keep an existing campaign's `.agents` skill files synced with the latest bundled templates."""
        if not self.skill_src.exists():
            return
        try:
            cdir = self.campaign_dir(campaign_id)
            if cdir.is_dir():
                shutil.copytree(self.skill_src, cdir / ".agents", dirs_exist_ok=True)
        except Exception:
            pass

    def create_campaign(
        self,
        preference: str = "",
        use_real_event_search: bool = True,
        kp_model: str = "",
        kp_thought_level: str = "",
        npc_model_tier: str = "inherit",
        campaign_scope: str = "standard",
        archive_region: str = "any",
        use_scifi_sparks: bool = False,
        kp_directive: str = "",
        module_origin: str = "original",
        module_mode: str = "",
        source_module_title: str = "",
        source_module_text: str = "",
        source_module_key: str = "",
        difficulty_mode: str = "classic",
        ruleset_id: str = "coc7e",
        ruleset_name: str = "克苏鲁的呼唤 7e（标准主规则）",
        ruleset_short_name: str = "CoC 7e",
        ruleset_era_id: str = "",
        tutorial_mode: bool = False,
        tutorial_track_id: str = "",
        ruleset_snapshot: dict[str, Any] | None = None,
        teammate_slots: int = 0,
        allow_teammates: bool = False,
    ) -> dict[str, Any]:
        cid = f"camp-{uuid.uuid4().hex[:8]}"
        cdir = self.campaign_dir(cid)
        cdir.mkdir(parents=True, exist_ok=True)
        (cdir / "handouts").mkdir(exist_ok=True)
        (cdir / ".internal").mkdir(exist_ok=True)

        # Install coc7-kp workspace Skill cleanly inside this campaign
        dst_agents = cdir / ".agents"
        if self.skill_src.exists():
            shutil.copytree(self.skill_src, dst_agents, dirs_exist_ok=True)

        # Copy standard CoC 7e Excel sheet template into bright vault
        shutil.copy2(self.template_xlsx, cdir / "investigator.xlsx")

        scope = campaign_scope if campaign_scope in {"short", "standard", "long"} else "standard"
        region = archive_region if archive_region in {"any", "random", "us", "eu", "cn"} else "any"
        origin = (
            module_origin
            if module_origin in {"original", "upload", "online_free", "cnmods", "ruleset_bundled", "ruleset_remote", "tutorial"}
            else "original"
        )
        m_mode = module_mode if module_mode in {"faithful", "reskin", "evolve"} else ("reskin" if origin != "original" else "")
        diff_mode = "beginner" if tutorial_mode else (difficulty_mode if difficulty_mode in {"classic", "beginner"} else "classic")

        if source_module_text.strip():
            (cdir / ".internal" / "source_module.md").write_text(
                source_module_text.strip() + "\n", encoding="utf-8"
            )

        db = CampaignDB(cdir)
        manifest = (ruleset_snapshot or {}).get("manifest") if isinstance(ruleset_snapshot, dict) else None
        from app.ruleset_manager import apply_ruleset_sheet_overrides, resolve_tutorial_track

        chosen_track = resolve_tutorial_track(manifest, tutorial_track_id) if tutorial_mode else None
        resolved_track_id = str(chosen_track.get("id") or "") if isinstance(chosen_track, dict) else ""
        if tutorial_mode and isinstance(chosen_track, dict) and chosen_track.get("title"):
            title = str(chosen_track["title"])
        else:
            title = f"{preference[:16]} · 新档案" if preference.strip() else "新调查团（演化中）"
        init_era = (
            str(chosen_track.get("era") or "教学模式")
            if (tutorial_mode and isinstance(chosen_track, dict))
            else "演化中"
        )
        init_loc = (
            str(chosen_track.get("location") or "待定")
            if (tutorial_mode and isinstance(chosen_track, dict))
            else "待定"
        )
        preset_sheet = None
        if tutorial_mode and isinstance(chosen_track, dict) and chosen_track.get("chargenMode") == "preset":
            presets_map = (ruleset_snapshot or {}).get("tutorialPresets") if isinstance(ruleset_snapshot, dict) else {}
            if isinstance(presets_map, dict) and isinstance(presets_map.get(resolved_track_id), dict):
                preset_sheet = presets_map[resolved_track_id]

        meta = db.update_meta(
            {
                "id": cid,
                "title": title,
                "era": init_era,
                "location": init_loc,
                "inGameTime": "专项演练准备中" if preset_sheet else ("教学准备中" if tutorial_mode else "筹备中"),
                "weather": "—",
                "clockMinutes": 9 * 60,
                "day": 1,
                "status": ("active" if preset_sheet else "chargen") if tutorial_mode else "prequel",
                "investigatorName": str(preset_sheet.get("name") or "待车卡") if isinstance(preset_sheet, dict) else "待车卡",
                "preference": preference.strip(),
                "useRealEventSearch": False if tutorial_mode else bool(use_real_event_search),
                "useScifiSparks": False if tutorial_mode else bool(use_scifi_sparks),
                "campaignScope": "short" if tutorial_mode else scope,
                "difficultyMode": diff_mode,
                "archiveRegion": region,
                "kpDirective": kp_directive.strip()[:800],
                "moduleOrigin": "tutorial" if tutorial_mode else origin,
                "moduleMode": m_mode,
                "sourceModuleTitle": source_module_title.strip(),
                "sourceModuleKey": source_module_key.strip(),
                "kpModel": kp_model.strip(),
                "kpThoughtLevel": kp_thought_level.strip(),
                "npcModelTier": npc_model_tier or "inherit",
                "rulesetId": str(ruleset_id or "coc7e"),
                "rulesetName": str(ruleset_name or "克苏鲁的呼唤 7e（标准主规则）"),
                "rulesetShortName": str(ruleset_short_name or "CoC 7e"),
                "rulesetEraId": str(ruleset_era_id or ""),
                "tutorialMode": bool(tutorial_mode),
                "tutorialTrackId": resolved_track_id,
                "allowTeammates": False if tutorial_mode else bool(allow_teammates or int(teammate_slots or 0) > 0),
                "teammateSlots": (
                    0
                    if tutorial_mode
                    else (
                        max(1, min(2, int(teammate_slots or 2)))
                        if (allow_teammates or int(teammate_slots or 0) > 0)
                        else 0
                    )
                ),
            }
        )
        if isinstance(ruleset_snapshot, dict):
            db.set_kv("ruleset_snapshot", ruleset_snapshot)

        # Seed default blank investigator state (or hydrate preset tutorial investigator)
        chars = {"STR": 50, "CON": 50, "SIZ": 55, "DEX": 50, "APP": 50, "INT": 60, "POW": 50, "EDU": 60}
        age = 25
        if isinstance(preset_sheet, dict):
            if isinstance(preset_sheet.get("characteristics"), dict):
                for ck, cv in preset_sheet["characteristics"].items():
                    if ck in chars:
                        try:
                            chars[ck] = int(cv)
                        except (TypeError, ValueError):
                            pass
            try:
                age = int(preset_sheet.get("age") or 25)
            except (TypeError, ValueError):
                age = 25
        derived = compute_derived_stats(chars, age=age)
        skills_list = default_skills_for_chars(chars)
        if isinstance(preset_sheet, dict):
            raw_skills = preset_sheet.get("skills")
            skill_by_name = {s["name"]: s for s in skills_list}
            if isinstance(raw_skills, dict):
                for sname, sval in raw_skills.items():
                    try:
                        iv = int(sval)
                    except (TypeError, ValueError):
                        continue
                    if sname in skill_by_name:
                        skill_by_name[sname]["value"] = iv
                    else:
                        new_s = {"name": str(sname), "category": "专业", "base": 1, "value": iv}
                        skills_list.append(new_s)
                        skill_by_name[str(sname)] = new_s
            elif isinstance(raw_skills, list):
                for item in raw_skills:
                    if not isinstance(item, dict) or not item.get("name"):
                        continue
                    sname = str(item["name"])
                    if sname in skill_by_name:
                        skill_by_name[sname].update(item)
                    else:
                        skills_list.append(dict(item))
                        skill_by_name[sname] = skills_list[-1]

        luck_val = 60 if tutorial_mode else 50
        if isinstance(preset_sheet, dict):
            if isinstance(preset_sheet.get("vitals"), dict) and preset_sheet["vitals"].get("luck") is not None:
                luck_val = int(preset_sheet["vitals"]["luck"])
            elif preset_sheet.get("luck") is not None:
                luck_val = int(preset_sheet["luck"])

        blank_sheet = {
            "name": str(preset_sheet.get("name") or "待车卡") if isinstance(preset_sheet, dict) else "待车卡",
            "occupation": str(preset_sheet.get("occupation") or "待定") if isinstance(preset_sheet, dict) else "待定",
            "age": age,
            "era": str(preset_sheet.get("era") or init_era) if isinstance(preset_sheet, dict) else "待定",
            "residence": str(preset_sheet.get("residence") or "") if isinstance(preset_sheet, dict) else "",
            "excelFileName": "investigator.xlsx",
            "characteristics": chars,
            "vitals": {
                "hp": derived["hp_max"],
                "hpMax": derived["hp_max"],
                "mp": derived["mp_max"],
                "mpMax": derived["mp_max"],
                "san": derived["starting_san"],
                "sanMax": derived["san_max"],
                "sanStartOfDay": derived["starting_san"],
                "luck": luck_val,
                "db": derived["db"],
                "build": derived["build"],
                "mov": derived["mov"],
                "majorWound": False,
            },
            "madnessState": "清醒",
            "creditRating": int(preset_sheet.get("creditRating") or 0) if isinstance(preset_sheet, dict) else 0,
            "cash": str(preset_sheet.get("cash") or "") if isinstance(preset_sheet, dict) else "",
            "skills": skills_list,
            "backstory": (
                preset_sheet["backstory"]
                if isinstance(preset_sheet, dict) and isinstance(preset_sheet.get("backstory"), list)
                else [
                    {"label": "个人形象", "value": ""},
                    {"label": "思想信念", "value": ""},
                    {"label": "重要之人", "value": ""},
                    {"label": "意义非凡之地", "value": ""},
                    {"label": "宝贵之物", "value": ""},
                    {"label": "特质", "value": ""},
                    {"label": "伤口与疤痕", "value": ""},
                ]
            ),
            "gear": list(preset_sheet.get("gear") or []) if isinstance(preset_sheet, dict) else [],
            "stashedGear": [],
            "rulesetData": {
                "identity": dict((preset_sheet.get("rulesetData") or {}).get("identity") or {})
                if isinstance(preset_sheet, dict)
                else {},
                "extraResources": dict((preset_sheet.get("rulesetData") or {}).get("extraResources") or {})
                if isinstance(preset_sheet, dict)
                else {},
                "sections": dict((preset_sheet.get("rulesetData") or {}).get("sections") or {})
                if isinstance(preset_sheet, dict)
                else {},
                "cooldowns": {},
            },
        }
        if isinstance(manifest, dict):
            blank_sheet = apply_ruleset_sheet_overrides(blank_sheet, manifest)
            if isinstance(preset_sheet, dict):
                # Sync current MP/HP to overridden max for preset characters
                blank_sheet["vitals"]["mp"] = blank_sheet["vitals"]["mpMax"]
                blank_sheet["vitals"]["hp"] = blank_sheet["vitals"]["hpMax"]
        db.set_kv("investigator_sheet", blank_sheet)
        db.set_kv("teammates", [])
        if tutorial_mode:
            db.append_stream_entry(
                {
                    "id": f"div-tut-{uuid.uuid4().hex[:6]}",
                    "type": "system_divider",
                    "label": (
                        f"专项演练已就绪（预设角色直进） · {meta.get('title', '专项演练')}"
                        if preset_sheet
                        else f"新手引导模式已就绪 · {meta.get('title', '教学短团')}"
                    ),
                }
            )
        return meta

    def delete_campaign(self, campaign_id: str) -> bool:
        """Permanently delete a campaign folder (used to clean up cancelled unfinished prequels)."""
        import gc
        import time

        cdir = self.campaign_dir(campaign_id)
        if not cdir.exists():
            return False
        for _ in range(5):
            gc.collect()
            shutil.rmtree(cdir, ignore_errors=True)
            if not cdir.exists():
                return True
            time.sleep(0.08)
        return not cdir.exists()

    def list_campaigns(self) -> list[dict[str, Any]]:
        results: list[tuple[float, dict[str, Any]]] = []
        for child in self.campaigns_root.iterdir():
            if not child.is_dir():
                continue
            db_file = child / ".internal" / "state.db"
            if not db_file.exists():
                continue
            try:
                db = CampaignDB(child)
                meta = db.get_meta()
                results.append((db_file.stat().st_mtime, meta))
            except Exception:
                continue
        results.sort(key=lambda pair: pair[0], reverse=True)
        return [m for _, m in results]

    def get_campaign_snapshot(self, campaign_id: str) -> dict[str, Any]:
        from app.teammate_helper import normalize_teammate, recommend_teammate_count

        db = self.get_db(campaign_id)
        meta = db.ensure_legacy_act_backfilled()
        sheet = db.get_kv("investigator_sheet")
        if sheet is None:
            xlsx = self.campaign_dir(campaign_id) / "investigator.xlsx"
            if xlsx.exists():
                sheet = read_standard_excel_to_state(xlsx)
        raw_tms = db.get_kv("teammates", []) or []
        teammates = [normalize_teammate(t) for t in raw_tms if isinstance(t, dict)]
        tm_enabled = bool(meta.get("allowTeammates") or int(meta.get("teammateSlots") or 0) > 0 or teammates)
        tm_rec = (
            recommend_teammate_count(self.campaign_dir(campaign_id), meta, len(db.list_core_npcs()))
            if tm_enabled
            else None
        )
        return {
            "meta": meta,
            "investigator": sheet,
            "teammates": teammates,
            "teammateRecommendation": tm_rec,
            "teammateOocMessages": db.list_ooc_messages(80) if tm_enabled else [],
            "handouts": db.list_handouts(),
            "entries": db.list_stream_entries(),
            "notes": db.get_kv("player_notes", []),
            "mapChat": db.get_kv("map_chat", []),
            "mapBoard": db.get_map_board(),
            "madnessBout": db.get_kv("madness_bout", None),
            "characterBoard": db.get_kv("character_board", {"characters": [], "relations": []}),
            "rulesetSnapshot": db.get_kv("ruleset_snapshot", None),
        }

    def save_player_notes(self, campaign_id: str, notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Persist player highlight notes and compile them into a clean single-page Markdown file."""
        db = self.get_db(campaign_id)
        db.set_kv("player_notes", notes)

        meta = db.get_meta()
        lines = [
            f"# 调查员手记 — {meta.get('title', '未命名档案')}",
            "",
        ]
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

        notes_path = self.campaign_dir(campaign_id) / "investigator_notes.md"
        notes_path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
        return notes

    def open_bright_file(self, campaign_id: str, relative_path: str) -> str:
        """Open a player-visible file (investigator.xlsx or handouts/...) using the OS default app."""
        cdir = self.campaign_dir(campaign_id)
        target = (cdir / relative_path).resolve()
        if not str(target).startswith(str(cdir)):
            raise PermissionError("Cannot open files outside the campaign directory")
        # Never allow opening .internal/
        if ".internal" in target.parts:
            raise PermissionError("Cannot open internal vault files")
        if not target.exists():
            raise FileNotFoundError(relative_path)
        if os.name == "nt":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif platform.system() == "Darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return str(target)

    def import_campaign_directory(self, source_dir: str | Path) -> dict[str, Any]:
        """Copy an existing campaign directory (e.g. from a dev workspace) into `campaigns_root`."""
        src = Path(source_dir).expanduser().resolve()
        if not src.is_dir() or not (src / ".internal" / "state.db").exists():
            raise FileNotFoundError("指定目录不是有效的 Keeper Desk 存档（缺少 .internal/state.db）")
        cid = re.sub(r"[^a-zA-Z0-9_\-]", "", src.name) or f"camp-{uuid.uuid4().hex[:8]}"
        dst = self.campaign_dir(cid)
        if dst.resolve() == src:
            return self.get_db(cid).get_meta()
        shutil.copytree(src, dst, dirs_exist_ok=True)
        if self.skill_src.exists():
            shutil.copytree(self.skill_src, dst / ".agents", dirs_exist_ok=True)
        return self.get_db(cid).get_meta()
