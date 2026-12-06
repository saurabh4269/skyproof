# skyproof

**An agent that proves a drone's failsafes actually fire.** It breaks a simulated PX4 vehicle on purpose, checks what the vehicle really does, fixes the configuration gaps it finds (with a person's approval), and re-runs the same faults to show the fix worked.

- **Workflow:** A UAV avionics / flight-safety engineer, before first flight and after every parameter change. Today they read the PX4 docs, set failsafe parameters by hand in QGroundControl, test RC loss on the bench, and find the gaps in forum threads after a flyaway or a crash.
- **Input:** A vehicle's parameter file, a PX4-Autopilot checkout (parameter metadata, docs, commander source) and a running PX4 SITL simulation.
- **Action:** Builds a fault matrix for that vehicle, injects each fault into the simulator, and proposes a parameter patch for every scenario where the vehicle does not do the right thing. A person approves the patch. The agent then re-runs the failed scenarios.
- **Proof:** Each scenario passes or fails on measured telemetry (mode changes, landed state, time to respond, descent rate), not on what a model says. Headline numbers: battery-critical goes from FAIL to PASS after the agent's patch, in a fresh PX4 run. SIE finds the governing parameter in its top 5 for 0.88 of symptom queries, against 0.59 for a BM25 baseline, searching 2,034 PX4 parameters.

> **Status: in active development** (Infer-a-Thon, Track 2: Agentic Engineering). Every model call in the loop is an SIE (Superlinked Inference Engine) call: encode, score, extract and generate. The primary backend is **SIE Serverless**. A self-hosted `sie-server` on CPU is an optional second backend. If SIE is not reachable the agent stops and says why; there is no fallback. See [Status](#status) and [results/](results/README.md).

## What SIE does in the loop

`skyproof agent --run <saved run> [--fly]` runs the steps below. Each step goes through the guard and the audit log (`agent.run_agent`). Every SIE call is printed as `[SIE <task> <model> @ <backend>, <latency>]` and logged to `sie_calls.jsonl`.

| Step | SIE call | Model (Serverless) | What it decides |
|---|---|---|---|
| `read_flight` | `extract`, typed decision | `fastino/GLiNER2.5-Decide` | Did the vehicle switch to Return, Land or Descend after the fault? This is checked against the telemetry judge, and a disagreement is flagged for a person. |
| `read_flight` | `extract`, GLiNER2 schema | `fastino/gliner2-large-v1` | Facts from the vehicle's own messages: warning, failsafe action, hold time |
| `search_params` | `encode`, then `score` | `Qwen/Qwen3-Embedding-4B`, `Qwen/Qwen3-Reranker-4B` | Which of the 2,034 PX4 parameters governs this failure (dense shortlist of 30, then rerank) |
| `propose_fix` | `generate` (chat completions) | `Qwen/Qwen3.8-27B-FP8` | The planner. It reads the failed test, the telemetry and the SIE search results with their docs and values, and proposes one change as JSON. The change is rejected if the parameter is not in the search results or the value is not valid. |
| `propose_fix`, `apply_param_patch` | `extract`, typed decision on each value label | `fastino/GLiNER2.5-Decide` | What the old and new value do (nothing / warn / hold / return-or-land / terminate). The guard refuses a patch, before a person sees it, if SIE says the new value is weaker. This runs after the hard rules in `policy.yaml`. |

SIE labels what a value does, and plain code compares the labels. The telemetry judge, not SIE, decides pass or fail.

### Measured on labelled data (6 Dec 2026)

Full tables: [results/sie_eval_serverless.md](results/sie_eval_serverless.md) and [results/sie_eval_self_hosted.md](results/sie_eval_self_hosted.md). Reproduce with `skyproof eval-sie`.

| Task | SIE Serverless | SIE self-hosted (CPU) | Baseline |
|---|---|---|---|
| Find the governing parameter: 17 symptom queries ([eval/diagnosis_queries.yaml](eval/diagnosis_queries.yaml)), hit@1 / hit@5 / MRR | 0.29 / **0.88** / 0.58 | 0.47 / 0.71 / 0.58 | BM25: 0.24 / 0.59 / 0.40 |
| Protective action yes/no, 8 real flights (judge is ground truth) | 7/8 | 8/8 | |
| Patch guard: 20 labelled changes ([eval/patch_risk.yaml](eval/patch_risk.yaml)) | 18/20 (caught 7/9 weakening, 0/11 false alarms) | 19/20 (8/9, 0/11) | Hard rules catch only the values listed in `policy.yaml` |
| What happened (returned / landed / kept flying / fell), 8 flights | 3/8 | 3/8 | |

Self-hosted used `intfloat/e5-base-v2`, `BAAI/bge-reranker-base`, `convaiinnovations/laya-typed-decisions` and `fastino/gliner2-base-v1`.

Weak spots, stated plainly:
- The Qwen3 reranker gives near-1.0 scores to its whole top 5, so its hit@1 is lower than the small self-hosted reranker's. Its top 5 is better.
- Neither backend tells Return from Land well from text, so the outcome label is printed but no decision uses it.
- Both guards missed `FD_ACT_EN 1 → 0`, which turns motor failure detection off. It is now a hard rule.
- Serverless also missed `COM_FAIL_ACT_T 5 → 25` (a longer hold before acting).
- Serverless said the vehicle took a protective action in the unpatched battery flight, where it did not. In the agent that shows up as a flagged disagreement with the judge.
- 15 of the 17 diagnosis queries were written by us from PX4's `safety.md`; 2 are real forum titles.

### A fresh run with SIE in the loop (Serverless)

`skyproof agent --sie serverless --run results/2026-12-06_firmware-defaults --approve --fly` ([results/2026-12-06_agent-serverless](results/2026-12-06_agent-serverless/), 20 SIE calls):

1. SIE read the 4 flights. It agreed with the judge on 3 and flagged battery-critical as a disagreement.
2. For battery-critical, SIE search ranked `COM_LOW_BAT_ACT` first. The SIE planner (`Qwen3.8-27B`) proposed `COM_LOW_BAT_ACT 0 → 3`. SIE decide confirmed the change goes from "warning" to "return or land".
3. For motor-out, SIE search ranked `CA_FAILURE_MODE`, `COM_ACT_FAIL_ACT` and `FD_ACT_EN` top 5. The planner proposed `FD_ACT_EN 0 → 1` (turn on motor failure detection).
4. The hard rules and the SIE second opinion passed both changes, and they were approved with `--approve`.
5. Re-flown in PX4 SIH:
   - Battery-critical is now **PASS**: Return 5.7 s after the fault, touchdown at 0.1 m/s, disarmed at 49.7 s.
   - Motor-out is still **FAIL** (fell at 6.78 m/s). SIH has no ESC current, so detection never fires, and a quad can't hold itself on three motors anyway. The patch does not hide this.

The same loop on self-hosted SIE ([results/2026-12-06_agent-self-hosted](results/2026-12-06_agent-self-hosted/), 26 calls) used value labels instead of a generate model, because there is no generate model on that box. It proposed `COM_LOW_BAT_ACT 0 → 3` and `COM_ACT_FAIL_ACT 0 → 3`, with the same re-flight results.

`skyproof check-patch --patch patches/quiet-weakening.yaml` demonstrates the guard on changes that are not on the hard-rule list. SIE refuses `COM_RC_LOSS_T 0.5 → 30` and `GF_ACTION 2 → 0`. `COM_LOW_BAT_ACT 0 → 2` passes and waits for a person.

## Measured flights (6 Dec 2026, PX4 main @ 96e2f636, `sihsim_quadx`)

| Scenario | Firmware-default params | Hand-written patch `battery-and-motor` | Agent's patch (SIE Serverless) |
|---|---|---|---|
| Stick input lost in Position mode | PASS: Return 6.1 s after loss, landed and disarmed at 24.1 s | PASS (6.0 s / 24.0 s) | not re-flown (was safe) |
| GPS lost mid-mission | PASS: Descend 5.4 s after loss, landed at 0.19 m/s, disarmed at 39.4 s | PASS (5.5 s / 37.5 s) | not re-flown (was safe) |
| Battery critical mid-mission | **FAIL**: `COM_LOW_BAT_ACT=0` only warns, so the vehicle finished the mission and loitered at 20 m | PASS: Return 5.9 s, disarmed at 49.9 s | PASS: Return 5.7 s, disarmed at 49.7 s |
| One motor stops while hovering | **FAIL**: fell from 10 m at up to 6.8 m/s, stayed armed | **FAIL** | **FAIL** (6.78 m/s); not fixable by parameters on a quad in SIH |
| **Safe** | **2/4** | **3/4** | **3/4** |

The guard also refused a patch that set `COM_LOW_BAT_ACT=0` before anything ran.

Superlinked has permission to republish this project as an example.

## Why

Failsafe settings in PX4 are spread over dozens of parameters with interacting conditions (flight mode, home position set or not, link type, which sensor failed). Getting one wrong looks fine on the bench and fails in the air. PX4 forum threads such as ["RC Loss failsafe not triggered"](https://github.com/PX4/PX4-Autopilot/issues/12015) and ["Link loss behaviour in position mode not working"](https://discuss.px4.io/t/link-loss-behaviour-in-position-mode-not-working-quadcopter/7660) show people finding this out after the fact. PX4 can already inject faults in simulation ([failure injection docs](https://docs.px4.io/main/en/debug/failure_injection)), but someone still has to decide which faults to run, read what happened, and work out which parameter to change.

## How it works (design)

1. **Plan.** Read the vehicle's parameters and build a fault matrix from `scenarios/`, extended from the docs.
2. **Break it.** Inject a fault in PX4 SITL (SIH simulator, headless), over MAVLink.
3. **Observe.** Read nav state, landed state and time to respond from telemetry and the ULog. Pass or fail against the scenario's expectation.
4. **Diagnose.** For a failed scenario, find which parameters govern that behaviour (SIE encode + score).
5. **Propose and ask.** Draft a parameter patch from what SIE says each value does. The guard checks it (hard rules, then SIE), and a person approves it.
6. **Re-run.** Apply the patch to the simulator only, re-run the failed scenarios, report before and after.

Every tool call goes through the guard and the audit log (`src/skyproof/agent.py`).

### The planner

The order of steps is fixed (`sie_agent.ScriptedPlanner`). The patch itself comes from an SIE generate model. The fault matrix is still written by hand in `scenarios/`.

### Safety

- Simulator only. The guard refuses any target that is not the simulator.
- Parameter changes always wait for a person's yes.
- Changes that would disable or weaken a failsafe are refused outright: values listed in `policy.yaml` by the hard rules, and anything else SIE judges weaker than the current value. Reboots, parameter resets, flashing and motor kills are refused too.
- Every proposal, decision and result is appended to a JSONL audit log.

## Closest existing work

- [drone-mission-sim-tests](https://github.com/Alexli18/drone-mission-sim-tests) launches PX4 SITL, injects failures and asserts a configured failsafe response. Its scenarios are written by hand.
- [paramguard](https://github.com/ahmed-hashim-pro/paramguard) statically checks PX4 parameter values and blocks unsafe failsafe settings.
- Flight-log post-mortem tools such as [ulog-why](https://github.com/reacherwu/ulog-why) and [flightmortem](https://github.com/raydeoliveira/flightmortem) explain a crash after it happened.

skyproof aims at what none of them do together: derive the tests from the vehicle's own configuration and the PX4 docs, find the parameter behind each failure, propose the fix, and prove it in the same simulator.

## Status

Real and run on the box:
- `scripts/setup_px4_sih.sh` builds PX4 SITL with SIH on Debian.
- `sim.py` is a PX4 SIH adapter over pymavlink. It runs each flight in a fresh directory and handles:
  - params, with read-back
  - arming, takeoff and mission upload
  - MAVLink stick input
  - failure injection (`MAV_CMD_INJECT_FAILURE`)
  - a telemetry recorder
- `runner.py`, `expectations.py`, `judge.py` fly a scenario, inject the fault, and judge it from telemetry. The judge checks that the vehicle did what its own parameters say, and that the result is safe under `policy.yaml`.
- `sie_client.py`, `sie_steps.py`, `sie_agent.py`: the SIE connection (Serverless, or self-hosted; no fallback), the SIE steps, and `skyproof agent`.
- `skyproof eval-sie` measures every SIE step on labelled data. BM25 is the labelled no-SIE baseline.
- `skyproof diagnose` uses SIE; `skyproof diagnose --baseline bm25` runs the baseline. Also `skyproof check-patch`, `skyproof check-sie`, and `skyproof run --patch ... --approve`.
- 17 unit tests: guard, agent loop, judge, the SIE steps against a fake client, and a test that nothing falls back when SIE is missing.

Not done:
- Motor-out on a hexarotor (`sihsim_hex`), where `CA_FAILURE_MODE` can actually help.
- The SIE planner choosing the fault matrix (scenarios are hand-written).
- More scenarios: datalink loss, geofence, and RC loss in Mission with `COM_RCL_EXCEPT`.
- Demo video.

## Run

```bash
scripts/setup_px4_sih.sh                     # PX4 SITL + SIH build and Python env (.venv)
. .venv/bin/activate && pytest

export SIE_API_KEY=...                       # SIE Serverless (or put the key in ../.sie_key; never committed)
skyproof check-sie                           # one call to each SIE model

skyproof run --vehicle vehicles/px4_firmware_defaults.yaml --out results/my-run
skyproof agent --run results/my-run --fly    # SIE reads, searches, proposes, guards; asks you; re-flies
skyproof check-patch --patch patches/quiet-weakening.yaml
skyproof eval-sie                            # SIE vs BM25 -> results/sie_eval_<backend>.md

# Optional: self-hosted SIE on CPU instead of Serverless
uv pip install --torch-backend cpu "sie-server[local]" gliner gliclass   # in its own venv
sie-server serve --host 127.0.0.1 --port 8080 --device cpu &
SIE_BASE_URL=http://127.0.0.1:8080 skyproof agent --sie self_hosted --run results/my-run
```
