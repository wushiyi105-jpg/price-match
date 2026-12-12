"""只读工具：查询报价、历史、渠道、候选池与口径。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Any

TOOL_VERSION = "1.0"
TOOL_STEP_LIMIT = 5


class ToolError(ValueError):
    """工具名、参数或选择不合法。"""


class ToolNotFoundError(ToolError):
    """工具未注册。"""


class ToolArgumentError(ToolError):
    """参数不符合工具契约。"""


def _sha(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _require_str(args: dict[str, Any], key: str) -> str:
    if key not in args:
        raise ToolArgumentError(f"missing argument: {key}")
    value = args[key]
    if not isinstance(value, str) or not value.strip():
        raise ToolArgumentError(f"argument {key} must be a non-empty string")
    return value.strip()


def _require_one(args: dict[str, Any], keys: tuple[str, ...]) -> None:
    extra = [key for key in args if key not in keys]
    if extra:
        raise ToolArgumentError(f"unexpected arguments: {sorted(extra)}")


class ToolRegistry:
    def __init__(self, facts: dict[str, Any], source_refs: list[dict[str, Any]]) -> None:
        self.facts = facts
        self.source_refs = source_refs
        self._offers = {item["offer_id"]: item for item in facts["offers"]}
        self._tools: dict[str, tuple[str, Callable[[dict[str, Any]], dict[str, Any]]]] = {
            "offer_overview": (
                "报价总览：报价数、候选数、排除数、风险数、价格区间与最便宜现货",
                self._offer_overview,
            ),
            "target_detail": (
                "读取目标商品：品牌、型号、品类、关键属性、预算与截止日",
                self._target_detail,
            ),
            "offer_detail": (
                "按 O 编号读取报价：渠道、标题、到手价、标价、折扣、库存与退换",
                self._offer_detail,
            ),
            "history_detail": (
                "按 O 编号读取价格历史：区间、中位、P10、趋势、分位与是否低点",
                self._history_detail,
            ),
            "channel_detail": (
                "按 O 编号读取渠道：类型、评分、等级、退换天数与渠道风险",
                self._channel_detail,
            ),
            "pool_detail": (
                "读取候选池：同款候选编号、排除项及排除原因",
                self._pool_detail,
            ),
            "source_lookup": (
                "按 S 序号读取口径来源名称与版本",
                self._source_lookup,
            ),
        }

    @property
    def names(self) -> list[str]:
        return sorted(self._tools)

    def describe(self) -> list[dict[str, Any]]:
        return [
            {"name": name, "description": desc}
            for name, (desc, _) in sorted(self._tools.items())
        ]

    def call(self, name: Any, args: Any) -> dict[str, Any]:
        if not isinstance(name, str) or name not in self._tools:
            raise ToolNotFoundError(f"unknown tool: {name!r}")
        if not isinstance(args, dict):
            raise ToolArgumentError("arguments must be an object")
        _, handler = self._tools[name]
        observation = handler(args)
        return {
            "tool": name,
            "args": args,
            "observation": observation,
            "observation_sha256": _sha(observation),
        }

    def _offer_overview(self, args: dict[str, Any]) -> dict[str, Any]:
        _require_one(args, ())
        return {
            "counts": self.facts["counts"],
            "pool": {
                "ids": self.facts["pool"]["ids"],
                "size": self.facts["pool"]["size"],
                "price_min": self.facts["pool"]["price_min"],
                "price_max": self.facts["pool"]["price_max"],
                "price_spread": self.facts["pool"]["price_spread"],
                "cheapest": self.facts["pool"]["cheapest"],
                "cheapest_in_stock": self.facts["pool"]["cheapest_in_stock"],
            },
        }

    def _target_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        _require_one(args, ())
        return {"target": self.facts["target"], "user_needs": self.facts["user_needs"]}

    def _offer_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        offer_id = _require_str(args, "offer_id")
        _require_one(args, ("offer_id",))
        offer = self._offers.get(offer_id)
        if offer is None:
            raise ToolArgumentError(f"unknown offer: {offer_id}")
        return {
            "offer_id": offer["offer_id"],
            "channel": offer["channel"],
            "channel_type": offer["channel_type"],
            "title": offer["title"],
            "list_price": offer["list_price"],
            "discount_total": offer["discount_total"],
            "discounts": offer["discounts"],
            "declared_final_price": offer["declared_final_price"],
            "computed_final_price": offer["computed_final_price"],
            "price_used": offer["price_used"],
            "price_mismatch": offer["price_mismatch"],
            "unit_price": offer["unit_price"],
            "unit_label": offer["unit_label"],
            "stock_status": offer["stock_status"],
            "return_days": offer["return_days"],
            "in_budget": offer["in_budget"],
            "pool": offer["pool"],
        }

    def _history_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        offer_id = _require_str(args, "offer_id")
        _require_one(args, ("offer_id",))
        offer = self._offers.get(offer_id)
        if offer is None:
            raise ToolArgumentError(f"unknown offer: {offer_id}")
        return {
            "offer_id": offer_id,
            "price_used": offer["price_used"],
            "history": offer["history"],
        }

    def _channel_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        offer_id = _require_str(args, "offer_id")
        _require_one(args, ("offer_id",))
        offer = self._offers.get(offer_id)
        if offer is None:
            raise ToolArgumentError(f"unknown offer: {offer_id}")
        return {
            "offer_id": offer_id,
            "channel": offer["channel"],
            "channel_type": offer["channel_type"],
            "channel_score": offer["channel_score"],
            "channel_grade": offer["channel_grade"],
            "return_days": offer["return_days"],
            "stock_status": offer["stock_status"],
            "risks": offer["risks"],
        }

    def _pool_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        _require_one(args, ())
        return dict(self.facts["pool"])

    def _source_lookup(self, args: dict[str, Any]) -> dict[str, Any]:
        index = _require_str(args, "source_id")
        _require_one(args, ("source_id",))
        if not index.startswith("S") or not index[1:].isdigit():
            raise ToolArgumentError("source_id must look like S1")
        position = int(index[1:]) - 1
        if position < 0 or position >= len(self.source_refs):
            raise ToolArgumentError(f"unknown source: {index}")
        return {"source_id": index, **self.source_refs[position]}
