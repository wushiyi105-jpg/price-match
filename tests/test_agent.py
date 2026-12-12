"""Agent protocol tests: tool-or-final, observation replay and BYOK settings."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from price_match.domain.engine import confirm_review, run_agent_review
from price_match.domain.facts import build_facts
from price_match.domain.model import ModelConfig
from price_match.domain.plan import PlanError
from price_match.iface.web import app as web_app
from tests.fixture_model import build_output

CONFIG = ModelConfig(base_url="http://127.0.0.1:9/v1", model="synthetic", api_key="", timeout=1.0)


def decide_factory(facts: dict[str, Any], output: dict[str, Any], calls: list[str]):
    def decide(state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
        if state["step"] == 1:
            calls.append("pool_detail")
            return {
                "action": "tool",
                "tool": "pool_detail",
                "args": {},
                "reason": "先确认哪些报价属于候选池",
            }
        if state["step"] == 2:
            calls.append("history_detail")
            pick = output["comparison"]["pick"]["offer_id"]
            return {
                "action": "tool",
                "tool": "history_detail",
                "args": {"offer_id": pick},
                "reason": "核对推荐报价的历史位置",
            }
        calls.append("final")
        return {"action": "final", "output": output, "reason": "证据已足够，可以收口"}

    return decide


def test_agent_review_runs_tool_then_final(sample_case: dict[str, Any]) -> None:
    facts = build_facts(sample_case)
    output = build_output(facts)
    calls: list[str] = []
    review = run_agent_review(sample_case, decide_factory(facts, output, calls), config=CONFIG)
    assert review["status"] == "validated"
    assert review["stage"] == "C"
    assert review["gate"]["passed"] is True
    assert review["plan_summary"]["tool_calls"] == 2
    assert calls == ["pool_detail", "history_detail", "final"]
    assert review["plan"][-1]["action"] == "final"
    assert "第 1 步：查 pool_detail" in review["plan_explanation"]
    assert review["model_output"]["comparison"]["pick"]["offer_id"] == "O-03"


def test_agent_confirm_replays_observations(sample_case: dict[str, Any]) -> None:
    facts = build_facts(sample_case)
    review = run_agent_review(
        sample_case, decide_factory(facts, build_output(facts), []), config=CONFIG
    )
    confirmed = confirm_review(review)
    assert confirmed["status"] == "confirmed"
    tampered = {**review, "plan": [dict(item) for item in review["plan"]]}
    for item in tampered["plan"]:
        if item.get("action") == "tool":
            item["observation"] = {"tampered": True}
            break
    with pytest.raises(ValueError):
        confirm_review(tampered)


def test_agent_rejects_final_without_tools(sample_case: dict[str, Any]) -> None:
    facts = build_facts(sample_case)
    output = build_output(facts)

    def decide(state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
        return {"action": "final", "output": output, "reason": "跳过工具"}

    with pytest.raises(PlanError):
        run_agent_review(sample_case, decide, config=CONFIG)


def test_agent_web_requires_model(
    sample_case: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.setenv("PRICE_MATCH_DB", str(tmp_path / "agent.db"))
    client = TestClient(web_app)
    response = client.post("/agent/reviews", json=sample_case)
    assert response.status_code == 502


def test_seven_pages_and_settings_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PRICE_MATCH_DB", str(tmp_path / "pages.db"))
    client = TestClient(web_app)
    for path in ("/", "/workbench", "/compare", "/assistant", "/settings", "/about"):
        assert client.get(path).status_code == 200
    saved = client.post(
        "/api/settings",
        json={"base_url": "https://example.com/v1", "model": "demo", "api_key": "sk-demo-9999"},
    )
    assert saved.status_code == 200
    assert saved.json()["key_masked"] == "••••9999"
    assert client.post("/api/settings/clear-key").status_code == 200
