"""Model client behaviour: configuration, transport failures and parsing."""
from __future__ import annotations

import json
from typing import Any

import pytest

from price_match.domain.facts import build_facts
from price_match.domain.model import (
    HttpTransport,
    ModelConfig,
    ModelHTTPError,
    ModelNotConfigured,
    ModelOutputError,
    ModelTimeout,
    call_model,
    config_from_env,
    parse_output,
)
from tests.fixture_model import build_output


def config(server: Any, timeout: float = 5.0) -> ModelConfig:
    return ModelConfig(
        base_url=server.base_url, model="synthetic-model", api_key="", timeout=timeout
    )


def test_missing_configuration_fails_loudly() -> None:
    with pytest.raises(ModelNotConfigured):
        config_from_env({})
    with pytest.raises(ModelNotConfigured):
        config_from_env({"LLM_BASE_URL": "http://x/v1"})


def test_config_reads_timeout() -> None:
    cfg = config_from_env(
        {"LLM_BASE_URL": "http://x/v1/", "LLM_MODEL": "m", "LLM_TIMEOUT_SECONDS": "7"}
    )
    assert cfg.base_url == "http://x/v1"
    assert cfg.timeout == 7.0


def test_call_model_uses_single_request(
    sample_case: dict[str, Any], model_server: Any
) -> None:
    facts = build_facts(sample_case)
    model_server.answer(build_output(facts))
    output, requests = call_model(sample_case, facts, config(model_server), HttpTransport(5.0))
    assert requests == 1
    assert model_server.requests == 1
    assert output["matches"]
    body = model_server.last_body or {}
    assert body["model"] == "synthetic-model"
    assert body["messages"][0]["role"] == "system"


def test_http_error_is_not_swallowed(sample_case: dict[str, Any], model_server: Any) -> None:
    facts = build_facts(sample_case)
    model_server.fail(500)
    with pytest.raises(ModelHTTPError):
        call_model(sample_case, facts, config(model_server), HttpTransport(5.0))


def test_timeout_is_explicit(sample_case: dict[str, Any], model_server: Any) -> None:
    facts = build_facts(sample_case)
    model_server.answer(build_output(facts))
    model_server.delay = 0.6
    with pytest.raises(ModelTimeout):
        call_model(sample_case, facts, config(model_server, timeout=0.2), HttpTransport(0.2))


def test_non_json_answer_is_rejected(sample_case: dict[str, Any], model_server: Any) -> None:
    facts = build_facts(sample_case)
    model_server.answer("这不是 JSON")
    with pytest.raises(ModelOutputError):
        call_model(sample_case, facts, config(model_server), HttpTransport(5.0))


def test_empty_answer_is_rejected(sample_case: dict[str, Any], model_server: Any) -> None:
    facts = build_facts(sample_case)
    model_server.answer("")
    with pytest.raises(ModelOutputError):
        call_model(sample_case, facts, config(model_server), HttpTransport(5.0))


def test_missing_key_is_rejected() -> None:
    payload = {"summary": "x" * 100, "matches": [], "comparison": {"pick": {}}}
    with pytest.raises(ModelOutputError):
        parse_output(json.dumps(payload, ensure_ascii=False))


def test_extra_key_is_rejected() -> None:
    payload = {
        "summary": "x" * 100,
        "matches": [],
        "comparison": {"pick": {}},
        "wordings": [],
        "debug": True,
    }
    with pytest.raises(ModelOutputError):
        parse_output(json.dumps(payload, ensure_ascii=False))
