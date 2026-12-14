"""Model-driven tool-or-final plan loop for price_match."""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Callable
from typing import Any

from price_match.domain.gate import GateRejected, check_output
from price_match.domain.model import planner_messages
from price_match.domain.tools import (
    TOOL_STEP_LIMIT,
    TOOL_VERSION,
    ToolError,
    ToolRegistry,
)

ActionCallback = Callable[[dict[str, Any], list[dict[str, Any]]], dict[str, Any]]

TOOL_KEYS = {
    "step",
    "action",
    "tool",
    "args",
    "reason",
    "ok",
    "observation",
    "observation_sha256",
    "error",
}
FINAL_KEYS = {"step", "action", "output", "reason", "ok", "error"}


class PlanError(ValueError):
    """The plan violates the tool-or-final protocol."""


class PlanStepLimitError(PlanError):
    """The plan exceeded the allowed number of model decisions."""


def _digest(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _step_record(
    index: int,
    action: str,
    payload: dict[str, Any],
    *,
    ok: bool,
    observation: dict[str, Any] | None = None,
    error: str = "",
    observation_sha256: str = "",
) -> dict[str, Any]:
    if action == "tool":
        return {
            "step": index,
            "action": "tool",
            "tool": payload.get("tool"),
            "args": copy.deepcopy(payload.get("args", {})),
            "reason": payload.get("reason", ""),
            "ok": ok,
            "observation": copy.deepcopy(observation),
            "observation_sha256": observation_sha256,
            "error": error,
        }
    return {
        "step": index,
        "action": "final",
        "output": copy.deepcopy(payload.get("output")),
        "reason": payload.get("reason", ""),
        "ok": ok,
        "error": error,
    }


def _decision(step: Any, index: int) -> dict[str, Any]:
    if not isinstance(step, dict):
        raise PlanError(f"step {index} must be an object")
    action = step.get("action")
    if action not in {"tool", "final"}:
        raise PlanError(f"step {index} action must be tool or final")
    if action == "tool":
        expected = {"action", "tool", "args", "reason"}
        extra = [key for key in step if key not in expected]
        missing = [key for key in expected if key not in step]
        if missing or extra:
            raise PlanError(f"step {index} tool keys must be exactly {sorted(expected)}")
        if not isinstance(step["tool"], str) or not step["tool"].strip():
            raise PlanError(f"step {index} tool must be a non-empty string")
        if not isinstance(step["args"], dict):
            raise PlanError(f"step {index} args must be an object")
        if not isinstance(step["reason"], str) or not step["reason"].strip():
            raise PlanError(f"step {index} reason must be a non-empty string")
    else:
        expected = {"action", "output", "reason"}
        extra = [key for key in step if key not in expected]
        missing = [key for key in expected if key not in step]
        if missing or extra:
            raise PlanError(f"step {index} final keys must be exactly {sorted(expected)}")
        if not isinstance(step["output"], dict):
            raise PlanError(f"step {index} output must be an object")
        if not isinstance(step["reason"], str) or not step["reason"].strip():
            raise PlanError(f"step {index} reason must be a non-empty string")
    return step


def validate_output(facts: dict[str, Any], output: Any) -> dict[str, Any]:
    if not isinstance(output, dict):
        raise PlanError("final output must be an object")
    report = check_output(output, facts)
    if not report["passed"]:
        raise GateRejected(report)
    return output


def run_plan(
    facts: dict[str, Any],
    source_refs: list[dict[str, Any]],
    decide: ActionCallback,
    *,
    max_steps: int = TOOL_STEP_LIMIT,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    registry = ToolRegistry(facts, source_refs)
    trace: list[dict[str, Any]] = []
    tool_calls = 0
    for index in range(1, max_steps + 1):
        try:
            step = decide({"step": index, "tools": registry.describe(), "trace": trace}, trace)
        except PlanStepLimitError:
            raise
        except Exception as exc:
            raise PlanError(f"model decision failed at step {index}: {exc}") from exc
        step = _decision(step, index)
        if step["action"] == "tool":
            try:
                result = registry.call(step["tool"], step["args"])
            except ToolError as exc:
                error = f"{type(exc).__name__}: {exc}"
                trace.append(_step_record(index, "tool", step, ok=False, error=error))
                continue
            tool_calls += 1
            trace.append(
                _step_record(
                    index,
                    "tool",
                    step,
                    ok=True,
                    observation=result["observation"],
                    observation_sha256=result["observation_sha256"],
                )
            )
            continue
        if tool_calls == 0:
            message = "final requires tool observation"
            trace.append(_step_record(index, "final", step, ok=False, error=message))
            raise PlanError("final before any successful tool call")
        try:
            checked = validate_output(facts, step["output"])
        except (GateRejected, PlanError) as exc:
            trace.append(_step_record(index, "final", step, ok=False, error=str(exc)))
            raise
        trace.append(_step_record(index, "final", step, ok=True))
        return checked, trace
    raise PlanStepLimitError(f"plan exceeded {max_steps} steps without final")


def _expected_error(registry: ToolRegistry, item: dict[str, Any]) -> None:
    try:
        registry.call(item.get("tool"), item.get("args"))
    except ToolError as exc:
        expected = f"{type(exc).__name__}: {exc}"
        if expected != item.get("error"):
            raise PlanError(
                f"failed tool replay mismatch at step {item.get('step')}: "
                f"{item.get('error')} != {expected}"
            ) from exc
        return
    raise PlanError(f"failed tool step {item.get('step')} replays as success")


def validate_plan(
    trace: Any,
    output: Any,
    facts: dict[str, Any],
    source_refs: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Strictly bind every step, every observation and the unique final output."""
    if not isinstance(trace, list) or not trace:
        raise PlanError("plan trace must be a non-empty array")
    if len(trace) > TOOL_STEP_LIMIT:
        raise PlanError(f"plan trace exceeds {TOOL_STEP_LIMIT} steps")
    checked_output = validate_output(facts, output)
    if source_refs is None:
        raise PlanError("source_refs are required to replay tools")
    registry = ToolRegistry(facts, source_refs)

    finals = 0
    successes = 0
    for position, item in enumerate(trace, start=1):
        if not isinstance(item, dict):
            raise PlanError(f"step {position} must be an object")
        if item.get("step") != position:
            raise PlanError(f"step numbers must be continuous from 1 (got {item.get('step')})")
        action = item.get("action")
        if action == "tool":
            if set(item) != TOOL_KEYS:
                raise PlanError(f"step {position} tool keys must be exactly {sorted(TOOL_KEYS)}")
            if not isinstance(item.get("tool"), str) or not item["tool"].strip():
                raise PlanError(f"step {position} tool must be a non-empty string")
            if not isinstance(item.get("args"), dict):
                raise PlanError(f"step {position} args must be an object")
            if not isinstance(item.get("reason"), str) or not item["reason"].strip():
                raise PlanError(f"step {position} reason must be a non-empty string")
            if not isinstance(item.get("ok"), bool):
                raise PlanError(f"step {position} ok must be a bool")
            if item["ok"]:
                successes += 1
                if not isinstance(item.get("observation"), dict):
                    raise PlanError(f"step {position} success must carry an observation")
                if not isinstance(item.get("observation_sha256"), str) or not item[
                    "observation_sha256"
                ]:
                    raise PlanError(f"step {position} success must carry observation_sha256")
                if item.get("error"):
                    raise PlanError(f"step {position} success must not carry an error")
                result = registry.call(item["tool"], item["args"])
                if result["observation_sha256"] != item["observation_sha256"]:
                    raise PlanError(f"tool observation digest mismatch at step {position}")
                if result["observation"] != item["observation"]:
                    raise PlanError(f"tool observation content mismatch at step {position}")
            else:
                if item.get("observation") is not None:
                    raise PlanError(f"step {position} failure must not carry an observation")
                if item.get("observation_sha256") != "":
                    raise PlanError(
                        f"step {position} failure must carry an empty observation_sha256"
                    )
                if not isinstance(item.get("error"), str) or not item["error"].strip():
                    raise PlanError(f"step {position} failure must carry a non-empty error")
                _expected_error(registry, item)
        elif action == "final":
            finals += 1
            if finals > 1:
                raise PlanError("plan must contain exactly one final step")
            if set(item) != FINAL_KEYS:
                raise PlanError(f"step {position} final keys must be exactly {sorted(FINAL_KEYS)}")
            if item.get("ok") is not True:
                raise PlanError("plan must end with a successful final step")
            if item.get("error"):
                raise PlanError("final step must not carry an error")
            if not isinstance(item.get("reason"), str) or not item["reason"].strip():
                raise PlanError(f"step {position} final reason must be a non-empty string")
            if not isinstance(item.get("output"), dict):
                raise PlanError("final step must carry the output object")
            if item["output"] != checked_output:
                raise PlanError("final output does not match the confirmed output")
        else:
            raise PlanError(f"step {position} action must be tool or final")

    last = trace[-1]
    if last.get("action") != "final":
        raise PlanError("plan must end with a successful final step")
    if successes == 0:
        raise PlanError("plan must contain at least one successful tool call")
    return checked_output


def replay_tools(
    facts: dict[str, Any],
    source_refs: list[dict[str, Any]],
    trace: list[dict[str, Any]],
) -> None:
    """Compatibility wrapper: strict replay is part of validate_plan."""
    registry = ToolRegistry(facts, source_refs)
    for item in trace:
        if not isinstance(item, dict) or item.get("action") != "tool":
            continue
        if item.get("ok") is True:
            result = registry.call(item.get("tool"), item.get("args"))
            if result["observation_sha256"] != item.get("observation_sha256"):
                raise PlanError(f"tool observation digest mismatch at step {item.get('step')}")
            if result["observation"] != item.get("observation"):
                raise PlanError(f"tool observation content mismatch at step {item.get('step')}")
        elif item.get("ok") is False:
            _expected_error(registry, item)


def plan_summary(trace: list[dict[str, Any]]) -> dict[str, Any]:
    tools = [item["tool"] for item in trace if item.get("action") == "tool" and item.get("ok")]
    return {
        "tool_version": TOOL_VERSION,
        "step_limit": TOOL_STEP_LIMIT,
        "step_count": len(trace),
        "tool_calls": len(tools),
        "tools": tools,
    }


def explain_trace(trace: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for item in trace:
        if item.get("action") == "tool":
            status = "成功" if item.get("ok") else "失败"
            lines.append(
                f"第 {item['step']} 步：查 {item['tool']}（{status}）；"
                f"原因：{item.get('reason', '')}"
            )
        else:
            lines.append(f"第 {item['step']} 步：给出比较卡")
    return "\n".join(lines)


def planner_request_sha256(
    facts: dict[str, Any],
    source_refs: list[dict[str, Any]],
    trace: list[dict[str, Any]],
    model: str,
) -> str:
    registry = ToolRegistry(facts, source_refs)
    bodies = []
    for index in range(1, len(trace) + 1):
        state = {"step": index, "tools": registry.describe(), "trace": trace[: index - 1]}
        bodies.append(
            {
                "model": model,
                "temperature": 0,
                "messages": planner_messages(facts, state),
                "response_format": {"type": "json_object"},
            }
        )
    return _digest(bodies)


def dump_trace(trace: list[dict[str, Any]]) -> str:
    return json.dumps(trace, ensure_ascii=False, sort_keys=True, separators=(",", ":"))