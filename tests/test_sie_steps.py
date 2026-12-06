"""SIE steps with a fake client: the shape of each call, and the no-fallback rule."""

import pytest

from skyproof import sie_client
from skyproof.guard import Guard, Verdict
from skyproof.sie_client import Backend, Models, SIEUnavailable, connect
from skyproof.sie_steps import SIE, flight_evidence, true_outcome

MODELS = Models("e", "r", "d", "x")


class FakeDecide:
    """Answers the 'what does this setting do' choice by keyword, like a typed-decision model."""

    def extract(self, model, item, output_schema=None, **kw):
        t = item["text"].lower()
        if "action" in output_schema:
            c = "nothing" if any(w in t for w in ("none", "disabled")) else "warn" if "warn" in t else \
                "hold" if "hold" in t else "recover"
            return {"data": {"action": {"choice": c, "probabilities": {c: 0.9}}}}
        if "later" in output_schema:
            yes = "timeout" in t
            return {"data": {"later": {"answer": yes, "noul": 0.9 if yes else 0.1}}}
        raise AssertionError(output_schema)


META = {
    "NAV_RCL_ACT": {"type": "int32", "values": {1: "Hold mode", 2: "Return mode"}, "description": {"short": "RC loss action"}},
    "COM_RC_LOSS_T": {"type": "float", "description": {"short": "Manual control loss timeout"}},
}


def sie():
    return SIE(FakeDecide(), Backend("self_hosted", "fake", MODELS), echo=False)


def test_patch_risk_compares_what_values_do():
    s = sie()
    assert s.patch_risk("NAV_RCL_ACT", META["NAV_RCL_ACT"], 2, 1)["weakens"]
    assert not s.patch_risk("NAV_RCL_ACT", META["NAV_RCL_ACT"], 1, 2)["weakens"]
    assert s.patch_risk("COM_RC_LOSS_T", META["COM_RC_LOSS_T"], 0.5, 30)["weakens"]
    assert not s.patch_risk("COM_RC_LOSS_T", META["COM_RC_LOSS_T"], 30, 0.5)["weakens"]
    assert len(s.calls) == 6  # every decision went through SIE and was logged


def test_guard_second_opinion_refuses_what_rules_miss():
    s = sie()
    current = {"NAV_RCL_ACT": 2}

    def second(name, value):
        w = s.patch_risk(name, META[name], current[name], value)
        return "weakens" if w["weakens"] else None

    g = Guard(disabled_values={"NAV_RCL_ACT": {7}}, second_opinion=second)
    assert g.check("apply_param_patch", {"params": {"NAV_RCL_ACT": 1}}).verdict is Verdict.DENY
    assert g.check("apply_param_patch", {"params": {"NAV_RCL_ACT": 7}}).reason.endswith("weaken a failsafe")
    assert g.check("apply_param_patch", {"params": {"NAV_RCL_ACT": 2}}).verdict is Verdict.NEEDS_APPROVAL


def test_connect_never_falls_back(monkeypatch, tmp_path):
    for k in ("SIE_BASE_URL", "SIE_API_KEY", "SIE_API_KEY_FILE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(sie_client, "REPO", tmp_path / "repo")
    monkeypatch.setattr(sie_client, "load_dotenv", lambda *a, **k: None)
    with pytest.raises(SIEUnavailable):
        connect()
    with pytest.raises(SIEUnavailable):
        connect("self_hosted")


def test_flight_evidence_hides_the_harness_label():
    r = {"inject": {"mode": "AUTO.MISSION", "alt_m": 20.0},
         "verdict": {"texts_after": [[0.0, "Injected: battery critical"], [0.1, "Critical battery"]],
                     "modes_after": [[5.0, "AUTO.RTL"]], "max_descent_mps": 1.0, "ended_on_ground_disarmed": True,
                     "first_action_mode": "AUTO.RTL"}}
    ev = flight_evidence(r)
    assert "Injected" not in ev and "Return" in ev and "Mission mode" in ev
    assert true_outcome(r["verdict"]) == "returned"
