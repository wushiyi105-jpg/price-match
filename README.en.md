# Same-item price comparison (price-match)

Focuses on **historical price movement**, not live price scraping. An independent tool for the retail domain.

## Stage

Stage B: the runtime model is on the critical path and every answer must pass seven gate families.

Flow: validate input → compute hard facts in code → runtime model confirms same-item candidates and builds the comparison → gates → persist (pick wording may be edited, gates re-run) → confirm → export the card.
Missing configuration, timeouts, non-2xx, empty or malformed JSON fail loudly; no review is produced.

## Core model task

> 在价格记录与商品属性中确认同款候选并组织可追溯选购比较

Formal artifact: 同款价格比较卡 (same-item price comparison card).

## What code computes

Final price from discount lines (mismatch > 0.01 flagged), unit price per 100 ml/g, history statistics (min/max/median/P10/rank/slope/window), historical-low flag,
the candidate pool (brand + model + every key spec), channel score and grade, and risk flags
(price mismatch, bundle, thin history, suspiciously low price, out of stock).

## Gates

G1 structure and lengths · G2 one-to-one offer coverage · G3 verdicts constrained by hard facts ·
G4 every number traceable to facts · G5 legal pick with reasons/cautions/dimensions ·
G6 no unknown references and per-offer number ownership · G7 wording limits and banned promises.

## Quick start

```bash
pip install -e ".[dev]"
export LLM_BASE_URL=https://your-endpoint/v1
export LLM_MODEL=your-model
python -m price_match run --input examples/price-match-case.json --out review.json
python -m price_match show -r PM-XXXXXXXXXXXX
uvicorn price_match.iface.web:app --reload
```

Exit codes: 2 invalid input, 3 model failure, 4 gate or confirmation failure.

## Author

Nathaniel Brooks · GitHub @wuNathaniel Brooks105-jpg · MiltonWouters@outlook.com
