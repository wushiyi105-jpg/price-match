# 同款比价

重「历史价趋势」非实时比价。本仓从「电商/零售」场景的独立任务出发，不做通用聊天壳。

## 当前阶段

阶段 C：运行时模型在代理模式下先查只读工具，再确认同款并组织比较；七类门禁、确认重放与七页 UI 齐备。

流程固定为：输入校验 → 程序算硬事实 → 模型逐轮查工具 → 模型收口 → 七类门禁 → 落库（可改写推荐措辞并重跑门禁）→ 确认重放工具观测与摘要 → 导出比较卡。
未配置模型、超时、非 2xx、空输出或非法 JSON 一律显式失败，不生成正式结果；
模型输出违反任一门禁同样拒绝落库；final 前没有成功工具观测也拒绝。

## 核心模型任务

> 在价格记录与商品属性中确认同款候选并组织可追溯选购比较

正式产物：同款价格比较卡

模型负责两件程序做不到的事：在候选池内确认哪些报价确实是同一件商品（处理套装、旧版、别名等语义），
以及组织可追溯的选购比较与推荐措辞。金额、优惠、历史分位、渠道评分、候选池由程序先算，模型不得改写。

## 硬事实（全部由程序算定）

- 到手价 = 标价 − 优惠明细合计；与申报到手价偏差超过 0.01 元即标记「到手价与优惠明细不一致」，并以重算值参与比较。
- 单位价：按容量折算每 100ml / 每 100g，套装按标注容量合计，无法解析则不参与。
- 历史价：历史点数量、最低/最高、中位数、P10、当前价的历史分位、按月斜率与趋势方向（样本少于 4 点判「样本不足」）。
- 历史低位：≥5 个历史点且当前价 ≤ P10 且 ≤ 中位数 × 0.93。
- 同款候选池：品牌、型号与全部关键属性一致才进入；关键属性缺失或不符、品牌/型号冲突逐条给出排除理由。
- 渠道评分与等级：官方旗舰 90 / 平台自营 85 / 第三方专营 70 / 个人卖家 50，退货少于 7 天扣 10、缺货扣 5；A ≥ 85、B ≥ 70、其余 C。
- 风险标记：到手价不一致、疑似套装或组合装、历史样本不足、疑似异常低价、缺货/预售。

## 七类门禁

| 门禁 | 拦截内容 |
| --- | --- |
| G1 结构与长度 | 四键精确、matches 每条四键、summary 80-500 字、维度和话术字段长度 |
| G2 覆盖 | matches 必须与输入报价一一对应，缺失、重复、多出都拒 |
| G3 判定 | 品牌/型号冲突必须判不同款；关键属性缺失不得判同款；疑似套装不得判同款；同款必须写明无差异 |
| G4 数字 | 模型文本中的每个数字都必须能在硬事实里找到出处 |
| G5 推荐 | 推荐必须落在候选池、判定同款、非缺货；理由 2-4 条、注意事项 1-3 条、维度 ≥3 且不重复 |
| G6 引用 | 不得引用不存在的报价；单条依据里的数字必须属于该报价或全局硬事实 |
| G7 措辞 | 话术 3-6 条且渠道合法；禁止「全网最低」「保证正品」「假一赔十」「绕过平台」等承诺 |

## 四项能力

1. **独立接任务**：CLI `agent` 与 `POST /agent/reviews` 接受同一份案例 JSON，自行规划、执行工具、返回卡片；原 `run` / `POST /reviews` 保留单轮路径。
2. **先查证据再判断**：7 个只读工具覆盖报价、目标、历史、渠道、候选池与口径；规划器最多 5 轮，final 前必须至少成功调用一次工具。
3. **可改写、可确认、可重放**：只允许改写推荐 reasons / cautions，保存前重跑全部门禁；确认时逐项重算工具观测并比对内容与 SHA，再校验四段摘要。
4. **可交付**：`GET /reviews/{id}/card` 与 CLI `export` 输出同款价格比较卡 Markdown；七页 UI 提供总览、工作台、详情、方法、助手、设置与可靠性说明。

## 快速开始

```bash
python -m venv .venv
. .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

export LLM_BASE_URL=https://your-endpoint/v1
export LLM_MODEL=your-model
export LLM_API_KEY=...
export PRICE_MATCH_DB=price-match.sqlite3

python -m price_match intake --input examples/price-match-case.json --out draft.json   # 仅校验
python -m price_match run --input examples/price-match-case.json --out review.json    # 单轮模型 + 门禁
python -m price_match agent --input examples/price-match-case.json --out review.json  # 工具循环 + 门禁
python -m price_match show -r PM-XXXXXXXXXXXX
python -m price_match edit -r PM-XXXXXXXXXXXX --input edits.json
python -m price_match confirm -r PM-XXXXXXXXXXXX
python -m price_match export -r PM-XXXXXXXXXXXX --out card.md
uvicorn price_match.iface.web:app --reload
```

退出码：2 输入无效｜3 模型未配置或调用失败｜4 门禁/确认失败。

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/` | 总览落地页 |
| GET | `/workbench` | 工作台（输入、运行代理、改写、确认、历史） |
| GET | `/detail/{id}` | 复核详情（卡片、工具轨迹、四段摘要） |
| GET | `/compare` | 同款判定与七个门禁族说明 |
| GET | `/assistant` | 7 个只读工具与规划示例 |
| GET | `/settings` | BYOK 模型设置 |
| GET | `/about` | 可靠性边界 |
| GET | `/sample` | 合成样例 |
| POST | `/intake` | 只做校验与硬事实摘要 |
| POST | `/reviews` | 单轮模型跑完整链路并落库 |
| POST | `/agent/reviews` | 工具循环：先查证据，再收口并落库 |
| GET | `/reviews` | 最近复核列表 |
| GET | `/reviews/{id}` | 完整复核 JSON（含 plan 轨迹） |
| GET | `/reviews/{id}/card` | 比较卡 Markdown |
| POST | `/reviews/{id}/edits` | 改写推荐措辞并重跑门禁 |
| POST | `/reviews/{id}/confirm` | 重放工具观测、校验摘要后确认 |
| GET/POST | `/api/settings` | 读取 / 保存 BYOK 设置 |
| POST | `/api/settings/probe` | 探测模型连通性 |
| POST | `/api/settings/clear-key` | 清除已保存 Key |
| GET | `/healthz` | 健康检查 |

## 样例结果（合成）

6 件报价，4 件进入候选池（O-05 礼盒容量不符、O-06 旧型号排除），价差 80 元；
推荐 O-03（到手价 329 元、现货）；风险标记 6 项（两处到手价口径不一致、套装、缺货、两处历史样本不足）。

## 目录

```text
price_match/
  domain/spec.py       输入校验与归一化
  domain/facts.py      到手价、单位价、历史分位、渠道评级、候选池
  domain/tools.py      7 个只读工具与观测摘要
  domain/plan.py       工具或收口循环、轨迹校验与重放
  domain/model.py      运行时模型客户端、规划提示与连通性探测
  domain/ai_settings.py BYOK 设置存储与 Key 封印
  domain/gate.py       七类门禁
  domain/engine.py     编排、代理循环、改写、确认、摘要
  domain/render.py     比较卡渲染
  domain/store.py      SQLite 复核存储
  iface/               Typer CLI / FastAPI Web
  templates/           七页模板
  static/              样式与页面脚本
examples/              合成输入
docs/                  商用标准、AI 能力边界、页面与自检、构建状态
tests/                 领域、门禁、模型、代理、流程测试
```

## 开发边界

- Python 3.10+；依赖见 `pyproject.toml`。
- 不在仓库内提交真实 Key；`.env.example` 仅列变量名。
- CI 用本地合成 OpenAI 兼容 HTTP 端点跑通真实模型路径，真实模型效果另行记录。
- 商用标准全文见 `docs/PRODUCT_STANDARD.md`，能力边界见 `docs/AI_CAPABILITIES.md`。

## 作者

Nathaniel Brooks · GitHub @wuNathaniel Brooks105-jpg · MiltonWouters@outlook.com
