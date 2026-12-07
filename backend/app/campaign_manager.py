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
        ruleset_snapshot: dict[str, Any] | None = None,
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
        tut_cfg = (manifest or {}).get("tutorial") if isinstance(manifest, dict) else {}
        if tutorial_mode and isinstance(tut_cfg, dict) and tut_cfg.get("title"):
            title = str(tut_cfg["title"])
        else:
            title = f"{preference[:16]} · 新档案" if preference.strip() else "新调查团（演化中）"
        init_era = str(tut_cfg.get("era") or "教学模式") if (tutorial_mode and isinstance(tut_cfg, dict)) else "演化中"
        init_loc = str(tut_cfg.get("location") or "待定") if (tutorial_mode and isinstance(tut_cfg, dict)) else "待定"
        meta = db.update_meta(
            {
                "id": cid,
                "title": title,
                "era": init_era,
                "location": init_loc,
                "inGameTime": "教学准备中" if tutorial_mode else "筹备中",
                "weather": "—",
                "clockMinutes": 9 * 60,
                "day": 1,
                "status": "prequel",
                "investigatorName": "待车卡",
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
            }
        )
        if isinstance(ruleset_snapshot, dict):
            db.set_kv("ruleset_snapshot", ruleset_snapshot)

        # Seed default blank investigator state
        chars = {"STR": 50, "CON": 50, "SIZ": 55, "DEX": 50, "APP": 50, "INT": 60, "POW": 50, "EDU": 60}
        derived = compute_derived_stats(chars, age=25)
        blank_sheet = {
            "name": "待车卡",
            "occupation": "待定",
            "age": 25,
            "era": "待定",
            "residence": "",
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
                "luck": 50,
                "db": derived["db"],
                "build": derived["build"],
                "mov": derived["mov"],
                "majorWound": False,
            },
            "madnessState": "清醒",
            "creditRating": 0,
            "cash": "",
            "skills": default_skills_for_chars(chars),
            "backstory": [
                {"label": "个人形象", "value": ""},
                {"label": "思想信念", "value": ""},
                {"label": "重要之人", "value": ""},
                {"label": "意义非凡之地", "value": ""},
                {"label": "宝贵之物", "value": ""},
                {"label": "特质", "value": ""},
                {"label": "伤口与疤痕", "value": ""},
            ],
            "gear": [],
            "stashedGear": [],
            "rulesetData": {
                "identity": {},
                "extraResources": {},
                "sections": {},
                "cooldowns": {},
            },
        }
        if isinstance(manifest, dict):
            from app.ruleset_manager import apply_ruleset_sheet_overrides

            blank_sheet = apply_ruleset_sheet_overrides(blank_sheet, manifest)
        db.set_kv("investigator_sheet", blank_sheet)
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
        db = self.get_db(campaign_id)
        meta = db.ensure_legacy_act_backfilled()
        sheet = db.get_kv("investigator_sheet")
        if sheet is None:
            xlsx = self.campaign_dir(campaign_id) / "investigator.xlsx"
            if xlsx.exists():
                sheet = read_standard_excel_to_state(xlsx)
        return {
            "meta": meta,
            "investigator": sheet,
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
