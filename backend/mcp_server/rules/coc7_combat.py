"""Official CoC 7th Edition Combat, Damage, Major Wound & Dying rules."""

from __future__ import annotations

from typing import Any, Literal

from .coc7_dice import (
    OUTCOME_RANK,
    evaluate_roll,
    raw_success_level,
    roll_d100,
    roll_formula,
)


def sort_initiative(combatants: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort combatants by DEX descending (+50 if firearm readied)."""
    enriched = []
    for c in combatants:
        dex = int(c.get("dex", 50))
        readied_gun = bool(c.get("readied_firearm", False))
        eff = dex + (50 if readied_gun else 0)
        enriched.append(
            {
                "name": str(c.get("name", "未命名")),
                "dex": dex,
                "readied_firearm": readied_gun,
                "effective_dex": eff,
                "is_player": bool(c.get("is_player", False)),
            }
        )
    enriched.sort(key=lambda x: (x["effective_dex"], x["dex"]), reverse=True)
    return enriched


def resolve_melee_exchange(
    attacker_name: str,
    attacker_skill: int,
    defender_name: str,
    defender_skill: int,
    defense_choice: Literal["dodge", "fight_back"],
    attacker_bonus_penalty: int = 0,
    defender_bonus_penalty: int = 0,
    forced_attacker_roll: int | None = None,
    forced_defender_roll: int | None = None,
) -> dict[str, Any]:
    """Official CoC 7e asymmetric melee resolution.

    - Dodge wins on equal or higher success tier (defender >= attacker, provided defender succeeded).
    - Fight Back requires defender strictly higher success tier (defender > attacker) to hit back;
      otherwise attacker wins the tie.
    """
    atk_roll = (
        {"rolled": forced_attacker_roll, "bonus_penalty": attacker_bonus_penalty, "tens_candidates": []}
        if forced_attacker_roll is not None
        else roll_d100(attacker_bonus_penalty)
    )
    def_roll = (
        {"rolled": forced_defender_roll, "bonus_penalty": defender_bonus_penalty, "tens_candidates": []}
        if forced_defender_roll is not None
        else roll_d100(defender_bonus_penalty)
    )

    atk_lvl = raw_success_level(atk_roll["rolled"], attacker_skill)
    def_lvl = raw_success_level(def_roll["rolled"], defender_skill)
    atk_rank = OUTCOME_RANK[atk_lvl]
    def_rank = OUTCOME_RANK[def_lvl]

    winner: str
    effect: str
    impale_or_max_damage = False

    if atk_rank <= 0 and def_rank <= 0:
        winner = "none"
        effect = "双方均失手，本轮无人命中。"
    elif defense_choice == "dodge":
        if def_rank > 0 and def_rank >= atk_rank:
            winner = defender_name
            effect = f"{defender_name} 闪避成功（{def_lvl} vs {atk_lvl}），完全避开攻击。"
        else:
            winner = attacker_name
            impale_or_max_damage = atk_lvl in ("extreme", "critical")
            effect = f"{attacker_name} 命中 {defender_name}（{atk_lvl} vs {def_lvl}）。"
    else:
        # Fight Back
        if def_rank > atk_rank and def_rank > 0:
            winner = defender_name
            effect = f"{defender_name} 反击压制成功（{def_lvl} > {atk_lvl}），对 {attacker_name} 造成伤害！"
        elif atk_rank > 0:
            winner = attacker_name
            impale_or_max_damage = atk_lvl in ("extreme", "critical")
            effect = f"{attacker_name} 在拼斗中占先命中（{atk_lvl} vs {def_lvl}）。"
        else:
            winner = "none"
            effect = "双方均未命中。"

    return {
        "defense_choice": defense_choice,
        "attacker": {"name": attacker_name, "skill": attacker_skill, **atk_roll, "outcome": atk_lvl},
        "defender": {"name": defender_name, "skill": defender_skill, **def_roll, "outcome": def_lvl},
        "winner": winner,
        "extreme_or_critical_hit": impale_or_max_damage,
        "effect": effect,
        "next_required": (
            f"命中已确认，请调用 apply_damage_and_heal 结算伤害。"
            if winner != "none" and not (defense_choice == "dodge" and winner == defender_name)
            else None
        ),
    }


def resolve_ranged_attack(
    shooter_name: str,
    shooter_skill: int,
    range_band: Literal["point_blank", "base", "long", "extreme"] = "base",
    cover_penalty: bool = False,
    into_melee: bool = False,
    malfunction_threshold: int = 100,
    extra_bonus_penalty: int = 0,
    forced_roll: int | None = None,
) -> dict[str, Any]:
    """Resolve CoC 7e firearms/ranged check with range difficulty, bonus/penalty, and jam."""
    difficulty: Literal["regular", "hard", "extreme"] = "regular"
    bp = extra_bonus_penalty
    if range_band == "point_blank":
        bp += 1
    elif range_band == "long":
        difficulty = "hard"
    elif range_band == "extreme":
        difficulty = "extreme"

    if cover_penalty:
        bp -= 1
    if into_melee:
        bp -= 1

    roll = (
        {"rolled": forced_roll, "bonus_penalty": bp, "tens_candidates": []}
        if forced_roll is not None
        else roll_d100(bp)
    )
    rolled = int(roll["rolled"])
    malfunctioned = rolled >= malfunction_threshold
    outcome = "fumble" if malfunctioned else evaluate_roll(rolled, shooter_skill, difficulty)
    hit = outcome not in ("fail", "fumble")

    return {
        "shooter": shooter_name,
        "skill": shooter_skill,
        "range_band": range_band,
        "difficulty": difficulty,
        **roll,
        "outcome": outcome,
        "hit": hit,
        "malfunctioned": malfunctioned,
        "impale": outcome in ("extreme", "critical"),
        "next_required": (
            "射击命中！请调用 apply_damage_and_heal 结算枪械伤害。"
            if hit
            else ("枪械发生故障/卡壳！" if malfunctioned else None)
        ),
    }


def apply_damage_calculation(
    damage_formula: str,
    damage_bonus: str,
    armor: int,
    current_hp: int,
    max_hp: int,
    already_major_wound: bool = False,
    include_db: bool = True,
    impale_max_plus_roll: bool = False,
    forced_raw_damage: int | None = None,
) -> dict[str, Any]:
    """Apply CoC 7e damage, armor, Major Wound, Unconscious, Dying, and Instant Death."""
    if forced_raw_damage is not None:
        raw_total = max(0, int(forced_raw_damage))
        rolls_detail: list[int] = [raw_total]
    else:
        base_eval = roll_formula(damage_formula)
        raw_total = int(base_eval["total"])
        rolls_detail = list(base_eval["rolls"])
        if impale_max_plus_roll:
            from .coc7_dice import formula_max_value

            raw_total += formula_max_value(damage_formula)
        if include_db and damage_bonus and damage_bonus.strip() not in ("0", ""):
            db_clean = damage_bonus.strip()
            if db_clean.startswith("-"):
                sub = roll_formula(db_clean[1:])["total"]
                raw_total = max(0, raw_total - sub)
            else:
                add = roll_formula(db_clean.lstrip("+"))["total"]
                raw_total += add

    net_damage = max(0, raw_total - max(0, int(armor)))
    new_hp = max(0, current_hp - net_damage)

    instant_death = net_damage >= max_hp
    new_major_wound = already_major_wound or (net_damage >= (max_hp // 2) and net_damage > 0)
    triggered_major_wound_now = (not already_major_wound) and new_major_wound

    status = "存活"
    next_required: str | None = None
    if instant_death:
        status = "即死"
        next_required = "单次伤害达到或超过最大体力，角色当场身亡。"
    elif new_hp == 0 and new_major_wound:
        status = "濒死"
        next_required = "体力归零且带有重伤，进入濒死状态！昏迷倒地，每轮必须通过体质 (CON) 检定否则死亡，需急救稳定。"
    elif new_hp == 0:
        status = "昏迷"
        next_required = "体力归零（无重伤），角色陷入昏迷但暂未濒死。"
    elif triggered_major_wound_now:
        status = "重伤"
        next_required = "单次伤害达到最大体力一半，触发重伤并倒地！请立即要求进行体质 (CON) 检定，失败则昏迷。"

    return {
        "raw_damage": raw_total,
        "rolls": rolls_detail,
        "armor": armor,
        "net_damage": net_damage,
        "hp_before": current_hp,
        "new_hp": new_hp,
        "max_hp": max_hp,
        "major_wound": new_major_wound,
        "triggered_major_wound_now": triggered_major_wound_now,
        "instant_death": instant_death,
        "status": status,
        "next_required": next_required,
    }
