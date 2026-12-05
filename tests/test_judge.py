from skyproof.expectations import expected_for
from skyproof.judge import judge

POLICY = {"protective_modes": ["AUTO.RTL", "AUTO.LAND", "AUTO.DESCEND"], "max_time_to_protective_s": 15,
          "must_end_on_ground_disarmed": True, "max_touchdown_speed_mps": 3.0, "max_descent_mps": 5.0}


def hover(t0, t1, alt=10.0):
    return [{"t": t0 + i * 0.1, "kind": "pos", "alt": alt} for i in range(int((t1 - t0) * 10))]


def test_rc_loss_return_then_land_passes():
    rows = hover(0, 20) + [
        {"t": 10.5, "kind": "mode", "mode": "AUTO.LOITER", "armed": True},
        {"t": 15.6, "kind": "mode", "mode": "AUTO.RTL", "armed": True},
        {"t": 30.0, "kind": "landed", "landed": "on_ground"},
        {"t": 32.0, "kind": "mode", "mode": "AUTO.RTL", "armed": False},
    ]
    rows.sort(key=lambda r: r["t"])
    v = judge(rows, 10.0, expected_for("rc-loss-position", {"NAV_RCL_ACT": 2, "COM_RC_LOSS_T": 0.5, "COM_FAIL_ACT_T": 5}), POLICY)
    assert v.config_consistent and v.safe and v.first_action_mode == "AUTO.RTL"


def test_warning_only_battery_is_consistent_but_unsafe():
    rows = hover(0, 60)
    v = judge(rows, 10.0, expected_for("battery-critical-mission", {"COM_LOW_BAT_ACT": 0}), POLICY)
    assert v.config_consistent and not v.safe


def test_fall_is_flagged():
    rows = hover(0, 10) + [{"t": 10 + i * 0.1, "kind": "pos", "alt": max(0.0, 10 - 0.8 * i)} for i in range(30)]
    v = judge(rows, 10.0, expected_for("motor-out-hover", {"FD_ACT_EN": 0}), POLICY)
    assert not v.safe and v.max_descent_mps > 5


def test_diagnosis_query_hides_param_names():
    from skyproof.diagnose import query_for

    q = query_for({"description": "One motor stops", "verdict": {"reasons": ["params say land (COM_ACT_FAIL_ACT=2); never saw"]}})
    assert "COM_ACT_FAIL_ACT" not in q
