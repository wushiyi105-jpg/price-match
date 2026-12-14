"""Markdown rendering of the same-item price comparison card."""
from __future__ import annotations

from typing import Any


def _money(value: float | None) -> str:
    return "—" if value is None else f"¥{value:.2f}"


def _history_cell(history: dict[str, Any]) -> str:
    if not history["points"]:
        return "无历史"
    return (
        f"中位 {_money(history['median'])} / P10 {_money(history['p10'])} / "
        f"{history['direction']}（{history['points']} 点）"
    )


def render_card(review: dict[str, Any]) -> str:
    facts = review["hard_facts"]
    output = review.get("model_output") or {}
    target = facts["target"]
    verdicts = {
        item.get("offer_id"): item
        for item in output.get("matches", [])
        if isinstance(item, dict)
    }
    lines: list[str] = []
    lines.append(f"# 同款价格比较卡 · {review.get('case_id', '')}")
    lines.append("")
    lines.append(
        f"目标商品：{target['brand']} {target['model']}（{target['category']}）；"
        + "、".join(f"{key} {value}" for key, value in target["key_specs"].items())
    )
    lines.append("")
    if output.get("summary"):
        lines.append("## 结论")
        lines.append("")
        lines.append(output["summary"])
        lines.append("")
    lines.append("## 报价对照")
    lines.append("")
    lines.append("| 报价 | 渠道 | 到手价 | 单位价 | 历史位置 | 渠道等级 | 同款判定 | 风险 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for offer in facts["offers"]:
        verdict = verdicts.get(offer["offer_id"], {})
        unit = (
            f"{_money(offer['unit_price'])}/{offer['unit_label'][1:]}"
            if offer["unit_price"] is not None and offer["unit_label"]
            else "—"
        )
        risks = "、".join(offer["risks"]) if offer["risks"] else "无"
        header = (
            "| {oid} {title} | {channel} | {price} | {unit} | {history} "
            "| {grade} | {verdict} | {risks} |"
        )
        lines.append(
            header.format(
                oid=offer["offer_id"],
                title=offer["title"],
                channel=offer["channel"],
                price=_money(offer["price_used"]),
                unit=unit,
                history=_history_cell(offer["history"]),
                grade=offer["channel_grade"],
                verdict=verdict.get("verdict", "未判定"),
                risks=risks,
            )
        )
    lines.append("")
    excluded = facts["pool"]["excluded"]
    if excluded:
        lines.append("未进入候选池：")
        for item in excluded:
            lines.append(f"- {item['offer_id']}：{'；'.join(item['reasons'])}")
        lines.append("")
    pick = (output.get("comparison") or {}).get("pick") or {}
    if pick:
        lines.append(f"## 推荐：{pick.get('offer_id', '—')}")
        lines.append("")
        for reason in pick.get("reasons", []):
            lines.append(f"- {reason}")
        lines.append("")
        if pick.get("cautions"):
            lines.append("注意事项：")
            for caution in pick.get("cautions", []):
                lines.append(f"- {caution}")
            lines.append("")
    notes = (output.get("comparison") or {}).get("dimension_notes") or []
    if notes:
        lines.append("## 维度说明")
        lines.append("")
        for note in notes:
            lines.append(f"- **{note['dimension']}**：{note['note']}")
        lines.append("")
    wordings = output.get("wordings") or []
    if wordings:
        lines.append("## 可用措辞")
        lines.append("")
        for item in wordings:
            lines.append(f"- **{item['channel']}**：{item['text']}")
        lines.append("")
    lines.append("## 核对信息")
    lines.append("")
    lines.append(f"- 复核编号：{review.get('review_id', '')}｜状态：{review.get('status', '')}")
    lines.append(
        f"- 报价 {facts['counts']['offers']} 件｜候选池 {facts['counts']['pool']} 件｜"
        f"排除 {facts['counts']['excluded']} 件｜风险标记 {facts['counts']['risk_flags']} 项"
    )
    lines.append(
        f"- 摘要：input {review['input_sha256'][:8]} / facts {review['hard_facts_sha256'][:8]} / "
        f"model {review['model_output_sha256'][:8]} / final {review['final_sha256'][:8]}"
    )
    original_sha = review.get("original_output_sha256", review["model_output_sha256"])
    lines.append(
        f"- 来源：原模型稿 {original_sha[:8]}｜编辑终稿 {review['model_output_sha256'][:8]}｜"
        f"编辑 {review.get('edit_count', 0)} 处"
    )
    lines.append("")
    lines.append("金额、折扣、历史分位、渠道评分与同款候选池均由程序算定；模型只负责同款确认与比较组织。")
    return "\n".join(lines)
