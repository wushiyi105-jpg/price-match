"""Input specification and validation for price-match."""
from __future__ import annotations

import hashlib
import json
import unicodedata
from pathlib import Path
from typing import Any

REQUIRED_FIELDS = ("case_id", "title", "context", "facts", "sources")
ARTIFACT_KIND = "同款价格比较卡"
MODEL_TASK = "在价格记录与商品属性中确认同款候选并组织可追溯选购比较"

CHANNEL_TYPES = ("官方旗舰", "平台自营", "第三方专营", "个人卖家")
STOCK_STATES = ("现货", "缺货", "预售")


class CaseValidationError(ValueError):
    """Raised when an input case misses required facts or sources."""


def load_case(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise CaseValidationError("case root must be a JSON object")
    return data


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CaseValidationError(f"{field} must be a non-empty string")
    return value.strip()


def _money(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CaseValidationError(f"{field} must be a number")
    number = float(value)
    if number <= 0:
        raise CaseValidationError(f"{field} must be positive")
    return number


def _specs(value: Any, field: str) -> dict[str, str]:
    if not isinstance(value, dict) or not value:
        raise CaseValidationError(f"{field} must be a non-empty object")
    cleaned: dict[str, str] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not key.strip():
            raise CaseValidationError(f"{field} contains an empty attribute name")
        cleaned[key.strip()] = _text(item, f"{field}.{key}")
    return cleaned


def validate_target(target: Any) -> None:
    if not isinstance(target, dict):
        raise CaseValidationError("facts.target must be an object")
    _text(target.get("brand"), "facts.target.brand")
    _text(target.get("model"), "facts.target.model")
    _text(target.get("category"), "facts.target.category")
    _specs(target.get("key_specs"), "facts.target.key_specs")


def validate_offer(index: int, offer: Any) -> None:
    prefix = f"facts.offers[{index}]"
    if not isinstance(offer, dict):
        raise CaseValidationError(f"{prefix} must be an object")
    _text(offer.get("offer_id"), f"{prefix}.offer_id")
    _text(offer.get("channel"), f"{prefix}.channel")
    channel_type = _text(offer.get("channel_type"), f"{prefix}.channel_type")
    if channel_type not in CHANNEL_TYPES:
        raise CaseValidationError(f"{prefix}.channel_type must be one of {CHANNEL_TYPES}")
    _text(offer.get("title"), f"{prefix}.title")
    _money(offer.get("list_price"), f"{prefix}.list_price")
    _money(offer.get("final_price"), f"{prefix}.final_price")
    stock = _text(offer.get("stock_status"), f"{prefix}.stock_status")
    if stock not in STOCK_STATES:
        raise CaseValidationError(f"{prefix}.stock_status must be one of {STOCK_STATES}")
    return_days = offer.get("return_days")
    if isinstance(return_days, bool) or not isinstance(return_days, int) or return_days < 0:
        raise CaseValidationError(f"{prefix}.return_days must be a non-negative integer")
    discounts = offer.get("discounts", [])
    if not isinstance(discounts, list):
        raise CaseValidationError(f"{prefix}.discounts must be an array")
    for d_index, discount in enumerate(discounts):
        if not isinstance(discount, dict):
            raise CaseValidationError(f"{prefix}.discounts[{d_index}] must be an object")
        _text(discount.get("name"), f"{prefix}.discounts[{d_index}].name")
        _money(discount.get("amount"), f"{prefix}.discounts[{d_index}].amount")
    history = offer.get("history", [])
    if not isinstance(history, list):
        raise CaseValidationError(f"{prefix}.history must be an array")
    for h_index, point in enumerate(history):
        if not isinstance(point, dict):
            raise CaseValidationError(f"{prefix}.history[{h_index}] must be an object")
        _text(point.get("date"), f"{prefix}.history[{h_index}].date")
        _money(point.get("price"), f"{prefix}.history[{h_index}].price")


def validate_case(case: dict[str, Any]) -> None:
    for field in REQUIRED_FIELDS:
        if field not in case:
            raise CaseValidationError(f"missing field: {field}")
    for field in ("case_id", "title", "context"):
        _text(case[field], field)
    facts = case["facts"]
    if not isinstance(facts, dict) or not facts:
        raise CaseValidationError("facts must be a non-empty object")
    validate_target(facts.get("target"))
    offers = facts.get("offers")
    if not isinstance(offers, list) or not offers:
        raise CaseValidationError("facts.offers must be a non-empty array")
    seen: set[str] = set()
    for index, offer in enumerate(offers):
        validate_offer(index, offer)
        offer_id = offer["offer_id"].strip()
        if offer_id in seen:
            raise CaseValidationError(f"duplicate offer_id: {offer_id}")
        seen.add(offer_id)
    needs = facts.get("user_needs", {})
    if not isinstance(needs, dict):
        raise CaseValidationError("facts.user_needs must be an object")
    budget = needs.get("budget_max")
    if budget is not None:
        _money(budget, "facts.user_needs.budget_max")
    sources = case["sources"]
    if not isinstance(sources, list) or not sources:
        raise CaseValidationError("sources must be a non-empty array")
    for index, source in enumerate(sources):
        if not isinstance(source, dict):
            raise CaseValidationError(f"sources[{index}] must be an object")
        _text(source.get("name"), f"sources[{index}].name")
        _text(source.get("version"), f"sources[{index}].version")


def normalize_attr(value: str) -> str:
    """Normalize an attribute value for hard comparisons."""
    text = unicodedata.normalize("NFKC", str(value)).strip().lower()
    for char in (" ", "\t", "·", "-", "_", "/", "，", ",", "、"):
        text = text.replace(char, "")
    return text


def canonical_digest(case: dict[str, Any]) -> str:
    payload = json.dumps(case, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
