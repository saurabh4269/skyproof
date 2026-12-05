# Results

Every run below was flown for real in PX4 SITL with the SIH simulator (PX4-Autopilot main @ 96e2f636,
`sihsim_quadx`, real time, on a Debian box) on 6 Dec 2026. Each scenario folder has `telemetry.jsonl` (what
the recorder saw over MAVLink, stamped with vehicle boot time), `px4_console.log` and `result.json`
(parameters read back from PX4, expected action, verdict). ULogs (11-41 MB each) are kept out of git.

| Run | Safe scenarios | Notes |
|---|---|---|
| [`2026-12-06_firmware-defaults`](2026-12-06_firmware-defaults/summary.md) | **2/4** | Battery critical: firmware default `COM_LOW_BAT_ACT=0` only warns; the vehicle finished its mission and loitered at 20 m with a critical battery. Motor out: the quad fell from 10 m (up to 6.8 m/s) and stayed armed on the ground. |
| [`2026-12-06_patched`](2026-12-06_patched/summary.md) | **3/4** | Patch [`battery-and-motor`](../patches/battery-and-motor.yaml), approved with `--approve`. Battery critical now returns (RTL 5.9 s after the fault, landed and disarmed at 49.9 s). Motor out still fails, see below. |
| [`2026-12-06_guard-refusal`](2026-12-06_guard-refusal/audit.jsonl) | n/a | The guard refused [`unsafe-example`](../patches/unsafe-example.yaml) (`COM_LOW_BAT_ACT=0`) before anything ran. |

What is still open:

- **Motor out on a quadrotor is not fixed by parameters, and skyproof says so rather than claiming a fix.** `FD_ACT_EN` detects motor failure from ESC current, and SIH does not simulate ESC current, so the detector never fires in this simulator. Even with detection, a quad cannot hold attitude on three motors. To test this properly we need a hexarotor (`sihsim_hex`), or a simulator that reports ESC current.
- The `firmware-defaults` run was re-judged from its saved telemetry with `skyproof judge` after two judge fixes: the PX4 Descend sub-mode (20) was mapped, and fall detection was added. The vehicle was not re-flown. The `patched` run was judged by the fixed code from the start.
- The patch was written by hand from the PX4 docs. The LLM and SIE steps that would propose it are not built yet.
