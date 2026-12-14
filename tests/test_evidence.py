"""PM-R3 remote evidence: exchanges, dual finals, edits, recovery and byte manifest."""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from price_match.domain.engine import apply_edits, confirm_review, run_agent_review, run_review
from price_match.domain.facts import build_facts
from price_match.domain.model import HttpTransport, ModelConfig
from price_match.iface.web import app as web_app
from tests.fixture_model import build_output

EDITED_CAUTION = "下单前请再次核对结算页的券后实付金额与退换条款，避免页面展示与说明不一致。"


def _write_json(root: Path, name: str, payload: Any) -> None:
    (root / name).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def _write_text(root: Path, name: str, text: str) -> None:
    (root / name).write_text(text + "\n", encoding="utf-8")


def _content(output: dict[str, Any]) -> str:
    return json.dumps(output, ensure_ascii=False)


def _decisions(output: dict[str, Any], *, fail_first: bool = False) -> list[str]:
    steps: list[dict[str, Any]] = []
    if fail_first:
        steps.append(
            {
                "action": "tool",
                "tool": "offer_detail",
                "args": {"offer_id": "O-NOT-EXIST"},
                "reason": "先查一个不存在的报价，验证失败恢复",
            }
        )
    steps.extend(
        [
            {
                "action": "tool",
                "tool": "pool_detail",
                "args": {},
                "reason": "确认候选池",
            },
            {
                "action": "tool",
                "tool": "history_detail",
                "args": {"offer_id": output["comparison"]["pick"]["offer_id"]},
                "reason": "核对推荐报价历史",
            },
            {"action": "final", "output": output, "reason": "证据足够"},
        ]
    )
    return [json.dumps(item, ensure_ascii=False) for item in steps]


def _config(server: Any) -> ModelConfig:
    return ModelConfig(base_url=server.base_url, model="synthetic-model", api_key="", timeout=5.0)


def _manifest(root: Path) -> dict[str, Any]:
    entries = []
    for path in sorted(root.glob("*")):
        if not path.is_file() or path.name == "manifest.json":
            continue
        data = path.read_bytes()
        entries.append(
            {"name": path.name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        )
    mismatches = []
    for entry in entries:
        data = (root / entry["name"]).read_bytes()
        if len(data) != entry["bytes"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
            mismatches.append(entry["name"])
    return {
        "files": entries,
        "mismatches": len(mismatches),
        "mismatch_details": mismatches,
        "sha256": hashlib.sha256(
            json.dumps(entries, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
    }


def _verify(root: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    mismatches = []
    for entry in manifest["files"]:
        data = (root / entry["name"]).read_bytes()
        if len(data) != entry["bytes"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
            mismatches.append(entry["name"])
    return {"mismatches": len(mismatches), "mismatch_details": mismatches}


def test_manifest_hashes_original_bytes_and_detects_byte_change(tmp_path: Path) -> None:
    path = tmp_path / "base-a-record.json"
    path.write_bytes(b'{"a":1}\n')
    manifest = _manifest(tmp_path)
    assert _verify(tmp_path, manifest)["mismatches"] == 0
    changed = bytearray(path.read_bytes())
    changed[-2] ^= 0x01
    path.write_bytes(bytes(changed))
    assert _verify(tmp_path, manifest)["mismatches"] == 1


def test_remote_evidence(
    sample_case: dict[str, Any],
    synthetic_servers: Any,
    isolated_db: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = os.getenv("PRICE_MATCH_EVIDENCE_DIR")
    if not target:
        pytest.skip("未设置远端证据输出目录")
    root = Path(target)
    root.mkdir(parents=True, exist_ok=True)
    _write_json(root, "case.json", sample_case)
    facts = build_facts(sample_case)
    review_a = build_output(facts)
    review_b = copy.deepcopy(review_a)
    review_b["summary"] += "本单为同输入下的第二份合法稿本，仅调整表述，不改变硬事实与推荐边界。"
    base_a = synthetic_servers(_content(review_a))
    _use(monkeypatch, base_a)
    bundle_a = run_review(sample_case, config=_config(base_a), transport=HttpTransport(5.0))
    record_a = confirm_review(bundle_a)
    base_b = synthetic_servers(_content(review_b))
    _use(monkeypatch, base_b)
    bundle_b = run_review(sample_case, config=_config(base_b), transport=HttpTransport(5.0))
    record_b = confirm_review(bundle_b)
    _write_json(root, "base-a-bundle.json", bundle_a)
    _write_json(root, "base-a-record.json", record_a)
    _write_text(root, "base-a.md", record_a["card_markdown"])
    _write_json(root, "base-b-bundle.json", bundle_b)
    _write_json(root, "base-b-record.json", record_b)
    _write_text(root, "base-b.md", record_b["card_markdown"])
    _write_json(root, "exchange-base.json", base_a.bodies)

    agent_server = synthetic_servers(queue=_decisions(review_a))
    _use(monkeypatch, agent_server)
    agent_bundle = run_agent_review(
        sample_case, config=_config(agent_server), transport=HttpTransport(5.0)
    )
    agent_record = confirm_review(agent_bundle)
    _write_json(root, "agent-bundle.json", agent_bundle)
    _write_json(root, "agent-record.json", agent_record)
    _write_text(root, "agent.md", agent_record["card_markdown"])
    _write_json(root, "exchange-agent.json", agent_server.bodies)

    edited = apply_edits(bundle_a, cautions=[EDITED_CAUTION])
    edited_record = confirm_review(edited)
    _write_json(root, "edited-bundle.json", edited)
    _write_json(root, "edited-record.json", edited_record)
    _write_json(
        root,
        "edit-log.json",
        {
            "original_output": edited["original_output"],
            "final_output": edited["model_output"],
            "edit_log": edited["edit_log"],
            "original_output_sha256": edited["original_output_sha256"],
            "model_output_sha256": edited["model_output_sha256"],
        },
    )
    _write_text(root, "edited.md", edited_record["card_markdown"])

    recovery_server = synthetic_servers(queue=_decisions(review_a, fail_first=True))
    _use(monkeypatch, recovery_server)
    recovery_bundle = run_agent_review(
        sample_case, config=_config(recovery_server), transport=HttpTransport(5.0)
    )
    recovery_record = confirm_review(recovery_bundle)
    _write_json(root, "recovery-bundle.json", recovery_bundle)
    _write_json(root, "recovery-record.json", recovery_record)
    _write_text(root, "recovery.md", recovery_record["card_markdown"])
    _write_json(root, "exchange-recovery.json", recovery_server.bodies)

    live_a = synthetic_servers(_content(review_a))
    live_b = synthetic_servers(_content(review_b))
    for key in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY", "LLM_TIMEOUT_SECONDS"):
        monkeypatch.delenv(key, raising=False)
    client = TestClient(web_app)
    save_a = client.post(
        "/api/settings",
        json={"base_url": live_a.base_url, "model": "synthetic-a", "api_key": "synthetic-key-a"},
    )
    review_live_a = client.post("/reviews", json=sample_case)
    save_b = client.post(
        "/api/settings",
        json={"base_url": live_b.base_url, "model": "synthetic-b", "api_key": "synthetic-key-b"},
    )
    review_live_b = client.post("/reviews", json=sample_case)
    assert save_a.status_code == 200
    assert review_live_a.status_code == 200, review_live_a.text
    assert review_live_a.json()["status"] == "validated"
    assert live_a.authorization[-1] == "Bearer synthetic-key-a"
    assert save_b.status_code == 200
    assert review_live_b.status_code == 200, review_live_b.text
    assert live_b.authorization[-1] == "Bearer synthetic-key-b"
    auth_a = live_a.authorization[-1]
    auth_b = live_b.authorization[-1]
    before_a = len(live_a.bodies)
    before_b = len(live_b.bodies)
    clear = client.post("/api/settings/clear-key")
    review_clear = client.post("/reviews", json=sample_case)
    assert clear.status_code == 200
    assert review_clear.status_code == 200, review_clear.text
    assert live_b.authorization[-1] == ""
    assert len(live_a.bodies) == before_a
    assert len(live_b.bodies) == before_b + 1
    monkeypatch.setenv("LLM_API_KEY", "env-key")
    review_env = client.post("/reviews", json=sample_case)
    assert review_env.status_code == 200, review_env.text
    assert live_b.authorization[-1] == "Bearer env-key"
    _write_json(
        root,
        "live-byok-http.json",
        {
            "db": str(isolated_db),
            "phases": [
                {"phase": "save-a", "status": save_a.status_code, "view": save_a.json()},
                {
                    "phase": "review-a",
                    "status": review_live_a.status_code,
                    "model": review_live_a.json().get("review_id"),
                    "authorization": auth_a,
                },
                {"phase": "save-b", "status": save_b.status_code, "view": save_b.json()},
                {
                    "phase": "review-b",
                    "status": review_live_b.status_code,
                    "model": review_live_b.json().get("review_id"),
                    "authorization": auth_b,
                },
                {"phase": "clear", "status": clear.status_code, "view": clear.json()},
                {
                    "phase": "review-after-clear",
                    "status": review_clear.status_code,
                    "detail": review_clear.json().get("detail"),
                },
                {
                    "phase": "review-with-env-key",
                    "status": review_env.status_code,
                    "authorization": live_b.authorization[-1],
                },
            ],
            "live_a_requests": len(live_a.bodies),
            "live_b_requests": len(live_b.bodies),
        },
    )

    manifest = _manifest(root)
    manifest.update(_verify(root, manifest))
    _write_json(root, "manifest.json", manifest)
    assert manifest["mismatches"] == 0
    assert manifest["files"]


def _use(monkeypatch: pytest.MonkeyPatch, server: Any) -> None:
    monkeypatch.setenv("LLM_BASE_URL", server.base_url)
    monkeypatch.setenv("LLM_MODEL", "synthetic-model")
    monkeypatch.setenv("LLM_API_KEY", "synthetic-key")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "5")