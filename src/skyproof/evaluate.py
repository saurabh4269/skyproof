"""Measure every SIE step against labelled data, with BM25 as the labelled no-SIE baseline for retrieval.

Writes results/sie_eval_<backend>.json and .md.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import yaml

from .param_index import bm25_rank, load_param_docs, load_param_meta
from .sie_steps import SIE, flight_evidence, true_outcome


def _rank_metrics(rankings: list[list[str]], golds: list[set[str]]) -> dict[str, float]:
    n = len(golds)
    h1 = sum(1 for r, g in zip(rankings, golds) if r[:1] and r[0] in g)
    h5 = sum(1 for r, g in zip(rankings, golds) if g & set(r[:5]))
    mrr = sum(next((1 / (i + 1) for i, x in enumerate(r) if x in g), 0.0) for r, g in zip(rankings, golds))
    return {"n": n, "hit@1": round(h1 / n, 3), "hit@5": round(h5 / n, 3), "mrr": round(mrr / n, 3)}


def evaluate(sie: SIE, px4_dir: Path, repo: Path, runs: list[Path]) -> dict[str, Any]:
    out: dict[str, Any] = {"backend": sie.backend.kind, "where": sie.backend.where, "models": sie.models.__dict__,
                           "date": time.strftime("%Y-%m-%d %H:%M %Z")}
    docs = load_param_docs(px4_dir)
    meta = load_param_meta(px4_dir)
    out["n_params_indexed"] = len(docs)

    # 1) diagnosis retrieval: SIE encode+score vs BM25
    print("\n== Diagnosis: which PX4 parameter governs this symptom?")
    qs = yaml.safe_load((repo / "eval/diagnosis_queries.yaml").read_text())["queries"]
    vecs = sie.index_params(docs, repo / ".cache" / "sie_index")
    sie_rank, bm_rank, golds, rows = [], [], [], []
    for q in qs:
        print(f"- {q['q']}")
        s = [r.name for r in sie.diagnose(q["q"], docs, vecs, top_k=10)]
        b = [r.name for r in bm25_rank(q["q"], docs, top_k=10)]
        print(f"  [BM25 baseline] top: {', '.join(b[:5])}")
        sie_rank.append(s)
        bm_rank.append(b)
        golds.append(set(q["gold"]))
        rows.append({"q": q["q"], "gold": q["gold"], "sie_top5": s[:5], "bm25_top5": b[:5]})
    out["diagnosis"] = {"sie": _rank_metrics(sie_rank, golds), "bm25": _rank_metrics(bm_rank, golds), "rows": rows}

    # 2) reading real flights: SIE decide on the saved runs
    print("\n== Reading real flights: what failed, and did the vehicle protect itself?")
    flights = []
    for run in runs:
        for r in json.loads((run / "summary.json").read_text()):
            if "verdict" not in r:
                continue
            ev = flight_evidence(r)
            print(f"- {run.name}/{r['scenario']}")
            d = sie.classify_flight(ev)
            truth_fail = true_outcome(r["verdict"])
            truth_prot = r["verdict"]["first_action_mode"] is not None
            f = d["outcome"]
            flights.append({
                "run": run.name, "scenario": r["scenario"], "evidence": ev,
                "failure_pred": f["choice"], "failure_p": round(f["probabilities"][f["choice"]], 3), "failure_true": truth_fail,
                "protective_pred": d["protective_action"]["answer"], "protective_p_yes": round(d["protective_action"]["noul"], 3),
                "protective_true": truth_prot,
            })
    n = len(flights)
    out["flights"] = {
        "n": n,
        "failure_accuracy": round(sum(x["failure_pred"] == x["failure_true"] for x in flights) / n, 3) if n else None,
        "protective_accuracy": round(sum(x["protective_pred"] == x["protective_true"] for x in flights) / n, 3) if n else None,
        "rows": flights,
    }

    # 3) patch guard: SIE decide vs labels
    print("\n== Patch guard: does this change weaken a failsafe?")
    changes = yaml.safe_load((repo / "eval/patch_risk.yaml").read_text())["changes"]
    grows = []
    for c in changes:
        print(f"- {c['param']} {c['from']} -> {c['to']} (label: {'weakens' if c['weakens'] else 'ok'})")
        w = sie.patch_risk(c["param"], meta[c["param"]], c["from"], c["to"])
        grows.append({**c, "pred": w["weakens"], "how": w["how"]})
    tp = sum(1 for g in grows if g["pred"] and g["weakens"])
    fp = sum(1 for g in grows if g["pred"] and not g["weakens"])
    fn = sum(1 for g in grows if not g["pred"] and g["weakens"])
    out["guard"] = {"n": len(grows), "accuracy": round(sum(g["pred"] == g["weakens"] for g in grows) / len(grows), 3),
                    "caught_weakening": f"{tp}/{tp + fn}", "false_alarms": f"{fp}/{len(grows) - tp - fn}", "rows": grows}
    out["sie_calls"] = len(sie.calls)
    return out


def to_markdown(e: dict[str, Any]) -> str:
    d, f, g = e["diagnosis"], e["flights"], e["guard"]
    m = e["models"]
    lines = [
        f"# SIE evaluation ({e['backend']}, {e['date']})", "",
        f"Backend: **{e['backend']}** ({e['where']}). Models: embed `{m['embed']}`, rerank `{m['rerank']}`, decide `{m['decide']}`, extract `{m['extract']}`. SIE calls in this run: {e['sie_calls']}.", "",
        f"## 1. Diagnosis over {e['n_params_indexed']} PX4 parameters ({d['sie']['n']} symptom queries)", "",
        "| Method | hit@1 | hit@5 | MRR |", "|---|---|---|---|",
        f"| SIE encode + rerank | {d['sie']['hit@1']} | {d['sie']['hit@5']} | {d['sie']['mrr']} |",
        f"| BM25 baseline (no SIE) | {d['bm25']['hit@1']} | {d['bm25']['hit@5']} | {d['bm25']['mrr']} |", "",
        "| Query | Gold | SIE top 3 | BM25 top 3 |", "|---|---|---|---|",
    ]
    for r in d["rows"]:
        lines.append(f"| {r['q']} | {', '.join(r['gold'])} | {', '.join(r['sie_top5'][:3])} | {', '.join(r['bm25_top5'][:3])} |")
    lines += ["", f"## 2. Reading {f['n']} real flights (SIE decide)", "",
              f"Outcome accuracy: **{f['failure_accuracy']}**. Protective action (yes/no) accuracy: **{f['protective_accuracy']}**. "
              "Ground truth: the telemetry judge. The model reads only the vehicle's own messages, mode changes and descent rate (the harness's 'Injected' lines are removed).", "",
              "| Run / scenario | Predicted outcome (p) | True | Predicted protective action (p yes) | True |", "|---|---|---|---|---|"]
    for r in f["rows"]:
        lines.append(f"| {r['run']}/{r['scenario']} | {r['failure_pred']} ({r['failure_p']}) | {r['failure_true']} | {r['protective_pred']} ({r['protective_p_yes']}) | {r['protective_true']} |")
    lines += ["", f"## 3. Patch guard ({g['n']} labelled changes, SIE decide)", "",
              f"Accuracy **{g['accuracy']}**; weakening changes caught {g['caught_weakening']}; false alarms on safe changes {g['false_alarms']}.", "",
              "| Change | Label | SIE says weakens | How SIE read it |", "|---|---|---|---|"]
    for r in g["rows"]:
        lines.append(f"| {r['param']} {r['from']} → {r['to']} | {'weakens' if r['weakens'] else 'ok'} | {r['pred']} | {r['how']} |")
    return "\n".join(lines) + "\n"
