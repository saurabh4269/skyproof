"""The agent loop: a planner proposes tool calls; the guard, a human and the audit log sit between
the planner and the simulator. Nothing reaches the vehicle except through `run_agent`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from .audit import AuditLog
from .guard import Decision, Guard, Verdict


@dataclass(frozen=True)
class ToolCall:
    tool: str
    args: dict[str, Any]


@dataclass(frozen=True)
class Done:
    summary: str


@dataclass(frozen=True)
class Step:
    call: ToolCall | None = None
    done: Done | None = None


class Planner(Protocol):
    """Decides the next step from the history so far. An LLM-backed planner goes here."""

    def next_step(self, history: list[dict[str, Any]]) -> Step: ...


Tool = Callable[..., Any]
Approver = Callable[[ToolCall, Decision], bool]


def run_agent(
    planner: Planner,
    tools: dict[str, Tool],
    guard: Guard,
    approver: Approver,
    audit: AuditLog,
    *,
    target: str = "sim",
    max_steps: int = 50,
) -> list[dict[str, Any]]:
    """Run until the planner is done or `max_steps`. Returns the history it built."""
    history: list[dict[str, Any]] = []
    for _ in range(max_steps):
        step = planner.next_step(history)
        if step.done is not None:
            audit.write("done", summary=step.done.summary)
            break
        call = step.call
        if call is None:
            raise ValueError("planner returned neither a call nor done")
        decision = guard.check(call.tool, call.args, target=target)
        audit.write("proposed", tool=call.tool, args=call.args, verdict=decision.verdict, reason=decision.reason)
        if decision.verdict is Verdict.NEEDS_APPROVAL and not approver(call, decision):
            decision = Decision(Verdict.DENY, "a person declined")
            audit.write("declined", tool=call.tool, args=call.args)
        if decision.verdict is Verdict.DENY:
            history.append({"tool": call.tool, "args": call.args, "blocked": decision.reason})
            continue
        fn = tools.get(call.tool)
        if fn is None:
            history.append({"tool": call.tool, "args": call.args, "blocked": "no such tool"})
            audit.write("error", tool=call.tool, error="no such tool")
            continue
        try:
            result = fn(**call.args)
        except Exception as exc:  # report to the planner, never crash the loop
            history.append({"tool": call.tool, "args": call.args, "error": str(exc)})
            audit.write("error", tool=call.tool, error=str(exc))
            continue
        history.append({"tool": call.tool, "args": call.args, "result": result})
        audit.write("executed", tool=call.tool, args=call.args, result=result)
    return history
