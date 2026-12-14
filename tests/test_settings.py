"""PM-R2: one live effective_config for base, agent, settings and probe."""

from __future__ import annotations

import json
from typing import Any

from fastapi.testclient import TestClient

from price_match.domain.ai_settings import (
    clear_key,
    effective_config,
    save_settings,
    settings_view,
)
from price_match.domain.facts import build_facts
from price_match.iface.web import app
from tests.fixture_model import build_output


def _content(case: dict[str, Any]) -> str:
    return json.dumps(build_output(build_facts(case)), ensure_ascii=False)


def test_live_switch_clear_and_env_restore(
    sample_case: dict[str, Any],
    synthetic_servers: Any,
    isolated_db: Any,
    monkeypatch: Any,
) -> None:
    server_a = synthetic_servers(_content(sample_case))
    server_b = synthetic_servers(_content(sample_case))
    client = TestClient(app)
    saved_a = client.post(
        "/api/settings",
        json={"base_url": server_a.base_url, "model": "synthetic-a", "api_key": "key-a"},
    )
    assert saved_a.status_code == 200
    assert saved_a.json()["source"] == "database"
    review_a = client.post("/reviews", json=sample_case)
    assert review_a.status_code == 200, review_a.text
    assert server_a.authorization[-1] == "Bearer key-a"

    saved_b = client.post(
        "/api/settings",
        json={"base_url": server_b.base_url, "model": "synthetic-b", "api_key": "key-b"},
    )
    assert saved_b.status_code == 200
    review_b = client.post("/reviews", json=sample_case)
    assert review_b.status_code == 200, review_b.text
    assert server_b.authorization[-1] == "Bearer key-b"

    before_a = len(server_a.bodies)
    before_b = len(server_b.bodies)
    cleared = client.post("/api/settings/clear-key")
    assert cleared.status_code == 200
    assert cleared.json()["saved_key_masked"] == ""
    no_key = client.post("/reviews", json=sample_case)
    assert no_key.status_code == 200, no_key.text
    assert server_b.authorization[-1] == ""
    assert len(server_a.bodies) == before_a
    assert len(server_b.bodies) == before_b + 1

    assert client.post("/api/settings/clear-key").status_code == 200
    save_settings(server_b.base_url, "synthetic-b", None)
    client.post("/api/settings", json={"base_url": server_b.base_url, "model": "synthetic-b"})
    monkeypatch.setenv("LLM_API_KEY", "env-key")
    restored = client.post("/reviews", json=sample_case)
    assert restored.status_code == 200, restored.text
    assert server_b.authorization[-1] == "Bearer env-key"
    view = settings_view()
    assert view["sources"]["api_key"] == "environment"
    assert "LLM_API_KEY" in view["env_fields"]
    cfg = effective_config()
    assert cfg.api_key == "env-key"


def test_settings_view_masks_and_rejects_empty(isolated_db: Any) -> None:
    view = settings_view()
    assert view["effective_timeout"] == "30"
    assert view["saved_key_masked"] == ""
    saved = save_settings("https://example.com/v1", "demo", "sk-demo-9999")
    assert saved["key_masked"] == "••••9999"
    clear_key()
    assert settings_view()["saved_key_masked"] == ""
    cfg = effective_config()
    assert cfg.api_key == ""