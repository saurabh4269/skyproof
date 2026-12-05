# skyproof

**An agent that proves a drone's failsafes actually fire.** It breaks a simulated PX4 vehicle on purpose, checks what the vehicle really does, fixes the configuration gaps it finds (with a person's approval), and re-runs the same faults to show the fix worked.

> **Status: in active development** (Infer-a-Thon, Track 2: Agentic Engineering). Real today: a headless PX4 SITL + SIH simulator driven over MAVLink, four fault scenarios flown and judged from telemetry, a guarded parameter patch, and parameter diagnosis with a BM25 baseline. Not built yet: the LLM planner and the SIE models (no SIE key yet). See [Status](#status) and [results/](results/README.md).

## Measured so far (6 Dec 2026, PX4 main @ 96e2f636, `sihsim_quadx`)

| Scenario | Firmware-default params | After patch `battery-and-motor` |
|---|---|---|
| Stick input lost in Position mode | PASS: Return 6.1 s after loss, landed and disarmed at 24.1 s | PASS (6.0 s / 24.0 s) |
| GPS lost mid-mission | PASS: Descend 5.4 s after loss, landed at 0.19 m/s, disarmed at 39.4 s | PASS (5.5 s / 37.5 s) |
| Battery critical mid-mission | **FAIL**: `COM_LOW_BAT_ACT=0` only warns, so the vehicle finished the mission and loitered at 20 m | PASS: Return 5.9 s after the fault, disarmed at 49.9 s |
| One motor stops while hovering | **FAIL**: fell from 10 m at up to 6.8 m/s, stayed armed | **FAIL**: not fixable by parameters on a quad, and SIH has no ESC current for `FD_ACT_EN` to detect |
| **Safe** | **2/4** | **3/4** |

The guard also refused a patch that set `COM_LOW_BAT_ACT=0` before anything ran. Diagnosis (which parameter governs a failure) over the 2,034 parameters in the checkout: the BM25 baseline finds the right parameter in its top 5 for 3 of 4 scenarios. The motor case is the miss. The SIE embed + rerank comparison is waiting on a key.

Superlinked has permission to republish this project as an example.

- **Workflow:** A UAV avionics / flight-safety engineer, before first flight and after every parameter change. Today they read the PX4 docs, set failsafe parameters by hand in QGroundControl, test RC loss on the bench, and find the gaps in forum threads after a flyaway or a crash.
- **Input:** A vehicle's parameter file, a PX4-Autopilot checkout (parameter metadata, docs, commander source) and a running PX4 SITL simulation.
- **Action:** Builds a fault matrix for that vehicle, injects each fault into the simulator, and proposes a parameter patch for every scenario where the vehicle does not do the right thing. A person approves the patch. The agent then re-runs the failed scenarios.
- **Proof:** Each scenario passes or fails on measured telemetry (nav state transitions, landed state, time to respond), not on what a model says. The headline number will be scenarios passing before and after the patch, plus how often SIE retrieval finds the right governing parameter compared with no retrieval.

## Why

Failsafe settings in PX4 are spread over dozens of parameters with interacting conditions (flight mode, home position set or not, link type, which sensor failed). Getting one wrong looks fine on the bench and fails in the air. PX4 forum threads such as ["RC Loss failsafe not triggered"](https://github.com/PX4/PX4-Autopilot/issues/12015) and ["Link loss behaviour in position mode not working"](https://discuss.px4.io/t/link-loss-behaviour-in-position-mode-not-working-quadcopter/7660) show people finding this out after the fact. PX4 can already inject faults in simulation ([failure injection docs](https://docs.px4.io/main/en/debug/failure_injection)), but someone still has to decide which faults to run, read what happened, and work out which parameter to change.

## How it works (design)

1. **Plan.** Read the vehicle's parameters and build a fault matrix from `scenarios/`, extended from the docs.
2. **Break it.** Inject a fault in PX4 SITL (SIH simulator, headless), over MAVLink.
3. **Observe.** Read nav state, landed state and time to respond from telemetry and the ULog. Pass or fail against the scenario's expectation.
4. **Diagnose.** For a failed scenario, find which parameters govern that behaviour. This is the SIE retrieval step.
5. **Propose and ask.** Draft a parameter patch. The guard checks it, a person approves it.
6. **Re-run.** Apply the patch to the simulator only, re-run the failed scenarios, report before and after.

Every tool call goes through the guard and the audit log (`src/skyproof/agent.py`).

### Where SIE and the LLM are used

| Step | Who does it |
|---|---|
| Find the parameters that explain a failed behaviour: embed the PX4 parameter metadata and docs, then rerank | SIE embedding + reranker (`Qwen/Qwen3-Embedding-4B`, `Qwen/Qwen3-Reranker-4B`, see `src/skyproof/knowledge.py`) |
| Pull the failsafe events out of SITL console and ULog text | SIE extraction (planned) |
| Label an outcome (correct response, wrong response, no response) | SIE classify / decide (planned) |
| Second opinion on what the agent is about to run | SIE guard model (planned), on top of the deterministic guard that exists |
| Plan the fault matrix, reason about interacting parameters, write the patch | A frontier LLM (planned) |

### Safety

- Simulator only. The guard refuses any target that is not the simulator.
- Parameter changes always wait for a person's yes.
- Changes that would disable or weaken a failsafe are refused outright, and so are reboots, parameter resets, flashing and motor kills.
- Every proposal, decision and result is appended to a JSONL audit log.

## Closest existing work

- [drone-mission-sim-tests](https://github.com/Alexli18/drone-mission-sim-tests) launches PX4 SITL, injects failures and asserts a configured failsafe response. Its scenarios are written by hand.
- [paramguard](https://github.com/ahmed-hashim-pro/paramguard) statically checks PX4 parameter values and blocks unsafe failsafe settings.
- Flight-log post-mortem tools such as [ulog-why](https://github.com/reacherwu/ulog-why) and [flightmortem](https://github.com/raydeoliveira/flightmortem) explain a crash after it happened.

skyproof aims at what none of them do together: derive the tests from the vehicle's own configuration and the PX4 docs, find the parameter behind each failure, propose the fix, and prove it in the same simulator.

## Status

Real and run on the box:
- `scripts/setup_px4_sih.sh` builds PX4 SITL with SIH on Debian.
- `sim.py` is a PX4 SIH adapter over pymavlink. It does start/stop in a fresh directory per run, params (with read-back), arming, takeoff, mission upload, MAVLink stick input, failure injection (`MAV_CMD_INJECT_FAILURE`), and a telemetry recorder.
- `runner.py`, `expectations.py`, `judge.py`: fly a scenario, inject the fault, and judge two things from telemetry. First, did the vehicle do what its own parameters say (mapped from PX4 `commander_params.yaml` and `safety.md`)? Second, was that safe under `policy.yaml` (protective mode within 15 s, ends landed and disarmed, no fall faster than 5 m/s)?
- `skyproof run --patch ... --approve`: patches pass the guard first and need a person's approval. Everything goes to `audit.jsonl`.
- `skyproof diagnose`: indexes the PX4 parameter metadata and ranks the parameters behind each unsafe scenario. It uses SIE when `SIE_API_KEY` or `SIE_BASE_URL` is set, otherwise BM25, and labels which one it used.
- 13 unit tests (guard, agent loop, retrieval, judge).

Not done:
- An SIE key, and the SIE embed + rerank run (code exists, tested only against a fake). SIE extraction / classify / guard steps.
- The LLM planner. Patches are hand-written from the PX4 docs today.
- The motor-out scenario on a hexarotor (`sihsim_hex`), where a parameter fix (`CA_FAILURE_MODE`) can actually be tested.
- Wiring the CLI flow through the `agent.py` loop end to end; the CLI uses the guard and audit log directly today.

## Roadmap

1. SIE key, then SIE embed + rerank diagnosis compared with the BM25 baseline (hit@k).
2. LLM planner: read a failed run plus diagnosis candidates, propose a patch, guard, approval, re-fly.
3. More scenarios: datalink loss, hexarotor motor out, geofence, RC loss in Mission with `COM_RCL_EXCEPT`.
4. Demo video.

## Run

```bash
scripts/setup_px4_sih.sh                     # PX4 SITL + SIH build and Python env (.venv)
. .venv/bin/activate
pytest
skyproof scenarios
skyproof run --vehicle vehicles/px4_firmware_defaults.yaml --out results/my-run
skyproof run --vehicle vehicles/px4_firmware_defaults.yaml --patch patches/battery-and-motor.yaml --out results/my-run-patched
skyproof diagnose --run results/my-run --all # SIE if configured in .env, else BM25
skyproof check-sie                           # one live embed + rerank call (needs SIE_API_KEY)
```
