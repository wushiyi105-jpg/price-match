"""The seven gate families must reject every off-spec model answer."""
from __future__ import annotations

import copy
from typing import Any

import pytest

from price_match.domain.facts import build_facts
from price_match.domain.gate import GateRejected, check_output, require_pass
from tests.fixture_model import build_output


@pytest.fixture
def facts(sample_case: dict[str, Any]) -> dict[str, Any]:
    return build_facts(sample_case)


@pytest.fixture
def output(facts: dict[str, Any]) -> dict[str, Any]:
    return build_output(facts)


def rules(report: dict[str, Any]) -> set[str]:
    return {item["rule"] for item in report["checks"] if not item["passed"]}


def test_fixture_output_passes(facts: dict[str, Any], output: dict[str, Any]) -> None:
    report = check_output(output, facts)
    assert report["passed"], report["failures"]
    assert len(report["checks"]) >= 9


def test_missing_offer_breaks_coverage(facts: dict[str, Any], output: dict[str, Any]) -> None:
    broken = copy.deepcopy(output)
    broken["matches"].pop()
    report = check_output(broken, facts)
    assert "G2" in rules(report)


def test_duplicate_offer_breaks_coverage(facts: dict[str, Any], output: dict[str, Any]) -> None:
    broken = copy.deepcopy(output)
    broken["matches"][-1]["offer_id"] = broken["matches"][0]["offer_id"]
    report = check_output(broken, facts)
    assert "G2" in rules(report)


def test_pool_excluded_offer_cannot_be_same_item(
    facts: dict[str, Any], output: dict[str, Any]
) -> None:
    broken = copy.deepcopy(output)
    target = next(item for item in broken["matches"] if item["offer_id"] == "O-05")
    target["verdict"] = "同款"
    target["diff_note"] = "无关键差异，商品本身与目标规格完全一致"
    report = check_output(broken, facts)
    assert "G3" in rules(report)


def test_bundle_cannot_be_same_item(facts: dict[str, Any], output: dict[str, Any]) -> None:
    broken = copy.deepcopy(output)
    broken["matches"][4]["verdict"] = "同款"
    broken["matches"][4]["diff_note"] = "无关键差异，商品本身与目标规格完全一致"
    report = check_output(broken, facts)
    assert "G3" in rules(report)


def test_pick_must_be_in_stock(facts: dict[str, Any], output: dict[str, Any]) -> None:
    broken = copy.deepcopy(output)
    broken["comparison"]["pick"]["offer_id"] = "O-04"
    report = check_output(broken, facts)
    assert "G5" in rules(report)


def test_pick_must_be_confirmed_same_item(facts: dict[str, Any], output: dict[str, Any]) -> None:
    broken = copy.deepcopy(output)
    broken["comparison"]["pick"]["offer_id"] = "O-05"
    report = check_output(broken, facts)
    assert "G5" in rules(report)


def test_invented_number_is_blocked(facts: dict[str, Any], output: dict[str, Any]) -> None:
    broken = copy.deepcopy(output)
    broken["wordings"][0]["text"] = broken["wordings"][0]["text"] + "折后还可以再减 888 元。"
    report = check_output(broken, facts)
    assert "G4" in rules(report)


def test_unknown_offer_reference_is_blocked(facts: dict[str, Any], output: dict[str, Any]) -> None:
    broken = copy.deepcopy(output)
    broken["matches"][0]["basis"] = broken["matches"][0]["basis"] + " 可参考 O-99 的报价。"
    report = check_output(broken, facts)
    assert "G6" in rules(report)


def test_number_from_another_offer_is_blocked(
    facts: dict[str, Any], output: dict[str, Any]
) -> None:
    broken = copy.deepcopy(output)
    broken["matches"][5]["basis"] = broken["matches"][5]["basis"] + " 与 349 元那件同款。"
    report = check_output(broken, facts)
    assert "G6" in rules(report)


def test_forbidden_promise_is_blocked(facts: dict[str, Any], output: dict[str, Any]) -> None:
    broken = copy.deepcopy(output)
    broken["wordings"][1]["text"] = "这家是全网最低，保证正品，可以直接下单。"
    report = check_output(broken, facts)
    assert "G7" in rules(report)


def test_short_summary_is_blocked(facts: dict[str, Any], output: dict[str, Any]) -> None:
    broken = copy.deepcopy(output)
    broken["summary"] = "太短"
    report = check_output(broken, facts)
    assert "G1" in rules(report)


def test_extra_match_key_is_blocked(facts: dict[str, Any], output: dict[str, Any]) -> None:
    broken = copy.deepcopy(output)
    broken["matches"][0]["confidence"] = 0.9
    report = check_output(broken, facts)
    assert "G1" in rules(report)


def test_short_reason_is_blocked(facts: dict[str, Any], output: dict[str, Any]) -> None:
    broken = copy.deepcopy(output)
    broken["comparison"]["pick"]["reasons"] = ["便宜", "现货"]
    report = check_output(broken, facts)
    assert "G5" in rules(report)


def test_unknown_dimension_is_blocked(facts: dict[str, Any], output: dict[str, Any]) -> None:
    broken = copy.deepcopy(output)
    broken["comparison"]["dimension_notes"][0]["dimension"] = "玄学"
    report = check_output(broken, facts)
    assert "G5" in rules(report)


def test_require_pass_raises_with_report(facts: dict[str, Any], output: dict[str, Any]) -> None:
    broken = copy.deepcopy(output)
    broken["summary"] = "太短"
    report = check_output(broken, facts)
    with pytest.raises(GateRejected) as excinfo:
        require_pass(report)
    assert excinfo.value.report["failures"]
