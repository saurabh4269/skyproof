"""Fly a scenario in PX4 SIH, break something, record telemetry, judge it."""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

import yaml

from .expectations import expected_for
from .judge import judge
from .scenarios import Scenario
from .sim import PX4SIHSimulator

M_PER_DEG_LAT = 111_111.0


def load_yaml(path: Path) -> dict[str, Any]:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def _setup(sim: PX4SIHSimulator, scenario: Scenario) -> None:
    if scenario.setup == "hover_position":
        sim.start_manual_control()
        sim.takeoff(10.0)
        sim.wait_for(lambda s: s["mode"] == "AUTO.LOITER", 15)
        sim.set_mode("POSCTL")
        if not sim.wait_for(lambda s: s["mode"] == "POSCTL", 5):
            raise RuntimeError("could not enter POSCTL")
        time.sleep(5)
    elif scenario.setup == "hover_loiter":
        sim.takeoff(10.0)
        sim.wait_for(lambda s: s["mode"] == "AUTO.LOITER", 15)
        time.sleep(5)
    elif scenario.setup == "mission":
        lat, lon = sim.home()
        wps = [(lat + d / M_PER_DEG_LAT, lon, 20.0) for d in (150.0, 300.0)]
        sim.set_param("MIS_TAKEOFF_ALT", 20.0)
        sim.upload_mission(wps)
        sim.arm()
        sim.set_mode("MISSION")
        if not sim.wait_for(lambda s: s["mode"] == "AUTO.MISSION" and (s["alt"] or 0) > 18, 60):
            raise RuntimeError("mission did not start")
        time.sleep(8)  # well into the first leg
    else:
        raise ValueError(scenario.setup)


def _inject(sim: PX4SIHSimulator, scenario: Scenario) -> None:
    inj = scenario.inject
    if inj["kind"] == "stop_manual_control":
        sim.stop_manual_control()
    elif inj["kind"] == "failure":
        res = sim.inject_failure(inj["component"], inj["type"], inj.get("instance"))
        if res not in (0, None):
            raise RuntimeError(f"PX4 refused failure injection {inj} (ack {res})")
    else:
        raise ValueError(inj)


def run_scenario(
    px4_dir: Path,
    scenario: Scenario,
    vehicle_params: dict[str, Any],
    policy: dict[str, Any],
    out_dir: Path,
    speed_factor: float = 1.0,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    work = out_dir / "work"
    sim = PX4SIHSimulator(px4_dir, work, speed_factor=speed_factor)
    result: dict[str, Any] = {"scenario": scenario.id, "description": scenario.description}
    sim.start()
    try:
        if not sim.wait_for(lambda s: s["landed"] == "on_ground" and s["alt"] is not None, 60):
            raise TimeoutError("vehicle not ready")
        applied = {}
        for name, value in {**vehicle_params, **scenario.harness_params}.items():
            sim.set_param(name, value)
            applied[name] = sim.read_param(name)
        result["params_read_back"] = applied
        expected = expected_for(scenario.id, applied)
        result["expected"] = expected.__dict__
        time.sleep(4)  # preflight checks settle (heading reference)
        _setup(sim, scenario)
        t_inject = sim.state["t"]
        result["inject"] = {**scenario.inject, "t_boot_s": t_inject, "alt_m": sim.state["alt"], "mode": sim.state["mode"]}
        _inject(sim, scenario)
        deadline = time.time() + scenario.observe_s / speed_factor
        while time.time() < deadline:
            if not sim.state["armed"] and sim.state["landed"] == "on_ground":
                time.sleep(2)
                break
            time.sleep(0.2)
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        sim.stop()
        rows = sim.telemetry.snapshot()
        sim.save_telemetry(out_dir / "telemetry.jsonl")
        shutil.copy(work / "px4_console.log", out_dir / "px4_console.log")
        ulog = sim.latest_ulog()
        if ulog:
            result["ulog"] = {"file": ulog.name, "bytes": ulog.stat().st_size}
            shutil.copy(ulog, out_dir / "flight.ulg")
        shutil.rmtree(work, ignore_errors=True)

    if "error" not in result:
        v = judge(rows, result["inject"]["t_boot_s"], expected, policy)
        result["verdict"] = v.to_dict()
        result["passed"] = v.safe
    else:
        result["passed"] = False
    (out_dir / "result.json").write_text(json.dumps(result, indent=2, default=str))
    return result
