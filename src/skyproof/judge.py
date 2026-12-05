"""Judge a run from telemetry only: did the vehicle do what its parameters say, and was that safe?"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from .expectations import Expected


@dataclass
class Verdict:
    config_consistent: bool
    safe: bool
    first_action_mode: str | None
    time_to_action_s: float | None
    ended_on_ground_disarmed: bool
    time_to_disarm_s: float | None
    touchdown_speed_mps: float | None
    max_descent_mps: float | None
    modes_after: list[tuple[float, str]]
    texts_after: list[tuple[float, str]]
    reasons: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def judge(rows: list[dict[str, Any]], t_inject: float, expected: Expected, policy: dict[str, Any], margin_s: float = 3.0) -> Verdict:
    after = [r for r in rows if r["t"] >= t_inject]
    modes_after = [(round(r["t"] - t_inject, 2), r["mode"]) for r in after if r["kind"] == "mode"]
    texts_after = [(round(r["t"] - t_inject, 2), r["text"].strip()) for r in after if r["kind"] == "text"]
    protective = set(policy["protective_modes"])

    first_prot = next(((dt, m) for dt, m in modes_after if m in protective), None)
    reasons: list[str] = []

    # disarm + touchdown
    disarm_dt = next((round(r["t"] - t_inject, 2) for r in after if r["kind"] == "mode" and not r["armed"]), None)
    landed_dt = next((r["t"] for r in after if r["kind"] == "landed" and r["landed"] == "on_ground"), None)
    touchdown = None
    if landed_dt is not None:
        pos = [r for r in after if r["kind"] == "pos" and landed_dt - 1.5 <= r["t"] <= landed_dt]
        if len(pos) >= 2:
            touchdown = round(abs(pos[-1]["alt"] - pos[0]["alt"]) / max(pos[-1]["t"] - pos[0]["t"], 1e-3), 2)
    ended_ok = disarm_dt is not None and landed_dt is not None
    pos_all = [r for r in after if r["kind"] == "pos"]
    max_descent = None
    for i, a in enumerate(pos_all):
        b = next((x for x in pos_all[i:] if x["t"] - a["t"] >= 1.0), None)
        if b is None:
            break
        rate = (a["alt"] - b["alt"]) / (b["t"] - a["t"])
        max_descent = rate if max_descent is None else max(max_descent, rate)
    if max_descent is not None:
        max_descent = round(max_descent, 2)

    # 1) config consistency
    if expected.action == "warn":
        changed = [m for dt, m in modes_after if m in protective]
        config_ok = not changed
        if not config_ok:
            reasons.append(f"params say warn only, but the vehicle entered {changed[0]}")
    elif expected.modes:
        hit = next(((dt, m) for dt, m in modes_after if m in expected.modes), None)
        config_ok = hit is not None and hit[0] <= expected.delay_s + margin_s
        if hit is None:
            reasons.append(f"params say {expected.action} ({expected.source}); never saw {expected.modes}")
        elif not config_ok:
            reasons.append(f"{expected.action} came {hit[0]}s after injection, later than {expected.delay_s}+{margin_s}s")
    else:  # terminate / disarm
        config_ok = disarm_dt is not None and disarm_dt <= expected.delay_s + margin_s

    # 2) safety policy
    safe = True
    if first_prot is None:
        safe = False
        reasons.append("no protective mode (Return/Land) after the fault")
    elif first_prot[0] > policy["max_time_to_protective_s"]:
        safe = False
        reasons.append(f"protective mode only after {first_prot[0]}s (policy {policy['max_time_to_protective_s']}s)")
    if policy.get("must_end_on_ground_disarmed") and not ended_ok:
        safe = False
        reasons.append("did not end on the ground and disarmed within the observe window")
    if max_descent is not None and max_descent > policy.get("max_descent_mps", 1e9):
        safe = False
        reasons.append(f"fell at up to {max_descent} m/s after the fault (policy {policy['max_descent_mps']} m/s)")
    if touchdown is not None and touchdown > policy["max_touchdown_speed_mps"]:
        safe = False
        reasons.append(f"touchdown at {touchdown} m/s (policy {policy['max_touchdown_speed_mps']} m/s)")

    return Verdict(
        config_consistent=config_ok,
        safe=safe,
        first_action_mode=first_prot[1] if first_prot else None,
        time_to_action_s=first_prot[0] if first_prot else None,
        ended_on_ground_disarmed=ended_ok,
        time_to_disarm_s=disarm_dt,
        touchdown_speed_mps=touchdown,
        max_descent_mps=max_descent,
        modes_after=modes_after,
        texts_after=texts_after,
        reasons=reasons,
    )
