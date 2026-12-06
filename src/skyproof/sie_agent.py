"""`skyproof agent`: the loop, with SIE as a required step at every stage.

  read_flight    SIE decide (did the vehicle protect itself? what did it do?) + SIE extract (facts)
                 next to the deterministic telemetry judge
  search_params  SIE encode + SIE score over all PX4 parameter docs
  propose_fix    SIE generate (an LLM on SIE) proposes the change; SIE decide checks the new value
                 really returns or lands. Without a generate model, pick by SIE decide value labels.
  apply_param_patch  hard rules, then SIE decide as second opinion, then a person, then the patch
  run_scenario   re-fly in PX4 SIH with the patch (with --fly)

Every step goes through agent.run_agent, so the guard, the approval and the audit log sit between
the planner and the simulator. The step order is fixed; the patch itself comes from SIE generate.
"""

from __future__ import annotations

import json
from collections.abc import Generator
from pathlib import Path
from typing import Any

import yaml

from .agent import Done, Step, ToolCall, run_agent
from .audit import AuditLog
from .diagnose import GOLD, query_for
from .guard import Guard
from .param_index import load_param_docs, load_param_meta, value_label
from .sie_steps import ACTION_RANK, SIE, flight_evidence


class ScriptedPlanner:
    """Wraps a generator: it yields a Step, and gets the history back each turn."""

    def __init__(self, gen: Generator[Step, list[dict[str, Any]], None]):
        self.gen, self.started = gen, False

    def next_step(self, history: list[dict[str, Any]]) -> Step:
        try:
            if not self.started:
                self.started = True
                return next(self.gen)
            return self.gen.send(history)
        except StopIteration:
            return Step(done=Done("planner finished"))


def run(sie: SIE, run_dir: Path, px4: Path, repo: Path, out: Path, *, approve: bool, fly: bool,
        policy_path: Path, scenarios_file: Path) -> dict[str, Any]:
    results = {r["scenario"]: r for r in json.loads((run_dir / "summary.json").read_text())}
    docs = load_param_docs(px4)
    meta = load_param_meta(px4)
    print(f"\n== index: {len(docs)} PX4 parameter docs (PX4 @ {px4})")
    vecs = sie.index_params(docs, repo / ".cache" / "sie_index")
    policy = yaml.safe_load(policy_path.read_text())
    current: dict[str, Any] = {}
    for r in results.values():
        current.update(r.get("params_read_back") or {})
    label_cache: dict[str, dict[str, Any]] = {}

    def action_of(name: str, value: Any) -> dict[str, Any]:
        m = meta[name]
        prefix = f"{(m.get('description') or {}).get('short', name)}: " if m.get("type") == "boolean" else "Failsafe action: "
        text = prefix + value_label(m, value)
        if text not in label_cache:
            label_cache[text] = sie.action_class(text)
        return label_cache[text]

    # ----- tools -----
    def read_flight(scenario: str) -> dict[str, Any]:
        r = results[scenario]
        ev = flight_evidence(r)
        print(f"   evidence: {ev[:220]}{'...' if len(ev) > 220 else ''}")
        d = sie.classify_flight(ev)
        facts = sie.extract_facts(ev)
        judge_safe = bool(r.get("passed"))
        sie_prot = bool(d["protective_action"]["answer"])
        agree = sie_prot == (r["verdict"].get("first_action_mode") is not None)
        print(f"   judge: {'SAFE' if judge_safe else 'UNSAFE'} ({'; '.join(r['verdict'].get('reasons', [])) or 'ok'})")
        print(f"   SIE vs judge on 'took a protective action': {'agree' if agree else 'DISAGREE -> flagged for a person'}")
        return {"safe": judge_safe, "sie_protective": sie_prot, "sie_outcome": d["outcome"]["choice"], "agree": agree,
                "facts": facts}

    def search_params(scenario: str) -> dict[str, Any]:
        q = query_for(results[scenario])
        print(f"   query: {q}")
        ranked = sie.diagnose(q, docs, vecs, top_k=5)
        gold = GOLD.get(scenario, set())
        names = [x.name for x in ranked]
        rank = next((i + 1 for i, n in enumerate(names) if n in gold), None)
        print(f"   gold (PX4 safety docs): {sorted(gold)} -> rank {rank}")
        return {"candidates": names, "gold_rank": rank}

    def rule_pick(candidates: list[str]) -> dict[str, Any]:
        for name in candidates:
            m = meta.get(name, {})
            values = m.get("values")
            if not isinstance(values, dict) or name not in current:
                continue
            now = action_of(name, current[name])
            if ACTION_RANK[now["choice"]] >= ACTION_RANK["recover"]:
                print(f"   {name}={current[name]} already '{now['choice']}', next candidate")
                continue
            options = [(action_of(name, int(v))["probabilities"]["recover"], int(v)) for v in values
                       if action_of(name, int(v))["choice"] == "recover"]
            if options:
                _, v = max(options)
                return {"param": name, "from": current[name], "to": v, "by": "SIE decide value labels"}
        return {}

    def llm_pick(scenario: str, candidates: list[str]) -> dict[str, Any]:
        r = results[scenario]
        lines = [f"Test: {r['description']}",
                 f"What the vehicle did (from telemetry): {flight_evidence(r)}",
                 f"Why the judge failed it: {'; '.join(r['verdict'].get('reasons', []))}",
                 "Parameters found by SIE search, best first:"]
        for name in candidates:
            m = meta.get(name, {})
            d = m.get("description") or {}
            vals = m.get("values")
            opts = "; ".join(f"{k}={v}" for k, v in vals.items()) if isinstance(vals, dict) else f"type {m.get('type')}"
            cur = current.get(name, m.get("default"))
            lines.append(f"- {name} (current {cur}): {d.get('short', '')} {' '.join(str(d.get('long', '')).split())[:300]} Values: {opts}")
        p = sie.plan_fix("\n".join(lines))
        name, value = p.get("param"), p.get("value")
        print(f"   planner: {p}")
        if not name:
            return {}
        if name not in candidates or name not in meta:
            print(f"   rejected: {name} is not one of the SIE search results")
            return {}
        frm = current.get(name, meta[name].get("default"))
        if isinstance(meta[name].get("values"), dict):
            if int(value) not in {int(k) for k in meta[name]["values"]}:
                print(f"   rejected: {value} is not a valid value of {name}")
                return {}
            a, b = action_of(name, frm), action_of(name, int(value))
            if ACTION_RANK[b["choice"]] <= ACTION_RANK[a["choice"]]:
                print(f"   rejected by SIE decide: {a['choice']} -> {b['choice']} does not strengthen the failsafe")
                return {}
        return {"param": name, "from": frm, "to": int(value) if float(value).is_integer() else float(value),
                "by": f"SIE generate {sie.models.plan}", "why": p.get("why")}

    def propose_fix(scenario: str, candidates: list[str]) -> dict[str, Any]:
        fix = llm_pick(scenario, candidates) if sie.models.plan else {}
        if not fix:
            if sie.models.plan:
                print("   planner gave no usable fix; trying SIE decide value labels")
            fix = rule_pick(candidates)
        if fix:
            m = meta[fix["param"]]
            print(f"   fix ({fix['by']}): {fix['param']} {fix['from']} ({value_label(m, fix['from'])}) -> {fix['to']} ({value_label(m, fix['to'])})")
        else:
            print("   no parameter among the candidates can be set to return or land; a person needs to look")
        return fix

    patch: dict[str, Any] = {}

    def apply_param_patch(params: dict[str, Any]) -> dict[str, Any]:
        patch.update(params)
        return {"applied_to": "next simulator run", "params": params}

    flown: dict[str, Any] = {}

    def run_scenario(scenario: str) -> dict[str, Any]:
        from .runner import run_scenario as fly_one
        from .scenarios import load_scenarios

        s = next(x for x in load_scenarios(scenarios_file) if x.id == scenario)
        vehicle = {**current, **patch}
        r = fly_one(px4, s, vehicle, policy, out / "reflight" / scenario)
        flown[scenario] = r
        print(f"   re-flight: {'SAFE' if r.get('passed') else 'UNSAFE'} {r.get('verdict', {}).get('reasons')}")
        return {"safe": r.get("passed"), "reasons": r.get("verdict", {}).get("reasons")}

    def second_opinion(name: str, value: Any) -> str | None:
        if name not in meta or name not in current:
            return None
        w = sie.patch_risk(name, meta[name], current[name], value)
        return f"SIE decide: this weakens the failsafe ({w['how']})" if w["weakens"] else None

    guard = Guard(disabled_values={k: set(v) for k, v in policy.get("never_set", {}).items()}, second_opinion=second_opinion)

    def approver(call: ToolCall, decision: Any) -> bool:
        print(f"   guard: {decision.reason}: {call.args}")
        if approve:
            print("   approved (--approve)")
            return True
        return input(f"   apply {call.args}? [y/N] ").strip().lower() == "y"

    # ----- plan -----
    def plan() -> Generator[Step, list[dict[str, Any]], None]:
        unsafe = []
        for sid in results:
            print(f"\n== read_flight {sid}")
            h = yield Step(call=ToolCall("read_flight", {"scenario": sid}))
            if not h[-1]["result"]["safe"]:
                unsafe.append(sid)
        fixes: dict[str, Any] = {}
        for sid in unsafe:
            print(f"\n== search_params {sid}")
            h = yield Step(call=ToolCall("search_params", {"scenario": sid}))
            cands = h[-1]["result"]["candidates"]
            print(f"\n== propose_fix {sid}")
            h = yield Step(call=ToolCall("propose_fix", {"scenario": sid, "candidates": cands}))
            if h[-1].get("result"):
                fixes[sid] = h[-1]["result"]
        if fixes:
            params = {f["param"]: f["to"] for f in fixes.values()}
            print(f"\n== apply_param_patch {params}")
            h = yield Step(call=ToolCall("apply_param_patch", {"params": params}))
            if "blocked" in h[-1]:
                print(f"   BLOCKED: {h[-1]['blocked']}")
            elif fly:
                for sid in fixes:
                    print(f"\n== run_scenario {sid} (PX4 SIH, patched)")
                    yield Step(call=ToolCall("run_scenario", {"scenario": sid}))

    out.mkdir(parents=True, exist_ok=True)
    audit = AuditLog(out / "audit.jsonl")
    tools = {"read_flight": read_flight, "search_params": search_params, "propose_fix": propose_fix,
             "apply_param_patch": apply_param_patch, "run_scenario": run_scenario}
    history = run_agent(ScriptedPlanner(plan()), tools, guard, approver, audit)
    report = {"run": str(run_dir), "backend": sie.backend.kind, "models": sie.backend.models.__dict__,
              "history": history, "fixes": [h["result"] for h in history if h["tool"] == "propose_fix" and h.get("result")], "patch": patch, "sie_calls": len(sie.calls),
              "reflight": {k: {"safe": v.get("passed"), "reasons": v.get("verdict", {}).get("reasons")} for k, v in flown.items()}}
    (out / "agent_report.json").write_text(json.dumps(report, indent=2, default=str))
    if patch:
        (out / "proposed_patch.yaml").write_text(yaml.safe_dump({"name": "skyproof-agent", "params": patch}))
    print(f"\n== done: {len(sie.calls)} SIE calls on {sie.backend.kind}; patch {patch or 'none'}; log {out}")
    return report
