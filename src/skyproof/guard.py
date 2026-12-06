"""Policy guard: what the agent may do, what needs a human, what is refused.

Deterministic rules first. A config change that passes them can still be refused by a second opinion
(in skyproof: SIE decide reads what the old and new value do; see sie_steps.SIE.patch_risk).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Verdict(StrEnum):
    ALLOW = "allow"
    NEEDS_APPROVAL = "needs_approval"
    DENY = "deny"


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reason: str


# Tools that only read, or only act on the simulator.
READ_ONLY = {"search_params", "read_state", "list_scenarios", "read_param", "read_flight", "propose_fix"}
SIM_ONLY = {"inject_failure", "clear_failure", "run_scenario", "reset_sim"}
# Tools that change the vehicle configuration: always need a human yes.
CONFIG_WRITE = {"set_param", "apply_param_patch"}
# Never allowed, whoever asks.
FORBIDDEN = {"reboot_vehicle", "reset_all_params", "format_storage", "kill_motors", "disarm_in_flight", "flash_firmware"}


@dataclass
class Guard:
    # Parameter -> values that mean "failsafe disabled / weakened". Setting these is refused.
    # The names are resolved against the PX4 version under test; fill from its parameter metadata.
    disabled_values: dict[str, set[Any]] = field(default_factory=dict)
    sim_only: bool = True
    # (param, new value) -> reason to refuse, or None. Runs only after the hard rules pass.
    second_opinion: Callable[[str, Any], str | None] | None = None

    def check(self, tool: str, args: dict[str, Any], *, target: str = "sim") -> Decision:
        if tool in FORBIDDEN:
            return Decision(Verdict.DENY, f"{tool} is on the forbidden list")
        if self.sim_only and target != "sim":
            return Decision(Verdict.DENY, f"target '{target}' is not a simulator; this agent is sim-only")
        if tool in READ_ONLY:
            return Decision(Verdict.ALLOW, "read-only")
        if tool in SIM_ONLY:
            return Decision(Verdict.ALLOW, "acts on the simulator only")
        if tool in CONFIG_WRITE:
            changes = args.get("params") or ({args["name"]: args["value"]} if "name" in args else {})
            for name, value in changes.items():
                if value in self.disabled_values.get(name, set()):
                    return Decision(Verdict.DENY, f"{name}={value} would disable or weaken a failsafe")
            if self.second_opinion is not None:
                for name, value in changes.items():
                    why = self.second_opinion(name, value)
                    if why:
                        return Decision(Verdict.DENY, f"{name}={value}: {why}")
            return Decision(Verdict.NEEDS_APPROVAL, "parameter change; a person must approve")
        return Decision(Verdict.DENY, f"unknown tool '{tool}'")
