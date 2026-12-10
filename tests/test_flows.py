"""End-to-end flows: model run, persistence, edit, confirm, CLI and web."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from price_match.domain import store
from price_match.domain.engine import apply_edits, confirm_review, run_review
from price_match.domain.facts import build_facts
from price_match.domain.model import HttpTransport, ModelConfig
from price_match.iface.cli import app as cli_app
from price_match.iface.web import app as web_app
from tests.fixture_model import build_output

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "examples" / "price-match-case.json"
runner = CliRunner()


def config(server: Any) -> ModelConfig:
    return ModelConfig(base_url=server.base_url, model="synthetic-model", api_key="", timeout=5.0)


def make_review(sample_case: dict[str, Any], server: Any) -> dict[str, Any]:
    server.answer(build_output(build_facts(sample_case)))
    return run_review(sample_case, config=config(server), transport=HttpTransport(5.0))


def test_run_review_produces_validated_card(sample_case: dict[str, Any], model_server: Any) -> None:
    review = make_review(sample_case, model_server)
    assert review["status"] == "validated"
    assert review["gate"]["passed"] is True
    assert review["review_id"].startswith("PM-")
    assert review["model_output"]["comparison"]["pick"]["offer_id"] == "O-03"
    assert "同款价格比较卡" in review["card_markdown"]
    assert len(review["input_sha256"]) == 64
    evidence_path = os.environ.get("PRICE_MATCH_SYNTHETIC_EVIDENCE")
    if evidence_path:
        evidence = {
            "artifact_kind": review["artifact_kind"],
            "counts": review["hard_facts"]["counts"],
            "final_sha256": review["final_sha256"],
            "gate_checks": len(review["gate"]["checks"]),
            "gate_passed": review["gate"]["passed"],
            "hard_facts_sha256": review["hard_facts_sha256"],
            "http_requests": 1,
            "input_sha256": review["input_sha256"],
            "model_output_sha256": review["model_output_sha256"],
            "model_run_status": review["status"],
            "pool_ids": review["hard_facts"]["pool"]["ids"],
            "review_id": review["review_id"],
            "synthetic": True,
        }
        target = Path(evidence_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


def test_run_review_rejects_invalid_model_answer(
    sample_case: dict[str, Any], model_server: Any
) -> None:
    facts = build_facts(sample_case)
    broken = build_output(facts)
    broken["comparison"]["pick"]["offer_id"] = "O-05"
    model_server.answer(broken)
    from price_match.domain.gate import GateRejected

    with pytest.raises(GateRejected):
        run_review(sample_case, config=config(model_server), transport=HttpTransport(5.0))


def test_store_upsert_keeps_latest_version(
    sample_case: dict[str, Any], model_server: Any, tmp_path: Path
) -> None:
    review = make_review(sample_case, model_server)
    conn = store.connect(tmp_path / "reviews.db")
    try:
        store.save_review(conn, review)
        reasons = list(review["model_output"]["comparison"]["pick"]["reasons"])
        reasons[0] = "改写后：O-03 到手价 329 元，是候选池里最低的现货报价。"
        edited = apply_edits(review, reasons=reasons)
        store.save_review(conn, edited)
        assert store.count_reviews(conn) == 1
        assert store.get_review(conn, edited["review_id"]) is not None
        assert store.get_review(conn, review["review_id"]) is None
    finally:
        conn.close()


def test_edit_reruns_gates(sample_case: dict[str, Any], model_server: Any) -> None:
    review = make_review(sample_case, model_server)
    from price_match.domain.gate import GateRejected

    with pytest.raises(GateRejected):
        apply_edits(review, reasons=["太短"])
    edited = apply_edits(review, cautions=["下单前核对结算页实付金额，避免券后价与页面不一致。"])
    assert edited["edited"] is True
    assert edited["review_id"] != review["review_id"]
    assert edited["final_sha256"] != review["final_sha256"]
    assert edited["gate"]["passed"] is True


def test_confirm_checks_digest(sample_case: dict[str, Any], model_server: Any) -> None:
    review = make_review(sample_case, model_server)
    confirmed = confirm_review(review)
    assert confirmed["status"] == "confirmed"
    tampered = dict(review)
    tampered["model_output"] = json.loads(json.dumps(review["model_output"]))
    tampered["model_output"]["summary"] = "被改过的内容" + "啊" * 90
    with pytest.raises(ValueError):
        confirm_review(tampered)


def test_web_flow_with_synthetic_model(
    sample_case: dict[str, Any], model_server: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_BASE_URL", model_server.base_url)
    monkeypatch.setenv("LLM_MODEL", "synthetic-model")
    monkeypatch.setenv("PRICE_MATCH_DB", str(tmp_path / "web.db"))
    model_server.answer(build_output(build_facts(sample_case)))
    client = TestClient(web_app)
    assert client.get("/healthz").json()["status"] == "ok"
    response = client.post("/reviews", json=sample_case)
    assert response.status_code == 200, response.text
    review_id = response.json()["review_id"]
    card = client.get(f"/reviews/{review_id}/card")
    assert card.status_code == 200
    assert "同款价格比较卡" in card.text
    detail = client.get(f"/reviews/{review_id}").json()
    reasons = detail["model_output"]["comparison"]["pick"]["reasons"]
    edited = client.post(f"/reviews/{review_id}/edits", json={"reasons": reasons})
    assert edited.status_code == 200, edited.text
    new_id = edited.json()["review_id"]
    assert client.get(f"/reviews/{new_id}").status_code == 200
    confirmed = client.post(f"/reviews/{new_id}/confirm")
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "confirmed"
    listed = client.get("/reviews").json()
    assert len(listed) == 1
    assert client.get("/sample").json()["case_id"] == sample_case["case_id"]


def test_web_reports_missing_model_config(
    sample_case: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.setenv("PRICE_MATCH_DB", str(tmp_path / "web.db"))
    client = TestClient(web_app)
    response = client.post("/reviews", json=sample_case)
    assert response.status_code == 502
    assert "模型失败" in response.json()["detail"]


def test_cli_run_without_model_exits_three(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    result = runner.invoke(
        cli_app, ["run", "--input", str(SAMPLE), "--db", str(tmp_path / "cli.db")]
    )
    assert result.exit_code == 3
    assert "模型失败" in result.output


def test_cli_roundtrip_with_synthetic_model(
    model_server: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sample_case: dict[str, Any]
) -> None:
    monkeypatch.setenv("LLM_BASE_URL", model_server.base_url)
    monkeypatch.setenv("LLM_MODEL", "synthetic-model")
    model_server.answer(build_output(build_facts(sample_case)))
    db = tmp_path / "cli.db"
    payload = tmp_path / "review.json"
    result = runner.invoke(
        cli_app, ["run", "--input", str(SAMPLE), "--db", str(db), "--out", str(payload)]
    )
    assert result.exit_code == 0, result.output
    review = json.loads(payload.read_text(encoding="utf-8"))
    shown = runner.invoke(cli_app, ["show", "-r", review["review_id"], "--db", str(db)])
    assert shown.exit_code == 0
    assert "同款价格比较卡" in shown.output
    card_path = tmp_path / "card.md"
    exported = runner.invoke(
        cli_app, ["export", "-r", review["review_id"], "--db", str(db), "--out", str(card_path)]
    )
    assert exported.exit_code == 0
    assert "报价对照" in card_path.read_text(encoding="utf-8")
    confirmed = runner.invoke(cli_app, ["confirm", "-r", review["review_id"], "--db", str(db)])
    assert confirmed.exit_code == 0
