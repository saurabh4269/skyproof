"""Simulator adapter. The agent only touches the vehicle through this.

`PX4SIHSimulator` runs PX4 SITL with PX4's built-in SIH physics (headless, no Gazebo) and talks to it
over MAVLink with pymavlink: parameters, arming, takeoff, missions, MANUAL_CONTROL (stick input),
failure injection (MAV_CMD_INJECT_FAILURE, needs SYS_FAILURE_EN=1) and a telemetry recorder.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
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


# PX4 custom mode decoding (px4_custom_mode.h): main mode in byte 2, sub mode in byte 3.
_MAIN = {1: "MANUAL", 2: "ALTCTL", 3: "POSCTL", 4: "AUTO", 5: "ACRO", 6: "OFFBOARD", 7: "STABILIZED", 8: "RATTITUDE"}
_AUTO_SUB = {1: "READY", 2: "TAKEOFF", 3: "LOITER", 4: "MISSION", 5: "RTL", 6: "LAND", 7: "RTGS", 8: "FOLLOW", 9: "PRECLAND", 10: "VTOL_TAKEOFF", 19: "GUIDED_COURSE", 20: "DESCEND"}
_SET_MODE = {  # name -> (main, sub)
    "POSCTL": (3, 0), "ALTCTL": (2, 0), "LOITER": (4, 3), "MISSION": (4, 4), "RTL": (4, 5), "LAND": (4, 6), "TAKEOFF": (4, 2),
}
LANDED_STATES = {0: "undefined", 1: "on_ground", 2: "in_air", 3: "takeoff", 4: "landing"}

FAILURE_UNITS = {
    "gyro": 0, "accel": 1, "mag": 2, "baro": 3, "gps": 4, "optical_flow": 5, "vio": 6, "distance_sensor": 7,
    "airspeed": 8, "battery": 100, "motor": 101, "servo": 102, "avoidance": 103, "rc": 104, "mavlink": 105,
}
FAILURE_TYPES = {"ok": 0, "off": 1, "stuck": 2, "garbage": 3, "wrong": 4, "slow": 5, "delayed": 6, "intermittent": 7}


def decode_mode(custom_mode: int) -> str:
    main = (custom_mode >> 16) & 0xFF
    sub = (custom_mode >> 24) & 0xFF
    name = _MAIN.get(main, f"MAIN{main}")
    if main == 4:
        return f"AUTO.{_AUTO_SUB.get(sub, f'SUB{sub}')}"
    return name


@dataclass
class Telemetry:
    """Everything the recorder saw, stamped with vehicle boot time (sim time) in seconds."""

    samples: list[dict[str, Any]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def add(self, **row: Any) -> None:
        with self.lock:
            self.samples.append(row)

    def snapshot(self) -> list[dict[str, Any]]:
        with self.lock:
            return list(self.samples)


class PX4SIHSimulator:
    """One PX4 SITL + SIH instance in its own working directory, so every run starts from defaults."""

    target = "sim"

    def __init__(
        self,
        px4_dir: Path,
        run_dir: Path,
        *,
        build: str = "px4_sitl_sih",
        autostart: int = 10040,  # sihsim_quadx
        model: str = "sihsim_quadx",
        speed_factor: float = 1.0,
        gcs_port: int = 14550,
    ) -> None:
        self.px4_dir = Path(px4_dir).resolve()
        self.build_dir = self.px4_dir / "build" / build
        self.run_dir = Path(run_dir).resolve()
        self.autostart = autostart
        self.model = model
        self.speed_factor = speed_factor
        self.gcs_port = gcs_port
        self.proc: subprocess.Popen[bytes] | None = None
        self.mav: Any = None
        self.telemetry = Telemetry()
        self._rx: threading.Thread | None = None
        self._stop = threading.Event()
        self._manual: threading.Thread | None = None
        self._manual_on = threading.Event()
        self._params: dict[str, float] = {}
        self._acks: dict[int, int] = {}
        self._mission_req: list[Any] = []
        self._cond = threading.Condition()
        self.state: dict[str, Any] = {"mode": None, "armed": False, "landed": None, "alt": None, "t": 0.0, "battery": None}

    # ---------- lifecycle ----------
    def start(self, timeout_s: float = 90.0) -> None:
        binary = self.build_dir / "bin" / "px4"
        if not binary.exists():
            raise FileNotFoundError(f"{binary} not found; build with scripts/setup_px4_sih.sh")
        rootfs = self.run_dir / "rootfs"
        if rootfs.exists():
            shutil.rmtree(rootfs)
        rootfs.mkdir(parents=True)
        env = dict(os.environ, PX4_SYS_AUTOSTART=str(self.autostart), PX4_SIM_MODEL=self.model, HEADLESS="1")
        if self.speed_factor != 1.0:
            env["PX4_SIM_SPEED_FACTOR"] = str(self.speed_factor)
        self._console = (self.run_dir / "px4_console.log").open("wb")
        self.proc = subprocess.Popen(
            [str(binary), "-d", str(self.build_dir / "etc")],
            cwd=rootfs, env=env, stdout=self._console, stderr=subprocess.STDOUT, start_new_session=True,
        )
        from pymavlink import mavutil

        self.mav = mavutil.mavlink_connection(f"udpin:127.0.0.1:{self.gcs_port}", source_system=255, source_component=190)
        if not self.mav.wait_heartbeat(timeout=timeout_s):
            raise TimeoutError("no heartbeat from PX4")
        self._stop.clear()
        self._rx = threading.Thread(target=self._recv_loop, daemon=True)
        self._rx.start()
        self._gcs = threading.Thread(target=self._gcs_heartbeat, daemon=True)
        self._gcs.start()
        self._request_streams()

    def stop(self) -> None:
        self._manual_on.clear()
        self._stop.set()
        if self.proc and self.proc.poll() is None:
            os.killpg(self.proc.pid, signal.SIGINT)
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)
                self.proc.wait()
        if self.mav:
            self.mav.close()
        if getattr(self, "_console", None):
            self._console.close()

    def reset(self) -> None:
        self.stop()
        self.telemetry = Telemetry()
        self.start()

    # ---------- receive ----------
    def _recv_loop(self) -> None:
        while not self._stop.is_set():
            try:
                msg = self.mav.recv_match(blocking=True, timeout=0.5)
            except Exception:
                continue
            if msg is None:
                continue
            t = msg.get_type()
            if t == "HEARTBEAT" and msg.get_srcComponent() == 1 and msg.get_srcSystem() == self.mav.target_system:
                armed = bool(msg.base_mode & 128)
                mode = decode_mode(msg.custom_mode)
                if mode != self.state["mode"] or armed != self.state["armed"]:
                    self.telemetry.add(t=self.state["t"], kind="mode", mode=mode, armed=armed)
                self.state.update(mode=mode, armed=armed)
            elif t == "SYSTEM_TIME":
                self.state["t"] = msg.time_boot_ms / 1000.0
            elif t == "GLOBAL_POSITION_INT":
                self.state["t"] = msg.time_boot_ms / 1000.0
                self.state["alt"] = msg.relative_alt / 1000.0
                self.telemetry.add(t=self.state["t"], kind="pos", alt=self.state["alt"], lat=msg.lat / 1e7, lon=msg.lon / 1e7)
            elif t == "EXTENDED_SYS_STATE":
                landed = LANDED_STATES.get(msg.landed_state, str(msg.landed_state))
                if landed != self.state["landed"]:
                    self.telemetry.add(t=self.state["t"], kind="landed", landed=landed)
                self.state["landed"] = landed
            elif t == "SYS_STATUS":
                if msg.battery_remaining != self.state["battery"]:
                    self.telemetry.add(t=self.state["t"], kind="battery", remaining=msg.battery_remaining)
                self.state["battery"] = msg.battery_remaining
            elif t == "STATUSTEXT":
                self.telemetry.add(t=self.state["t"], kind="text", severity=msg.severity, text=msg.text)
            elif t == "PARAM_VALUE":
                value: float = msg.param_value
                if msg.param_type in (1, 2, 3, 4, 5, 6):  # int types arrive bytewise packed in the float
                    import struct

                    value = struct.unpack("<i", struct.pack("<f", msg.param_value))[0]
                with self._cond:
                    self._params[msg.param_id] = value
                    self._cond.notify_all()
            elif t == "COMMAND_ACK":
                with self._cond:
                    self._acks[msg.command] = msg.result
                    self._cond.notify_all()
            elif t in ("MISSION_REQUEST_INT", "MISSION_REQUEST", "MISSION_ACK"):
                with self._cond:
                    self._mission_req.append(msg)
                    self._cond.notify_all()

    def _gcs_heartbeat(self) -> None:
        from pymavlink import mavutil

        while not self._stop.is_set():
            self.mav.mav.heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS, mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
            time.sleep(1.0)

    def _request_streams(self) -> None:
        from pymavlink import mavutil

        for msg_id, hz in ((33, 10), (245, 5), (1, 2), (2, 2)):  # GLOBAL_POSITION_INT, EXTENDED_SYS_STATE, SYS_STATUS, SYSTEM_TIME
            self.command(mavutil.mavlink.MAV_CMD_SET_MESSAGE_INTERVAL, msg_id, int(1e6 / hz), wait_ack=False)

    # ---------- commands ----------
    def command(self, cmd: int, *params: float, wait_ack: bool = True, timeout_s: float = 5.0) -> int | None:
        p = list(params) + [0.0] * (7 - len(params))
        with self._cond:
            self._acks.pop(cmd, None)
        self.mav.mav.command_long_send(self.mav.target_system, self.mav.target_component, cmd, 0, *p)
        if not wait_ack:
            return None
        deadline = time.time() + timeout_s
        with self._cond:
            while cmd not in self._acks:
                left = deadline - time.time()
                if left <= 0:
                    raise TimeoutError(f"no COMMAND_ACK for {cmd}")
                self._cond.wait(left)
            return self._acks[cmd]

    def read_param(self, name: str, timeout_s: float = 5.0) -> float:
        with self._cond:
            self._params.pop(name, None)
        self.mav.mav.param_request_read_send(self.mav.target_system, self.mav.target_component, name.encode(), -1)
        deadline = time.time() + timeout_s
        with self._cond:
            while name not in self._params:
                left = deadline - time.time()
                if left <= 0:
                    raise TimeoutError(f"no PARAM_VALUE for {name}")
                self._cond.wait(left)
            return self._params[name]

    def set_param(self, name: str, value: Any, timeout_s: float = 5.0) -> float:
        from pymavlink import mavutil

        is_int = isinstance(value, int) and not isinstance(value, bool)
        ptype = mavutil.mavlink.MAV_PARAM_TYPE_INT32 if is_int else mavutil.mavlink.MAV_PARAM_TYPE_REAL32
        if is_int:  # PX4 sends int params bytewise packed into the float field
            import struct

            wire = struct.unpack("<f", struct.pack("<i", value))[0]
        else:
            wire = float(value)
        for _ in range(3):
            with self._cond:
                self._params.pop(name, None)
            self.mav.mav.param_set_send(self.mav.target_system, self.mav.target_component, name.encode(), wire, ptype)
            deadline = time.time() + timeout_s
            with self._cond:
                while name not in self._params and time.time() < deadline:
                    self._cond.wait(0.2)
                got = self._params.get(name)
            if got is not None and abs(float(got) - float(value)) < 1e-4:
                self.telemetry.add(t=self.state["t"], kind="param", name=name, value=value)
                return got
        raise RuntimeError(f"PX4 did not confirm {name}={value} (last value {got})")

    def set_mode(self, name: str) -> None:
        from pymavlink import mavutil

        main, sub = _SET_MODE[name]
        self.command(mavutil.mavlink.MAV_CMD_DO_SET_MODE, mavutil.mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED, main, sub)

    def arm(self, timeout_s: float = 30.0) -> None:
        from pymavlink import mavutil

        deadline = time.time() + timeout_s
        while time.time() < deadline:
            res = self.command(mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM, 1)
            if res == 0 and self.wait_for(lambda s: s["armed"], 3):
                return
            time.sleep(1.0)
        raise TimeoutError("vehicle would not arm (see px4_console.log and STATUSTEXT)")

    def takeoff(self, alt_m: float = 10.0, timeout_s: float = 60.0) -> None:
        from pymavlink import mavutil

        self.set_param("MIS_TAKEOFF_ALT", float(alt_m))
        self.arm()
        self.command(mavutil.mavlink.MAV_CMD_NAV_TAKEOFF, 0, 0, 0, float("nan"), float("nan"), float("nan"), float("nan"))
        if not self.wait_for(lambda s: (s["alt"] or 0) > alt_m * 0.9, timeout_s):
            raise TimeoutError("takeoff did not reach altitude")

    def upload_mission(self, waypoints: list[tuple[float, float, float]], timeout_s: float = 10.0) -> None:
        """Upload takeoff + waypoints (lat, lon, rel alt)."""
        from pymavlink import mavutil

        m = mavutil.mavlink
        items = [(m.MAV_CMD_NAV_TAKEOFF, *waypoints[0])] + [(m.MAV_CMD_NAV_WAYPOINT, *wp) for wp in waypoints]
        with self._cond:
            self._mission_req.clear()
        self.mav.mav.mission_count_send(self.mav.target_system, self.mav.target_component, len(items), 0)
        sent = set()
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            with self._cond:
                if not self._mission_req:
                    self._cond.wait(0.5)
                    continue
                msg = self._mission_req.pop(0)
            if msg.get_type() == "MISSION_ACK":
                if msg.type != 0:
                    raise RuntimeError(f"mission rejected: {msg.type}")
                if len(sent) == len(items):
                    return
                continue
            seq = msg.seq
            cmd, lat, lon, alt = items[seq]
            self.mav.mav.mission_item_int_send(
                self.mav.target_system, self.mav.target_component, seq, m.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT, cmd,
                0, 1, 0, 0, 0, float("nan"), int(lat * 1e7), int(lon * 1e7), alt, 0,
            )
            sent.add(seq)
        raise TimeoutError("mission upload timed out")

    def home(self) -> tuple[float, float]:
        if not self.wait_for(lambda s: s["alt"] is not None, 30):
            raise TimeoutError("no position")
        for row in reversed(self.telemetry.snapshot()):
            if row["kind"] == "pos":
                return row["lat"], row["lon"]
        raise RuntimeError("no position sample")

    # ---------- stick input (MAVLink manual control, COM_RC_IN_MODE=1 in SITL) ----------
    def start_manual_control(self) -> None:
        def loop() -> None:
            while self._manual_on.is_set() and not self._stop.is_set():
                self.mav.mav.manual_control_send(self.mav.target_system, 0, 0, 500, 0, 0)
                time.sleep(0.05 / max(self.speed_factor, 1.0))

        self._manual_on.set()
        self._manual = threading.Thread(target=loop, daemon=True)
        self._manual.start()

    def stop_manual_control(self) -> None:
        self._manual_on.clear()
        self.telemetry.add(t=self.state["t"], kind="inject", what="manual_control_stopped")

    # ---------- failures ----------
    def inject_failure(self, component: str, failure_type: str, instance: int | None = None) -> int | None:
        from pymavlink import mavutil

        res = self.command(
            mavutil.mavlink.MAV_CMD_INJECT_FAILURE, FAILURE_UNITS[component], FAILURE_TYPES[failure_type], instance or 0
        )
        self.telemetry.add(t=self.state["t"], kind="inject", what=f"{component}:{failure_type}", instance=instance, ack=res)
        return res

    def clear_failure(self, component: str, instance: int | None = None) -> int | None:
        return self.inject_failure(component, "ok", instance)

    # ---------- helpers ----------
    def wait_for(self, pred: Any, timeout_s: float) -> bool:
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            if pred(self.state):
                return True
            time.sleep(0.1)
        return False

    def save_telemetry(self, path: Path) -> None:
        with path.open("w", encoding="utf-8") as f:
            for row in self.telemetry.snapshot():
                f.write(json.dumps(row) + "\n")

    def latest_ulog(self) -> Path | None:
        logs = sorted((self.run_dir / "rootfs" / "fs" / "log").rglob("*.ulg"), key=lambda p: p.stat().st_mtime)
        return logs[-1] if logs else None

    def run_scenario(self, scenario: Scenario) -> Outcome:  # implemented by the runner (runner.py)
        raise NotImplementedError("use skyproof.runner.run_scenario")
