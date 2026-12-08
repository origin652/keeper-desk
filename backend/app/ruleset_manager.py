"""Declarative Ruleset Pack Manager for Keeper Desk.

Supports:
- Built-in locked `coc7e` core ruleset (cannot be deleted)
- User-installed external ruleset packs in `<data_dir>/rulesets/<id>/` (strictly declarative JSON + Markdown, zero code execution)
- Safe AST-whitelisted formula & condition evaluator (`safe_eval_expr`)
- Automatic local SQLite FTS5 Knowledge Base indexing & querying (`knowledge/*.md`, `knowledge/*.json`)
- Whitelisted MediaWiki API search client (`worldgen.wikiSources`) with SSRF protection & TTL cache
- Declarative bundled & remote module sources (`scenarios/`, `json_index`, `http_search`)
- Campaign ruleset snapshotting so Cloudflare R2 cloud sync carries packs across devices seamlessly
"""

from __future__ import annotations

import ast
import hashlib
import io
import ipaddress
import json
import math
import os
import re
import shutil
import socket
import sqlite3
import time
import urllib.parse
import zipfile
from pathlib import Path
from typing import Any

import httpx

BUILTIN_COC7E_ID = "coc7e"
_SAFE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{0,47}$")
_WIKI_CACHE_TTL = 1800  # 30 minutes


# ---------------------------------------------------------------------------
# Safe Declarative Formula & Condition Evaluator (Zero eval/exec)
# ---------------------------------------------------------------------------

class _AttrDict(dict):
    """Dictionary with attribute access for clean declarative expressions like `identity.race`."""

    def __getattr__(self, key: str) -> Any:
        return self.get(key, "")


def _build_eval_env(sheet: dict[str, Any] | None = None) -> dict[str, Any]:
    sheet = sheet or {}
    chars = sheet.get("characteristics") or {}
    skills_list = sheet.get("skills") or []
    skill_map: dict[str, int] = {}
    for sk in skills_list:
        if isinstance(sk, dict) and sk.get("name"):
            try:
                skill_map[str(sk["name"])] = int(sk.get("value", 0) or 0)
            except (TypeError, ValueError):
                skill_map[str(sk["name"])] = 0

    rs_data = sheet.get("rulesetData") or {}
    identity = _AttrDict(rs_data.get("identity") or {})
    extra_res = _AttrDict(rs_data.get("extraResources") or {})
    vitals = sheet.get("vitals") or {}

    env: dict[str, Any] = {
        "STR": int(chars.get("STR", 50) or 0),
        "CON": int(chars.get("CON", 50) or 0),
        "SIZ": int(chars.get("SIZ", 50) or 0),
        "DEX": int(chars.get("DEX", 50) or 0),
        "APP": int(chars.get("APP", 50) or 0),
        "INT": int(chars.get("INT", 50) or 0),
        "POW": int(chars.get("POW", 50) or 0),
        "EDU": int(chars.get("EDU", 50) or 0),
        "Luck": int(vitals.get("luck", 50) or 0),
        "LUCK": int(vitals.get("luck", 50) or 0),
        "HP": int(vitals.get("hp", 10) or 0),
        "MP": int(vitals.get("mp", 10) or 0),
        "SAN": int(vitals.get("san", 50) or 0),
        "MOV": int(vitals.get("mov", 8) or 8),
        "age": int(sheet.get("age", 25) or 25),
        "skill": skill_map,
        "identity": identity,
        "resource": extra_res,
    }
    return env


_SAFE_FUNCS: dict[str, Any] = {
    "floor": math.floor,
    "ceil": math.ceil,
    "min": min,
    "max": max,
    "abs": abs,
    "int": int,
    "round": round,
    "len": len,
}


def _eval_ast(node: ast.AST, env: dict[str, Any]) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_ast(node.body, env)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float, str, bool)) or node.value is None:
            return node.value
        raise ValueError("Unsupported constant type")
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        if node.id in ("true", "True"):
            return True
        if node.id in ("false", "False"):
            return False
        return 0
    if isinstance(node, ast.List):
        return [_eval_ast(e, env) for e in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_eval_ast(e, env) for e in node.elts)
    if isinstance(node, ast.Attribute):
        val = _eval_ast(node.value, env)
        if node.attr.startswith("_"):
            raise ValueError("Private attribute access forbidden")
        if isinstance(val, dict):
            return val.get(node.attr, "")
        raise ValueError("Attribute access only allowed on mapping objects")
    if isinstance(node, ast.Subscript):
        container = _eval_ast(node.value, env)
        key = _eval_ast(node.slice, env)
        if isinstance(container, dict):
            return container.get(key, 0)
        if isinstance(container, (list, tuple)) and isinstance(key, int):
            return container[key] if 0 <= key < len(container) else 0
        return 0
    if isinstance(node, ast.UnaryOp):
        operand = _eval_ast(node.operand, env)
        if isinstance(node.op, ast.USub):
            return -operand
        if isinstance(node.op, ast.UAdd):
            return +operand
        if isinstance(node.op, ast.Not):
            return not bool(operand)
        raise ValueError("Unsupported unary operator")
    if isinstance(node, ast.BinOp):
        left = _eval_ast(node.left, env)
        right = _eval_ast(node.right, env)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right if right else 0
        if isinstance(node.op, ast.FloorDiv):
            return left // right if right else 0
        if isinstance(node.op, ast.Mod):
            return left % right if right else 0
        raise ValueError("Unsupported binary operator")
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            result = True
            for v in node.values:
                result = _eval_ast(v, env)
                if not result:
                    return False
            return bool(result)
        if isinstance(node.op, ast.Or):
            for v in node.values:
                res = _eval_ast(v, env)
                if res:
                    return True
            return False
        raise ValueError("Unsupported boolean operator")
    if isinstance(node, ast.Compare):
        left = _eval_ast(node.left, env)
        for op, comp in zip(node.ops, node.comparators):
            right = _eval_ast(comp, env)
            ok = False
            if isinstance(op, ast.Eq):
                ok = left == right
            elif isinstance(op, ast.NotEq):
                ok = left != right
            elif isinstance(op, ast.Lt):
                ok = left < right
            elif isinstance(op, ast.LtE):
                ok = left <= right
            elif isinstance(op, ast.Gt):
                ok = left > right
            elif isinstance(op, ast.GtE):
                ok = left >= right
            elif isinstance(op, ast.In):
                ok = left in right if isinstance(right, (list, tuple, set, str, dict)) else False
            elif isinstance(op, ast.NotIn):
                ok = left not in right if isinstance(right, (list, tuple, set, str, dict)) else True
            else:
                raise ValueError("Unsupported comparison operator")
            if not ok:
                return False
            left = right
        return True
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_FUNCS:
            raise ValueError("Disallowed function call in expression")
        args = [_eval_ast(a, env) for a in node.args]
        return _SAFE_FUNCS[node.func.id](*args)
    raise ValueError(f"Unsupported expression node: {type(node).__name__}")


def safe_eval_expr(expr: str, sheet: dict[str, Any] | None = None, default: Any = 0) -> Any:
    """Safely evaluate a whitelisted ruleset formula or `when` condition."""
    text = str(expr or "").strip()
    if not text:
        return default
    try:
        tree = ast.parse(text, mode="eval")
        return _eval_ast(tree, _build_eval_env(sheet))
    except Exception:
        return default


def safe_eval_condition(when: str | None, sheet: dict[str, Any] | None = None) -> bool:
    if not when or not str(when).strip():
        return True
    return bool(safe_eval_expr(str(when), sheet, default=False))


_CHARACTERISTIC_SKILL_NAMES = {
    "str", "con", "siz", "dex", "app", "int", "pow", "edu", "luck", "san",
    "力量", "体质", "体型", "敏捷", "外貌", "智力", "灵感", "意志", "教育", "幸运", "理智",
}


def _normalize_skill_key(name: str) -> str:
    s = str(name or "").strip()
    if s.endswith("检定"):
        s = s[:-2].strip()
    return re.sub(r"\s+", "", s.replace("：", ":")).lower()


def _item_matches_rolled_skill(
    obj: dict[str, Any],
    rolled_skill_name: str,
    sheet: dict[str, Any],
    skill_field: str = "boundSkill",
) -> bool:
    norm_rolled = _normalize_skill_key(rolled_skill_name)
    if not norm_rolled or norm_rolled in _CHARACTERISTIC_SKILL_NAMES:
        return False

    explicit = obj.get(skill_field)
    if isinstance(explicit, str) and explicit.strip():
        return _normalize_skill_key(explicit) == norm_rolled
    if isinstance(explicit, list) and explicit:
        return any(isinstance(v, str) and _normalize_skill_key(v) == norm_rolled for v in explicit)

    # Backward-compatible fallback when explicit boundSkill field is absent:
    # only match real sheet skills explicitly mentioned in the item text.
    raw_skills = sheet.get("skills") or []
    sheet_skill_keys: set[str] = set()
    if isinstance(raw_skills, list):
        for s in raw_skills:
            if isinstance(s, dict) and s.get("name"):
                sheet_skill_keys.add(_normalize_skill_key(str(s["name"])))
    elif isinstance(raw_skills, dict):
        for k in raw_skills.keys():
            sheet_skill_keys.add(_normalize_skill_key(str(k)))
    if norm_rolled not in sheet_skill_keys:
        return False

    blob = _normalize_skill_key(f"{obj.get('name', '')} {obj.get('effect', '')} {obj.get('summary', '')}")
    return len(norm_rolled) >= 2 and norm_rolled in blob


def is_roll_modifier_available(
    mod: dict[str, Any] | None,
    sheet: dict[str, Any] | None,
    skill_name: str = "",
) -> bool:
    if not isinstance(mod, dict) or not isinstance(sheet, dict):
        return False
    when_expr = mod.get("when")
    if when_expr and not safe_eval_condition(str(when_expr), sheet):
        return False
    rs_data = sheet.get("rulesetData") or {}
    if not isinstance(rs_data, dict):
        rs_data = {}
    wsh = mod.get("whenSectionHas")
    if isinstance(wsh, dict):
        sec_id = str(wsh.get("sectionId") or "").strip()
        cat = str(wsh.get("category") or "").strip()
        match_skill = bool(wsh.get("matchSkill"))
        skill_field = str(wsh.get("skillField") or "boundSkill").strip() or "boundSkill"
        raw = (rs_data.get("sections") or {}).get(sec_id) if isinstance(rs_data.get("sections"), dict) else None
        if not isinstance(raw, list) or not raw:
            return False
        matched = False
        for item in raw:
            if not isinstance(item, dict):
                continue
            if cat and cat not in f"{item.get('category') or ''} {item.get('typeLabel') or ''}":
                continue
            if match_skill:
                if not skill_name:
                    continue
                if _item_matches_rolled_skill(item, skill_name, sheet, skill_field=skill_field):
                    matched = True
                    break
            else:
                matched = True
                break
        if not matched:
            return False
    cools = rs_data.get("cooldowns") or {}
    mod_id = str(mod.get("id") or "").strip()
    if isinstance(cools, dict) and mod_id and str(cools.get(mod_id) or "").strip():
        return False
    return True


def normalize_tutorial_tracks(manifest: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Normalize manifest.tutorial into a list of tutorial tracks (backward-compatible with single-tutorial manifests)."""
    if not isinstance(manifest, dict):
        return []
    tut = manifest.get("tutorial")
    if not isinstance(tut, dict) or not tut.get("enabled"):
        return []
    raw_tracks = tut.get("tracks")
    if isinstance(raw_tracks, list) and len(raw_tracks) > 0:
        out: list[dict[str, Any]] = []
        for idx, tr in enumerate(raw_tracks):
            if not isinstance(tr, dict):
                continue
            tid = str(tr.get("id") or f"track_{idx + 1}").strip()
            kind = str(tr.get("kind") or ("main" if idx == 0 else "addon")).strip()
            if kind not in {"main", "addon"}:
                kind = "addon"
            cg_mode = str(tr.get("chargenMode") or "guided").strip()
            if cg_mode not in {"guided", "preset"}:
                cg_mode = "guided"
            out.append(
                {
                    "id": tid,
                    "kind": kind,
                    "badge": str(tr.get("badge") or ("推荐首玩" if kind == "main" else "专项演练")),
                    "title": str(tr.get("title") or tut.get("title") or "新手引导短团"),
                    "summary": str(tr.get("summary") or tut.get("summary") or ""),
                    "estimatedMinutes": tr.get("estimatedMinutes") or tut.get("estimatedMinutes") or 20,
                    "era": str(tr.get("era") or tut.get("era") or "教学模式"),
                    "location": str(tr.get("location") or tut.get("location") or "教学舞台"),
                    "chargenMode": cg_mode,
                    "chargenGuideFile": str(tr.get("chargenGuideFile") or (tut.get("chargenGuideFile") if kind == "main" else "") or ""),
                    "scenarioFile": str(tr.get("scenarioFile") or (tut.get("scenarioFile") if kind == "main" else "") or ""),
                    "presetInvestigatorFile": str(tr.get("presetInvestigatorFile") or ""),
                    "hideModularComposer": bool(tr.get("hideModularComposer", False)),
                    "checkpoints": tr.get("checkpoints") if isinstance(tr.get("checkpoints"), list) else [],
                    "forceBeginnerMode": tr.get("forceBeginnerMode", tut.get("forceBeginnerMode", True)),
                    "disableSheetImport": tr.get("disableSheetImport", tut.get("disableSheetImport", True)),
                    "explainHiddenRolls": tr.get("explainHiddenRolls", tut.get("explainHiddenRolls", True)),
                }
            )
        if out:
            return out
    return [
        {
            "id": "default",
            "kind": "main",
            "badge": "推荐首玩",
            "title": str(tut.get("title") or "新手引导短团"),
            "summary": str(tut.get("summary") or ""),
            "estimatedMinutes": tut.get("estimatedMinutes") or 20,
            "era": str(tut.get("era") or "教学模式"),
            "location": str(tut.get("location") or "教学舞台"),
            "chargenMode": "guided",
            "chargenGuideFile": str(tut.get("chargenGuideFile") or ""),
            "scenarioFile": str(tut.get("scenarioFile") or ""),
            "presetInvestigatorFile": "",
            "checkpoints": tut.get("checkpoints") if isinstance(tut.get("checkpoints"), list) else [],
            "forceBeginnerMode": tut.get("forceBeginnerMode", True),
            "disableSheetImport": tut.get("disableSheetImport", True),
            "explainHiddenRolls": tut.get("explainHiddenRolls", True),
        }
    ]


def resolve_tutorial_track(manifest: dict[str, Any] | None, track_id: str = "") -> dict[str, Any] | None:
    tracks = normalize_tutorial_tracks(manifest)
    if not tracks:
        return None
    tid = (track_id or "").strip()
    if tid:
        for tr in tracks:
            if tr["id"] == tid:
                return tr
    return tracks[0]


def compute_mp_recovery_delta(
    sheet: dict[str, Any],
    manifest: dict[str, Any] | None,
    elapsed_minutes: int,
    *,
    days_crossed: int = 0,
    acc_minutes: int = 0,
) -> tuple[int, int]:
    """Compute automatic MP recovery delta and leftover minute accumulator from declarative manifest rules.

    Defaults to standard CoC 7e recovery (1 MP/hour, full after 24 hours).
    Returns (mp_delta, new_acc_minutes).
    """
    if elapsed_minutes <= 0:
        return 0, max(0, int(acc_minutes))

    vitals = sheet.get("vitals") or {}
    mp = int(vitals.get("mp", 0) or 0)
    mp_max = int(vitals.get("mpMax", 0) or 0)
    if mp_max <= 0 or mp >= mp_max:
        return 0, 0

    mech = (manifest.get("mechanics") if isinstance(manifest, dict) else None) or {}
    cfg = mech.get("mpRecovery") if isinstance(mech.get("mpRecovery"), dict) else {}

    per_hour: float = float(cfg.get("perHour", 1))
    percent_per_hour: float = float(cfg.get("percentPerHour", 0))
    per_day: float = float(cfg.get("perDay", 0))
    full_after_hours: float = float(cfg.get("fullAfterHours", 24))
    skip_if_major_wound: bool = bool(cfg.get("skipIfMajorWound", False))

    for rule in cfg.get("rules") or []:
        if not isinstance(rule, dict):
            continue
        when_expr = rule.get("when")
        if when_expr and not safe_eval_condition(str(when_expr), sheet):
            continue
        # Matched rule overrides base recovery parameters
        if "perHour" in rule:
            per_hour = float(rule["perHour"])
        elif "perDay" in rule or "percentPerHour" in rule:
            per_hour = 0.0
        percent_per_hour = float(rule.get("percentPerHour", 0))
        per_day = float(rule.get("perDay", 0))
        full_after_hours = float(rule.get("fullAfterHours", full_after_hours if per_hour > 0 else 0))
        skip_if_major_wound = bool(rule.get("skipIfMajorWound", skip_if_major_wound))
        break

    if skip_if_major_wound and vitals.get("majorWound"):
        return 0, 0

    # Full rest threshold (e.g., 8 hours continuous rest/sleep refills MP)
    if full_after_hours > 0 and elapsed_minutes >= int(full_after_hours * 60):
        return max(0, mp_max - mp), 0

    total_min = max(0, int(acc_minutes)) + int(elapsed_minutes)
    hours_gained = total_min // 60
    new_acc = total_min % 60

    delta = 0
    if per_hour > 0 and hours_gained > 0:
        delta += int(hours_gained * per_hour)
    if percent_per_hour > 0 and hours_gained > 0:
        step = max(1, int(round(mp_max * percent_per_hour / 100.0)))
        delta += step * hours_gained
    if per_day > 0 and days_crossed > 0:
        delta += int(days_crossed * per_day)

    delta = min(max(0, delta), max(0, mp_max - mp))
    if mp + delta >= mp_max:
        new_acc = 0
    return delta, new_acc


def apply_ruleset_sheet_overrides(sheet: dict[str, Any], manifest: dict[str, Any] | None) -> dict[str, Any]:
    """Apply declarative ruleset skill patches, derivedOverrides (e.g. maxMp), and extraResources."""
    if not manifest or not isinstance(sheet, dict):
        return sheet

    out = json.loads(json.dumps(sheet, ensure_ascii=False))
    sheet_cfg = manifest.get("sheet") or {}

    rs_data = out.get("rulesetData")
    if not isinstance(rs_data, dict):
        rs_data = {}
    rs_data.setdefault("identity", {})
    rs_data.setdefault("extraResources", {})
    rs_data.setdefault("sections", {})
    rs_data.setdefault("cooldowns", {})
    out["rulesetData"] = rs_data

    # 1. Skill patches (rename / add / remove)
    patches = sheet_cfg.get("skillPatches") or {}
    renames = patches.get("rename") or {}
    remove_set = set(patches.get("remove") or [])
    skills: list[dict[str, Any]] = list(out.get("skills") or [])

    if renames or remove_set:
        updated_skills: list[dict[str, Any]] = []
        for sk in skills:
            if not isinstance(sk, dict):
                continue
            name = str(sk.get("name") or "")
            if name in remove_set:
                continue
            if name in renames:
                sk = {**sk, "name": str(renames[name])}
            updated_skills.append(sk)
        skills = updated_skills

    existing_names = {str(sk.get("name") or "") for sk in skills if isinstance(sk, dict)}
    for add_spec in patches.get("add") or []:
        if not isinstance(add_spec, dict) or not add_spec.get("name"):
            continue
        if not safe_eval_condition(add_spec.get("when"), out):
            continue
        sk_name = str(add_spec["name"])
        if sk_name in existing_names:
            continue
        base_val = int(add_spec.get("base", 0) or 0)
        if add_spec.get("baseFormula"):
            base_val = max(0, min(99, int(safe_eval_expr(str(add_spec["baseFormula"]), out, default=base_val) or 0)))
        skills.append(
            {
                "name": sk_name,
                "category": str(add_spec.get("category") or "专业"),
                "base": base_val,
                "value": base_val,
                "ticked": False,
            }
        )
        existing_names.add(sk_name)
    out["skills"] = skills

    # 2. Derived overrides (e.g., maxMp, mov)
    vitals = out.get("vitals") or {}
    for ov in sheet_cfg.get("derivedOverrides") or []:
        if not isinstance(ov, dict):
            continue
        if not safe_eval_condition(ov.get("when"), out):
            continue
        target = str(ov.get("target") or "")
        formula = str(ov.get("formula") or "")
        if not target or not formula:
            continue
        val = int(safe_eval_expr(formula, out, default=0) or 0)
        if target in ("maxMp", "mpMax"):
            old_max = int(vitals.get("mpMax", 0) or 0)
            old_mp = int(vitals.get("mp", 0) or 0)
            vitals["mpMax"] = max(0, val)
            if old_mp == old_max or old_mp > vitals["mpMax"]:
                vitals["mp"] = vitals["mpMax"]
        elif target in ("maxHp", "hpMax"):
            vitals["hpMax"] = max(1, val)
            vitals["hp"] = min(int(vitals.get("hp", vitals["hpMax"])), vitals["hpMax"])
        elif target == "mov":
            vitals["mov"] = max(1, val)
    out["vitals"] = vitals

    # 3. Extra resources
    extra_res = dict(rs_data.get("extraResources") or {})
    for rspec in sheet_cfg.get("extraResources") or []:
        if not isinstance(rspec, dict) or not rspec.get("key"):
            continue
        rkey = str(rspec["key"])
        if not safe_eval_condition(rspec.get("when"), out):
            continue
        if rspec.get("formula"):
            extra_res[rkey] = int(safe_eval_expr(str(rspec["formula"]), out, default=rspec.get("default", 0)) or 0)
        elif rkey not in extra_res and "default" in rspec:
            extra_res[rkey] = rspec["default"]
    rs_data["extraResources"] = extra_res

    # 4. Initialize custom section defaults
    sections_state = dict(rs_data.get("sections") or {})
    for sec in sheet_cfg.get("customSections") or []:
        if not isinstance(sec, dict) or not sec.get("id"):
            continue
        sid = str(sec["id"])
        kind = str(sec.get("kind") or "traits")
        if sid not in sections_state:
            if kind == "status_modes":
                modes = sec.get("modes") or []
                sections_state[sid] = modes[0]["id"] if modes and isinstance(modes[0], dict) else ""
            elif kind == "key_value":
                sections_state[sid] = {}
            else:
                sections_state[sid] = []
    rs_data["sections"] = sections_state

    return out


# ---------------------------------------------------------------------------
# SSRF & External Domain Validation
# ---------------------------------------------------------------------------

def extract_public_https_domain(url: str) -> str:
    """Validate URL is public HTTPS (blocking localhost/private/link-local SSRF) and return host."""
    parsed = urllib.parse.urlparse(str(url or "").strip())
    if parsed.scheme != "https":
        raise ValueError(f"外部来源仅允许 HTTPS 协议：{url}")
    host = (parsed.hostname or "").strip().lower()
    if not host or host in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        raise ValueError(f"禁止访问本机或内网地址：{host}")
    if host.endswith(".local") or host.endswith(".internal") or host.endswith(".lan"):
        raise ValueError(f"禁止访问内网域名：{host}")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError(f"禁止访问私有/保留 IP：{host}")
    except ValueError as exc:
        if "禁止访问" in str(exc):
            raise
        # Hostname (not literal IP): optional DNS check if resolvable
        # Note: 198.18.0.0/15 (RFC 2544) is commonly used by TUN/Clash Fake-IP proxies for public domains.
        _fake_ip_net = ipaddress.ip_network("198.18.0.0/15")
        try:
            infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
            for info in infos:
                addr = info[4][0]
                ip_obj = ipaddress.ip_address(addr)
                if ip_obj.version == 4 and ip_obj in _fake_ip_net:
                    continue
                if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
                    raise ValueError(f"目标域名解析到内网地址，已拒绝：{host}")
        except socket.gaierror:
            pass
    return host


def collect_manifest_external_domains(manifest: dict[str, Any]) -> list[dict[str, str]]:
    """Collect all external domains declared in wikiSources & moduleSources.remoteSources."""
    out: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    for w in (manifest.get("worldgen") or {}).get("wikiSources") or []:
        if not isinstance(w, dict) or not w.get("apiUrl"):
            continue
        parsed = urllib.parse.urlparse(str(w["apiUrl"]))
        dom = (parsed.hostname or "").lower()
        if dom and ("wiki", dom) not in seen:
            seen.add(("wiki", dom))
            out.append(
                {
                    "kind": "wiki",
                    "id": str(w.get("id") or dom),
                    "name": str(w.get("name") or dom),
                    "domain": dom,
                    "url": str(w["apiUrl"]),
                    "disclaimer": str(w.get("disclaimer") or ""),
                }
            )

    for rs in (manifest.get("moduleSources") or {}).get("remoteSources") or []:
        if not isinstance(rs, dict):
            continue
        raw_url = str(rs.get("indexUrl") or rs.get("searchUrlTemplate") or "")
        if not raw_url:
            continue
        parsed = urllib.parse.urlparse(raw_url.replace("{query}", "test"))
        dom = (parsed.hostname or "").lower()
        if dom and ("module", dom) not in seen:
            seen.add(("module", dom))
            out.append(
                {
                    "kind": "module",
                    "id": str(rs.get("id") or dom),
                    "name": str(rs.get("name") or dom),
                    "domain": dom,
                    "url": raw_url,
                    "disclaimer": str(rs.get("disclaimer") or ""),
                }
            )

    return out


# ---------------------------------------------------------------------------
# RulesetManager
# ---------------------------------------------------------------------------

class RulesetManager:
    """Manages built-in locked `coc7e` and user-installed declarative ruleset packs."""

    def __init__(self, builtin_root: str | Path, data_dir: str | Path) -> None:
        self.builtin_root = Path(builtin_root).resolve()
        self.data_dir = Path(data_dir).resolve()
        self.user_rulesets_dir = self.data_dir / "rulesets"
        self.cache_dir = self.data_dir / ".ruleset_cache"
        self.consent_file = self.data_dir / "ruleset_consents.json"

        self.user_rulesets_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        self._wiki_cache: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}

    # --- Consent Persistence ---

    def _load_consents(self) -> dict[str, dict[str, Any]]:
        if self.consent_file.exists():
            try:
                raw = json.loads(self.consent_file.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return raw
            except Exception:
                pass
        return {}

    def _save_consents(self, data: dict[str, dict[str, Any]]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.consent_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def has_external_consent(self, ruleset_id: str, manifest: dict[str, Any] | None = None) -> bool:
        m = manifest or self.get_manifest(ruleset_id)
        if not m:
            return False
        domains = collect_manifest_external_domains(m)
        if not domains:
            return True
        consents = self._load_consents()
        entry = consents.get(ruleset_id) or {}
        approved = set(entry.get("domains") or [])
        needed = {d["domain"] for d in domains}
        return needed.issubset(approved)

    def grant_external_consent(self, ruleset_id: str) -> dict[str, Any]:
        m = self.get_manifest(ruleset_id)
        if not m:
            raise FileNotFoundError(f"Ruleset not found: {ruleset_id}")
        domains = [d["domain"] for d in collect_manifest_external_domains(m)]
        consents = self._load_consents()
        consents[ruleset_id] = {
            "domains": sorted(set(domains)),
            "consentedAt": int(time.time() * 1000),
        }
        self._save_consents(consents)
        return {"ok": True, "rulesetId": ruleset_id, "domains": sorted(set(domains))}

    def revoke_external_consent(self, ruleset_id: str) -> None:
        consents = self._load_consents()
        if ruleset_id in consents:
            consents.pop(ruleset_id, None)
            self._save_consents(consents)

    # --- Discovery & Manifest Loading ---

    def _ruleset_dir(self, ruleset_id: str) -> tuple[Path | None, bool]:
        """Return `(path, is_builtin)` for a ruleset id."""
        if ruleset_id == BUILTIN_COC7E_ID:
            p = self.builtin_root / BUILTIN_COC7E_ID
            return (p if p.is_dir() else None), True
        if not _SAFE_ID_RE.match(ruleset_id or ""):
            return None, False
        p = self.user_rulesets_dir / ruleset_id
        return (p if p.is_dir() else None), False

    def _load_manifest_from_dir(self, pack_dir: Path, *, builtin: bool) -> dict[str, Any] | None:
        mp = pack_dir / "manifest.json"
        if not mp.is_file():
            return None
        try:
            raw = json.loads(mp.read_text(encoding="utf-8"))
        except Exception:
            return None
        if not isinstance(raw, dict) or not raw.get("id"):
            return None

        m = dict(raw)
        m["id"] = str(m["id"]).strip()
        m["name"] = str(m.get("name") or m["id"])
        m["shortName"] = str(m.get("shortName") or m["name"])
        m["version"] = str(m.get("version") or "1.0.0")
        m["engine"] = str(m.get("engine") or "coc7e_d100")
        m["builtin"] = bool(builtin)
        m["locked"] = bool(builtin)

        # Merge inherited defaults from builtin coc7e when extends == "coc7e"
        if not builtin and m.get("extends") == BUILTIN_COC7E_ID:
            base = self._load_manifest_from_dir(self.builtin_root / BUILTIN_COC7E_ID, builtin=True)
            if base:
                merged_term = {**(base.get("terminology") or {}), **(m.get("terminology") or {})}
                m["terminology"] = merged_term

        ext_domains = collect_manifest_external_domains(m)
        m["externalDomains"] = ext_domains
        m["externalConsentGranted"] = self.has_external_consent(m["id"], m)
        m["hasKnowledgeBase"] = (pack_dir / str((m.get("knowledge") or {}).get("dir") or "knowledge")).is_dir()
        m["hasExcelMapping"] = bool(
            (m.get("sheetIo") or {}).get("excelMappingFile")
            and (pack_dir / str((m.get("sheetIo") or {}).get("excelMappingFile"))).is_file()
        )
        scenarios_dir = pack_dir / str((m.get("moduleSources") or {}).get("bundledScenariosDir") or "scenarios")
        m["bundledScenarioCount"] = (
            len([f for f in scenarios_dir.iterdir() if f.is_file()]) if scenarios_dir.is_dir() else 0
        )
        return m

    def list_rulesets(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        builtin_dir = self.builtin_root / BUILTIN_COC7E_ID
        if builtin_dir.is_dir():
            m = self._load_manifest_from_dir(builtin_dir, builtin=True)
            if m:
                items.append(m)

        if self.user_rulesets_dir.is_dir():
            for child in sorted(self.user_rulesets_dir.iterdir(), key=lambda p: p.name.lower()):
                if not child.is_dir() or child.name == BUILTIN_COC7E_ID:
                    continue
                m = self._load_manifest_from_dir(child, builtin=False)
                if m:
                    items.append(m)
        return items

    def get_manifest(self, ruleset_id: str, snapshot: dict[str, Any] | None = None) -> dict[str, Any] | None:
        pack_dir, is_builtin = self._ruleset_dir(ruleset_id)
        if pack_dir:
            m = self._load_manifest_from_dir(pack_dir, builtin=is_builtin)
            if m:
                return m
        # Fallback to campaign-embedded snapshot (critical for R2 cross-device sync!)
        if isinstance(snapshot, dict) and isinstance(snapshot.get("manifest"), dict):
            m = dict(snapshot["manifest"])
            m["fromCampaignSnapshot"] = True
            m["externalDomains"] = collect_manifest_external_domains(m)
            m["externalConsentGranted"] = self.has_external_consent(str(m.get("id") or ruleset_id), m)
            return m
        if ruleset_id != BUILTIN_COC7E_ID:
            return self.get_manifest(BUILTIN_COC7E_ID)
        return None

    # --- Safe Zip Import & Deletion ---

    def import_ruleset_zip(self, zip_bytes: bytes) -> dict[str, Any]:
        """Safely validate and install an external declarative ruleset pack (.zip)."""
        try:
            zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
        except zipfile.BadZipFile as exc:
            raise ValueError("上传的文件不是有效的 .zip 规则包") from exc

        with zf:
            members = [m for m in zf.infolist() if not m.is_dir()]
            if not members:
                raise ValueError("规则包压缩档为空")

            # Security: forbid executable code files & path traversal
            manifest_candidates: list[str] = []
            for info in members:
                norm = info.filename.replace("\\", "/")
                if norm.startswith("/") or ".." in norm.split("/"):
                    raise ValueError(f"检测到非法路径：{norm}")
                ext = Path(norm).suffix.lower()
                if ext in (".py", ".pyc", ".exe", ".dll", ".bat", ".cmd", ".ps1", ".sh", ".js", ".mjs", ".cjs"):
                    raise ValueError(f"安全限制：规则包仅支持纯声明式文件（JSON/Markdown/文档），禁止包含可执行脚本：{norm}")
                if Path(norm).name == "manifest.json":
                    manifest_candidates.append(norm)

            if not manifest_candidates:
                raise ValueError("规则包缺少必需的 manifest.json")

            # Pick shallowest manifest.json
            manifest_member = min(manifest_candidates, key=lambda s: s.count("/"))
            prefix = manifest_member[: -len("manifest.json")]

            try:
                raw_manifest = json.loads(zf.read(manifest_member).decode("utf-8"))
            except Exception as exc:
                raise ValueError(f"manifest.json 解析失败：{exc}") from exc

            if not isinstance(raw_manifest, dict):
                raise ValueError("manifest.json 必须是 JSON 对象")

            pack_id = str(raw_manifest.get("id") or "").strip().lower()
            if not _SAFE_ID_RE.match(pack_id):
                raise ValueError("manifest.json 的 id 仅允许小写字母、数字、下划线或连字符（最长 48 字符）")
            if pack_id == BUILTIN_COC7E_ID:
                raise ValueError("不可覆盖内置主规则包 coc7e")

            # Validate external URLs right away (SSRF guard)
            for dom_info in collect_manifest_external_domains(raw_manifest):
                extract_public_https_domain(dom_info["url"].replace("{query}", "test"))

            dest_dir = self.user_rulesets_dir / pack_id
            tmp_dir = self.user_rulesets_dir / f".importing_{pack_id}_{int(time.time())}"
            if tmp_dir.exists():
                shutil.rmtree(tmp_dir, ignore_errors=True)
            tmp_dir.mkdir(parents=True, exist_ok=True)

            try:
                for info in members:
                    norm = info.filename.replace("\\", "/")
                    if prefix and not norm.startswith(prefix):
                        continue
                    rel = norm[len(prefix):] if prefix else norm
                    if not rel or rel.endswith("/"):
                        continue
                    target = (tmp_dir / rel).resolve()
                    if not str(target).startswith(str(tmp_dir.resolve())):
                        raise ValueError(f"非法解压路径：{rel}")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(zf.read(info))

                if dest_dir.exists():
                    shutil.rmtree(dest_dir)
                shutil.move(str(tmp_dir), str(dest_dir))
            finally:
                if tmp_dir.exists():
                    shutil.rmtree(tmp_dir, ignore_errors=True)

        # Rebuild local FTS5 KB cache immediately
        self.rebuild_kb_index(pack_id)
        installed = self.get_manifest(pack_id)
        if not installed:
            raise ValueError("规则包安装后校验失败")
        return installed

    def delete_ruleset(self, ruleset_id: str) -> dict[str, Any]:
        if ruleset_id == BUILTIN_COC7E_ID:
            raise PermissionError("内置主规则 coc7e 不可删除")
        pack_dir, is_builtin = self._ruleset_dir(ruleset_id)
        if is_builtin:
            raise PermissionError("内置规则包不可删除")
        if not pack_dir or not pack_dir.exists():
            raise FileNotFoundError(f"未找到规则包：{ruleset_id}")
        shutil.rmtree(pack_dir)
        kb_db = self._kb_db_path(ruleset_id)
        if kb_db.exists():
            kb_db.unlink(missing_ok=True)
        self.revoke_external_consent(ruleset_id)
        return {"deleted": True, "id": ruleset_id}

    # --- Campaign Snapshot (for R2 Cloud Sync Portability) ---

    def build_campaign_ruleset_snapshot(self, ruleset_id: str) -> dict[str, Any]:
        """Build a compact JSON-serializable snapshot stored in campaign `kv_state['ruleset_snapshot']`."""
        pack_dir, is_builtin = self._ruleset_dir(ruleset_id)
        manifest = self.get_manifest(ruleset_id)
        if not manifest:
            manifest = self.get_manifest(BUILTIN_COC7E_ID) or {"id": BUILTIN_COC7E_ID, "name": "CoC 7e"}
            pack_dir, is_builtin = self._ruleset_dir(BUILTIN_COC7E_ID)

        prompts_text: dict[str, str] = {}
        excel_mapping: dict[str, Any] | None = None
        kb_entries: list[dict[str, str]] = []

        if pack_dir and pack_dir.is_dir():
            prompts_cfg = manifest.get("prompts") or {}
            for key in ("rules", "chargen", "worldgen", "kpNotes"):
                rel = prompts_cfg.get(key)
                if rel:
                    p = (pack_dir / str(rel)).resolve()
                    if p.is_file() and str(p).startswith(str(pack_dir.resolve())):
                        prompts_text[key] = p.read_text(encoding="utf-8", errors="replace")

            tut_cfg = manifest.get("tutorial") or {}
            for key in ("scenarioFile", "chargenGuideFile"):
                rel = tut_cfg.get(key)
                if rel:
                    p = (pack_dir / str(rel)).resolve()
                    if p.is_file() and str(p).startswith(str(pack_dir.resolve())):
                        prompts_text[f"tutorial_{key}"] = p.read_text(encoding="utf-8", errors="replace")

            tutorial_presets: dict[str, dict[str, Any]] = {}
            for tr in normalize_tutorial_tracks(manifest):
                tid = tr["id"]
                for key in ("scenarioFile", "chargenGuideFile"):
                    rel = tr.get(key)
                    if rel:
                        p = (pack_dir / str(rel)).resolve()
                        if p.is_file() and str(p).startswith(str(pack_dir.resolve())):
                            prompts_text[f"tutorial_{tid}_{key}"] = p.read_text(encoding="utf-8", errors="replace")
                preset_rel = tr.get("presetInvestigatorFile")
                if preset_rel:
                    pp = (pack_dir / str(preset_rel)).resolve()
                    if pp.is_file() and str(pp).startswith(str(pack_dir.resolve())):
                        try:
                            parsed_preset = json.loads(pp.read_text(encoding="utf-8"))
                            if isinstance(parsed_preset, dict):
                                tutorial_presets[tid] = parsed_preset
                        except Exception:
                            pass

            # Excel mapping if present
            map_rel = (manifest.get("sheetIo") or {}).get("excelMappingFile")
            if map_rel:
                mp = (pack_dir / str(map_rel)).resolve()
                if mp.is_file() and str(mp).startswith(str(pack_dir.resolve())):
                    try:
                        excel_mapping = json.loads(mp.read_text(encoding="utf-8"))
                    except Exception:
                        excel_mapping = None

            # Compact knowledge entries (only for non-builtin external packs, capped at 500 KB)
            if not is_builtin:
                entries = self._extract_kb_entries_from_dir(pack_dir, manifest)
                total_chars = 0
                for ent in entries:
                    sz = len(ent.get("content", "")) + len(ent.get("title", ""))
                    if total_chars + sz > 450_000:
                        break
                    kb_entries.append(ent)
                    total_chars += sz

        return {
            "rulesetId": manifest["id"],
            "version": manifest.get("version", "1.0.0"),
            "manifest": manifest,
            "prompts": prompts_text,
            "excelMapping": excel_mapping,
            "kbEntries": kb_entries,
            "tutorialPresets": tutorial_presets if pack_dir and pack_dir.is_dir() else {},
        }

    def get_excel_mapping(self, ruleset_id: str, snapshot: dict[str, Any] | None = None) -> dict[str, Any] | None:
        pack_dir, _ = self._ruleset_dir(ruleset_id)
        manifest = self.get_manifest(ruleset_id, snapshot=snapshot)
        if pack_dir and manifest:
            map_rel = (manifest.get("sheetIo") or {}).get("excelMappingFile")
            if map_rel:
                mp = (pack_dir / str(map_rel)).resolve()
                if mp.is_file() and str(mp).startswith(str(pack_dir.resolve())):
                    try:
                        return json.loads(mp.read_text(encoding="utf-8"))
                    except Exception:
                        pass
        if isinstance(snapshot, dict) and isinstance(snapshot.get("excelMapping"), dict):
            return snapshot["excelMapping"]
        return None

    # --- Knowledge Base (SQLite FTS5) ---

    def _kb_db_path(self, ruleset_id: str) -> Path:
        return self.cache_dir / f"{ruleset_id}_kb.sqlite"

    def _extract_kb_entries_from_dir(self, pack_dir: Path, manifest: dict[str, Any]) -> list[dict[str, str]]:
        kb_rel = str((manifest.get("knowledge") or {}).get("dir") or "knowledge")
        kb_dir = (pack_dir / kb_rel).resolve()
        if not kb_dir.is_dir() or not str(kb_dir).startswith(str(pack_dir.resolve())):
            return []

        entries: list[dict[str, str]] = []
        for fp in sorted(kb_dir.rglob("*")):
            if not fp.is_file():
                continue
            ext = fp.suffix.lower()
            default_cat = fp.stem.lower()
            if ext in (".md", ".txt"):
                raw = fp.read_text(encoding="utf-8", errors="replace")
                # Split Markdown by # / ## / ### headings for crisp FTS hits
                chunks = re.split(r"(?m)^(?=#{1,3}\s+)", raw)
                for chunk in chunks:
                    c = chunk.strip()
                    if not c:
                        continue
                    lines = c.splitlines()
                    if lines[0].startswith("#"):
                        title = lines[0].lstrip("#").strip()
                        body = "\n".join(lines[1:]).strip()
                        # Skip bare document-title stubs (e.g. "# Title" immediately followed by "## Section")
                        if not body:
                            continue
                    else:
                        title = fp.stem
                        body = c
                    entries.append(
                        {
                            "category": default_cat,
                            "title": title[:160],
                            "tags": fp.stem,
                            "content": body,
                            "source": fp.name,
                        }
                    )
            elif ext == ".json":
                try:
                    data = json.loads(fp.read_text(encoding="utf-8"))
                except Exception:
                    continue
                records: list[Any] = []
                if isinstance(data, list):
                    records = data
                elif isinstance(data, dict):
                    if isinstance(data.get("entries"), list):
                        records = data["entries"]
                    else:
                        for k, v in data.items():
                            if isinstance(v, dict):
                                records.append({"title": k, **v})
                            else:
                                records.append({"title": k, "content": str(v)})
                for rec in records:
                    if not isinstance(rec, dict):
                        continue
                    title = str(rec.get("title") or rec.get("name") or rec.get("id") or fp.stem)
                    cat = str(rec.get("category") or default_cat)
                    tags = rec.get("tags")
                    tag_str = ", ".join(str(t) for t in tags) if isinstance(tags, list) else str(tags or "")
                    # Format readable content block
                    if rec.get("content"):
                        body = str(rec["content"])
                    else:
                        parts = [f"{k}: {v}" for k, v in rec.items() if v not in (None, "", [])]
                        body = "\n".join(parts)
                    entries.append(
                        {
                            "category": cat,
                            "title": title[:160],
                            "tags": tag_str,
                            "content": body,
                            "source": fp.name,
                        }
                    )
        return entries

    def _compute_kb_fingerprint(self, pack_dir: Path, manifest: dict[str, Any]) -> str:
        kb_rel = str((manifest.get("knowledge") or {}).get("dir") or "knowledge")
        kb_dir = (pack_dir / kb_rel).resolve()
        h = hashlib.sha256()
        h.update(b"kb_parser_v2\n")
        if kb_dir.is_dir():
            for fp in sorted(kb_dir.rglob("*")):
                if fp.is_file():
                    st = fp.stat()
                    h.update(f"{fp.relative_to(kb_dir)}:{st.st_mtime_ns}:{st.st_size}\n".encode("utf-8"))
        return h.hexdigest()

    def rebuild_kb_index(self, ruleset_id: str) -> int:
        pack_dir, is_builtin = self._ruleset_dir(ruleset_id)
        if not pack_dir:
            return 0
        manifest = self._load_manifest_from_dir(pack_dir, builtin=is_builtin)
        if not manifest:
            return 0
        entries = self._extract_kb_entries_from_dir(pack_dir, manifest)
        fp_hash = self._compute_kb_fingerprint(pack_dir, manifest)

        db_path = self._kb_db_path(ruleset_id)
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("DROP TABLE IF EXISTS kb_meta")
            conn.execute("DROP TABLE IF EXISTS kb_entries")
            conn.execute("CREATE TABLE kb_meta (key TEXT PRIMARY KEY, value TEXT)")
            conn.execute(
                """
                CREATE VIRTUAL TABLE kb_entries USING fts5(
                    category, title, tags, content, source,
                    tokenize = 'unicode61'
                )
                """
            )
            conn.execute("INSERT INTO kb_meta (key, value) VALUES ('fingerprint', ?)", (fp_hash,))
            for ent in entries:
                conn.execute(
                    "INSERT INTO kb_entries (category, title, tags, content, source) VALUES (?, ?, ?, ?, ?)",
                    (ent["category"], ent["title"], ent["tags"], ent["content"], ent["source"]),
                )
            conn.commit()
            return len(entries)
        finally:
            conn.close()

    def _ensure_kb_fresh(self, ruleset_id: str) -> Path | None:
        pack_dir, is_builtin = self._ruleset_dir(ruleset_id)
        if not pack_dir:
            return None
        manifest = self._load_manifest_from_dir(pack_dir, builtin=is_builtin)
        if not manifest:
            return None
        fp_hash = self._compute_kb_fingerprint(pack_dir, manifest)
        db_path = self._kb_db_path(ruleset_id)
        if db_path.exists():
            try:
                conn = sqlite3.connect(db_path)
                try:
                    row = conn.execute("SELECT value FROM kb_meta WHERE key = 'fingerprint'").fetchone()
                    if row and row[0] == fp_hash:
                        return db_path
                finally:
                    conn.close()
            except Exception:
                pass
        self.rebuild_kb_index(ruleset_id)
        return db_path if db_path.exists() else None

    def query_kb(
        self,
        ruleset_id: str,
        query: str = "",
        *,
        category: str = "",
        limit: int = 8,
        snapshot: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Search a ruleset's local SQLite FTS5 knowledge base (with substring & snapshot fallback)."""
        limit = max(1, min(30, int(limit or 8)))
        q = str(query or "").strip()
        cat = str(category or "").strip().lower()

        db_path = self._ensure_kb_fresh(ruleset_id)
        if db_path and db_path.exists():
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            try:
                rows: list[sqlite3.Row] = []
                if q:
                    # Try FTS5 match first (token-safe)
                    tokens = [re.sub(r'["\'*^():]', "", t) for t in re.split(r"\s+", q) if t.strip()]
                    fts_query = " OR ".join(f'"{t}"' for t in tokens if t)
                    if fts_query:
                        try:
                            if cat:
                                rows = conn.execute(
                                    "SELECT category, title, tags, content, source FROM kb_entries "
                                    "WHERE kb_entries MATCH ? AND lower(category) = ? ORDER BY rank LIMIT ?",
                                    (fts_query, cat, limit),
                                ).fetchall()
                            else:
                                rows = conn.execute(
                                    "SELECT category, title, tags, content, source FROM kb_entries "
                                    "WHERE kb_entries MATCH ? ORDER BY rank LIMIT ?",
                                    (fts_query, limit),
                                ).fetchall()
                        except Exception:
                            rows = []
                    # CJK substring fallback when unicode61 tokenizing misses substrings
                    if not rows:
                        like_q = f"%{q}%"
                        if cat:
                            rows = conn.execute(
                                "SELECT category, title, tags, content, source FROM kb_entries "
                                "WHERE lower(category) = ? AND (title LIKE ? OR content LIKE ? OR tags LIKE ?) LIMIT ?",
                                (cat, like_q, like_q, like_q, limit),
                            ).fetchall()
                        else:
                            rows = conn.execute(
                                "SELECT category, title, tags, content, source FROM kb_entries "
                                "WHERE title LIKE ? OR content LIKE ? OR tags LIKE ? LIMIT ?",
                                (like_q, like_q, like_q, limit),
                            ).fetchall()
                else:
                    if cat:
                        rows = conn.execute(
                            "SELECT category, title, tags, content, source FROM kb_entries "
                            "WHERE lower(category) = ? LIMIT ?",
                            (cat, limit),
                        ).fetchall()
                    else:
                        rows = conn.execute(
                            "SELECT category, title, tags, content, source FROM kb_entries LIMIT ?",
                            (limit,),
                        ).fetchall()
                return [
                    {
                        "category": str(r["category"]),
                        "title": str(r["title"]),
                        "tags": str(r["tags"]),
                        "content": str(r["content"]),
                        "source": str(r["source"]),
                    }
                    for r in rows
                ]
            finally:
                conn.close()

        # Fallback: search embedded campaign snapshot kbEntries (cross-device R2 sync!)
        if isinstance(snapshot, dict) and isinstance(snapshot.get("kbEntries"), list):
            ql = q.lower()
            matched: list[dict[str, Any]] = []
            for ent in snapshot["kbEntries"]:
                if not isinstance(ent, dict):
                    continue
                if cat and str(ent.get("category") or "").lower() != cat:
                    continue
                if ql:
                    hay = f"{ent.get('title', '')} {ent.get('tags', '')} {ent.get('content', '')}".lower()
                    if ql not in hay:
                        continue
                matched.append(
                    {
                        "category": str(ent.get("category") or ""),
                        "title": str(ent.get("title") or ""),
                        "tags": str(ent.get("tags") or ""),
                        "content": str(ent.get("content") or ""),
                        "source": str(ent.get("source") or ""),
                    }
                )
                if len(matched) >= limit:
                    break
            return matched

        return []

    # --- External MediaWiki Search (Whitelisted + SSRF-safe + Cached) ---

    async def search_wiki(
        self,
        ruleset_id: str,
        source_id: str,
        query: str,
        *,
        limit: int = 3,
        proxy_url: str | None = None,
        snapshot: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Search a ruleset's whitelisted MediaWiki source cleanly and safely."""
        manifest = self.get_manifest(ruleset_id, snapshot=snapshot)
        if not manifest:
            return {"ok": False, "error": f"Ruleset not found: {ruleset_id}", "results": []}

        wiki_sources = (manifest.get("worldgen") or {}).get("wikiSources") or []
        src = next((w for w in wiki_sources if isinstance(w, dict) and w.get("id") == source_id), None)
        if not src:
            return {"ok": False, "error": f"未在规则包白名单中找到 Wiki 来源：{source_id}", "results": []}

        if not self.has_external_consent(ruleset_id, manifest):
            return {
                "ok": False,
                "error": "用户尚未同意该规则包访问外部 Wiki 域名，已自动降级为本地知识库。",
                "results": [],
            }

        api_url = str(src.get("apiUrl") or "").strip()
        try:
            extract_public_https_domain(api_url)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "results": []}

        q = str(query or "").strip()
        if not q:
            return {"ok": True, "source": src.get("name", source_id), "results": []}

        cache_key = (f"{ruleset_id}:{source_id}", q.lower())
        cached = self._wiki_cache.get(cache_key)
        if cached and (time.time() - cached[0]) < _WIKI_CACHE_TTL:
            return {"ok": True, "source": src.get("name", source_id), "cached": True, "results": cached[1][:limit]}

        client_kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(12.0, connect=6.0),
            "follow_redirects": True,
            "trust_env": False,
            "headers": {
                "User-Agent": "KeeperDesk-RulesetWikiClient/1.2 (+https://github.com/origin652/keeper-desk)",
                "Accept": "application/json",
            },
        }
        if proxy_url:
            client_kwargs["proxy"] = proxy_url

        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                s_res = await client.get(
                    api_url,
                    params={
                        "action": "query",
                        "list": "search",
                        "srsearch": q,
                        "srlimit": max(1, min(5, limit)),
                        "format": "json",
                        "utf8": "1",
                    },
                )
                s_res.raise_for_status()
                s_data = s_res.json()
                hits = (s_data.get("query") or {}).get("search") or []
                if not hits:
                    self._wiki_cache[cache_key] = (time.time(), [])
                    return {"ok": True, "source": src.get("name", source_id), "results": []}

                titles = "|".join(str(h.get("title") or "") for h in hits if h.get("title"))
                extracts_by_title: dict[str, str] = {}
                if titles:
                    e_res = await client.get(
                        api_url,
                        params={
                            "action": "query",
                            "prop": "extracts",
                            "exintro": "1",
                            "explaintext": "1",
                            "exchars": "1200",
                            "redirects": "1",
                            "titles": titles,
                            "format": "json",
                            "utf8": "1",
                        },
                    )
                    if e_res.status_code == 200:
                        pages = ((e_res.json().get("query") or {}).get("pages") or {}).values()
                        for p in pages:
                            if isinstance(p, dict) and p.get("title") and p.get("extract"):
                                extracts_by_title[str(p["title"])] = str(p["extract"]).strip()

                results: list[dict[str, Any]] = []
                base_site = api_url.split("/api.php")[0]
                for h in hits[:limit]:
                    t = str(h.get("title") or "")
                    snippet = re.sub(r"<[^>]+>", "", str(h.get("snippet") or "")).strip()
                    results.append(
                        {
                            "title": t,
                            "snippet": snippet,
                            "extract": extracts_by_title.get(t, snippet),
                            "url": f"{base_site}/wiki/{urllib.parse.quote(t.replace(' ', '_'))}",
                        }
                    )
                self._wiki_cache[cache_key] = (time.time(), results)
                return {"ok": True, "source": src.get("name", source_id), "results": results}
        except Exception as exc:
            return {
                "ok": False,
                "source": src.get("name", source_id),
                "error": f"外部 Wiki 请求失败（已自动降级）：{exc}",
                "results": [],
            }

    # --- Declarative Bundled & Remote Module Sources ---

    def list_bundled_scenarios(self, ruleset_id: str) -> list[dict[str, Any]]:
        pack_dir, is_builtin = self._ruleset_dir(ruleset_id)
        if not pack_dir:
            return []
        manifest = self._load_manifest_from_dir(pack_dir, builtin=is_builtin)
        if not manifest:
            return []
        rel_dir = str((manifest.get("moduleSources") or {}).get("bundledScenariosDir") or "scenarios")
        sdir = (pack_dir / rel_dir).resolve()
        if not sdir.is_dir() or not str(sdir).startswith(str(pack_dir.resolve())):
            return []

        items: list[dict[str, Any]] = []
        for fp in sorted(sdir.iterdir(), key=lambda p: p.name.lower()):
            if not fp.is_file():
                continue
            preview = ""
            if fp.suffix.lower() in (".md", ".txt"):
                txt = fp.read_text(encoding="utf-8", errors="replace").strip()
                preview = txt[:220].replace("\n", " ")
            items.append(
                {
                    "fileName": fp.name,
                    "title": fp.stem,
                    "sizeBytes": fp.stat().st_size,
                    "preview": preview,
                }
            )
        return items

    def read_bundled_scenario(self, ruleset_id: str, file_name: str) -> tuple[str, bytes]:
        pack_dir, is_builtin = self._ruleset_dir(ruleset_id)
        if not pack_dir:
            raise FileNotFoundError(f"Ruleset not found: {ruleset_id}")
        manifest = self._load_manifest_from_dir(pack_dir, builtin=is_builtin) or {}
        rel_dir = str((manifest.get("moduleSources") or {}).get("bundledScenariosDir") or "scenarios")
        sdir = (pack_dir / rel_dir).resolve()
        target = (sdir / Path(file_name).name).resolve()
        if not target.is_file() or not str(target).startswith(str(sdir)):
            raise FileNotFoundError(f"Scenario not found: {file_name}")
        return target.name, target.read_bytes()

    @staticmethod
    def _extract_dotted(obj: Any, path: str) -> Any:
        if not path:
            return obj
        cur = obj
        for seg in path.split("."):
            if isinstance(cur, dict):
                cur = cur.get(seg)
            else:
                return None
        return cur

    async def search_remote_module_source(
        self,
        ruleset_id: str,
        source_id: str,
        query: str = "",
        *,
        proxy_url: str | None = None,
    ) -> dict[str, Any]:
        """Query a ruleset's declarative `json_index` or `http_search` remote module source."""
        manifest = self.get_manifest(ruleset_id)
        if not manifest:
            raise FileNotFoundError(f"Ruleset not found: {ruleset_id}")
        sources = (manifest.get("moduleSources") or {}).get("remoteSources") or []
        src = next((s for s in sources if isinstance(s, dict) and s.get("id") == source_id), None)
        if not src:
            raise FileNotFoundError(f"未找到规则包模组源：{source_id}")
        if not self.has_external_consent(ruleset_id, manifest):
            raise PermissionError("请先在规则包管理中同意该规则包访问外部来源域名")

        stype = str(src.get("type") or "json_index")
        if stype == "json_index":
            url = str(src.get("indexUrl") or "")
        elif stype == "http_search":
            tmpl = str(src.get("searchUrlTemplate") or "")
            url = tmpl.replace("{query}", urllib.parse.quote(query.strip()))
        else:
            raise ValueError(f"不支持的远端模组源类型：{stype}")

        extract_public_https_domain(url)
        kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(15.0, connect=8.0),
            "follow_redirects": True,
            "trust_env": False,
        }
        if proxy_url:
            kwargs["proxy"] = proxy_url

        async with httpx.AsyncClient(**kwargs) as client:
            res = await client.get(url)
            res.raise_for_status()
            payload = res.json()

        raw_items = self._extract_dotted(payload, str(src.get("resultPath") or ""))
        if isinstance(raw_items, dict):
            raw_items = raw_items.get("items") or raw_items.get("modules") or []
        if not isinstance(raw_items, list):
            raw_items = []

        fmap = src.get("fields") or {}
        ql = query.strip().lower()
        out: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_items):
            if not isinstance(item, dict):
                continue
            title = str(self._extract_dotted(item, str(fmap.get("title") or "title")) or f"模组 #{idx + 1}")
            summary = str(self._extract_dotted(item, str(fmap.get("summary") or "summary")) or "")
            era = str(self._extract_dotted(item, str(fmap.get("era") or "era")) or "")
            dl = str(self._extract_dotted(item, str(fmap.get("downloadUrl") or "downloadUrl")) or "")
            tags = self._extract_dotted(item, str(fmap.get("tags") or "tags")) or []
            if stype == "json_index" and ql:
                hay = f"{title} {summary} {era} {tags}".lower()
                if ql not in hay:
                    continue
            out.append(
                {
                    "id": str(self._extract_dotted(item, str(fmap.get("id") or "id")) or f"{source_id}-{idx}"),
                    "title": title,
                    "summary": summary,
                    "era": era,
                    "tags": tags if isinstance(tags, list) else [str(tags)],
                    "downloadUrl": dl,
                    "downloadMode": str(src.get("downloadMode") or "direct_or_popup"),
                }
            )
        return {"ok": True, "source": src.get("name", source_id), "items": out[:40]}

    # --- Prompt Overlay Compilation ---

    def compile_prompt_overlay(
        self,
        ruleset_id: str,
        *,
        snapshot: dict[str, Any] | None = None,
        era_id: str = "",
        tutorial_mode: bool = False,
        tutorial_track_id: str = "",
        phase: str = "play",  # "prequel" | "chargen" | "play"
    ) -> str:
        """Assemble declarative ruleset prompt instructions for prequel, chargen, or active play."""
        manifest = self.get_manifest(ruleset_id, snapshot=snapshot)
        if not manifest:
            return ""

        pack_dir, _ = self._ruleset_dir(ruleset_id)
        snap_prompts = (snapshot or {}).get("prompts") if isinstance(snapshot, dict) else {}

        def _read_prompt(key: str, rel_path: str | None) -> str:
            if pack_dir and rel_path:
                p = (pack_dir / rel_path).resolve()
                if p.is_file() and str(p).startswith(str(pack_dir.resolve())):
                    return p.read_text(encoding="utf-8", errors="replace").strip()
            if isinstance(snap_prompts, dict) and snap_prompts.get(key):
                return str(snap_prompts[key]).strip()
            return ""

        parts: list[str] = []
        is_extension = manifest.get("id") != BUILTIN_COC7E_ID

        if is_extension:
            parts.append(
                f"## 当前启用的扩展规则包：{manifest.get('name')} (`{manifest.get('id')}` v{manifest.get('version')})\n"
                "- **覆写优先级**：凡与标准 CoC 7e 规则冲突之处，**一律以本扩展规则包为准**；未提及部分沿用 CoC 7e 基础规则。\n"
                "- 更新角色卡扩展字段（身份/血脉、特质/天赋、已记忆法术/能力、姿态状态、冷却等）时，调用 MCP 工具 `update_investigator_ruleset_data`。"
            )

            prompts_cfg = manifest.get("prompts") or {}
            rules_md = _read_prompt("rules", prompts_cfg.get("rules"))
            if rules_md:
                parts.append(f"### 扩展核心规则\n{rules_md}")

            if phase == "chargen":
                cg_md = _read_prompt("chargen", prompts_cfg.get("chargen"))
                if cg_md:
                    parts.append(f"### 扩展车卡指引\n{cg_md}")
            elif phase == "prequel":
                wg_md = _read_prompt("worldgen", prompts_cfg.get("worldgen"))
                if wg_md:
                    parts.append(f"### 扩展世界观与前传演化铁律\n{wg_md}")
            else:
                kp_md = _read_prompt("kpNotes", prompts_cfg.get("kpNotes"))
                if kp_md:
                    parts.append(f"### 扩展 KP 带团提醒\n{kp_md}")

        # Era profile overlay
        worldgen = manifest.get("worldgen") or {}
        eras = worldgen.get("eras") or []
        chosen_era = next((e for e in eras if isinstance(e, dict) and e.get("id") == era_id), None)
        if chosen_era:
            era_lines = [
                f"### 选定时代背景：{chosen_era.get('name')}",
                f"- 时代简介：{chosen_era.get('summary', '')}",
            ]
            if chosen_era.get("techLevel"):
                era_lines.append(f"- 科技与魔法水平：{chosen_era['techLevel']}")
            if chosen_era.get("namingStyle"):
                era_lines.append(f"- 命名与行文风格：{chosen_era['namingStyle']}")
            if chosen_era.get("forbiddenConcepts"):
                era_lines.append(
                    "- 绝对禁止出现的元素：" + "、".join(str(x) for x in chosen_era["forbiddenConcepts"])
                )
            if chosen_era.get("promptAddon"):
                era_lines.append(str(chosen_era["promptAddon"]))
            parts.append("\n".join(era_lines))

        # Real event adaptation rule (for prequel)
        if phase == "prequel":
            rem = str(worldgen.get("realEventMode") or "direct")
            if rem == "adapt_to_setting":
                adapt_txt = str(
                    worldgen.get("realEventAdaptPrompt")
                    or "请以搜集到的现实历史/奇闻作为悬疑因果骨架，但必须彻底改写转译为当前规则包与所选时代背景下的本土事件，绝不可残留现实地球国家、现代兵器或违和名词。"
                )
                parts.append(f"### 现实事件灵感转译规则（adapt_to_setting）\n{adapt_txt}")
            elif rem == "disabled":
                parts.append("### 世界观纯架空模式\n本规则包不检索现实地球历史事件，请完全基于本规则包世界观与知识库/Wiki 创作原创悬疑事件。")

        # Knowledge base TOC & Wiki source hints
        kb_cfg = manifest.get("knowledge") or {}
        if manifest.get("hasKnowledgeBase") or ((snapshot or {}).get("kbEntries")):
            cats = kb_cfg.get("categories") or []
            cat_str = "、".join(f"`{c.get('id')}`({c.get('label', c.get('id'))})" for c in cats if isinstance(c, dict))
            parts.append(
                "### 可用本地规则知识库（MCP 工具：`query_ruleset_kb`）\n"
                f"- 遇到具体种族、职业、魔法组件、怪物数值或背景细节不确定时，请主动调用 `query_ruleset_kb(query, category)` 精确查询，禁止凭记忆瞎编数值。"
                + (f"\n- 知识库分类：{cat_str}" if cat_str else "")
            )

        wiki_sources = worldgen.get("wikiSources") or []
        if wiki_sources and self.has_external_consent(manifest["id"], manifest):
            allowed_wikis = [
                w
                for w in wiki_sources
                if isinstance(w, dict)
                and (phase == "prequel" or str(w.get("usage") or "prequel_and_kp") == "prequel_and_kp")
            ]
            if allowed_wikis:
                w_lines = [
                    f"- `source_id=\"{w['id']}\"`（{w.get('name', w['id'])}）：{w.get('description', '')}"
                    for w in allowed_wikis
                ]
                parts.append(
                    "### 可用外部 Wiki 考据接口（MCP 工具：`search_ruleset_wiki`）\n"
                    "- 需要考据地名、历史事件、经典角色或生物设定时，可按需调用 `search_ruleset_wiki(source_id, query)`（若网络失败会自动降级，无需中断）：\n"
                    + "\n".join(w_lines)
                )

        # Tutorial mode overlay (strictly one-time explanation per rule concept + full coverage!)
        if tutorial_mode:
            track = resolve_tutorial_track(manifest, tutorial_track_id) or {}
            tid = str(track.get("id") or "default")
            cg_mode = str(track.get("chargenMode") or "guided")
            tut_cg = _read_prompt(f"tutorial_{tid}_chargenGuideFile", track.get("chargenGuideFile")) or _read_prompt(
                "tutorial_chargenGuideFile", (manifest.get("tutorial") or {}).get("chargenGuideFile")
            )
            tut_sc = _read_prompt(f"tutorial_{tid}_scenarioFile", track.get("scenarioFile")) or _read_prompt(
                "tutorial_scenarioFile", (manifest.get("tutorial") or {}).get("scenarioFile")
            )
            if cg_mode == "preset":
                tut_block = [
                    f"## 🎓 进阶专项教学演练（{track.get('title', '专项演练')}）",
                    "- 本局为 **固定专项教学短演练 + 强制新手友好模式**，已预置好教学角色卡并直接进入实战，**无需重新车卡**。",
                    "- **核心教学纪律（极其重要）**：",
                    "  1. **每个规则概念只详细解释一次**，讲透后后续不再重复唠叨。",
                    "  2. 严格按本专项演练剧本的关卡清单逐步带玩家实操演练，确保结团前覆盖全部目标知识点，切勿草草结束。",
                    "  3. 如需调用暗骰（`roll_hidden_check`），首次触发时系统会自动弹出一次性暗骰原理教学卡片；KP 仍须严守暗仓机密。",
                ]
            else:
                tut_block = [
                    f"## 🎓 强制新手教学引导模式（{track.get('title', 'Tutorial Mode')}）",
                    "- 本局为 **固定教学短模组 + 强制新手友好模式**，已禁止上传外部车卡表。",
                    "- **核心教学纪律（极其重要）**：",
                    "  1. **每个规则概念只详细解释一次**，不要在后续重复唠叨同一个概念。",
                    "  2. **第一次触发技能检定时，务必专门解释清楚**：为什么这次行动会触发检定（存在不确定性/压力/失败后果，日常稳妥事不掷骰），以及**常见会触发检定的典型场合**（搜查线索、听声辨位、说服套话、专业修理/救治、危急闪避等），并简要说明常规/困难/极难门槛。",
                    "  3. 车卡阶段必须**逐项解释每个核心属性与衍生数值的用处**，分步推进，不一次性倾倒大段表格。",
                    "  4. 教学短模组中覆盖面要全：在结团前必须自然覆盖本规则包的核心机制（常规/困难检定、奖惩骰、孤注一掷与烧幸运、对抗、至少一次暗骰、理智检定、低风险冲突应对，以及本规则包的特色机制），切勿什么都没讲完就草草结束。",
                    "  5. 暗骰（`roll_hidden_check`）首次触发时，系统会自动给玩家弹出一次性暗骰原理教学卡片；KP 仍须严守暗仓机密，绝不向玩家透露暗骰点数或幕后底牌。",
                ]
                if phase == "chargen" and tut_cg:
                    tut_block.append(f"\n### 本规则包教学车卡教案\n{tut_cg}")
            if tut_sc:
                tut_block.append(f"\n### 本次固定教学剧本\n{tut_sc}")
            parts.append("\n".join(tut_block))

        return "\n\n".join(p for p in parts if p.strip())
