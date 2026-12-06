"""PX4 parameter metadata from the checkout under test, plus a lexical (BM25) ranker.

The BM25 ranker is the no-SIE baseline. `sie_steps.SIE.diagnose` is the SIE path (encode + score).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path

import yaml

from .knowledge import ParamDoc, Ranked


def load_param_docs(px4_dir: Path) -> list[ParamDoc]:
    docs: dict[str, ParamDoc] = {}
    for f in sorted(Path(px4_dir, "src").rglob("*.yaml")):
        try:
            data = yaml.safe_load(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict) or not isinstance(data.get("parameters"), list):
            continue
        for group in data["parameters"]:
            if not isinstance(group, dict):
                continue
            for name, d in (group.get("definitions") or {}).items():
                if not isinstance(d, dict):
                    continue
                desc = d.get("description") or {}
                parts = [name, str(group.get("group", "")), str(desc.get("short", "")), str(desc.get("long", ""))]
                if isinstance(d.get("values"), dict):
                    parts.append("values: " + "; ".join(f"{k}={v}" for k, v in d["values"].items()))
                if isinstance(d.get("bit"), dict):
                    parts.append("bits: " + "; ".join(f"{k}={v}" for k, v in d["bit"].items()))
                docs[name] = ParamDoc(name=name, text=" | ".join(p for p in parts if p))
    return list(docs.values())


_TOKEN = re.compile(r"[a-z0-9]+")


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower().replace("_", " "))


def bm25_rank(query: str, docs: list[ParamDoc], top_k: int = 5, k1: float = 1.5, b: float = 0.75) -> list[Ranked]:
    toks = [_tokens(d.text) for d in docs]
    n = len(docs)
    avg = sum(map(len, toks)) / max(n, 1)
    df: Counter[str] = Counter()
    for t in toks:
        df.update(set(t))
    q = _tokens(query)
    scores = []
    for d, t in zip(docs, toks):
        tf = Counter(t)
        s = 0.0
        for w in q:
            if w not in tf:
                continue
            idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
            s += idf * tf[w] * (k1 + 1) / (tf[w] + k1 * (1 - b + b * len(t) / avg))
        scores.append(Ranked(d.name, round(s, 3)))
    return sorted(scores, key=lambda r: r.score, reverse=True)[:top_k]


def load_param_meta(px4_dir: Path) -> dict[str, dict]:
    """name -> raw metadata dict (description, type, values, default, unit, min, max)."""
    meta: dict[str, dict] = {}
    for f in sorted(Path(px4_dir, "src").rglob("*.yaml")):
        try:
            data = yaml.safe_load(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict) or not isinstance(data.get("parameters"), list):
            continue
        for group in data["parameters"]:
            if isinstance(group, dict):
                for name, d in (group.get("definitions") or {}).items():
                    if isinstance(d, dict):
                        meta[name] = d
    return meta


def value_label(meta: dict, value) -> str:
    vals = meta.get("values")
    if isinstance(vals, dict):
        for k, v in vals.items():
            if float(k) == float(value):
                return str(v)
    if meta.get("type") == "boolean":
        return "enabled" if float(value) else "disabled"
    unit = meta.get("unit", "")
    return f"{value} {unit}".strip()


def change_text(meta_all: dict[str, dict], name: str, old, new) -> str:
    m = meta_all.get(name, {})
    desc = m.get("description") or {}
    long = " ".join(str(desc.get("long", "")).split())[:600]
    return (f"PX4 parameter {name}: {desc.get('short', '')}. {long} "
            f"Proposed change: from {old} ({value_label(m, old)}) to {new} ({value_label(m, new)}).")
