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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="skyproof")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-sie", help="call SIE once to confirm credentials and the embed/rerank models")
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
    dg = sub.add_parser("diagnose", help="rank the PX4 parameters behind each unsafe scenario (SIE, or BM25 if SIE is not configured)")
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

    if args.cmd == "diagnose":
        from dotenv import load_dotenv

        from .diagnose import diagnose_run

        load_dotenv()
        d = diagnose_run(args.run, args.px4, args.top_k, args.all)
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

        from .sie_client import load_models, make_client

        models = load_models()
        try:
            client = make_client()
        except RuntimeError as exc:
            print(f"SIE not configured: {exc}", file=sys.stderr)
            return 2
        vec = client.encode(models.embed, Item(text="RC link lost in position mode"))
        print(f"embed {models.embed}: dense dim {len(vec['dense'])}")
        scored = client.score(
            models.rerank,
            Item(text="what happens when the RC link is lost?"),
            [Item(id="a", text="RC loss failsafe action"), Item(id="b", text="battery low threshold")],
        )
        print(f"rerank {models.rerank}: {scored['scores']}")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
