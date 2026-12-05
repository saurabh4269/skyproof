"""Fault scenarios: how to fly, what to break, how long to watch."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class Scenario:
    id: str
    description: str
    setup: str                      # hover_position | hover_loiter | mission
    inject: dict[str, Any]          # {"kind": "failure", "component": "gps", "type": "off"} | {"kind": "stop_manual_control"}
    observe_s: float
    harness_params: dict[str, Any] = field(default_factory=dict)  # test-rig params, not vehicle config
    tags: list[str] = field(default_factory=list)


def load_scenarios(path: Path) -> list[Scenario]:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return [Scenario(**item) for item in raw["scenarios"]]


@dataclass(frozen=True)
class Outcome:
    scenario_id: str
    passed: bool
    observed_modes: list[str]
    ended: str
    detail: str
