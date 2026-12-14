"""Runtime model client for price-match.

The model is the only source of the same-item judgement and the shopping
comparison. Missing configuration, timeouts, non-2xx responses and malformed
output must fail loudly — a review can never be produced without a real answer.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from price_match.domain.spec import MODEL_TASK

SUMMARY_MIN, SUMMARY_MAX = 80, 500
VERDICTS = ("同款", "近似款", "不同款")
DIMENSIONS = ("价格", "渠道", "售后", "风险", "时效")
WORDING_CHANNELS = ("客服问询", "渠道沟通", "内部备忘", "比价说明")

SYSTEM_PROMPT = """你是同款比价助手。程序已算好全部价格、历史分位、渠道评分与属性核对结果，
你只做两件程序做不到的事：
1. 在候选池里确认哪些报价确实是「同一件商品」，并解释依据；
2. 组织可追溯的选购比较，给出唯一推荐和注意事项，再写沟通过程会用到的措辞。

硬性规则：
- 只能使用输入中出现的数字，不得自己计算或编造价格、折扣、天数、百分比。
- 商品判定必须落在程序给出的候选池与属性差异上：型号/品牌/关键属性冲突的报价判「不同款」；
  关键属性缺失的只能判「近似款」或「不同款」；只有候选池内的报价可以判「同款」。
- 推荐只能选候选池内、判定为同款、且不是缺货的报价。
- 不得承诺「全网最低」「保证正品」「假一赔十」，不得建议绕过平台私下交易。

只输出一个 JSON 对象，不要 Markdown 代码块，键固定为：
{
  "summary": "80-500 字综述：整体价格位置、候选质量、是否值得现在买",
  "matches": [
    {"offer_id": "报价编号", "verdict": "同款|近似款|不同款",
     "basis": "40-260 字判定依据，必须引用该报价的属性或价格事实",
     "diff_note": "20-160 字差异说明，无差异写「无关键差异」"}
  ],
  "comparison": {
    "dimension_notes": [
      {"dimension": "价格|渠道|售后|风险|时效", "note": "30-200 字"}
    ],
    "pick": {"offer_id": "报价编号", "reasons": ["25-150 字，2-4 条"],
             "cautions": ["20-140 字，1-3 条"]}
  },
  "wordings": [
    {"channel": "客服问询|渠道沟通|内部备忘|比价说明", "text": "40-300 字"}
  ]
}
matches 必须覆盖输入里的每一个报价，不多不少；dimension_notes 至少 3 条；wordings 3-6 条。"""


class ModelError(RuntimeError):
    """Base class for explicit model failures."""


class ModelNotConfigured(ModelError):
    """Raised when base url / model name are absent."""


class ModelTimeout(ModelError):
    """Raised when the model call exceeds the configured timeout."""


class ModelHTTPError(ModelError):
    """Raised on non-2xx model responses."""


class ModelOutputError(ModelError):
    """Raised when the model answer is not the required JSON object."""


@dataclass(frozen=True)
class ModelConfig:
    base_url: str
    model: str
    api_key: str
    timeout: float


class Transport(Protocol):
    def post(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        """Return the decoded JSON response body."""


def _digest(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def config_from_env(env: dict[str, str] | None = None) -> ModelConfig:
    source = os.environ if env is None else env
    base_url = (source.get("LLM_BASE_URL") or "").strip().rstrip("/")
    model = (source.get("LLM_MODEL") or "").strip()
    if not base_url or not model:
        raise ModelNotConfigured("LLM_BASE_URL 与 LLM_MODEL 必须配置；未配置时不会生成正式结果")
    timeout = float(source.get("LLM_TIMEOUT_SECONDS") or 30)
    return ModelConfig(
        base_url=base_url,
        model=model,
        api_key=source.get("LLM_API_KEY", ""),
        timeout=timeout,
    )


def resolve_config() -> ModelConfig:
    """Resolve the live config on every call; never read a stale process overlay."""
    from price_match.domain.ai_settings import effective_config

    return effective_config()


class HttpTransport:
    """httpx based transport; one attempt, no silent retries."""

    def __init__(self, timeout: float) -> None:
        self._timeout = timeout

    def post(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise ModelTimeout(f"模型调用超时（{self._timeout}s）") from exc
        except httpx.HTTPError as exc:
            raise ModelHTTPError(f"模型调用失败：{exc}") from exc
        if response.status_code >= 400:
            raise ModelHTTPError(f"模型返回 HTTP {response.status_code}: {response.text[:200]}")
        try:
            return response.json()
        except ValueError as exc:
            raise ModelOutputError("模型响应不是 JSON") from exc


def build_payload(case: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    user_payload = {
        "case_id": case["case_id"],
        "context": case["context"],
        "target": facts["target"],
        "user_needs": facts["user_needs"],
        "offers": facts["offers"],
        "pool": facts["pool"],
        "counts": facts["counts"],
    }
    return {
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": "以下为唯一事实来源，请按系统提示输出 JSON：\n"
                + json.dumps(user_payload, ensure_ascii=False, sort_keys=True),
            },
        ]
    }


def base_request_sha256(case: dict[str, Any], facts: dict[str, Any], model: str) -> str:
    return _digest(
        {
            "model": model,
            "temperature": 0,
            "messages": build_payload(case, facts)["messages"],
        }
    )


def _extract_content(response: dict[str, Any]) -> str:
    try:
        content = response["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ModelOutputError("模型响应缺少 choices[0].message.content") from exc
    if not isinstance(content, str) or not content.strip():
        raise ModelOutputError("模型返回了空内容")
    return content.strip()


def _strip_fence(text: str) -> str:
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return text


def parse_output(text: str) -> dict[str, Any]:
    body = _strip_fence(text)
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise ModelOutputError(f"模型输出不是合法 JSON：{exc.msg}") from exc
    if not isinstance(data, dict):
        raise ModelOutputError("模型输出必须是 JSON 对象")
    expected = {"summary", "matches", "comparison", "wordings"}
    missing = expected - set(data)
    extra = set(data) - expected
    if missing:
        raise ModelOutputError(f"模型输出缺少键：{sorted(missing)}")
    if extra:
        raise ModelOutputError(f"模型输出包含未知键：{sorted(extra)}")
    return data


def call_model(
    case: dict[str, Any],
    facts: dict[str, Any],
    config: ModelConfig | None = None,
    transport: Transport | None = None,
) -> tuple[dict[str, Any], int]:
    """Return (parsed_output, http_requests)."""
    cfg = config or resolve_config()
    client = transport or HttpTransport(cfg.timeout)
    headers = {"Content-Type": "application/json"}
    if cfg.api_key:
        headers["Authorization"] = f"Bearer {cfg.api_key}"
    body = client.post(_endpoint(cfg.base_url), headers, {
        "model": cfg.model,
        "temperature": 0,
        "messages": build_payload(case, facts)["messages"],
    })
    return parse_output(_extract_content(body)), 1


PLANNER_SYSTEM = (
    "你是同款比价的规划器。每轮只输出一个 JSON 决策："
    '{"action":"tool","tool":"工具名","args":{...},"reason":"为什么查"} 或 '
    '{"action":"final","output":{...},"reason":"为什么可收口"}。'
    "工具只返回程序已算定的报价、历史、渠道与候选池，不得改写数字或判定边界。"
    "最多 5 轮；final 前必须至少成功调用一次工具。"
    "final 必须只有 summary、matches、comparison、wordings："
    "matches 覆盖每个报价（offer_id、verdict、basis、diff_note），"
    "comparison 含 dimension_notes 与 pick（offer_id、reasons、cautions），"
    "wordings 3-6 条（channel、text）。数字逐字来自事实，只输出 JSON。"
)


def _endpoint(base_url: str) -> str:
    base = base_url.rstrip("/")
    return base if base.endswith("/chat/completions") else f"{base}/chat/completions"


def chat_json(
    messages: list[dict[str, str]],
    cfg: ModelConfig,
    transport: Transport | None = None,
) -> dict[str, Any]:
    client = transport or HttpTransport(cfg.timeout)
    headers = {"Content-Type": "application/json"}
    if cfg.api_key:
        headers["Authorization"] = f"Bearer {cfg.api_key}"
    body = client.post(
        _endpoint(cfg.base_url),
        headers,
        {
            "model": cfg.model,
            "temperature": 0,
            "messages": messages,
            "response_format": {"type": "json_object"},
        },
    )
    content = _extract_content(body)
    try:
        parsed = json.loads(_strip_fence(content))
    except json.JSONDecodeError as exc:
        raise ModelOutputError(f"模型输出不是合法 JSON：{exc}") from exc
    if not isinstance(parsed, dict):
        raise ModelOutputError("模型输出必须是 JSON 对象")
    return parsed


def probe_model(cfg: ModelConfig | None = None) -> dict[str, Any]:
    cfg = cfg or config_from_env()
    started = time.monotonic()
    try:
        chat_json(
            [{"role": "user", "content": "只回复 {\"status\":\"ok\"} 的 JSON。"}],
            cfg,
        )
    except ModelError as exc:
        return {"status": "failed", "detail": str(exc), "model": cfg.model}
    return {
        "status": "ok",
        "model": cfg.model,
        "host": cfg.base_url.split("//")[-1].split("/")[0],
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }


def _trace_view(trace: list[dict[str, Any]]) -> list[dict[str, Any]]:
    view = []
    for item in trace[-4:]:
        observation = item.get("observation")
        if isinstance(observation, dict):
            text = json.dumps(observation, ensure_ascii=False, separators=(",", ":"))
            if len(text) > 1600:
                observation = {"truncated": text[:1600]}
        view.append(
            {
                "step": item.get("step"),
                "action": item.get("action"),
                "tool": item.get("tool"),
                "args": item.get("args"),
                "reason": item.get("reason"),
                "ok": item.get("ok"),
                "error": item.get("error"),
                "observation": observation,
                "observation_sha256": item.get("observation_sha256"),
            }
        )
    return view


def planner_messages(facts: dict[str, Any], state: dict[str, Any]) -> list[dict[str, str]]:
    payload = {
        "task": MODEL_TASK,
        "target": facts["target"],
        "user_needs": facts["user_needs"],
        "counts": facts["counts"],
        "pool": facts["pool"],
        "offers": [
            {
                "offer_id": item["offer_id"],
                "channel": item["channel"],
                "channel_type": item["channel_type"],
                "price_used": item["price_used"],
                "stock_status": item["stock_status"],
                "pool": item["pool"],
                "risks": item["risks"],
            }
            for item in facts["offers"]
        ],
        "step": state["step"],
        "tools": state["tools"],
        "trace": _trace_view(state["trace"]),
    }
    return [
        {"role": "system", "content": PLANNER_SYSTEM},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))},
    ]
