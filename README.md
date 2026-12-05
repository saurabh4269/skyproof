# skyproof

**An agent that proves a drone's failsafes actually fire.** It breaks a simulated PX4 vehicle on purpose, checks what the vehicle really does, fixes the configuration gaps it finds (with a person's approval), and re-runs the same faults to show the fix worked.

> **Status: in active development** (Infer-a-Thon, Track 2: Agentic Engineering). What exists today is the skeleton listed under [Status](#status). The simulator adapter, the fault runs and the LLM planner are not built yet, and no results have been measured.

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

Done:
- Project skeleton, MIT licence.
- Agent loop with guard, approval hook and audit log (`agent.py`, `guard.py`, `audit.py`), with unit tests using a scripted planner.
- SIE client setup (`sie_client.py`) and two-stage parameter retrieval (`knowledge.py`), tested against a fake SIE only. Not yet run against live SIE.
- Fault scenario format and a four-scenario starter matrix (`scenarios/`).
- `scripts/setup_px4_sih.sh`, written but not yet run.

Not done:
- PX4 SIH simulator adapter (`sim.py` is an interface plus a stub).
- Running any fault scenario.
- LLM planner, SIE extraction / classify / guard steps.
- Measurements, demo, parameter-name mapping for the PX4 version under test.

## Roadmap

1. SIH adapter over MAVLink; run the first fault and read the response.
2. Index PX4 parameter metadata; measure retrieval with and without SIE.
3. Full fault matrix; before/after pass rates on a deliberately misconfigured vehicle and on real parameter files from public forum threads.
4. LLM planner and patch writer; human approval flow.
5. Demo: three real cases end to end, one blocked unsafe action, one "not sure" case.

## Run

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env        # set SIE_API_KEY (console.superlinked.com) or SIE_BASE_URL
pytest
skyproof scenarios
skyproof check-sie          # one live embed + rerank call
```
