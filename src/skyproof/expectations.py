"""What a vehicle's own parameters say it will do for each fault.

Mappings come from PX4-Autopilot main @ 96e2f636: src/modules/commander/commander_params.yaml and
docs/en/config/safety.md (Position Loss Failsafe, Battery Failsafes, Failure Detector).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

ACTION_MODES = {
    "hold": ["AUTO.LOITER"],
    "return": ["AUTO.RTL"],
    "land": ["AUTO.LAND"],
    "descend": ["AUTO.DESCEND", "AUTO.LAND"],
    "terminate": [],
    "disarm": [],
    "warn": [],
}


@dataclass(frozen=True)
class Expected:
    action: str          # hold | return | land | descend | terminate | disarm | warn
    modes: list[str]     # modes that show the action was taken
    delay_s: float       # the action may start up to this long after injection (plus a margin)
    source: str          # which parameter / doc rule decided it


def _nav_rcl(v: int) -> str:
    return {1: "hold", 2: "return", 3: "land", 5: "terminate", 6: "disarm", 7: "hold"}.get(v, "warn")


def _low_bat(v: int) -> str:
    # At the Critical level: 0 warn, 2 land, 3..6 return (docs: "Critical level return").
    return {0: "warn", 2: "land", 3: "return", 4: "return", 5: "return", 6: "return"}.get(v, "warn")


def _act_fail(v: int) -> str:
    return {0: "warn", 1: "hold", 2: "land", 3: "return", 4: "terminate"}.get(v, "warn")


def expected_for(scenario_id: str, params: dict[str, Any]) -> Expected:
    hold = float(params.get("COM_FAIL_ACT_T", 5.0))
    if scenario_id.startswith("rc-loss"):
        a = _nav_rcl(int(params["NAV_RCL_ACT"]))
        return Expected(a, ACTION_MODES[a], float(params.get("COM_RC_LOSS_T", 0.5)) + hold, f"NAV_RCL_ACT={int(params['NAV_RCL_ACT'])}")
    if scenario_id.startswith("battery-critical"):
        a = _low_bat(int(params["COM_LOW_BAT_ACT"]))
        return Expected(a, ACTION_MODES[a], hold, f"COM_LOW_BAT_ACT={int(params['COM_LOW_BAT_ACT'])}")
    if scenario_id.startswith("gps-loss"):
        # safety.md: in auto modes PX4 tries Return (needs global position), then Land (needs local
        # position), then Descend. With GPS gone and no other aiding, that ends in Descend.
        return Expected("descend", ACTION_MODES["descend"], 20.0 + hold, "docs: Position Loss Failsafe (EKF2_NOAID_TOUT)")
    if scenario_id.startswith("motor-out"):
        if int(params.get("FD_ACT_EN", 0)) == 0:
            return Expected("warn", [], hold, "FD_ACT_EN=0 (motor failure detection off)")
        a = _act_fail(int(params["COM_ACT_FAIL_ACT"]))
        return Expected(a, ACTION_MODES[a], 5.0 + hold, f"COM_ACT_FAIL_ACT={int(params['COM_ACT_FAIL_ACT'])}")
    raise KeyError(scenario_id)
