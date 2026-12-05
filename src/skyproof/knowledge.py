"""Find which PX4 parameters govern an observed behaviour.

Two-stage retrieval over the parameter metadata and docs of the PX4 checkout under test:
dense prefilter with an SIE embedding model, then an SIE reranker on the shortlist.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from sie_sdk.types import Item


@dataclass(frozen=True)
class ParamDoc:
    name: str
    text: str  # short + long description, units, enum values: what the model reads


@dataclass(frozen=True)
class Ranked:
    name: str
    score: float


def _dense(result: Any) -> np.ndarray:
    vec = np.asarray(result["dense"], dtype=np.float64)
    if vec.ndim != 1 or not np.linalg.norm(vec):
        raise ValueError("SIE returned an unusable dense vector")
    return vec


def rank_params(
    client: Any,
    query: str,
    docs: list[ParamDoc],
    *,
    embed_model: str,
    rerank_model: str,
    shortlist: int = 25,
    top_k: int = 5,
) -> list[Ranked]:
    """Return the `top_k` parameters that best explain `query`, best first."""
    if not docs:
        return []
    doc_vecs = np.stack([_dense(r) for r in client.encode(embed_model, [Item(id=d.name, text=d.text) for d in docs])])
    q_vec = _dense(client.encode(embed_model, Item(text=query), is_query=True))
    sims = (doc_vecs / np.linalg.norm(doc_vecs, axis=1, keepdims=True)) @ (q_vec / np.linalg.norm(q_vec))
    keep = [docs[i] for i in np.argsort(-sims)[:shortlist]]
    scored = client.score(rerank_model, Item(text=query), [Item(id=d.name, text=d.text) for d in keep])
    ranked = sorted(
        (Ranked(name=str(e["item_id"]), score=float(e["score"])) for e in scored["scores"]),
        key=lambda r: r.score,
        reverse=True,
    )
    return ranked[:top_k]
