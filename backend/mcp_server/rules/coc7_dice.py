"""Official Call of Cthulhu 7th Edition dice rolling and check resolution."""

from __future__ import annotations

import json
import re
import secrets
from pathlib import Path
from typing import Any, Literal

Difficulty = Literal["regular", "hard", "extreme"]
Outcome = Literal["critical", "extreme", "hard", "regular", "fail", "fumble"]

_RNG = secrets.SystemRandom()
_TABLES_CACHE: dict[str, Any] | None = None

OUTCOME_RANK: dict[Outcome, int] = {
    "fumble": -1,
    "fail": 0,
    "regular": 1,
    "hard": 2,
    "extreme": 3,
    "critical": 4,
}

DIFFICULTY_RANK: dict[Difficulty, int] = {
    "regular": 1,
    "hard": 2,
    "extreme": 3,
}


def load_tables() -> dict[str, Any]:
    global _TABLES_CACHE
    if _TABLES_CACHE is None:
        path = Path(__file__).parent / "coc7_tables.json"
        _TABLES_CACHE = json.loads(path.read_text(encoding="utf-8"))
    return _TABLES_CACHE


def get_threshold(skill_value: int, difficulty: Difficulty) -> int:
    if difficulty == "extreme":
        return skill_value // 5
    if difficulty == "hard":
        return skill_value // 2
    return skill_value


def is_fumble(rolled: int, skill_value: int) -> bool:
    """Official CoC 7e standard fumble rule."""
    return (skill_value < 50 and rolled >= 96) or (skill_value >= 50 and rolled == 100)


def raw_success_level(rolled: int, skill_value: int) -> Outcome:
    """Unfiltered success tier achieved by a d100 roll against skill_value."""
    if rolled == 1:
        return "critical"
    if is_fumble(rolled, skill_value):
        return "fumble"
    if rolled <= skill_value // 5:
        return "extreme"
    if rolled <= skill_value // 2:
        return "hard"
    if rolled <= skill_value:
        return "regular"
    return "fail"


def evaluate_roll(
    rolled: int,
    skill_value: int,
    difficulty: Difficulty = "regular",
) -> Outcome:
    achieved = raw_success_level(rolled, skill_value)
    if achieved == "fumble":
        return "fumble"
    if OUTCOME_RANK[achieved] < DIFFICULTY_RANK[difficulty]:
        return "fail"
    return achieved


def roll_d100(bonus_penalty: int = 0) -> dict[str, Any]:
    """Roll CoC 7e d100 with optional bonus (>0) or penalty (<0) tens dice."""
    bp = max(-2, min(2, int(bonus_penalty)))
    units = _RNG.randint(0, 9)
    tens_candidates = [_RNG.randint(0, 9) * 10 for _ in range(1 + abs(bp))]

    def combine(tens: int) -> int:
        return 100 if (tens == 0 and units == 0) else tens + units

    totals = [combine(t) for t in tens_candidates]
    if bp > 0:
        chosen_idx = totals.index(min(totals))
    elif bp < 0:
        chosen_idx = totals.index(max(totals))
    else:
        chosen_idx = 0

    return {
        "rolled": totals[chosen_idx],
        "units": units,
        "tens_candidates": tens_candidates,
        "chosen_tens": tens_candidates[chosen_idx],
        "bonus_penalty": bp,
    }


def calculate_luck_cost(
    rolled: int,
    skill_value: int,
    difficulty: Difficulty = "regular",
) -> int | None:
    """Return Luck points needed to succeed, or None if ineligible (e.g. fumble)."""
    if is_fumble(rolled, skill_value):
        return None
    target = get_threshold(skill_value, difficulty)
    if rolled <= target:
        return 0
    return rolled - target


def roll_formula(expr: str) -> dict[str, Any]:
    """Evaluate CoC dice expressions like '1d6', '2d6+6', '1d10-1', '0', '1'."""
    clean = str(expr).strip().lower().replace(" ", "")
    if re.fullmatch(r"[+-]?\d+", clean):
        val = int(clean)
        return {"formula": expr, "rolls": [val], "modifier": 0, "total": max(0, val)}

    match = re.fullmatch(r"(\d*)d(\d+)([+-]\d+)?", clean)
    if not match:
        raise ValueError(f"Unsupported dice formula: {expr}")

    count = int(match.group(1)) if match.group(1) else 1
    sides = int(match.group(2))
    modifier = int(match.group(3)) if match.group(3) else 0
    if count < 1 or count > 100 or sides < 2 or sides > 1000:
        raise ValueError(f"Dice bounds out of range: {expr}")

    rolls = [_RNG.randint(1, sides) for _ in range(count)]
    total = max(0, sum(rolls) + modifier)
    return {
        "formula": expr,
        "rolls": rolls,
        "modifier": modifier,
        "total": total,
    }


def formula_max_value(expr: str) -> int:
    """Maximum possible outcome of a dice formula (used for sanity loss cap)."""
    clean = str(expr).strip().lower().replace(" ", "")
    if re.fullmatch(r"[+-]?\d+", clean):
        return max(0, int(clean))
    match = re.fullmatch(r"(\d*)d(\d+)([+-]\d+)?", clean)
    if not match:
        return 0
    count = int(match.group(1)) if match.group(1) else 1
    sides = int(match.group(2))
    modifier = int(match.group(3)) if match.group(3) else 0
    return max(0, count * sides + modifier)


def opposed_roll(
    actor_a_name: str,
    actor_a_skill: int,
    actor_b_name: str,
    actor_b_skill: int,
    a_bonus_penalty: int = 0,
    b_bonus_penalty: int = 0,
) -> dict[str, Any]:
    """Official CoC 7e opposed roll: compare success tiers, tie-break by higher skill."""
    roll_a = roll_d100(a_bonus_penalty)
    roll_b = roll_d100(b_bonus_penalty)
    level_a = raw_success_level(roll_a["rolled"], actor_a_skill)
    level_b = raw_success_level(roll_b["rolled"], actor_b_skill)
    rank_a = OUTCOME_RANK[level_a]
    rank_b = OUTCOME_RANK[level_b]

    if rank_a <= 0 and rank_b <= 0:
        winner = "none"
        reason = "双方均未成功，局势僵持或按不利后果结算"
    elif rank_a > rank_b:
        winner = actor_a_name
        reason = f"{actor_a_name} 成功等级更高 ({level_a} > {level_b})"
    elif rank_b > rank_a:
        winner = actor_b_name
        reason = f"{actor_b_name} 成功等级更高 ({level_b} > {level_a})"
    elif actor_a_skill > actor_b_skill:
        winner = actor_a_name
        reason = f"成功等级相同 ({level_a})，{actor_a_name} 技能值更高 ({actor_a_skill} > {actor_b_skill})"
    elif actor_b_skill > actor_a_skill:
        winner = actor_b_name
        reason = f"成功等级相同 ({level_b})，{actor_b_name} 技能值更高 ({actor_b_skill} > {actor_a_skill})"
    else:
        winner = "tie"
        reason = "成功等级与技能值完全相同，平局"

    return {
        "actor_a": {
            "name": actor_a_name,
            "skill": actor_a_skill,
            **roll_a,
            "outcome": level_a,
        },
        "actor_b": {
            "name": actor_b_name,
            "skill": actor_b_skill,
            **roll_b,
            "outcome": level_b,
        },
        "winner": winner,
        "reason": reason,
    }


def combined_skill_roll(
    skill_a_name: str,
    skill_a_value: int,
    skill_b_name: str,
    skill_b_value: int,
    difficulty_a: Difficulty = "regular",
    difficulty_b: Difficulty = "regular",
    bonus_penalty: int = 0,
) -> dict[str, Any]:
    """Single d100 roll evaluated against two skills simultaneously."""
    roll = roll_d100(bonus_penalty)
    out_a = evaluate_roll(roll["rolled"], skill_a_value, difficulty_a)
    out_b = evaluate_roll(roll["rolled"], skill_b_value, difficulty_b)
    return {
        **roll,
        "skill_a": {
            "name": skill_a_name,
            "value": skill_a_value,
            "difficulty": difficulty_a,
            "outcome": out_a,
            "passed": out_a not in ("fail", "fumble"),
        },
        "skill_b": {
            "name": skill_b_name,
            "value": skill_b_value,
            "difficulty": difficulty_b,
            "outcome": out_b,
            "passed": out_b not in ("fail", "fumble"),
        },
    }
