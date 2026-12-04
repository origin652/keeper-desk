"""Official CoC 7th Edition Character Creation, Age Modifiers, and Derived Stats."""

from __future__ import annotations

from typing import Any

from .coc7_dice import load_tables, roll_d100, roll_formula


def compute_db_and_build(str_val: int, siz_val: int) -> tuple[str, int]:
    total = str_val + siz_val
    if total <= 64:
        return "-2", -2
    if total <= 84:
        return "-1", -1
    if total <= 124:
        return "0", 0
    if total <= 164:
        return "+1d4", 1
    if total <= 204:
        return "+1d6", 2
    steps = (total - 205) // 80 + 2
    return f"+{steps}d6", steps + 1


def compute_mov(str_val: int, dex_val: int, siz_val: int, age: int) -> int:
    if dex_val < siz_val and str_val < siz_val:
        base_mov = 7
    elif dex_val > siz_val and str_val > siz_val:
        base_mov = 9
    else:
        base_mov = 8

    # Official CoC 7e age MOV penalties
    if age >= 80:
        base_mov -= 5
    elif age >= 70:
        base_mov -= 4
    elif age >= 60:
        base_mov -= 3
    elif age >= 50:
        base_mov -= 2
    elif age >= 40:
        base_mov -= 1
    return max(1, base_mov)


def compute_derived_stats(
    chars: dict[str, int],
    age: int = 25,
    mythos_skill: int = 0,
) -> dict[str, Any]:
    s = int(chars["STR"])
    c = int(chars["CON"])
    z = int(chars["SIZ"])
    d = int(chars["DEX"])
    p = int(chars["POW"])
    i = int(chars["INT"])
    e = int(chars["EDU"])

    hp_max = max(1, (c + z) // 10)
    mp_max = max(1, p // 5)
    san_max = max(0, 99 - int(mythos_skill))
    starting_san = min(p, san_max)
    db, build = compute_db_and_build(s, z)
    mov = compute_mov(s, d, z, age)

    return {
        "hp_max": hp_max,
        "mp_max": mp_max,
        "starting_san": starting_san,
        "san_max": san_max,
        "db": db,
        "build": build,
        "mov": mov,
        "dodge_base": d // 2,
        "own_language_base": e,
        "personal_interest_points": i * 2,
    }


def roll_characteristics_set() -> dict[str, Any]:
    """Roll one full official CoC 7e characteristic set."""
    chars = {
        "STR": roll_formula("3d6")["total"] * 5,
        "CON": roll_formula("3d6")["total"] * 5,
        "SIZ": (roll_formula("2d6")["total"] + 6) * 5,
        "DEX": roll_formula("3d6")["total"] * 5,
        "APP": roll_formula("3d6")["total"] * 5,
        "INT": (roll_formula("2d6")["total"] + 6) * 5,
        "POW": roll_formula("3d6")["total"] * 5,
        "EDU": (roll_formula("2d6")["total"] + 6) * 5,
    }
    luck = roll_formula("3d6")["total"] * 5
    total_without_luck = sum(chars.values())
    derived = compute_derived_stats(chars, age=25)
    return {
        "characteristics": chars,
        "luck": luck,
        "total_without_luck": total_without_luck,
        "total_with_luck": total_without_luck + luck,
        "derived_preview": derived,
    }


def roll_edu_improvement(current_edu: int, checks: int) -> dict[str, Any]:
    """Official CoC 7e EDU improvement checks for investigator age."""
    edu = current_edu
    log = []
    for idx in range(checks):
        r = roll_d100(0)["rolled"]
        if r > edu:
            inc = roll_formula("1d10")["total"]
            edu = min(99, edu + inc)
            log.append({"check": idx + 1, "roll": r, "improved": True, "gain": inc, "edu": edu})
        else:
            log.append({"check": idx + 1, "roll": r, "improved": False, "gain": 0, "edu": edu})
    return {"edu_before": current_edu, "edu_after": edu, "checks": log}


def age_modifier_guidance(age: int) -> dict[str, Any]:
    """Return official CoC 7e age bracket instructions."""
    if age < 20:
        return {
            "bracket": "15-19",
            "edu_delta": -5,
            "edu_improvement_checks": 0,
            "physical_deduction": 5,
            "physical_pool": ["STR", "SIZ"],
            "app_deduction": 0,
            "luck_rule": "投两次幸运取较高值",
            "mov_penalty": 0,
        }
    if age < 40:
        return {
            "bracket": "20-39",
            "edu_delta": 0,
            "edu_improvement_checks": 1,
            "physical_deduction": 0,
            "physical_pool": [],
            "app_deduction": 0,
            "luck_rule": "常规",
            "mov_penalty": 0,
        }
    if age < 50:
        return {
            "bracket": "40-49",
            "edu_delta": 0,
            "edu_improvement_checks": 2,
            "physical_deduction": 5,
            "physical_pool": ["STR", "CON", "DEX"],
            "app_deduction": 5,
            "luck_rule": "常规",
            "mov_penalty": -1,
        }
    if age < 60:
        return {
            "bracket": "50-59",
            "edu_delta": 0,
            "edu_improvement_checks": 3,
            "physical_deduction": 10,
            "physical_pool": ["STR", "CON", "DEX"],
            "app_deduction": 10,
            "luck_rule": "常规",
            "mov_penalty": -2,
        }
    if age < 70:
        return {
            "bracket": "60-69",
            "edu_delta": 0,
            "edu_improvement_checks": 4,
            "physical_deduction": 20,
            "physical_pool": ["STR", "CON", "DEX"],
            "app_deduction": 15,
            "luck_rule": "常规",
            "mov_penalty": -3,
        }
    if age < 80:
        return {
            "bracket": "70-79",
            "edu_delta": 0,
            "edu_improvement_checks": 4,
            "physical_deduction": 40,
            "physical_pool": ["STR", "CON", "DEX"],
            "app_deduction": 20,
            "luck_rule": "常规",
            "mov_penalty": -4,
        }
    return {
        "bracket": "80-89",
        "edu_delta": 0,
        "edu_improvement_checks": 4,
        "physical_deduction": 80,
        "physical_pool": ["STR", "CON", "DEX"],
        "app_deduction": 25,
        "luck_rule": "常规",
        "mov_penalty": -5,
    }


def default_skills_for_chars(chars: dict[str, int]) -> list[dict[str, Any]]:
    """Build standard CoC 7e base skill table resolved against DEX and EDU."""
    tables = load_tables()
    skills = []
    for item in tables["skills"]:
        base_raw = item["base"]
        if base_raw == "DEX/2":
            base_val = int(chars.get("DEX", 50)) // 2
        elif base_raw == "EDU":
            base_val = int(chars.get("EDU", 50))
        else:
            base_val = int(base_raw)
        skills.append(
            {
                "name": item["name"],
                "en": item["en"],
                "category": item["category"],
                "base": base_val,
                "value": base_val,
                "ticked": False,
            }
        )
    return skills


def skill_development_check(skill_name: str, current_value: int) -> dict[str, Any]:
    """Official CoC 7e investigator development phase skill growth roll."""
    r = roll_d100(0)["rolled"]
    improved = r > current_value or r >= 96
    gain = roll_formula("1d10")["total"] if improved else 0
    new_val = min(99, current_value + gain)
    return {
        "skill": skill_name,
        "roll": r,
        "before": current_value,
        "improved": improved,
        "gain": gain,
        "after": new_val,
    }
