"""Orchestration for price-match: intake → hard facts → model → gates → card."""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from price_match.domain.facts import build_facts
from price_match.domain.gate import GateRejected, check_output, payload_digest_source, require_pass
from price_match.domain.model import (
    ModelConfig,
    Transport,
    call_model,
    chat_json,
    config_from_env,
    planner_messages,
)
from price_match.domain.plan import (
    PlanError,
    explain_trace,
    plan_summary,
    replay_tools,
    run_plan,
    validate_output,
)
from price_match.domain.render import render_card
from price_match.domain.spec import (
    ARTIFACT_KIND,
    MODEL_TASK,
    CaseValidationError,
    canonical_digest,
    validate_case,
)

CST = timezone(timedelta(hours=8))


def now_text() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


def _digest(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_draft(case: dict[str, Any]) -> dict[str, Any]:
    """Stage-A compatible draft: validated shell with no model output."""
    validate_case(case)
    facts = build_facts(case)
    return {
        "schema_version": "0.2",
        "case_id": case["case_id"].strip(),
        "status": "model_pending",
        "stage": "bootstrap",
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "input_sha256": canonical_digest(case),
        "hard_fact_summary": {
            "offers": facts["counts"]["offers"],
            "pool": facts["counts"]["pool"],
            "excluded": facts["counts"]["excluded"],
            "risk_flags": facts["counts"]["risk_flags"],
        },
        "hard_facts": facts,
        "source_refs": [
            {"name": item["name"].strip(), "version": item["version"].strip()}
            for item in case["sources"]
        ],
        "notice": (
            "阶段 A 仅完成输入校验与硬事实测算；"
            "同款判定与比较卡必须由运行时模型生成并通过门禁。"
        ),
    }


def _assemble(
    case: dict[str, Any],
    facts: dict[str, Any],
    output: dict[str, Any],
    report: dict[str, Any],
    edited: bool,
) -> dict[str, Any]:
    input_sha = canonical_digest(case)
    facts_sha = _digest(facts)
    model_sha = _digest(output)
    final_sha = _digest(
        {
            "input": input_sha,
            "facts": facts_sha,
            "output": model_sha,
            "edited": edited,
            "gate": report["passed"],
        }
    )
    review_id = f"PM-{final_sha[:12].upper()}"
    review = {
        "schema_version": "0.2",
        "review_id": review_id,
        "case_id": case["case_id"].strip(),
        "title": case["title"].strip(),
        "status": "validated",
        "stage": "B",
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "input_sha256": input_sha,
        "hard_facts_sha256": facts_sha,
        "model_output_sha256": model_sha,
        "final_sha256": final_sha,
        "edited": edited,
        "created_at": now_text(),
        "source_refs": [
            {"name": item["name"].strip(), "version": item["version"].strip()}
            for item in case["sources"]
        ],
        "hard_facts": facts,
        "model_output": output,
        "gate": report,
    }
    review["card_markdown"] = render_card(review)
    return review


def run_review(
    case: dict[str, Any],
    config: ModelConfig | None = None,
    transport: Transport | None = None,
) -> dict[str, Any]:
    validate_case(case)
    facts = build_facts(case)
    cfg = config if config is not None else config_from_env()
    output, requests = call_model(case, facts, config=cfg, transport=transport)
    report = check_output(output, facts)
    require_pass(report)
    review = _assemble(case, facts, output, report, edited=False)
    review["model_meta"] = {
        "base_url": cfg.base_url,
        "model": cfg.model,
        "http_requests": requests,
        "temperature": 0,
    }
    return review


def planner_decider(
    facts: dict[str, Any],
    cfg: ModelConfig,
    transport: Transport | None = None,
):
    def decide(state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
        return chat_json(planner_messages(facts, state), cfg, transport)

    return decide


def run_agent_review(
    case: dict[str, Any],
    decide: Any = None,
    config: ModelConfig | None = None,
    transport: Transport | None = None,
) -> dict[str, Any]:
    """Model-driven tool loop: tool observations first, then the final card."""
    validate_case(case)
    facts = build_facts(case)
    cfg = config if config is not None else config_from_env()
    decider = decide if decide is not None else planner_decider(facts, cfg, transport)
    output, trace = run_plan(facts, case["sources"], decider)
    report = check_output(output, facts)
    require_pass(report)
    review = _assemble(case, facts, output, report, edited=False)
    review["stage"] = "C"
    review["plan"] = trace
    review["plan_summary"] = {**plan_summary(trace), "output_sha256": _digest(output)}
    review["plan_explanation"] = explain_trace(trace)
    review["model_meta"] = {
        "base_url": cfg.base_url,
        "model": cfg.model,
        "http_requests": len(trace),
        "temperature": 0,
        "mode": "tool-or-final",
    }
    review["card_markdown"] = render_card(review)
    return review


def apply_edits(
    review: dict[str, Any],
    reasons: list[str] | None = None,
    cautions: list[str] | None = None,
) -> dict[str, Any]:
    """Only the pick wording may be edited; every other field is model-owned."""
    if review.get("status") == "confirmed":
        raise ValueError("已确认的复核不可再改写")
    output = copy.deepcopy(review["model_output"])
    pick = output["comparison"]["pick"]
    if reasons is not None:
        if not isinstance(reasons, list) or not all(isinstance(item, str) for item in reasons):
            raise ValueError("reasons 必须是字符串数组")
        pick["reasons"] = [item.strip() for item in reasons]
    if cautions is not None:
        if not isinstance(cautions, list) or not all(isinstance(item, str) for item in cautions):
            raise ValueError("cautions 必须是字符串数组")
        pick["cautions"] = [item.strip() for item in cautions]
    report = check_output(output, review["hard_facts"])
    require_pass(report)
    edited = {
        **review,
        "status": "validated",
        "edited": True,
        "model_output": output,
        "gate": report,
        "updated_at": now_text(),
    }
    final_sha = _digest(
        {
            "input": edited["input_sha256"],
            "facts": edited["hard_facts_sha256"],
            "output": _digest(output),
            "edited": True,
            "gate": True,
        }
    )
    edited["final_sha256"] = final_sha
    edited["review_id"] = f"PM-{final_sha[:12].upper()}"
    edited["card_markdown"] = render_card(edited)
    return edited


def confirm_review(review: dict[str, Any]) -> dict[str, Any]:
    if review.get("status") == "confirmed":
        return review
    if review.get("plan"):
        try:
            replay_tools(review["hard_facts"], review["source_refs"], review["plan"])
            validate_output(review["hard_facts"], review["model_output"])
        except (PlanError, GateRejected) as exc:
            raise ValueError(f"重放工具观测或门禁失败，拒绝确认：{exc}") from exc
    recomputed = _digest(
        {
            "input": review["input_sha256"],
            "facts": review["hard_facts_sha256"],
            "output": _digest(review["model_output"]),
            "edited": bool(review.get("edited")),
            "gate": bool(review["gate"]["passed"]),
        }
    )
    if recomputed != review["final_sha256"]:
        raise ValueError("内容摘要与确认记录不一致，拒绝确认")
    confirmed = copy.deepcopy(review)
    confirmed["status"] = "confirmed"
    confirmed["confirmed_at"] = now_text()
    confirmed["card_markdown"] = render_card(confirmed)
    return confirmed


__all__ = [
    "CaseValidationError",
    "GateRejected",
    "apply_edits",
    "build_draft",
    "confirm_review",
    "now_text",
    "planner_decider",
    "run_agent_review",
    "run_review",
    "payload_digest_source",
]
