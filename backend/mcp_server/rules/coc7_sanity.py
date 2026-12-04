"""Official CoC 7th Edition Sanity & Madness resolution."""

from __future__ import annotations

import secrets
from typing import Any, Literal

from .coc7_dice import formula_max_value, load_tables, roll_d100, roll_formula

_RNG = secrets.SystemRandom()

MADNESS_BOUT_NEAR_NORMAL_PROB = 0.60
MADNESS_CHOICE_SLIP_PROB = 0.20


def roll_madness_bout_rounds() -> int:
    """Roll 1d4 interactive rounds for a Bout of Madness."""
    return _RNG.randint(1, 4)


def roll_include_near_normal(prob: float = MADNESS_BOUT_NEAR_NORMAL_PROB) -> bool:
    """Server-side 60% roll deciding whether one of the 3 madness options is near-normal."""
    return _RNG.random() < prob


def resolve_madness_choice_slip(
    chosen_index: int,
    total_options: int = 3,
    slip_prob: float = MADNESS_CHOICE_SLIP_PROB,
) -> dict[str, Any]:
    """Server-side 20% roll: player's shaky willpower may slip to one of the other options."""
    if total_options <= 1:
        return {"slipped": False, "chosen_index": 0, "executed_index": 0}
    idx = max(0, min(total_options - 1, int(chosen_index)))
    slipped = _RNG.random() < slip_prob
    if slipped:
        others = [i for i in range(total_options) if i != idx]
        executed = _RNG.choice(others)
    else:
        executed = idx
    return {
        "slipped": slipped,
        "chosen_index": idx,
        "executed_index": executed,
    }


def resolve_sanity_check(
    current_san: int,
    san_start_of_day: int,
    loss_on_success: str,
    loss_on_fail: str,
    source_key: str = "",
    prior_loss_from_source: int = 0,
    mythos_skill: int = 0,
    is_mythos_source: bool = False,
    first_mythos_exposure: bool = False,
    forced_roll: int | None = None,
) -> dict[str, Any]:
    """Execute CoC 7e Sanity Check with entity loss cap, CM gain, and madness triggers."""
    roll_info = (
        {"rolled": forced_roll, "bonus_penalty": 0, "tens_candidates": []}
        if forced_roll is not None
        else roll_d100(0)
    )
    rolled = int(roll_info["rolled"])
    succeeded = rolled <= current_san and rolled != 100
    fumbled = rolled == 100 or (current_san < 50 and rolled >= 96)

    formula_used = loss_on_success if succeeded else loss_on_fail
    if fumbled:
        # Official CoC 7e: on a Sanity fumble, lose the maximum possible SAN!
        raw_loss = formula_max_value(loss_on_fail)
        loss_rolls = [raw_loss]
    else:
        loss_eval = roll_formula(formula_used)
        raw_loss = int(loss_eval["total"])
        loss_rolls = loss_eval["rolls"]

    # Entity familiarity cap (max loss from same monster/source cannot exceed max fail roll)
    max_source_cap = formula_max_value(loss_on_fail)
    capped = False
    applied_loss = raw_loss
    if source_key and max_source_cap > 0:
        remaining_cap = max(0, max_source_cap - prior_loss_from_source)
        if applied_loss > remaining_cap:
            applied_loss = remaining_cap
            capped = True

    new_san = max(0, current_san - applied_loss)

    # Mythos skill & SAN max update (only when losing SAN from Mythos source)
    cm_gain = 0
    if is_mythos_source and applied_loss > 0:
        cm_gain = 5 if first_mythos_exposure else 1
    new_mythos = min(99, mythos_skill + cm_gain)
    new_san_max = max(0, 99 - new_mythos)
    new_san = min(new_san, new_san_max)

    # Madness thresholds
    daily_loss_total = max(0, san_start_of_day - new_san)
    indefinite_threshold = max(1, san_start_of_day // 5)

    madness_trigger: str | None = None
    next_required: str | None = None
    if new_san == 0:
        madness_trigger = "permanent_madness"
        next_required = "理智归零，调查员陷入永久疯狂！"
    elif daily_loss_total >= indefinite_threshold:
        madness_trigger = "indefinite_madness"
        next_required = (
            f"同一游戏日累计理智损失 {daily_loss_total}（达到起始值 1/5 即 {indefinite_threshold}），"
            "触发不定性疯狂！请立即调用 madness_check 抽取疯狂症状。"
        )
    elif applied_loss >= 5:
        madness_trigger = "temporary_madness_int_check"
        next_required = (
            f"单次理智损失 {applied_loss}（≥5），请立即调用 madness_check 执行智力 (INT) 检定判定是否陷入临时疯狂。"
        )

    return {
        "rolled": rolled,
        "current_san_before": current_san,
        "succeeded": succeeded,
        "fumbled": fumbled,
        "formula_used": formula_used,
        "loss_rolls": loss_rolls,
        "raw_loss": raw_loss,
        "san_lost": applied_loss,
        "capped_by_familiarity": capped,
        "new_san": new_san,
        "new_san_max": new_san_max,
        "mythos_gain": cm_gain,
        "new_mythos": new_mythos,
        "daily_loss_total": daily_loss_total,
        "madness_trigger": madness_trigger,
        "next_required": next_required,
    }


def resolve_madness_check(
    int_value: int,
    trigger_type: Literal["temporary", "indefinite", "permanent"] = "temporary",
    mode: Literal["realtime", "summary"] = "realtime",
    forced_int_roll: int | None = None,
) -> dict[str, Any]:
    """Execute INT check for temporary madness and draw official CoC 7e bout of madness."""
    tables = load_tables()

    if trigger_type == "permanent":
        return {
            "insane": True,
            "madness_state": "永久疯狂",
            "summary": "调查员理智彻底崩溃，陷入永久疯狂。",
        }

    int_roll_val: int | None = None
    if trigger_type == "temporary":
        int_roll_val = (
            forced_int_roll if forced_int_roll is not None else roll_d100(0)["rolled"]
        )
        # In CoC 7e, SUCCEEDING the INT roll means grasping the horror -> temporary madness!
        if int_roll_val > int_value:
            return {
                "insane": False,
                "int_roll": int_roll_val,
                "int_value": int_value,
                "madness_state": "清醒",
                "summary": f"智力检定失败（{int_roll_val}/{int_value}），大脑本能压抑了恐怖真相，未陷入临时疯狂。",
            }

    bout_table = (
        tables["bouts_of_madness_realtime"]
        if mode == "realtime"
        else tables["bouts_of_madness_summary"]
    )
    bout_idx = _RNG.randint(0, len(bout_table) - 1)
    bout = bout_table[bout_idx]
    duration = roll_formula("1d10")["total"]
    unit = "轮" if mode == "realtime" else "小时"

    extra_trait: str | None = None
    if bout["roll"] == 9:
        extra_trait = _RNG.choice(tables["phobias"])
    elif bout["roll"] == 10:
        extra_trait = _RNG.choice(tables["manias"])

    madness_label = "临时疯狂" if trigger_type == "temporary" else "不定性疯狂"
    return {
        "insane": True,
        "int_roll": int_roll_val,
        "int_value": int_value,
        "madness_state": madness_label,
        "mode": mode,
        "bout_roll": bout["roll"],
        "bout_name": bout["name"],
        "bout_effect": bout["effect"],
        "duration": f"{duration} {unit}",
        "extra_trait": extra_trait,
        "next_suggested": "在疯狂持续期间，叙事应反映该症状或轻微感官扭曲（底层客观事实保持不变）；必要时可调用 alter_backstory 改写一条背景。",
    }
