"""Seven gate families that every model answer must pass for price-match."""
from __future__ import annotations

import json
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any

from price_match.domain.model import DIMENSIONS, VERDICTS, WORDING_CHANNELS

SUMMARY_MIN, SUMMARY_MAX = 80, 500
DIGITS = re.compile(r"\d+(?:\.\d+)?")
OFFER_TOKEN = re.compile(r"[A-Z]+-\d+")
FORBIDDEN = (
    "全网最低",
    "绝对最低",
    "历史最低价保证",
    "保证正品",
    "假一赔十",
    "内部渠道",
    "内部价",
    "绕过平台",
    "私下转账",
    "线下打款",
    "刷单",
    "百分百正品",
)


class GateRejected(ValueError):
    """Raised when the model answer violates a gate; carries the full report."""

    def __init__(self, report: dict[str, Any]) -> None:
        super().__init__("; ".join(report["failures"]))
        self.report = report


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _walk_numbers(node: Any, bucket: set[Decimal]) -> None:
    if isinstance(node, bool):
        return
    if isinstance(node, (int, float)):
        bucket.add(Decimal(str(node)).normalize())
    elif isinstance(node, str):
        normalized = unicodedata.normalize("NFKC", node).replace(",", "")
        for token in DIGITS.findall(normalized):
            try:
                bucket.add(Decimal(token).normalize())
            except InvalidOperation:
                continue
    elif isinstance(node, dict):
        for key, value in node.items():
            _walk_numbers(key, bucket)
            _walk_numbers(value, bucket)
    elif isinstance(node, (list, tuple)):
        for item in node:
            _walk_numbers(item, bucket)


def numbers_in(text: str) -> list[Decimal]:
    normalized = unicodedata.normalize("NFKC", text).replace(",", "")
    values: list[Decimal] = []
    for token in DIGITS.findall(normalized):
        try:
            values.append(Decimal(token).normalize())
        except InvalidOperation:
            continue
    return values


def _offer_numbers(facts: dict[str, Any], offer_id: str) -> set[Decimal]:
    bucket: set[Decimal] = set()
    for offer in facts["offers"]:
        if offer["offer_id"] == offer_id:
            _walk_numbers(offer, bucket)
    return bucket


def check_output(output: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def record(rule: str, name: str, passed: bool, detail: str) -> None:
        checks.append({"rule": rule, "name": name, "passed": passed, "detail": detail})

    offers = {item["offer_id"]: item for item in facts["offers"]}
    pool_ids = set(facts["pool"]["ids"])

    summary = _text(output.get("summary")).strip()
    record(
        "G1",
        "summary 长度",
        SUMMARY_MIN <= len(summary) <= SUMMARY_MAX,
        f"summary 长度 {len(summary)}，要求 {SUMMARY_MIN}-{SUMMARY_MAX}",
    )

    matches = output.get("matches")
    match_ok = isinstance(matches, list) and matches
    record("G1", "matches 为非空数组", match_ok, f"matches 类型 {type(matches).__name__}")

    comparison = output.get("comparison")
    comparison_ok = isinstance(comparison, dict) and isinstance(comparison.get("pick"), dict)
    record("G1", "comparison 结构", comparison_ok, "comparison 必须含 pick 对象")

    wordings = output.get("wordings")
    wording_ok = isinstance(wordings, list) and 3 <= len(wordings) <= 6
    wording_count = len(wordings) if isinstance(wordings, list) else "N/A"
    record("G1", "wordings 数量", wording_ok, f"wordings 数量 {wording_count}，要求 3-6")

    if not (match_ok and comparison_ok and wording_ok):
        return _report(checks)

    seen: list[str] = []
    shape_errors: list[str] = []
    for index, item in enumerate(matches):
        if not isinstance(item, dict):
            shape_errors.append(f"matches[{index}] 不是对象")
            continue
        if set(item) != {"offer_id", "verdict", "basis", "diff_note"}:
            shape_errors.append(f"matches[{index}] 键集不符：{sorted(item)}")
            continue
        seen.append(item["offer_id"])
    record("G1", "matches 键集", not shape_errors, "; ".join(shape_errors) or "全部 4 键齐备")

    record(
        "G2",
        "报价覆盖一一对应",
        sorted(seen) == sorted(offers) and len(seen) == len(set(seen)),
        f"模型覆盖 {sorted(seen)}；输入报价 {sorted(offers)}",
    )

    verdict_errors: list[str] = []
    for item in matches:
        if not isinstance(item, dict) or item.get("offer_id") not in offers:
            continue
        offer = offers[item["offer_id"]]
        verdict = item.get("verdict")
        if verdict not in VERDICTS:
            verdict_errors.append(f"{offer['offer_id']} 判定值非法：{verdict}")
            continue
        basis = _text(item.get("basis")).strip()
        if not 40 <= len(basis) <= 260:
            verdict_errors.append(f"{offer['offer_id']} basis 长度 {len(basis)} 不在 40-260")
        diff_note = _text(item.get("diff_note")).strip()
        if not 20 <= len(diff_note) <= 160:
            verdict_errors.append(
                f"{offer['offer_id']} diff_note 长度 {len(diff_note)} 不在 20-160"
            )
        if verdict == "同款":
            if not offer["pool"]:
                verdict_errors.append(f"{offer['offer_id']} 不在候选池却判同款")
            elif "疑似套装或组合装" in offer["risks"]:
                verdict_errors.append(f"{offer['offer_id']} 为疑似套装，不能直接判同款")
            elif not diff_note.strip().startswith("无"):
                verdict_errors.append(f"{offer['offer_id']} 判同款但 diff_note 未说明无差异")
        if verdict == "不同款" and offer["pool"] and "疑似异常低价" not in offer["risks"]:
            verdict_errors.append(f"{offer['offer_id']} 在候选池内却判不同款，缺少硬依据")
        if (
            verdict == "近似款"
            and not offer["pool"]
            and not offer["spec_diffs"]
            and offer["exclusion"]
        ):
            verdict_errors.append(f"{offer['offer_id']} 已因品牌/型号冲突排除，不能降格为近似款")
    record(
        "G3",
        "判定与硬约束一致",
        not verdict_errors,
        "; ".join(verdict_errors) or "判定全部落在硬约束内",
    )

    pick = comparison["pick"]
    pick_errors: list[str] = []
    pick_id = pick.get("offer_id")
    if pick_id not in offers:
        pick_errors.append(f"推荐报价不存在：{pick_id}")
    else:
        offer = offers[pick_id]
        verdict_map = {
            item.get("offer_id"): item.get("verdict") for item in matches if isinstance(item, dict)
        }
        if pick_id not in pool_ids:
            pick_errors.append("推荐报价不在候选池")
        if verdict_map.get(pick_id) != "同款":
            pick_errors.append(f"推荐报价的判定是 {verdict_map.get(pick_id)}，不是同款")
        if offer["stock_status"] != "现货":
            pick_errors.append(f"推荐报价库存状态为 {offer['stock_status']}")
    reasons = pick.get("reasons")
    if not isinstance(reasons, list) or not 2 <= len(reasons) <= 4:
        pick_errors.append("reasons 必须 2-4 条")
    else:
        for reason in reasons:
            if not isinstance(reason, str) or not 25 <= len(reason.strip()) <= 150:
                pick_errors.append("单条理由长度不在 25-150")
                break
    cautions = pick.get("cautions")
    if not isinstance(cautions, list) or not 1 <= len(cautions) <= 3:
        pick_errors.append("cautions 必须 1-3 条")
    else:
        for caution in cautions:
            if not isinstance(caution, str) or not 20 <= len(caution.strip()) <= 140:
                pick_errors.append("单条注意事项长度不在 20-140")
                break
    record("G5", "推荐合法", not pick_errors, "; ".join(pick_errors) or f"推荐 {pick_id} 合规")

    notes = comparison.get("dimension_notes")
    note_errors: list[str] = []
    if not isinstance(notes, list) or len(notes) < 3:
        note_errors.append("dimension_notes 至少 3 条")
    else:
        used: list[str] = []
        for note in notes:
            if not isinstance(note, dict) or set(note) != {"dimension", "note"}:
                note_errors.append("维度说明键集不符")
                continue
            if note["dimension"] not in DIMENSIONS:
                note_errors.append(f"未知维度：{note['dimension']}")
            used.append(note["dimension"])
            if not 30 <= len(_text(note["note"]).strip()) <= 200:
                note_errors.append(f"维度 {note['dimension']} 说明长度不在 30-200")
        if len(set(used)) != len(used):
            note_errors.append("维度重复")
    record("G5", "比较维度", not note_errors, "; ".join(note_errors) or "维度说明合规")

    wording_errors: list[str] = []
    covered: set[str] = set()
    for index, item in enumerate(wordings):
        if not isinstance(item, dict) or set(item) != {"channel", "text"}:
            wording_errors.append(f"wordings[{index}] 键集不符")
            continue
        if item["channel"] not in WORDING_CHANNELS:
            wording_errors.append(f"wordings[{index}] 渠道非法：{item['channel']}")
        else:
            covered.add(item["channel"])
        if not 40 <= len(_text(item["text"]).strip()) <= 300:
            wording_errors.append(f"wordings[{index}] 长度不在 40-300")
    record(
        "G7",
        "话术渠道与长度",
        not wording_errors,
        "; ".join(wording_errors) or f"覆盖渠道 {sorted(covered)}",
    )

    global_numbers: set[Decimal] = set()
    _walk_numbers(facts, global_numbers)
    # Aggregates only: a single offer's figures must not legitimise another offer's claim.
    aggregate_numbers: set[Decimal] = set()
    aggregates = {key: value for key, value in facts.items() if key != "offers"}
    _walk_numbers(aggregates, aggregate_numbers)
    number_errors: list[str] = []
    texts: list[tuple[str, str]] = [("summary", summary)]
    for item in matches:
        if isinstance(item, dict):
            texts.append((f"{item.get('offer_id')} basis", _text(item.get("basis"))))
            texts.append((f"{item.get('offer_id')} diff_note", _text(item.get("diff_note"))))
    for note in notes if isinstance(notes, list) else []:
        if isinstance(note, dict):
            texts.append((f"维度 {note.get('dimension')}", _text(note.get("note"))))
    for index, item in enumerate(wordings):
        if isinstance(item, dict):
            texts.append((f"wordings[{index}]", _text(item.get("text"))))
    if isinstance(reasons, list):
        texts.extend((f"理由 {i}", _text(r)) for i, r in enumerate(reasons))
    if isinstance(cautions, list):
        texts.extend((f"注意 {i}", _text(c)) for i, c in enumerate(cautions))
    for label, text in texts:
        for number in numbers_in(text):
            if number not in global_numbers:
                number_errors.append(f"{label} 出现无法回溯的数字 {number}")
                break
    record(
        "G4",
        "数字可回溯硬事实",
        not number_errors,
        "; ".join(number_errors) or "全部数字可回溯",
    )

    ref_errors: list[str] = []
    for label, text in texts:
        for token in OFFER_TOKEN.findall(text):
            if token not in offers:
                ref_errors.append(f"{label} 引用不存在的报价 {token}")
    offer_numbers = {offer_id: _offer_numbers(facts, offer_id) for offer_id in offers}
    for item in matches:
        if not isinstance(item, dict) or item.get("offer_id") not in offers:
            continue
        allowed = offer_numbers[item["offer_id"]] | aggregate_numbers
        for number in numbers_in(_text(item.get("basis"))):
            if number not in allowed:
                ref_errors.append(f"{item['offer_id']} basis 的数字 {number} 不属于该报价")
                break
    record("G6", "引用与数字归属", not ref_errors, "; ".join(ref_errors) or "引用全部可解析")

    joined = " ".join(text for _, text in texts)
    hits = [phrase for phrase in FORBIDDEN if phrase in joined]
    record("G7", "禁止表述", not hits, f"命中禁用词：{hits}" if hits else "未出现禁用表述")

    return _report(checks)


def _report(checks: list[dict[str, Any]]) -> dict[str, Any]:
    failures = [
        f"{item['rule']} {item['name']}: {item['detail']}"
        for item in checks
        if not item["passed"]
    ]
    return {"passed": not failures, "checks": checks, "failures": failures}


def require_pass(report: dict[str, Any]) -> None:
    if not report["passed"]:
        raise GateRejected(report)


def payload_digest_source(output: dict[str, Any]) -> str:
    return json.dumps(output, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
