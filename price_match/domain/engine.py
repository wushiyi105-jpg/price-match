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
    base_request_sha256,
    call_model,
    chat_json,
    planner_messages,
    resolve_config,
)
from price_match.domain.plan import (
    explain_trace,
    plan_summary,
    planner_request_sha256,
    run_plan,
    validate_plan,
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
        "title": case["title"].strip(),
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


def _edits_sha(log: list[dict[str, Any]]) -> str:
    return _digest(log)


def _final_sha(
    input_sha: str,
    facts_sha: str,
    original_sha: str,
    output_sha: str,
    edited: bool,
    gate_passed: bool,
    edit_log: list[dict[str, Any]],
) -> str:
    return _digest(
        {
            "input": input_sha,
            "facts": facts_sha,
            "original_output": original_sha,
            "output": output_sha,
            "edited": edited,
            "gate": gate_passed,
            "edits": _edits_sha(edit_log),
        }
    )


def _assemble(
    case: dict[str, Any],
    facts: dict[str, Any],
    output: dict[str, Any],
    report: dict[str, Any],
    edited: bool,
    *,
    stage: str,
    model_meta: dict[str, Any] | None = None,
    original: dict[str, Any] | None = None,
    edit_log: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    input_sha = canonical_digest(case)
    facts_sha = _digest(facts)
    original_output = copy.deepcopy(original if original is not None else output)
    log = copy.deepcopy(edit_log or [])
    model_sha = _digest(output)
    original_sha = _digest(original_output)
    final_sha = _final_sha(
        input_sha, facts_sha, original_sha, model_sha, edited, report["passed"], log
    )
    review_id = f"PM-{final_sha[:12].upper()}"
    review = {
        "schema_version": "0.2",
        "review_id": review_id,
        "case_id": case["case_id"].strip(),
        "title": case["title"].strip(),
        "status": "validated",
        "stage": stage,
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "input_sha256": input_sha,
        "hard_facts_sha256": facts_sha,
        "original_output_sha256": original_sha,
        "model_output_sha256": model_sha,
        "final_sha256": final_sha,
        "edited": edited,
        "edit_count": len(log),
        "edit_log": log,
        "created_at": now_text(),
        "case": copy.deepcopy(case),
        "source_refs": [
            {"name": item["name"].strip(), "version": item["version"].strip()}
            for item in case["sources"]
        ],
        "hard_facts": facts,
        "hard_fact_summary": {
            "offers": facts["counts"]["offers"],
            "pool": facts["counts"]["pool"],
            "excluded": facts["counts"]["excluded"],
            "risk_flags": facts["counts"]["risk_flags"],
        },
        "original_output": original_output,
        "model_output": copy.deepcopy(output),
        "gate": report,
        "model_meta": copy.deepcopy(model_meta or {}),
    }
    review["card_markdown"] = render_card(review)
    return review


def _model_meta(
    cfg: ModelConfig, requests: int, *, mode: str | None, request_sha: str
) -> dict[str, Any]:
    meta = {
        "base_url": cfg.base_url,
        "model": cfg.model,
        "http_requests": requests,
        "temperature": 0,
        "request_sha256": request_sha,
    }
    if mode:
        meta["mode"] = mode
    return meta


def run_review(
    case: dict[str, Any],
    config: ModelConfig | None = None,
    transport: Transport | None = None,
) -> dict[str, Any]:
    validate_case(case)
    facts = build_facts(case)
    cfg = config if config is not None else resolve_config()
    output, requests = call_model(case, facts, config=cfg, transport=transport)
    report = check_output(output, facts)
    require_pass(report)
    review = _assemble(
        case,
        facts,
        output,
        report,
        edited=False,
        stage="B",
        model_meta=_model_meta(
            cfg, requests, mode=None, request_sha=base_request_sha256(case, facts, cfg.model)
        ),
    )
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
    cfg = config if config is not None else resolve_config()
    decider = decide if decide is not None else planner_decider(facts, cfg, transport)
    output, trace = run_plan(facts, case["sources"], decider)
    report = check_output(output, facts)
    require_pass(report)
    model_sha = _digest(output)
    review = _assemble(
        case,
        facts,
        output,
        report,
        edited=False,
        stage="C",
        model_meta=_model_meta(
            cfg,
            len(trace),
            mode="tool-or-final",
            request_sha=planner_request_sha256(facts, case["sources"], trace, cfg.model),
        ),
    )
    review["plan"] = trace
    review["plan_summary"] = {**plan_summary(trace), "output_sha256": model_sha}
    review["plan_explanation"] = explain_trace(trace)
    review["card_markdown"] = render_card(review)
    return review


def apply_edits(
    review: dict[str, Any],
    reasons: list[str] | None = None,
    cautions: list[str] | None = None,
) -> dict[str, Any]:
    """Only the pick wording may be edited; the original model draft is preserved."""
    if review.get("status") == "confirmed":
        raise ValueError("已确认的复核不可再改写")
    if reasons is None and cautions is None:
        raise ValueError("至少提供 reasons 或 cautions 一项改写")
    if not isinstance(review.get("case"), dict):
        raise CaseValidationError("复核缺少原案件，不能改写")
    original = review.get("original_output")
    current = review.get("model_output")
    if not isinstance(original, dict) or not isinstance(current, dict):
        raise ValueError("复核缺少模型原稿，不能改写")
    facts = build_facts(review["case"])
    if review.get("stage") == "C":
        if not isinstance(review.get("plan"), list):
            raise ValueError("阶段 C 缺少计划，不能改写")
        validate_plan(review["plan"], original, facts, review["source_refs"])
    output = copy.deepcopy(current)
    pick = output["comparison"]["pick"]
    log = copy.deepcopy(review.get("edit_log") or [])
    if reasons is not None:
        if not isinstance(reasons, list) or not all(isinstance(item, str) for item in reasons):
            raise ValueError("reasons 必须是字符串数组")
        before = list(pick["reasons"])
        after = [item.strip() for item in reasons]
        pick["reasons"] = after
        log.append({"field": "reasons", "before": before, "after": after})
    if cautions is not None:
        if not isinstance(cautions, list) or not all(isinstance(item, str) for item in cautions):
            raise ValueError("cautions 必须是字符串数组")
        before = list(pick["cautions"])
        after = [item.strip() for item in cautions]
        pick["cautions"] = after
        log.append({"field": "cautions", "before": before, "after": after})
    report = check_output(output, facts)
    require_pass(report)
    edited = _assemble(
        review["case"],
        facts,
        output,
        report,
        True,
        stage=review.get("stage", "B"),
        model_meta=review.get("model_meta"),
        original=original,
        edit_log=log,
    )
    if review.get("stage") == "C":
        edited["plan"] = copy.deepcopy(review["plan"])
        edited["plan_summary"] = copy.deepcopy(review["plan_summary"])
        edited["plan_explanation"] = review["plan_explanation"]
    edited["updated_at"] = now_text()
    edited["replaces"] = {
        "review_id": review["review_id"],
        "final_sha256": review["final_sha256"],
    }
    return edited


def _replay_edits(
    original: dict[str, Any],
    log: Any,
    facts: dict[str, Any],
) -> dict[str, Any]:
    if not isinstance(log, list):
        raise CaseValidationError("edit_log 必须是数组")
    output = copy.deepcopy(original)
    pick = output["comparison"]["pick"]
    for index, entry in enumerate(log):
        if not isinstance(entry, dict) or set(entry) != {"field", "before", "after"}:
            raise CaseValidationError(
                f"edit_log[{index}] 字段必须只有 field/before/after"
            )
        field = entry["field"]
        if field not in {"reasons", "cautions"}:
            raise CaseValidationError(f"edit_log[{index}] 字段非法：{field}")
        if not isinstance(entry["before"], list) or not all(
            isinstance(item, str) for item in entry["before"]
        ):
            raise CaseValidationError(f"edit_log[{index}] before 必须是字符串数组")
        if not isinstance(entry["after"], list) or not all(
            isinstance(item, str) for item in entry["after"]
        ):
            raise CaseValidationError(f"edit_log[{index}] after 必须是字符串数组")
        if pick[field] != entry["before"]:
            raise CaseValidationError(f"edit_log[{index}] before 与当前稿不一致")
        pick[field] = list(entry["after"])
    report = check_output(output, facts)
    require_pass(report)
    return output


def _validate_model_meta(
    review: dict[str, Any],
    case: dict[str, Any],
    facts: dict[str, Any],
    stage: str,
) -> None:
    meta = review.get("model_meta")
    if not isinstance(meta, dict):
        raise CaseValidationError("缺少 model_meta")
    if not isinstance(meta.get("base_url"), str) or not meta["base_url"].strip():
        raise CaseValidationError("model_meta.base_url 非法")
    if not isinstance(meta.get("model"), str) or not meta["model"].strip():
        raise CaseValidationError("model_meta.model 非法")
    if meta.get("temperature") != 0:
        raise CaseValidationError("model_meta.temperature 必须为 0")
    if stage == "B":
        if meta.get("http_requests") != 1 or "mode" in meta:
            raise CaseValidationError("base model_meta 必须是一次调用且无 mode")
        expected = base_request_sha256(case, facts, meta["model"])
    else:
        trace = review.get("plan")
        if meta.get("http_requests") != len(trace):
            raise CaseValidationError("agent model_meta.http_requests 必须等于轨迹步数")
        if meta.get("mode") != "tool-or-final":
            raise CaseValidationError("agent model_meta.mode 必须是 tool-or-final")
        expected = planner_request_sha256(facts, review["source_refs"], trace, meta["model"])
    if meta.get("request_sha256") != expected:
        raise CaseValidationError("model_meta.request_sha256 与请求不一致")


def confirm_review(review: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(review, dict):
        raise CaseValidationError("复核必须是对象")
    if review.get("status") not in {"validated", "confirmed"}:
        raise CaseValidationError("复核尚未通过门禁，不能确认")
    case = review.get("case")
    if not isinstance(case, dict):
        raise CaseValidationError("复核缺少原案件，不能确认")
    draft = build_draft(case)
    if review.get("input_sha256") != draft["input_sha256"]:
        raise CaseValidationError("输入哈希不一致，案件材料在测算后被修改")
    if review.get("hard_facts_sha256") != _digest(draft["hard_facts"]):
        raise CaseValidationError("硬事实哈希不一致，证据或结论基线被修改")
    if review.get("hard_facts") != draft["hard_facts"]:
        raise CaseValidationError("硬事实正文与重建值不一致")
    if review.get("hard_fact_summary") != draft["hard_fact_summary"]:
        raise CaseValidationError("hard_fact_summary 与重建值不一致")
    if review.get("source_refs") != draft["source_refs"]:
        raise CaseValidationError("来源引用与案件不一致")
    if review.get("case_id") != draft["case_id"] or review.get("title") != draft["title"]:
        raise CaseValidationError("案件标识与重建值不一致")
    if review.get("artifact_kind") != ARTIFACT_KIND or review.get("model_task") != MODEL_TASK:
        raise CaseValidationError("artifact_kind 或 model_task 不一致")
    if review.get("schema_version") != "0.2" or review.get("stage") not in {"B", "C"}:
        raise CaseValidationError("schema_version 或 stage 非法")

    original = review.get("original_output")
    output = review.get("model_output")
    if not isinstance(original, dict) or not isinstance(output, dict):
        raise CaseValidationError("缺少原模型稿或确认稿")
    original_sha = _digest(original)
    output_sha = _digest(output)
    if review.get("original_output_sha256") != original_sha:
        raise CaseValidationError("原模型稿摘要不一致")
    if review.get("model_output_sha256") != output_sha:
        raise CaseValidationError("确认稿摘要不一致")
    report = check_output(output, draft["hard_facts"])
    if not report["passed"] or review.get("gate") != report:
        raise CaseValidationError("确认稿未通过当前门禁")
    if review.get("stage") == "B":
        if "plan" in review or "plan_summary" in review or "plan_explanation" in review:
            raise CaseValidationError("阶段 B 不得携带计划")
    else:
        trace = review.get("plan")
        validate_plan(trace, original, draft["hard_facts"], draft["source_refs"])
        expected_summary = {**plan_summary(trace), "output_sha256": original_sha}
        if review.get("plan_summary") != expected_summary:
            raise CaseValidationError("plan_summary 与轨迹不一致")
        if review.get("plan_explanation") != explain_trace(trace):
            raise CaseValidationError("plan_explanation 与轨迹不一致")
    _validate_model_meta(review, case, draft["hard_facts"], review["stage"])

    log = review.get("edit_log")
    if log is None:
        log = []
    if not isinstance(log, list):
        raise CaseValidationError("edit_log 必须是数组")
    if bool(review.get("edited")) != bool(log):
        raise CaseValidationError("edited 与 edit_log 不一致")
    if review.get("edit_count") != len(log):
        raise CaseValidationError("edit_count 与 edit_log 不一致")
    reconstructed = _replay_edits(original, log, draft["hard_facts"])
    if reconstructed != output:
        raise CaseValidationError("编辑日志重算结果与确认稿不一致")

    final_sha = _final_sha(
        draft["input_sha256"],
        review["hard_facts_sha256"],
        original_sha,
        output_sha,
        bool(review.get("edited")),
        True,
        log,
    )
    if review.get("final_sha256") != final_sha:
        raise CaseValidationError("内容摘要与确认记录不一致，拒绝确认")
    if review.get("review_id") != f"PM-{final_sha[:12].upper()}":
        raise CaseValidationError("review_id 与内容摘要不一致")
    card = render_card(review)
    if review.get("status") == "confirmed":
        if review.get("card_markdown") != card:
            raise CaseValidationError("已确认记录的比较卡被修改")
        return copy.deepcopy(review)

    confirmed = copy.deepcopy(review)
    confirmed["status"] = "confirmed"
    confirmed["confirmed_at"] = now_text()
    confirmed["card_markdown"] = card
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