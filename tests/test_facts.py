"""Hard-fact calculations: money, pool identity, history and channels."""
from __future__ import annotations

from typing import Any

from price_match.domain.facts import build_facts, parse_capacity


def offer(facts: dict[str, Any], offer_id: str) -> dict[str, Any]:
    return next(item for item in facts["offers"] if item["offer_id"] == offer_id)


def test_price_is_recomputed_from_discount_lines(sample_case: dict[str, Any]) -> None:
    facts = build_facts(sample_case)
    target = offer(facts, "O-02")
    assert target["computed_final_price"] == 399.0
    assert target["declared_final_price"] == 419.0
    assert target["price_mismatch"] is True
    assert target["price_used"] == 399.0


def test_unit_price_uses_capacity(sample_case: dict[str, Any]) -> None:
    facts = build_facts(sample_case)
    target = offer(facts, "O-01")
    assert target["unit_price"] == 698.0
    assert target["unit_label"] == "每100g"


def test_pool_requires_brand_model_and_key_specs(sample_case: dict[str, Any]) -> None:
    facts = build_facts(sample_case)
    assert facts["pool"]["ids"] == ["O-01", "O-02", "O-03", "O-04"]
    excluded = {item["offer_id"]: item["reasons"] for item in facts["pool"]["excluded"]}
    assert any("容量" in reason for reason in excluded["O-05"])
    assert any("型号" in reason for reason in excluded["O-06"])
    assert facts["counts"]["offers"] == 6
    assert facts["counts"]["pool"] == 4


def test_history_low_and_percentiles(sample_case: dict[str, Any]) -> None:
    facts = build_facts(sample_case)
    history = offer(facts, "O-01")["history"]
    assert history["points"] == 8
    assert history["median"] == 419.0
    assert history["p10"] == 369.0
    assert history["is_low"] is True
    assert history["direction"] in {"下降", "上升", "平稳"}


def test_short_history_is_flagged(sample_case: dict[str, Any]) -> None:
    facts = build_facts(sample_case)
    short = offer(facts, "O-03")
    assert short["history"]["points"] == 3
    assert short["history"]["direction"] == "样本不足"
    assert "历史样本不足" in short["risks"]


def test_channel_grade_reacts_to_stock_and_returns(sample_case: dict[str, Any]) -> None:
    facts = build_facts(sample_case)
    assert offer(facts, "O-01")["channel_grade"] == "A"
    assert offer(facts, "O-04")["channel_grade"] == "C"
    assert offer(facts, "O-06")["channel_score"] == 40


def test_bundle_and_mismatch_are_flagged(sample_case: dict[str, Any]) -> None:
    facts = build_facts(sample_case)
    assert "疑似套装或组合装" in offer(facts, "O-05")["risks"]
    assert "到手价与优惠明细不一致" in offer(facts, "O-02")["risks"]
    assert offer(facts, "O-06")["history"]["points"] == 0


def test_parse_capacity_normalizes_units() -> None:
    assert parse_capacity("50g") == (50.0, "g")
    assert parse_capacity("1.5L") == (1500.0, "ml")
    assert parse_capacity("无标注") is None
