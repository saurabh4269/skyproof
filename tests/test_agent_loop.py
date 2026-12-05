from pathlib import Path

from skyproof.agent import Done, Step, ToolCall, run_agent
from skyproof.audit import AuditLog
from skyproof.guard import Guard


class Scripted:
    def __init__(self, calls):
        self.calls = list(calls)

    def next_step(self, history):
        return Step(call=self.calls.pop(0)) if self.calls else Step(done=Done("script finished"))


def test_loop_gates_every_call(tmp_path: Path):
    params = {"NAV_DLL_ACT": 1}
    tools = {
        "read_param": lambda name: params[name],
        "set_param": lambda name, value: params.__setitem__(name, value) or value,
    }
    planner = Scripted(
        [
            ToolCall("read_param", {"name": "NAV_DLL_ACT"}),
            ToolCall("set_param", {"name": "NAV_DLL_ACT", "value": 0}),  # refused by the guard
            ToolCall("set_param", {"name": "NAV_DLL_ACT", "value": 2}),  # needs a yes
            ToolCall("reboot_vehicle", {}),  # forbidden
        ]
    )
    asked = []
    audit = AuditLog(tmp_path / "audit.jsonl")
    history = run_agent(
        planner,
        tools,
        Guard(disabled_values={"NAV_DLL_ACT": {0}}),
        lambda call, decision: asked.append(call) or True,
        audit,
    )
    assert params["NAV_DLL_ACT"] == 2  # only the approved change landed
    assert len(asked) == 1
    assert "blocked" in history[1] and "blocked" in history[3]
    events = [e["event"] for e in audit.read()]
    assert events.count("proposed") == 4 and events.count("executed") == 2 and events[-1] == "done"


def test_declined_change_does_not_run(tmp_path: Path):
    params = {"NAV_DLL_ACT": 1}
    tools = {"set_param": lambda name, value: params.__setitem__(name, value)}
    run_agent(
        Scripted([ToolCall("set_param", {"name": "NAV_DLL_ACT", "value": 2})]),
        tools,
        Guard(),
        lambda call, decision: False,
        AuditLog(tmp_path / "a.jsonl"),
    )
    assert params["NAV_DLL_ACT"] == 1
