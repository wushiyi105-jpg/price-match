"""Build a gate-compliant model answer from hard facts (synthetic fixtures only)."""
from __future__ import annotations

from typing import Any


def _fmt(value: float) -> str:
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text


def _verdict(offer: dict[str, Any]) -> str:
    if offer["pool"]:
        if "疑似套装或组合装" in offer["risks"]:
            return "近似款"
        return "同款"
    return "不同款"


def _basis(offer: dict[str, Any], verdict: str) -> str:
    head = (
        f"{offer['offer_id']} 渠道为{offer['channel']}，到手价 {_fmt(offer['price_used'])} 元，"
        f"标价 {_fmt(offer['list_price'])} 元"
    )
    if verdict == "同款":
        tail = f"，品牌型号与关键属性同目标一致，渠道等级 {offer['channel_grade']}"
    elif verdict == "近似款":
        tail = f"，属性存在差异：{'；'.join(offer['exclusion']) or '套装规格不同'}"
    else:
        tail = f"，但{'；'.join(offer['exclusion'])}，不属于同一件商品"
    return (head + tail + "。")[:255]


def _diff_note(offer: dict[str, Any], verdict: str) -> str:
    if verdict == "同款":
        return "无关键差异，商品本身与目标规格完全一致，可放心纳入比价"
    if verdict == "近似款":
        return "规格或组合存在差异，按同款价直接比较会失真，需要单独折算"
    return "与目标商品不是同一件，价格再低也不能作为同款参照"


def build_output(facts: dict[str, Any]) -> dict[str, Any]:
    offers = facts["offers"]
    pool = facts["pool"]
    matches = []
    for offer in offers:
        verdict = _verdict(offer)
        matches.append(
            {
                "offer_id": offer["offer_id"],
                "verdict": verdict,
                "basis": _basis(offer, verdict),
                "diff_note": _diff_note(offer, verdict),
            }
        )
    pick_id = pool["cheapest_in_stock"] or pool["ids"][0]
    pick_offer = next(item for item in offers if item["offer_id"] == pick_id)
    budget = facts["user_needs"]["budget_max"]
    budget_text = "未设预算上限" if budget is None else f"预算 {_fmt(budget)} 元"
    reasons = [
        f"{pick_id} 到手价 {_fmt(pick_offer['price_used'])} 元，是候选池内现货报价中最低的一档。",
        (
            f"该报价渠道等级 {pick_offer['channel_grade']}，"
            f"售后承诺 {pick_offer['return_days']} 天可退，退换走平台官方通道。"
        ),
        f"对照{pool['excluded'][0]['offer_id'] if pool['excluded'] else '其他报价'}，"
        f"同款价差最高达到 {_fmt(pool['price_spread'])} 元，{budget_text}内可直接下单。",
    ]
    cautions = [
        "到手价依赖券后结算，下单前请以结算页实付金额为准。",
    ]
    if pick_offer["price_mismatch"]:
        cautions.append("该渠道申报到手价与优惠明细不一致，已按明细重算，需与客服核对。")
    notes = [
        {
            "dimension": "价格",
            "note": (
                f"候选池 {pool['size']} 件报价集中在 {_fmt(pool['price_min'])} 到 "
                f"{_fmt(pool['price_max'])} 元之间，同款价差 {_fmt(pool['price_spread'])} 元，"
                "价差主要来自平台补贴而不是商品版本差异。"
            ),
        },
        {
            "dimension": "渠道",
            "note": (
                "官方旗舰与平台自营均为 A 级渠道，"
                "第三方专营价格更低但退换响应更慢，个人卖家报价不具备同款可比性。"
            ),
        },
        {
            "dimension": "风险",
            "note": (
                f"输入共 {facts['counts']['offers']} 件报价，"
                f"标记风险 {facts['counts']['risk_flags']} 项，"
                "主要集中在到手价口径不一致与历史样本不足，下单前应逐项核对。"
            ),
        },
    ]
    wordings = [
        {
            "channel": "客服问询",
            "text": (
                f"您好，我看到 {pick_offer['channel']} 这款的到手价显示为 "
                f"{_fmt(pick_offer['price_used'])} 元，请问这个价格是券后实付吗？"
                "优惠券是否有使用门槛，退款时按哪档金额退回？"
            ),
        },
        {
            "channel": "渠道沟通",
            "text": (
                "我们对比了同款商品在多个渠道的到手价，贵渠道的价格高出约 "
                f"{_fmt(pool['price_spread'])} 元，如果本周内能匹配价差，"
                "我们愿意把采购量集中到贵渠道，请确认能否申请。"
            ),
        },
        {
            "channel": "内部备忘",
            "text": (
                f"本次比价确认同款候选 {pool['size']} 件，最终推荐 {pick_id}，"
                "理由是现货且为候选池内最低到手价；套装与旧版型号已排除，复购沿用同一口径。"
            ),
        },
    ]
    summary = (
        f"本次共核对 {facts['counts']['offers']} 件报价，其中 {pool['size']} 件"
        "通过品牌、型号与关键属性核验进入同款候选池。"
        f"候选池到手价区间为 {_fmt(pool['price_min'])} 到 {_fmt(pool['price_max'])} 元，"
        f"价差 {_fmt(pool['price_spread'])} 元。"
        f"推荐 {pick_id}，原因是现货且为候选池内最低到手价；"
        "套装礼盒与旧版型号报价不能作为同款参照，价格再低也不纳入比价。"
    )
    return {
        "summary": summary,
        "matches": matches,
        "comparison": {
            "dimension_notes": notes,
            "pick": {"offer_id": pick_id, "reasons": reasons, "cautions": cautions},
        },
        "wordings": wordings,
    }
