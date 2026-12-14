"""PM-R1 hardening: rebuild input, bind the original model draft and the plan."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from price_match.domain.engine import (
    CaseValidationError,
    apply_edits,
    confirm_review,
    run_agent_review,
    run_review,
)
from price_match.domain.facts import build_facts
from price_match.domain.model import ModelConfig
from price_match.domain.plan import PlanError
from tests.fixture_model import build_output


def _config(server: Any) -> ModelConfig:
    return ModelConfig(base_url=server.base_url, model="synthetic-gate", api_key="", timeout=5.0)


def _base(sample_case: dict[str, Any], model_server: Any) -> dict[str, Any]:
    model_server.answer(build_output(build_facts(sample_case)))
    return run_review(sample_case, config=_config(model_server))


def _agent(sample_case: dict[str, Any]) -> dict[str, Any]:
    facts = build_facts(sample_case)
    output = build_output(facts)

    def decide(state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
        if state["step"] == 1:
            return {"action": "tool", "tool": "pool_detail", "args": {}, "reason": "先看候选池"}
        if state["step"] == 2:
            pick = output["comparison"]["pick"]["offer_id"]
            return {
                "action": "tool",
                "tool": "history_detail",
                "args": {"offer_id": pick},
                "reason": "核对历史位置",
            }
        return {"action": "final", "output": output, "reason": "证据足够"}

    return run_agent_review(
        sample_case, decide, config=ModelConfig("http://127.0.0.1:9/v1", "synthetic", "", 1.0)
    )


def test_base_confirm_rebuilds_input(sample_case: dict[str, Any], model_server: Any) -> None:
    review = _base(sample_case, model_server)
    record = confirm_review(review)
    assert record["status"] == "confirmed"
    assert record["stage"] == "B"


def test_only_input_sha_change_is_rejected(sample_case: dict[str, Any], model_server: Any) -> None:
    review = _base(sample_case, model_server)
    review["input_sha256"] = "0" * 64
    with pytest.raises(CaseValidationError, match="输入哈希"):
        confirm_review(review)


def test_hard_facts_body_and_summary_are_checked(
    sample_case: dict[str, Any], model_server: Any
) -> None:
    review = _base(sample_case, model_server)
    review["hard_facts"]["counts"]["offers"] = 99
    with pytest.raises(CaseValidationError, match="硬事实正文"):
        confirm_review(review)

    clean = _base(sample_case, model_server)
    clean["hard_fact_summary"]["offers"] = 99
    with pytest.raises(CaseValidationError, match="hard_fact_summary"):
        confirm_review(clean)


def test_base_stage_cannot_carry_plan(sample_case: dict[str, Any], model_server: Any) -> None:
    review = _base(sample_case, model_server)
    review["plan"] = []
    with pytest.raises(CaseValidationError, match="阶段 B"):
        confirm_review(review)


def test_agent_requires_plan_and_binds_model_meta(sample_case: dict[str, Any]) -> None:
    review = _agent(sample_case)
    record = confirm_review(review)
    assert record["stage"] == "C"
    assert len(record["plan"]) == 3

    missing = copy.deepcopy(review)
    missing.pop("plan")
    with pytest.raises((CaseValidationError, PlanError)):
        confirm_review(missing)

    bad_meta = copy.deepcopy(review)
    bad_meta["model_meta"]["request_sha256"] = "0" * 64
    with pytest.raises(CaseValidationError, match="request_sha256"):
        confirm_review(bad_meta)


def test_final_step_cannot_swap_in_another_legal_output(sample_case: dict[str, Any]) -> None:
    review = _agent(sample_case)
    other = copy.deepcopy(review["original_output"])
    other["summary"] += "这是同输入下另一份同样通过门禁的合法稿本，仅用于替换末步输出。"
    review["plan"][-1]["output"] = other
    with pytest.raises((CaseValidationError, PlanError)):
        confirm_review(review)


def test_plan_summary_and_explanation_are_rebuilt(sample_case: dict[str, Any]) -> None:
    review = _agent(sample_case)
    review["plan_summary"]["tool_calls"] = 99
    with pytest.raises(CaseValidationError, match="plan_summary"):
        confirm_review(review)

    clean = _agent(sample_case)
    clean["plan_explanation"] = "伪造解释"
    with pytest.raises(CaseValidationError, match="plan_explanation"):
        confirm_review(clean)


def test_edit_log_before_must_match_current_draft(
    sample_case: dict[str, Any], model_server: Any
) -> None:
    review = _base(sample_case, model_server)
    edited = apply_edits(
        review,
        cautions=["下单前请再次核对结算页的券后实付金额与退换条款，避免页面展示差异。"],
    )
    edited["edit_log"][0]["before"] = ["伪造的原稿"]
    with pytest.raises(CaseValidationError, match="before"):
        confirm_review(edited)


def test_legal_edit_keeps_original_and_confirms(
    sample_case: dict[str, Any], model_server: Any
) -> None:
    review = _base(sample_case, model_server)
    edited = apply_edits(
        review,
        cautions=["下单前请再次核对结算页的券后实付金额与退换条款，避免页面展示差异。"],
    )
    assert edited["original_output_sha256"] == review["original_output_sha256"]
    assert edited["original_output"] == review["original_output"]
    assert edited["model_output_sha256"] != edited["original_output_sha256"]
    assert edited["edit_log"][0]["before"] == (
        review["model_output"]["comparison"]["pick"]["cautions"]
    )
    record = confirm_review(edited)
    assert record["status"] == "confirmed"
    assert record["edited"] is True


def test_confirmed_content_change_is_rejected(
    sample_case: dict[str, Any], model_server: Any
) -> None:
    review = _base(sample_case, model_server)
    confirmed = confirm_review(review)
    changed = copy.deepcopy(confirmed)
    changed["model_output"]["comparison"]["pick"]["reasons"][0] += "补充一句"
    with pytest.raises((CaseValidationError, ValueError)):
        confirm_review(changed)