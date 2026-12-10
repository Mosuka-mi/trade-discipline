# trade-discipline

> Rule-based trading discipline evaluator for A-shares — deterministic, no LLM.

给交易复盘一张**可复现**的评分卡：输入一笔交易和它发生时的行情快照，按你自己定的规则判断是否违反纪律，输出 0~100 分和逐条证据。

同一份输入，跑两次 `diff` 为空。这就是全部卖点。

> 状态：持续开发中，223 个测试通过；尚未发布 PyPI，先从源码安装。

---

## 30 秒体验

```bash
git clone https://github.com/Mosuka-mi/trade-discipline
cd trade-discipline
pip install -e ".[dev]"
trade-discipline examples/chase_high.json
```

```text
交易纪律评分：70 / 100  (risky)  原始扣分 35
────────────────────────────
! chase_top       -15  成交价位于当日振幅 96% 位置
    建议：追高时把委托价下移到 VWAP 附近
✗ chase_day_surge -10  当日涨幅 6.8%，高于 5.0% 阈值
    建议：当日涨幅过大时，把买入推迟到次日开盘后重新判断
✗ far_above_ma20  -10  距 MA20 +9.2%，高于 8.0% 阈值
    建议：远离 20 日线时改用回踩加仓，不要在偏离最大的时候一次买满
指标：day_change_pct=6.8  intraday_pos=0.96  ma20_dev_pct=9.2  today_trade_count=1.0
────────────────────────────
```

## 它不做什么

- 不预测涨跌、不推荐买卖
- 不抓行情：`Snapshot` 由调用方构造，库零网络
- 不存流水：无数据库、无后台任务
- 不调外部 API：依赖只有 `pydantic` 和 `tzdata`
- 不让 LLM 打分：同一笔交易永远同一个分

## 规则

默认 10 条，阈值全部可在 `Context` 里改。

| id | 命中条件 | 扣分 | 级别 |
|---|---|---|---|
| `chase_day_surge` | 买入，当日涨幅 > 5% | 10 | violation |
| `far_above_ma20` | 买入，距 MA20 偏离 > 8% | 10 | violation |
| `far_above_year_line` | 买入，距年线（MA250）偏离 > 30% | 10 | warn |
| `panic_sell` | 卖出，当日跌幅 > 4% 且持有 < 3 天 | 20 | violation |
| `chase_top` | 买入，成交价位于当日振幅 90% 以上 | 15 | warn |
| `over_position` | 成交后该票仓位 > 20% | 25 | violation |
| `late_stop_loss` | 卖出，亏损 > 8% 且拖到持有 5 天以上才卖 | 20 | violation |
| `revenge_trade` | 卖出后 24h 内买回，或买入后 2h 内卖出 | 25 | violation |
| `overtrade` | 当日交易笔数 > 2 | 10 | warn |
| `no_reason` | 下单理由为空，或少于 8 字 | 5 | note |

打分：`raw_penalty` = 命中扣分之和（不封顶）；`score` = 100 − 按类别封顶后的扣分。类别预算默认 chase 30 / position 25 / exit 25 / behavior 25 / record 5。

每条 `Hit` 带 `actual / limit / subjects`（实际值、阈值、相关字段），可直接看出超出阈值多少。`Review.rule_audit` 记录全部 10 条规则的命中/通过，**通过项也带同一口径的 `actual / limit`**，能看出离阈值多近（如当日涨幅 4.8% 对 5% 的线）。规则不适用（卖出时不算追高）或缺数据时，这两项为 `null`。

`panic_sell`、`late_stop_loss` 各看两个值，通过项另有 `measured`：跌幅已越线但持有够久才卖时，只看 `actual / limit` 会误读成命中。

`trade_discipline.near_miss.proximity(rule, actual, limit)` 把通过项折算成 0~1 的接近度（1 = 正踩在阈值上），方向表见 `rules.DIRECTION`；双条件规则主读数越线但通过时返回 `None`——判断不了就不硬算。

工具返回另带 `audit_summary`：一行确定性摘要（命中 N 条、通过 M 条、双条件通过项点名提示），给模型复述用——让它引用结论，而不是自己解读 10 条数字。

完整规格见 [docs/rules-v1.md](docs/rules-v1.md)。

## 接入

### Agent 工具（最常用）

```python
from trade_discipline import TOOL_SCHEMA, run_tool

tools = [TOOL_SCHEMA]                    # 塞进请求的 tools
result = run_tool(tool_call.arguments)   # 模型返回的参数原样传入
```

`run_tool` 永不抛异常：参数错、缺时区、成交价越界都返回结构化错误，模型能读懂并自我纠正。参数是扁平的，`context` 单独一层。

接自己的行情源只需要一层薄适配：取数 → 拼扁平参数 → `run_tool`。完整循环见 [examples/agent_loop.py](examples/agent_loop.py)（不需要 key）。

### MCP

```bash
pip install "trade-discipline[mcp]"
trade-discipline-mcp
```

工具名 `check_trade_discipline`，schema 与 function calling 同源（`TOOL_SCHEMA`）。

### 库 / CLI / HTTP

```python
from trade_discipline import evaluate, Trade, Context

review = evaluate(trade, Context(max_single_pct=15))
print(review.score, review.verdict)
print(review.to_prompt_text())   # 约 200 tokens，直接喂给模型
```

```bash
trade-discipline trade.json --json
uvicorn trade_discipline.api:app          # 需安装 [api] extra，仅内网用
```

`evaluate` 是纯函数：无 I/O、无状态、无环境依赖。

## 审计链（可选）

`trade_discipline.audit` 是纯函数的哈希链工具，用来证明冻结的评分记录事后没被改过：

```python
from trade_discipline.audit import GENESIS_HASH, ChainLink, record_hash, verify_chain

# 宿主每存一条记录：record_hash = SHA256(prev_hash + SHA256(规范化 JSON))
# 事后重放整条链：字段被改、中间被删、链接被重指，都会指出第一条断链
result = verify_chain(links)   # {"verified": True, "checked_count": 12, ...}
```

`canonical_json` 键排序、紧凑分隔、不转义中文，同一份数据永远同一段字节。链只能证明「从第一条到当前头没被改动」；删掉最后一条无法由链本身发现——这是哈希链的固有边界。

## 三个设计决策

1. **判定不用 LLM。** 同一笔交易问两次模型可能得到两个结论；规则可复现、证据是数字、每条规则都有边界测试。
2. **快照必须在下单时记录。** `intraday_pos` 事后补不出来；库会校验成交价落在 `[day_low, day_high]` 内，不成立直接报错。
3. **阈值必须进版本快照。** `ruleset_version` 是常量，但阈值可配；每份 `Review` 冗余 `thresholds`，历史分数才可比。`Review.policy_hash` 再给这份快照一个指纹：同一套阈值/预算/版本永远同一个 hash，两次评分是不是同一套规则不用逐个数。

## 已知限制

- 阈值要自己校准，默认值只是起点。
- 只判断行为，不判断结果好坏；追涨偶尔赚钱也照样扣分。
- 分数只说明「没违反当前规则集」，不说明这笔交易做得好。
- 规则只看数字，不区分牛市/熊市。
- `recent` 必须完整，否则 `overtrade` / `revenge_trade` 会漏判。
- `late_stop_loss` 是代理指标：只能证明「穿了还拿着」，不能证明「持有期间早就穿线了」。

## 相关项目

- [交易纪律分析 Agent](https://github.com/Mosuka-mi/stock-discipline-agent)：把本库接进对话 Agent 的参考实现（仓库名 `stock-discipline-agent`）。

## License

MIT