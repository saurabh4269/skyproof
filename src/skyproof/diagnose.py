"""For every unsafe scenario in a run, find the parameters most likely to govern the behaviour.

SIE (encode + score) is required. BM25 runs only when asked for by name, as the no-SIE baseline. Gold labels (which parameter actually fixes it, from PX4 docs) let us score
hit@k for each backend.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .param_index import bm25_rank, load_param_docs

# Parameters that decide each scenario's failsafe response (PX4 docs/en/config/safety.md).
GOLD = {
    "rc-loss-position": {"NAV_RCL_ACT", "COM_RC_LOSS_T", "COM_RCL_EXCEPT"},
    "gps-loss-mission": {"COM_POS_FS_ACT", "COM_POS_FS_EPH", "EKF2_NOAID_TOUT"},
    "battery-critical-mission": {"COM_LOW_BAT_ACT", "BAT_CRIT_THR"},
    "motor-out-hover": {"COM_ACT_FAIL_ACT", "FD_ACT_EN", "CA_FAILURE_MODE"},
}


def query_for(result: dict[str, Any]) -> str:
    v = result.get("verdict", {})
    observed = "; ".join(v.get("reasons", [])) or "unexpected response"
    # Never leak parameter names (e.g. "params say land (COM_ACT_FAIL_ACT=2)") into the query.
    observed = re.sub(r"\(?[A-Z][A-Z0-9]*_[A-Z0-9_]+(=\S+)?\)?", "", observed)
    return f"{result['description']}. Observed: {observed}. Which failsafe action parameter controls this?"


def diagnose_run(run_dir: Path, px4_dir: Path, top_k: int = 5, all_scenarios: bool = False,
                 sie: Any = None, repo: Path | None = None) -> dict[str, Any]:
    """SIE encode + score when `sie` is given. `sie=None` is the labelled BM25 baseline, chosen
    explicitly with `--baseline bm25`; there is no silent fallback."""
    results = json.loads((run_dir / "summary.json").read_text())
    docs = load_param_docs(px4_dir)
    backend = f"sie-{sie.backend.kind}" if sie is not None else "bm25-baseline"
    vecs = sie.index_params(docs, (repo or Path(".")) / ".cache" / "sie_index") if sie is not None else None
    out: dict[str, Any] = {"backend": backend, "n_params_indexed": len(docs), "top_k": top_k, "scenarios": []}
    if sie is not None:
        out["models"] = sie.backend.models.__dict__
    for r in results:
        if r.get("passed") and not all_scenarios:
            continue
        q = query_for(r)
        ranked = sie.diagnose(q, docs, vecs, top_k=top_k) if sie is not None else bm25_rank(q, docs, top_k=top_k)
        gold = GOLD.get(r["scenario"], set())
        names = [x.name for x in ranked]
        out["scenarios"].append({
            "scenario": r["scenario"], "query": q, "candidates": [x.__dict__ for x in ranked],
            "gold": sorted(gold), "hit": bool(gold & set(names)),
            "first_gold_rank": next((i + 1 for i, n in enumerate(names) if n in gold), None),
        })
    hits = [s["hit"] for s in out["scenarios"]]
    out[f"hit_at_{top_k}"] = f"{sum(hits)}/{len(hits)}"
    return out
