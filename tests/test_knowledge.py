import numpy as np

from skyproof.knowledge import ParamDoc, rank_params


class FakeSIE:
    """Deterministic stand-in: a word-overlap 'embedding' and a reranker that counts shared words."""

    VOCAB = ["rc", "loss", "action", "battery", "low", "gps", "link"]

    def _vec(self, text):
        words = text.lower().split()
        return np.array([float(w in words) for w in self.VOCAB]) + 1e-6

    def encode(self, model, items, **kw):
        if isinstance(items, list):
            return [{"dense": self._vec(i["text"])} for i in items]
        return {"dense": self._vec(items["text"])}

    def score(self, model, query, items, **kw):
        q = set(query["text"].lower().split())
        return {"scores": [{"item_id": i["id"], "score": len(q & set(i["text"].lower().split()))} for i in items]}


def test_rank_params_orders_by_relevance():
    docs = [
        ParamDoc("NAV_RCL_ACT", "rc loss action"),
        ParamDoc("COM_LOW_BAT_ACT", "battery low action"),
        ParamDoc("NAV_DLL_ACT", "gps link loss action"),
    ]
    ranked = rank_params(FakeSIE(), "rc loss action", docs, embed_model="e", rerank_model="r", top_k=2)
    assert ranked[0].name == "NAV_RCL_ACT" and len(ranked) == 2
