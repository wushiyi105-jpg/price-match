"""Deterministic hard facts for price-match.

Everything money-, trend-, channel- or identity-related is computed here. The
model may only interpret these numbers, never invent or rewrite them.
"""
from __future__ import annotations

import math
import re
from datetime import date
from typing import Any

from price_match.domain.spec import normalize_attr

CAPACITY_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(ml|l|g|kg|片|粒|袋|瓶|包|抽|卷|支|双|对)", re.IGNORECASE
)
UNIT_BASE = {"ml": ("ml", 1.0), "l": ("ml", 1000.0), "g": ("g", 1.0), "kg": ("g", 1000.0)}
BUNDLE_TOKENS = ("套装", "组合", "双支", "两件", "2件", "三件", "礼盒", "家庭装")
CHANNEL_BASE = {"官方旗舰": 90, "平台自营": 85, "第三方专营": 70, "个人卖家": 50}


def _round(value: float | None) -> float | None:
    if value is None:
        return None
    return round(float(value), 2)


def parse_capacity(value: str) -> tuple[float, str] | None:
    match = CAPACITY_RE.search(str(value))
    if not match:
        return None
    amount = float(match.group(1))
    unit = match.group(2).lower()
    if unit in UNIT_BASE:
        base_unit, factor = UNIT_BASE[unit]
        return amount * factor, base_unit
    return amount, unit


def _p10(points: list[float]) -> float:
    ordered = sorted(points)
    index = max(0, math.ceil(0.1 * len(ordered)) - 1)
    return ordered[index]


def _median(points: list[float]) -> float:
    ordered = sorted(points)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def _trend(points: list[dict[str, Any]]) -> tuple[str, float | None]:
    if len(points) < 4:
        return "样本不足", None
    ordered = sorted(points, key=lambda item: item["date"])
    start = date.fromisoformat(ordered[0]["date"])
    xs = [(date.fromisoformat(item["date"]) - start).days for item in ordered]
    ys = [float(item["price"]) for item in ordered]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    variance = sum((x - mean_x) ** 2 for x in xs)
    if variance == 0:
        return "样本不足", None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)) / variance
    per_month = slope * 30
    median = _median(ys)
    if per_month <= -0.02 * median:
        return "下降", round(per_month, 2)
    if per_month >= 0.02 * median:
        return "上升", round(per_month, 2)
    return "平稳", round(per_month, 2)


def _discount_total(offer: dict[str, Any]) -> float:
    return round(sum(float(item["amount"]) for item in offer.get("discounts", [])), 2)


def _spec_diffs(target: dict[str, Any], offer: dict[str, Any]) -> dict[str, dict[str, str]]:
    diffs: dict[str, dict[str, str]] = {}
    target_specs = target["key_specs"]
    offer_specs = offer.get("specs") or {}
    normalized = {normalize_attr(key): value for key, value in offer_specs.items()}
    for key, expected in target_specs.items():
        actual = normalized.get(normalize_attr(key))
        if actual is None:
            diffs[key] = {"target": expected, "offer": "缺失"}
        elif normalize_attr(actual) != normalize_attr(expected):
            diffs[key] = {"target": expected, "offer": actual}
    return diffs


def _identity(target: dict[str, Any], offer: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    if normalize_attr(offer.get("brand", "")) != normalize_attr(target["brand"]):
        problems.append("品牌不一致")
    if normalize_attr(offer.get("model", "")) != normalize_attr(target["model"]):
        problems.append("型号不一致")
    return problems


def _channel(channel_type: str, return_days: int, stock: str) -> tuple[int, str]:
    score = CHANNEL_BASE[channel_type]
    if return_days < 7:
        score -= 10
    if stock == "缺货":
        score -= 5
    if score >= 85:
        grade = "A"
    elif score >= 70:
        grade = "B"
    else:
        grade = "C"
    return score, grade


def _unit_price(offer: dict[str, Any], price: float) -> tuple[float | None, str | None]:
    specs = offer.get("specs") or {}
    raw = None
    for key in ("容量", "净含量", "规格"):
        if key in specs:
            raw = specs[key]
            break
    if raw is None:
        return None, None
    parsed = parse_capacity(raw)
    if parsed is None or parsed[0] <= 0:
        return None, None
    amount, unit = parsed
    per = 100.0 if unit == "ml" else 100.0
    return round(price / amount * per, 2), f"每{int(per)}{unit}"


def _history_stats(offer: dict[str, Any], current: float) -> dict[str, Any]:
    points = offer.get("history", [])
    prices = [float(item["price"]) for item in points]
    direction, slope = _trend(points)
    base = {
        "points": len(prices),
        "min": _round(min(prices)) if prices else None,
        "max": _round(max(prices)) if prices else None,
        "median": _round(_median(prices)) if prices else None,
        "p10": _round(_p10(prices)) if prices else None,
        "direction": direction,
        "slope_per_month": slope,
        "current_rank_pct": None,
        "is_low": False,
        "is_high": False,
        "vs_median_pct": None,
        "vs_p10_pct": None,
        "window_days": None,
    }
    if not prices:
        return base
    below = sum(1 for price in prices if price < current)
    base["current_rank_pct"] = round(below / len(prices) * 100, 1)
    median = _median(prices)
    p10 = _p10(prices)
    base["vs_median_pct"] = round((current - median) / median * 100, 1)
    base["vs_p10_pct"] = round((current - p10) / p10 * 100, 1)
    base["is_low"] = len(prices) >= 5 and current <= p10 and current <= median * 0.93
    base["is_high"] = current >= max(prices)
    dates = sorted(item["date"] for item in points)
    base["window_days"] = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days
    return base


def build_facts(case: dict[str, Any]) -> dict[str, Any]:
    facts = case["facts"]
    target = facts["target"]
    needs = facts.get("user_needs") or {}
    budget = needs.get("budget_max")

    offers: list[dict[str, Any]] = []
    for raw in facts["offers"]:
        discount_total = _discount_total(raw)
        computed = round(float(raw["list_price"]) - discount_total, 2)
        declared = round(float(raw["final_price"]), 2)
        mismatch = abs(computed - declared) > 0.01
        price_used = computed if mismatch else declared
        identity = _identity(target, raw)
        diffs = _spec_diffs(target, raw)
        exclusion: list[str] = []
        if identity:
            exclusion.extend(identity)
        for key, diff in diffs.items():
            if diff["offer"] == "缺失":
                exclusion.append(f"关键属性缺失：{key}")
            else:
                exclusion.append(f"关键属性不符：{key}")
        pool = not exclusion
        score, grade = _channel(raw["channel_type"], int(raw["return_days"]), raw["stock_status"])
        unit_price, unit_label = _unit_price(raw, price_used)
        history = _history_stats(raw, price_used)
        risks: list[str] = []
        if mismatch:
            risks.append("到手价与优惠明细不一致")
        joined = f"{raw.get('title', '')} {raw.get('specs', {}).get('规格', '')}"
        if any(token in joined for token in BUNDLE_TOKENS):
            risks.append("疑似套装或组合装")
        if history["points"] < 4:
            risks.append("历史样本不足")
        median = history["median"]
        if median and price_used < median * 0.5:
            risks.append("疑似异常低价")
        if raw["stock_status"] != "现货":
            risks.append(raw["stock_status"])
        offers.append(
            {
                "offer_id": raw["offer_id"].strip(),
                "channel": raw["channel"].strip(),
                "channel_type": raw["channel_type"].strip(),
                "title": raw["title"].strip(),
                "list_price": round(float(raw["list_price"]), 2),
                "discount_total": discount_total,
                "discounts": [
                    {"name": item["name"].strip(), "amount": round(float(item["amount"]), 2)}
                    for item in raw.get("discounts", [])
                ],
                "declared_final_price": declared,
                "computed_final_price": computed,
                "price_used": price_used,
                "price_mismatch": mismatch,
                "unit_price": unit_price,
                "unit_label": unit_label,
                "history": history,
                "channel_score": score,
                "channel_grade": grade,
                "return_days": int(raw["return_days"]),
                "stock_status": raw["stock_status"].strip(),
                "spec_diffs": diffs,
                "pool": pool,
                "exclusion": exclusion,
                "risks": risks,
                "in_budget": budget is None or price_used <= float(budget),
            }
        )

    pool_offers = [item for item in offers if item["pool"]]
    in_stock = [item for item in pool_offers if item["stock_status"] == "现货"]
    cheapest_pool = min(pool_offers, key=lambda item: item["price_used"]) if pool_offers else None
    cheapest_stock = min(in_stock, key=lambda item: item["price_used"]) if in_stock else None
    prices = [item["price_used"] for item in pool_offers]
    return {
        "schema_version": "0.2",
        "target": {
            "item_id": target.get("item_id", ""),
            "brand": target["brand"].strip(),
            "model": target["model"].strip(),
            "category": target["category"].strip(),
            "key_specs": {key: value.strip() for key, value in target["key_specs"].items()},
        },
        "user_needs": {
            "budget_max": _round(budget) if budget is not None else None,
            "must_official": bool(needs.get("must_official", False)),
            "deadline": needs.get("deadline"),
        },
        "offers": offers,
        "pool": {
            "ids": [item["offer_id"] for item in pool_offers],
            "size": len(pool_offers),
            "excluded": [
                {"offer_id": item["offer_id"], "reasons": item["exclusion"]}
                for item in offers
                if not item["pool"]
            ],
            "price_min": _round(min(prices)) if prices else None,
            "price_max": _round(max(prices)) if prices else None,
            "price_spread": _round(max(prices) - min(prices)) if prices else None,
            "cheapest": cheapest_pool["offer_id"] if cheapest_pool else None,
            "cheapest_in_stock": cheapest_stock["offer_id"] if cheapest_stock else None,
        },
        "counts": {
            "offers": len(offers),
            "pool": len(pool_offers),
            "excluded": len(offers) - len(pool_offers),
            "in_stock": sum(1 for item in offers if item["stock_status"] == "现货"),
            "risk_flags": sum(len(item["risks"]) for item in offers),
        },
    }
