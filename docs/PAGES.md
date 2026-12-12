# 页面清单

| 路由 | 模板 | 作用 |
| --- | --- | --- |
| `/` | `landing.html` | 总览：六个渠道示例、四项能力、能力边界 |
| `/workbench` | `workbench.html` | 工作台：输入样例、运行代理、改写推荐、确认、历史 |
| `/detail/{id}` | `detail.html` | 详情：比较卡、工具轨迹、四段摘要、确认 |
| `/compare` | `compare.html` | 方法：硬事实、候选池、模型判断与七个门禁族 |
| `/assistant` | `assistant.html` | 模型助手：7 个只读工具与四步规划示例 |
| `/settings` | `settings.html` | BYOK：地址、模型、Key、探测与清除 |
| `/about` | `about.html` | 可靠性：未配置、超时、门禁失败、确认重放 |

公共导航、页脚与 Markdown 渲染分别来自 `templates/base.html`、`static/app.css`、
`static/app.js`；工作台、详情、设置另有独立页面脚本。
