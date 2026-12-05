"""Fault scenarios: what to break, and what a correct failsafe response looks like."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class Scenario:
    id: str
    description: str
    flight_mode: str
    failure: dict[str, Any]  # e.g. {"component": "gps", "type": "off"}
    expect_modes: list[str]  # nav states that count as a correct response
    within_s: float  # the response must appear within this long
    must_end: str = "landed"  # landed | holding | disarmed
    tags: list[str] = field(default_factory=list)


def load_scenarios(path: Path) -> list[Scenario]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [Scenario(**item) for item in raw["scenarios"]]


@dataclass(frozen=True)
class Outcome:
    scenario_id: str
    passed: bool
    observed_modes: list[str]
    ended: str
    detail: str
