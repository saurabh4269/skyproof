"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .scenarios import load_scenarios


def _summary_md(title: str, vehicle: dict, results: list[dict]) -> str:
    lines = [f"# {title}", "", f"Vehicle profile: `{vehicle['name']}`", "",
             "| Scenario | Params say | Vehicle did (first protective mode, s after fault) | Ended landed+disarmed (s) | Matches params | Safe (policy) |",
             "|---|---|---|---|---|---|"]
    for r in results:
        if "verdict" not in r:
            lines.append(f"| {r['scenario']} | | ERROR: {r.get('error')} | | | FAIL |")
            continue
        v, e = r["verdict"], r["expected"]
        did = f"{v['first_action_mode']} @ {v['time_to_action_s']}s" if v["first_action_mode"] else "no protective mode"
        lines.append(
            f"| {r['scenario']} | {e['action']} ({e['source']}) | {did} | {v['time_to_disarm_s'] if v['ended_on_ground_disarmed'] else 'no'} | "
            f"{'yes' if v['config_consistent'] else 'NO'} | {'PASS' if v['safe'] else 'FAIL'} |"
        )
    passed = sum(1 for r in results if r.get("passed"))
    lines += ["", f"**{passed}/{len(results)} scenarios safe.**", ""]
    for r in results:
        if r.get("verdict", {}).get("reasons"):
            lines.append(f"- {r['scenario']}: " + "; ".join(r["verdict"]["reasons"]))
    return "\n".join(lines) + "\n"


def _repo() -> Path:
    from .sie_client import REPO

    return REPO


def _sie_or_exit(prefer: str | None):
    """SIE is required: connect or stop with the reason. Never falls back."""
    from .sie_client import SIEUnavailable, connect
    from .sie_steps import SIE

    try:
        client, backend = connect(prefer)
    except SIEUnavailable as exc:
        print(f"SIE is required and not reachable: {exc}", file=sys.stderr)
        raise SystemExit(2)
    print(f"SIE backend: {backend.kind} ({backend.where})")
    print(f"  models: embed={backend.models.embed} rerank={backend.models.rerank} decide={backend.models.decide} extract={backend.models.extract} plan={backend.models.plan or '(none: rule-based on SIE labels)'}")
    return SIE(client, backend), backend


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="skyproof")
    sub = parser.add_subparsers(dest="cmd", required=True)
    cs = sub.add_parser("check-sie", help="call every SIE model once (encode, score, extract) and print what answered")
    cs.add_argument("--sie", choices=["self_hosted", "serverless"])
    cp = sub.add_parser("check-patch", help="guard a parameter patch: hard rules, then SIE decide as second opinion")
    cp.add_argument("--patch", type=Path, required=True)
    cp.add_argument("--vehicle", type=Path, default=Path("vehicles/px4_firmware_defaults.yaml"))
    cp.add_argument("--sie", choices=["self_hosted", "serverless"])
    cp.add_argument("--px4", type=Path, default=Path("PX4-Autopilot"))
    cp.add_argument("--policy", type=Path, default=Path("policy.yaml"))
    ag = sub.add_parser("agent", help="the skyproof loop: SIE reads each flight, finds the parameter, proposes and guards a fix")
    ag.add_argument("--run", type=Path, required=True, help="a saved run (results/<run>)")
    ag.add_argument("--sie", choices=["self_hosted", "serverless"])
    ag.add_argument("--px4", type=Path, default=Path("PX4-Autopilot"))
    ag.add_argument("--policy", type=Path, default=Path("policy.yaml"))
    ag.add_argument("--file", type=Path, default=Path("scenarios/failsafe_matrix.yaml"))
    ag.add_argument("--out", type=Path, help="default: <run>/agent_<backend>")
    ag.add_argument("--approve", action="store_true", help="a person approves the patch (otherwise asked interactively)")
    ag.add_argument("--fly", action="store_true", help="re-fly the fixed scenarios in PX4 SIH with the patch")
    sc = sub.add_parser("scenarios", help="list the fault scenarios")
    sc.add_argument("--file", type=Path, default=Path("scenarios/failsafe_matrix.yaml"))
    run = sub.add_parser("run", help="fly every scenario in PX4 SIH and judge it")
    run.add_argument("--vehicle", type=Path, required=True)
    run.add_argument("--patch", type=Path, help="parameter patch to apply on top of the vehicle (needs approval)")
    run.add_argument("--approve", action="store_true", help="a person approves the patch (otherwise asked interactively)")
    run.add_argument("--only", nargs="*", help="scenario ids")
    run.add_argument("--file", type=Path, default=Path("scenarios/failsafe_matrix.yaml"))
    run.add_argument("--policy", type=Path, default=Path("policy.yaml"))
    run.add_argument("--px4", type=Path, default=Path("PX4-Autopilot"))
    run.add_argument("--out", type=Path, required=True)
    rj = sub.add_parser("judge", help="re-judge saved runs from their telemetry (no flying)")
    rj.add_argument("--out", type=Path, required=True)
    rj.add_argument("--vehicle", type=Path, required=True)
    rj.add_argument("--policy", type=Path, default=Path("policy.yaml"))
    dg = sub.add_parser("diagnose", help="rank the PX4 parameters behind each unsafe scenario with SIE encode + score")
    dg.add_argument("--sie", choices=["self_hosted", "serverless"])
    dg.add_argument("--baseline", choices=["bm25"], help="run the no-SIE BM25 baseline instead (for comparison only)")
    dg.add_argument("--run", type=Path, required=True)
    dg.add_argument("--px4", type=Path, default=Path("PX4-Autopilot"))
    dg.add_argument("--top-k", type=int, default=5)
    dg.add_argument("--all", action="store_true", help="also scenarios that passed")
    ev = sub.add_parser("eval-sie", help="measure every SIE step on labelled data (BM25 shown as the no-SIE baseline)")
    ev.add_argument("--sie", choices=["self_hosted", "serverless"], help="force a backend (default: SIE_BASE_URL, else key)")
    ev.add_argument("--px4", type=Path, default=Path("PX4-Autopilot"))
    ev.add_argument("--runs", type=Path, nargs="*", default=[Path("results/2026-12-06_firmware-defaults"), Path("results/2026-12-06_patched")])
    args = parser.parse_args(argv)

    if args.cmd == "eval-sie":
        from .evaluate import evaluate, to_markdown
        from .sie_client import REPO, SIEUnavailable, connect
        from .sie_steps import SIE

        try:
            client, backend = connect(args.sie)
        except SIEUnavailable as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        print(f"SIE backend: {backend.kind} ({backend.where}); models: {backend.models}")
        out_base = REPO / "results" / f"sie_eval_{backend.kind}"
        sie = SIE(client, backend, log_path=Path(str(out_base) + "_calls.jsonl"))
        e = evaluate(sie, args.px4, REPO, args.runs)
        Path(str(out_base) + ".json").write_text(json.dumps(e, indent=2, default=str))
        md = to_markdown(e)
        Path(str(out_base) + ".md").write_text(md)
        print(md)
        return 0

    if args.cmd in ("diagnose", "agent", "check-sie", "check-patch"):
        from dotenv import load_dotenv

        load_dotenv()

    if args.cmd == "check-patch":
        from .guard import Guard
        from .param_index import load_param_meta
        from .runner import load_yaml

        sie, _ = _sie_or_exit(args.sie)
        meta = load_param_meta(args.px4)
        current = dict(load_yaml(args.vehicle)["params"])
        patch = load_yaml(args.patch)["params"]
        for k in patch:
            current.setdefault(k, meta.get(k, {}).get("default"))
        rules = {k: set(v) for k, v in load_yaml(args.policy).get("never_set", {}).items()}

        def second(name, value):
            w = sie.patch_risk(name, meta[name], current[name], value)
            return f"SIE decide: weakens the failsafe ({w['how']})" if w["weakens"] else None

        guard = Guard(disabled_values=rules, second_opinion=second)
        worst = 0
        for k, v in patch.items():
            print(f"\n== {k}: {current[k]} -> {v}")
            d = guard.check("apply_param_patch", {"params": {k: v}})
            print(f"   {d.verdict.value.upper()}: {d.reason}")
            worst = max(worst, 2 if d.verdict.value == "deny" else 0)
        return worst

    if args.cmd == "agent":
        from .sie_agent import run as run_loop

        sie, backend = _sie_or_exit(args.sie)
        out = args.out or args.run / f"agent_{backend.kind}"
        if out.joinpath("sie_calls.jsonl").exists():
            out.joinpath("sie_calls.jsonl").unlink()
        sie.log_path = out / "sie_calls.jsonl"
        run_loop(sie, args.run, args.px4, _repo(), out, approve=args.approve, fly=args.fly,
                 policy_path=args.policy, scenarios_file=args.file)
        return 0

    if args.cmd == "diagnose":
        from .diagnose import diagnose_run

        sie = None
        if args.baseline != "bm25":
            sie, _ = _sie_or_exit(args.sie)
        d = diagnose_run(args.run, args.px4, args.top_k, args.all, sie=sie, repo=_repo())
        name = f"diagnosis_{d['backend']}.json"
        (args.run / name).write_text(json.dumps(d, indent=2))
        print(f"backend={d['backend']} params={d['n_params_indexed']} hit@{args.top_k}={d[f'hit_at_{args.top_k}']}")
        for s in d["scenarios"]:
            print(f"- {s['scenario']}: " + ", ".join(f"{c['name']}({c['score']})" for c in s["candidates"]) + f"  gold rank: {s['first_gold_rank']}")
        return 0

    if args.cmd == "judge":
        from .expectations import Expected
        from .judge import judge
        from .runner import load_yaml

        policy, vehicle = load_yaml(args.policy), load_yaml(args.vehicle)
        old = {"AUTO.SUB20": "AUTO.DESCEND"}  # decoded before the DESCEND sub-mode was mapped
        results = json.loads((args.out / "summary.json").read_text())
        for r in results:
            if "inject" not in r or "expected" not in r:
                continue
            rows = [json.loads(line) for line in (args.out / r["scenario"] / "telemetry.jsonl").read_text().splitlines()]
            for row in rows:
                if row.get("kind") == "mode":
                    row["mode"] = old.get(row["mode"], row["mode"])
            from .expectations import expected_for

            exp = expected_for(r["scenario"], r["params_read_back"])
            r["expected"] = exp.__dict__
            v = judge(rows, r["inject"]["t_boot_s"], exp, policy)
            r["verdict"], r["passed"] = v.to_dict(), v.safe
            (args.out / r["scenario"] / "result.json").write_text(json.dumps(r, indent=2, default=str))
        (args.out / "summary.json").write_text(json.dumps(results, indent=2, default=str))
        md = _summary_md(f"skyproof run: {vehicle['name']}", vehicle, results)
        (args.out / "summary.md").write_text(md + "\n_Re-judged from the saved telemetry with `skyproof judge` (no re-flight)._\n")
        print(md)
        return 0

    if args.cmd == "scenarios":
        for s in load_scenarios(args.file):
            print(f"{s.id:28} {s.setup:15} {s.inject}  {s.description}")
        return 0

    if args.cmd == "run":
        from .audit import AuditLog
        from .guard import Guard, Verdict
        from .runner import load_yaml, run_scenario

        vehicle = load_yaml(args.vehicle)
        params = dict(vehicle["params"])
        audit = AuditLog(args.out / "audit.jsonl")
        title = f"skyproof run: {vehicle['name']}"
        if args.patch:
            patch = load_yaml(args.patch)
            guard = Guard(disabled_values={k: set(v) for k, v in load_yaml(args.policy).get("never_set", {}).items()})
            d = guard.check("apply_param_patch", {"params": patch["params"]})
            audit.write("proposed", tool="apply_param_patch", args=patch["params"], verdict=d.verdict, reason=d.reason)
            if d.verdict is Verdict.DENY:
                print(f"patch refused by guard: {d.reason}")
                return 2
            ok = args.approve or input(f"Apply patch {patch['params']}? [y/N] ").strip().lower() == "y"
            audit.write("approval", approved=ok, by="--approve flag" if args.approve else "interactive")
            if not ok:
                print("patch declined")
                return 3
            params.update(patch["params"])
            title += f" + patch {patch['name']}"
        policy = load_yaml(args.policy)
        results = []
        for s in load_scenarios(args.file):
            if args.only and s.id not in args.only:
                continue
            t0 = time.time()
            print(f"== {s.id}", flush=True)
            r = run_scenario(args.px4, s, params, policy, args.out / s.id)
            r["wall_s"] = round(time.time() - t0, 1)
            audit.write("scenario", scenario=s.id, passed=r.get("passed"), error=r.get("error"))
            print(json.dumps({k: r.get(k) for k in ("passed", "error")}), r.get("verdict", {}).get("reasons"), flush=True)
            results.append(r)
        (args.out / "summary.json").write_text(json.dumps(results, indent=2, default=str))
        (args.out / "summary.md").write_text(_summary_md(title, vehicle, results))
        print((args.out / "summary.md").read_text())
        return 0

    if args.cmd == "check-sie":
        from sie_sdk.types import Item

        sie, backend = _sie_or_exit(args.sie)
        m = backend.models
        sie._call("encode", m.embed, lambda: sie.client.encode(m.embed, Item(text="RC link lost in position mode")),
                  lambda r: f"dense dim {len(r['dense'])}")
        sie._call("score", m.rerank, lambda: sie.client.score(m.rerank, Item(text="what happens when the RC link is lost?"),
                  [Item(id="rc", text="RC loss failsafe action"), Item(id="bat", text="battery low threshold")]),
                  lambda r: {e["item_id"]: round(e["score"], 3) for e in r["scores"]})
        sie.action_class("Failsafe action: Return mode")
        sie.extract_facts("Failsafe activated: entering Hold for 5 seconds. Return: start return at 499 m. Landing detected.")
        if m.plan:
            sie.plan_fix("Test: RC lost in Position mode; vehicle kept hovering. Parameters found: NAV_RCL_ACT (current 0): "
                         "failsafe action on RC loss. Values: 0=Disabled; 1=Hold; 2=Return; 3=Land")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
