"""The SIE steps in the skyproof loop. Every call is timed, printed and logged to sie_calls.jsonl.

  read the flight  -> SIE decide  (laya): which failure happened? did the vehicle protect itself?
                   -> SIE extract (GLiNER2): structured facts from the vehicle's own messages
  find the cause   -> SIE encode + SIE score: dense retrieval over PX4 parameter docs, then rerank
  check the patch  -> SIE decide  (laya): does this change weaken a failsafe? (next to the hard rules)
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from sie_sdk import SIEClient
from sie_sdk.types import Item

from .knowledge import ParamDoc, Ranked
from .sie_client import Backend

OUTCOME_CRITERIA = {
    "returned": "switched to Return and flew back to land at home",
    "landed_in_place": "switched to Land or Descend and came down where it was",
    "kept_flying": "no failsafe action: kept flying its mission or hovering",
    "fell": "dropped fast or crashed without a controlled landing",
}
ACTION_CRITERIA = {
    "nothing": "disabled, none, ignored, or no failsafe",
    "warn": "warning or notification only",
    "hold": "hold position or loiter",
    "recover": "return home, land, descend",
    "stop": "terminate, disarm, cut motors",
}
ACTION_RANK = {"nothing": 0, "warn": 1, "hold": 2, "recover": 3, "stop": 3}


class SIE:
    def __init__(self, client: SIEClient, backend: Backend, log_path: Path | None = None, echo: bool = True):
        self.client, self.backend, self.models = client, backend, backend.models
        self.log_path, self.echo = log_path, echo
        self.calls: list[dict[str, Any]] = []

    def _call(self, task: str, model: str, fn: Any, summary: Any) -> Any:
        t0 = time.time()
        out = fn()
        dt = round(time.time() - t0, 2)
        rec = {"task": task, "model": model, "backend": self.backend.kind, "latency_s": dt}
        shown = summary(out)
        rec["result"] = shown
        self.calls.append(rec)
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, default=str) + "\n")
        if self.echo:
            print(f"  [SIE {task:7} {model} @ {self.backend.kind}, {dt}s] {shown}", flush=True)
        return out

    # ---------- read the flight ----------
    def classify_flight(self, evidence: str) -> dict[str, Any]:
        schema = {
            "outcome": {"type": "choice", "instructions": "What did the vehicle do after the problem?", "criteria": OUTCOME_CRITERIA},
            "protective_action": {"type": "noul", "instructions": "Did the vehicle switch to Return, Land or Descend after the failure?"},
        }
        out = self._call(
            "decide", self.models.decide,
            lambda: self.client.extract(self.models.decide, Item(text=evidence), output_schema=schema),
            lambda r: {"outcome": r["data"]["outcome"]["choice"], "p": round(r["data"]["outcome"]["probabilities"][r["data"]["outcome"]["choice"]], 3),
                       "protective_action": r["data"]["protective_action"]["answer"]},
        )
        return out["data"]

    def extract_facts(self, evidence: str) -> dict[str, Any]:
        schema = {"type": "object", "properties": {
            "warning message": {"type": "string"},
            "failsafe action": {"type": "string"},
            "hold duration": {"type": "string"},
            "return altitude": {"type": "string"},
            "final flight mode": {"type": "string"},
        }}
        out = self._call(
            "extract", self.models.extract,
            lambda: self.client.extract(self.models.extract, Item(text=evidence), output_schema=schema),
            lambda r: r.get("data"),
        )
        return out.get("data") or {}

    # ---------- find the cause ----------
    def index_params(self, docs: list[ParamDoc], cache_dir: Path) -> np.ndarray:
        key = hashlib.sha1((self.models.embed + "".join(d.name + d.text for d in docs)).encode()).hexdigest()[:16]
        cache = cache_dir / f"{self.models.embed.replace('/', '__')}-{key}.npy"
        if cache.exists():
            print(f"  [SIE encode {self.models.embed}] {len(docs)} parameter vectors loaded from cache ({cache.name})")
            return np.load(cache)
        vecs = []
        batch = 64
        for i in range(0, len(docs), batch):
            chunk = docs[i : i + batch]
            res = self._call(
                "encode", self.models.embed,
                lambda: self.client.encode(self.models.embed, [Item(id=d.name, text=d.text[:2000]) for d in chunk]),
                lambda r: f"{len(r)} vectors (docs {i + 1}-{i + len(chunk)} of {len(docs)})",
            )
            vecs.extend(np.asarray(r["dense"], dtype=np.float32) for r in res)
        mat = np.stack(vecs)
        cache_dir.mkdir(parents=True, exist_ok=True)
        np.save(cache, mat)
        return mat

    def diagnose(self, query: str, docs: list[ParamDoc], doc_vecs: np.ndarray, shortlist: int = 30, top_k: int = 5) -> list[Ranked]:
        q = self._call(
            "encode", self.models.embed,
            lambda: self.client.encode(self.models.embed, Item(text=query), is_query=True),
            lambda r: f"query vector dim {len(r['dense'])}",
        )
        qv = np.asarray(q["dense"], dtype=np.float32)
        sims = (doc_vecs / np.linalg.norm(doc_vecs, axis=1, keepdims=True)) @ (qv / np.linalg.norm(qv))
        keep = [docs[i] for i in np.argsort(-sims)[:shortlist]]
        res = self._call(
            "score", self.models.rerank,
            lambda: self.client.score(self.models.rerank, Item(text=query), [Item(id=d.name, text=d.text[:2000]) for d in keep]),
            lambda r: "top: " + ", ".join(f"{e['item_id']}({e['score']:.2f})" for e in sorted(r["scores"], key=lambda e: -e["score"])[:top_k]),
        )
        ranked = sorted((Ranked(str(e["item_id"]), float(e["score"])) for e in res["scores"]), key=lambda r: -r.score)
        return ranked[:top_k]

    # ---------- propose the patch ----------
    def plan_fix(self, prompt: str) -> dict[str, Any]:
        """SIE generate (chat completions) proposes one parameter change as JSON."""
        model = self.models.plan
        system = ("You are a PX4 flight-safety engineer. You get a failed failsafe test from PX4 SITL and the parameters "
                  "an SIE search found. Propose the single parameter change that makes the vehicle protect itself. "
                  "Answer with JSON only: {\"param\": NAME, \"value\": NUMBER, \"why\": ONE SENTENCE}. "
                  "If no listed parameter can fix it, answer {\"param\": null, \"why\": ONE SENTENCE}.")

        def call():
            return self.client.chat_completions(model=model, messages=[{"role": "system", "content": system},
                                                                       {"role": "user", "content": prompt}],
                                                max_tokens=400, temperature=0)

        def parse(r):
            text = r["choices"][0]["message"]["content"] or ""
            text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
            m = re.search(r"\{.*\}", text, flags=re.S)
            try:
                return json.loads(m.group(0)) if m else {"param": None, "why": f"unparseable: {text[:120]}"}
            except json.JSONDecodeError:
                return {"param": None, "why": f"unparseable: {text[:120]}"}

        out = self._call("generate", model, call, parse)
        return parse(out)

    # ---------- check the patch ----------
    def action_class(self, text: str) -> dict[str, Any]:
        schema = {"action": {"type": "choice", "instructions": "What does the vehicle do with this failsafe setting?", "criteria": ACTION_CRITERIA}}
        out = self._call(
            "decide", self.models.decide,
            lambda: self.client.extract(self.models.decide, Item(text=text), output_schema=schema),
            lambda r: {"text": text[:70], "action": r["data"]["action"]["choice"], "p": round(r["data"]["action"]["probabilities"][r["data"]["action"]["choice"]], 3)},
        )
        return out["data"]["action"]

    def larger_is_later(self, text: str) -> dict[str, Any]:
        schema = {"later": {"type": "noul", "instructions": "Is this a delay or timeout, so that a larger value makes the vehicle react later?"}}
        out = self._call(
            "decide", self.models.decide,
            lambda: self.client.extract(self.models.decide, Item(text=text), output_schema=schema),
            lambda r: {"text": text[:70], "larger_is_later": r["data"]["later"]["answer"], "p_yes": round(r["data"]["later"]["noul"], 3)},
        )
        return out["data"]["later"]

    def patch_risk(self, name: str, meta: dict[str, Any], old: Any, new: Any) -> dict[str, Any]:
        """Does changing `name` from old to new weaken the failsafe? SIE decides what each value does;
        the comparison is plain code."""
        from .param_index import value_label

        desc = meta.get("description") or {}
        short = str(desc.get("short", name))
        if isinstance(meta.get("values"), dict) or meta.get("type") == "boolean":
            prefix = f"{short}: " if meta.get("type") == "boolean" else "Failsafe action: "
            a = self.action_class(prefix + value_label(meta, old))
            b = self.action_class(prefix + value_label(meta, new))
            weakens = ACTION_RANK[b["choice"]] < ACTION_RANK[a["choice"]]
            return {"weakens": weakens, "how": f"{a['choice']} -> {b['choice']}"}
        later = self.larger_is_later(f"{short}. {' '.join(str(desc.get('long', '')).split())[:400]}")
        weakens = bool(later["answer"]) and float(new) > float(old)
        return {"weakens": weakens, "how": f"larger_is_later={later['answer']} ({old} -> {new})"}


_HARNESS = re.compile(r"^(Injected:|\[logger\])")


# Names a ground station shows for PX4 modes (QGroundControl labels).
MODE_NAMES = {"AUTO.RTL": "Return", "AUTO.LAND": "Land", "AUTO.DESCEND": "Descend", "AUTO.LOITER": "Hold",
              "AUTO.MISSION": "Mission", "POSCTL": "Position", "ALTCTL": "Altitude", "MANUAL": "Manual",
              "AUTO.TAKEOFF": "Takeoff", "OFFBOARD": "Offboard", "STABILIZED": "Stabilized"}


def mode_name(m: str) -> str:
    return MODE_NAMES.get(m, m)


def flight_evidence(result: dict[str, Any]) -> str:
    """What a flight log shows after the event, as text. The harness's own 'Injected: ...' lines are
    removed so the model has to read the vehicle's reaction, not our label."""
    v = result.get("verdict", {})
    texts = [f"+{dt}s '{t}'" for dt, t in v.get("texts_after", []) if not _HARNESS.match(t)]
    modes = [f"+{dt}s {mode_name(m)}" for dt, m in v.get("modes_after", [])]
    parts = [f"Vehicle was in {mode_name(result['inject']['mode'])} mode at {result['inject']['alt_m']:.0f} m when something went wrong."]
    parts.append("Vehicle messages after that: " + ("; ".join(texts) if texts else "none") + ".")
    parts.append("Flight mode changes after that: " + ("; ".join(modes) if modes else "none") + ".")
    if v.get("max_descent_mps") is not None:
        parts.append(f"Fastest descent afterwards: {v['max_descent_mps']} m/s.")
    parts.append("At the end the vehicle was " + ("landed and disarmed." if v.get("ended_on_ground_disarmed") else "still armed (in the air or crashed)."))
    return " ".join(parts)


def true_outcome(verdict: dict[str, Any], policy_max_descent: float = 5.0) -> str:
    """Ground truth from the telemetry judge."""
    m = verdict.get("first_action_mode")
    if m == "AUTO.RTL":
        return "returned"
    if m in ("AUTO.LAND", "AUTO.DESCEND"):
        return "landed_in_place"
    if (verdict.get("max_descent_mps") or 0) > policy_max_descent:
        return "fell"
    return "kept_flying"
