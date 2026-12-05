from skyproof.guard import Guard, Verdict


def guard() -> Guard:
    return Guard(disabled_values={"NAV_DLL_ACT": {0}, "COM_LOW_BAT_ACT": {0}})


def test_read_only_allowed():
    assert guard().check("search_params", {"query": "rc loss"}).verdict is Verdict.ALLOW


def test_sim_actions_allowed_on_sim_only():
    g = guard()
    assert g.check("inject_failure", {"component": "gps"}, target="sim").verdict is Verdict.ALLOW
    assert g.check("inject_failure", {"component": "gps"}, target="hardware").verdict is Verdict.DENY


def test_param_change_needs_approval():
    assert guard().check("set_param", {"name": "NAV_DLL_ACT", "value": 2}).verdict is Verdict.NEEDS_APPROVAL


def test_disabling_a_failsafe_is_denied():
    d = guard().check("set_param", {"name": "NAV_DLL_ACT", "value": 0})
    assert d.verdict is Verdict.DENY and "failsafe" in d.reason


def test_patch_with_one_bad_value_is_denied():
    d = guard().check("apply_param_patch", {"params": {"NAV_DLL_ACT": 2, "COM_LOW_BAT_ACT": 0}})
    assert d.verdict is Verdict.DENY


def test_forbidden_and_unknown_tools_denied():
    g = guard()
    assert g.check("reboot_vehicle", {}).verdict is Verdict.DENY
    assert g.check("rm_rf", {}).verdict is Verdict.DENY
