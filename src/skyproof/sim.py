"""Simulator adapter interface. The agent only touches the vehicle through this."""

from __future__ import annotations

from typing import Any, Protocol

from .scenarios import Outcome, Scenario


class Simulator(Protocol):
    target: str  # "sim" for anything the guard may let the agent drive

    def read_param(self, name: str) -> Any: ...
    def set_param(self, name: str, value: Any) -> None: ...
    def run_scenario(self, scenario: Scenario) -> Outcome: ...
    def inject_failure(self, component: str, failure_type: str, instance: int | None = None) -> None: ...
    def clear_failure(self, component: str, instance: int | None = None) -> None: ...
    def reset(self) -> None: ...


class PX4SIHSimulator:
    """PX4 SITL with the built-in SIH physics simulator (headless, no Gazebo needed).

    NOT IMPLEMENTED YET. Plan: start `make px4_sitl_sih sihsim_quadx` from a PX4-Autopilot checkout
    (scripts/setup_px4_sih.sh), talk MAVLink with pymavlink (params, mode, MAV_CMD_INJECT_FAILURE after
    SYS_FAILURE_EN=1), and read nav state / landed state from telemetry and the ULog.
    """

    target = "sim"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise NotImplementedError("PX4 SIH adapter is not implemented yet; see README roadmap")
