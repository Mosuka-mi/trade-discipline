# trade-discipline

给交易复盘一张**可复现**的评分卡。

输入一笔交易和它发生时的行情快照，用你自己定的规则判断这笔是否违反纪律，输出 0~100 分和逐条证据。

> **状态**：M1–M3 完成，185 个测试通过，CLI 与 HTTP 接口均可用。尚未发布到 PyPI —— 在此之前请从源码安装，见[开发](#开发)。

---

## 30 秒体验

```bash
pip install trade-discipline                      # PyPI 发布前：pip install -e ".[dev]"
git clone https://github.com/Mosuka-mi/trade-discipline && cd trade-discipline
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

同一份输入，跑两次 `diff` 为空。这就是全部卖点。

---

## 它不做什么

| 不做 | 原因 |
|---|---|
| 不预测涨跌 | 那是另一类问题，且做不好 |
| 不推荐买卖 | 判定违反纪律 ≠ 判定该不该交易 |
| 不抓行情 | `Snapshot` 由调用方构造，库零网络 |
| 不存流水 | 无数据库，无后台任务 |
| 不调外部 API | 依赖只有 `pydantic` 和 `tzdata` |

---

## 三个设计决策

### 1. 判定不用 LLM

同一笔交易问两次模型可能得到两个结论，无法做趋势对比；模型说"你情绪化了"，你无法核对它依据什么；没有断言，也就没有质量保证。

本库把这三件事反过来：规则可复现、证据是数字、每条规则都有边界测试。有一条测试专门守着证据的可核对性：

```python
assert re.search(r"\d", hit.evidence)   # 证据必须含具体数字
```

这条断言会逼所有规则写"下单理由 3 字，低于下限 8 字"，而不是"你太随意了"。

### 2. 快照必须在下单时记录

`intraday_pos`（成交价在当日振幅中的位置）只能在下单那一刻算出来。

某票当日最高 11.00、最低 10.00、收盘 10.20：

| 你的成交价 | 日内位置 | 判定 |
|---|---|---|
| 10.90 | 0.90 | 追高 |
| 10.10 | 0.10 | 低吸 |

**日线数据一模一样，事后补不出来。** 所以 `Trade` 里必须嵌一份 `Snapshot`，而不是只存一笔流水。库还会校验成交价落在快照的 `[day_low, day_high]` 内——不成立说明快照抓错了时点，会在构造时直接报错，而不是产出一个荒谬的分数。

### 3. 规则版本必须包含阈值

`ruleset_version` 是常量，但阈值是可配的。把单票上限从 20% 改成 10%，历史分数全部不可比，而版本号还是 `v1`——那这个版本号是骗人的。

所以每份 `Review` 都冗余一份 `thresholds` 快照，任何一条历史记录都能自证当时用的是哪套参数。

---

## 规则

默认 10 条，全部可在 `Context` 里改阈值。

| id | 命中条件 | 扣分 | 级别 | 类别 |
|---|---|---|---|---|
| `chase_day_surge` | 买入，当日涨幅 > 5% | 10 | violation | chase |
| `far_above_ma20` | 买入，距 MA20 偏离 > 8% | 10 | violation | chase |
| `far_above_year_line` | 买入，距年线（MA250）偏离 > 30% | 10 | warn | chase |
| `panic_sell` | 卖出，当日跌幅 > 4% 且持有 < 3 天 | 20 | violation | exit |
| `chase_top` | 买入，成交价位于当日振幅 90% 以上 | 15 | warn | chase |
| `over_position` | 成交后该票仓位 > 20% | 25 | violation | position |
| `late_stop_loss` | 卖出，亏损 > 8% 且拖到持有 5 天以上才卖 | 20 | violation | exit |
| `revenge_trade` | 卖出后 24h 内买回，或买入后 2h 内卖出 | 25 | violation | behavior |
| `overtrade` | 当日交易笔数 > 2 | 10 | warn | position |
| `no_reason` | 下单理由为空，或少于 8 字 | 5 | note | record |

> 三条追高规则故意拆开：只追当日暴涨、只买在均线高位、只买在年线高位是三种不同的
> 行为，合在一条里证据说不清、分数也没有区分度。只犯一半的错就只扣一半的分。
>
> `far_above_year_line` 的 30% 不能换成 8%——实测同一批样本里，MA250 偏离超 8% 的
> 交易日占 36.7%，那样它在三分之一的交易日里都会亮灯。

```python
raw_penalty = sum(hit.penalty for hit in hits)        # 不封顶：违反了多少条
# 每类累加后按 Context.category_budget 封顶，再一起从 100 里扣
score = max(0, 100 - sum(category_penalty.values()))
verdict = "ok" if score >= 85 else "risky" if score >= 60 else "violation"
# 护栏：含 violation 级命中时 verdict 不高于 risky（当前数值下不可达，为将来放宽扣分预留）
```

> **两个数分开看。** `score` 回答「这次违规有多重」，`raw_penalty` 回答「违反了多少条」。
> 没有分类预算时，追高类最多扣 45 分而记录类只有 5 分，分数实际只在测「你会不会追高」；
> 封顶后单一类别的错误再密集也不能独自把分数吃光（默认预算：chase 30、position 25、
> exit 25、behavior 25、record 5，可在 `Context` 里按类别覆盖）。

完整规格（守卫条件、证据模板、边界值）见 [docs/rules-v1.md](docs/rules-v1.md)。

---

## 接入方式

### 作为 agent 工具（最常用）

任何支持 function calling 的框架，两步接上：

```python
from trade_discipline import TOOL_SCHEMA, run_tool

tools = [TOOL_SCHEMA]                       # 塞进请求的 tools 列表
result = run_tool(tool_call.arguments)      # 模型返回的 arguments 原样传入
```

`run_tool` **永不抛异常**。参数错了、`ts` 缺时区、成交价不在当日振幅内，都返回结构化错误，模型能读懂并自我纠正，而不是让整个 agent 循环崩掉：

```python
{"ok": False,
 "error": "参数不合法 —— 成交价 99.0 不在当日振幅 [9.5, 10.5] 内，快照可能不是下单当时抓取的",
 "hint": "常见原因：ts 缺时区（要写 +08:00）、成交价不在 day_high/day_low 区间内…"}
```

参数是**扁平**的：成交字段和行情字段写在同一层，`context` 单独一层。让模型填嵌套 JSON 的失败率明显更高。

完整的循环（含「模型参数错 → 读错误 → 自我纠正」）见 [examples/agent_loop.py](examples/agent_loop.py)，不需要 key 就能跑：

```bash
python examples/agent_loop.py          # 脚本化假模型，演示三轮收敛
python examples/agent_loop.py --real   # 接真实 OpenAI 兼容端点
```

成功时返回完整 `Review`，外加两个现成文本：

| 字段 | 用途 |
|---|---|
| `score` / `verdict` / `raw_penalty` / `category_penalty` / `hits` / `metrics` / `thresholds` | 程序消费 |
| `prompt_text` | 直接喂给模型讲人话，通常 200–320 字符 |
| `markdown` | 直接贴进聊天窗或日志 |

### 作为 MCP 服务器

装好 extra 之后任何一个 MCP 客户端都能接：

```bash
pip install "trade-discipline[mcp]"
trade-discipline-mcp          # 或 python -m trade_discipline.mcp_server
```

Claude Desktop / Cursor 的配置：

```json
{
  "mcpServers": {
    "trade-discipline": {
      "command": "trade-discipline-mcp"
    }
  }
}
```

工具名 `check_trade_discipline`，参数与上面的 function calling 完全一致——**schema 只有一个来源**（`TOOL_SCHEMA`），所以 HTTP / function calling / MCP 三种接法永远不会描述出不同的参数。

参数错误时返回 `is_error: true` 而不是断开连接，会话照常活着：

```text
{"ok": false, "error": "参数不合法 —— ts: Input should have timezone info", "hint": "…"}
```

### 接入你自己的行情源

库不抓行情，所以接真实 agent 时需要一层**薄适配**：取行情 → 拼扁平参数 → `run_tool`。判定逻辑一行都不用写。

参考实现是股票 agent 里的 `tools/record_trade.py`（取数 + 判定 + 落库；判定本身只有一行 `run_tool`）。三个要点：

| 要点 | 原因 |
|---|---|
| 快照必须与成交**同一时点** | 盘后复盘用当日收盘数据即成立：收盘时 high/low/涨跌幅已成事实 |
| 不足 250 根时 `ma250_dev` 传 `None` | 规则会自动跳过，硬凑均线会算出一个假偏离 |
| 越界、缺字段交给 `run_tool` 报错 | 适配层自己判会把错误信息写坏，模型就读不懂了 |

注意区分两个 schema：**agent 面向**的只要 `code/price/date`（快照由适配层抓），**库面向**的 `TOOL_SCHEMA` 要求调用方提供完整快照。模型填前者，程序填后者。

### 作为库

```python
from trade_discipline import evaluate, Trade, Context

review = evaluate(trade, Context(max_single_pct=15))
print(review.score, review.verdict)
for hit in review.hits:
    print(hit.rule, hit.penalty, hit.evidence)
```

`evaluate` 是纯函数：无 I/O、无状态、无环境依赖。调用方提供全部输入，库不查库不抓行情。

### 作为 CLI

```bash
trade-discipline trade.json              # 人类可读评分卡
trade-discipline trade.json --json       # 机器可读
trade-discipline trade.json --context rules.json
cat trade.json | trade-discipline -      # 从 stdin 读
```

退出码：`0` = ok/risky，`1` = violation，`2` = 输入解析失败。

### 作为 HTTP 服务

```bash
pip install "trade-discipline[api]"
uvicorn trade_discipline.api:app
```

```http
POST /evaluate
{"trade": {...}, "context": {...}}
→ 200 Review JSON ｜ 422 输入校验失败
```

只在内网用，不内置鉴权；需要暴露公网请自行加网关。

### 接 LLM

库不导入任何模型 SDK，只提供一个固定格式的文本块：

```python
review.to_prompt_text()
```

```text
评分 70/100 (risky)
原始扣分 35（封顶后 30）
命中规则：
- chase_top (扣15): 成交价位于当日振幅 96% 位置
- chase_day_surge (扣10): 当日涨幅 6.8%，高于 5.0% 阈值
- far_above_ma20 (扣10): 距 MA20 +9.2%，高于 8.0% 阈值
指标：day_change_pct=6.8, intraday_pos=0.96, ma20_dev_pct=9.2, today_trade_count=1.0
规则版本：v1
```

喂给模型的是 Review（约 200 tokens），不是原始流水。token 可控，且模型无从编造——证据全是算好的数字。

给调用方 prompt 的三条硬约束：

1. 只能引用给定数据，不得新增事实
2. 不得预测涨跌
3. 不得给出买入/卖出指令，改为「按你的规则，下一步应……」

---

## 已知限制

- **阈值要自己校准。** 默认值只是起点，不同风格的人该用不同参数。
- **只判断行为，不判断结果好坏。** 追涨偶尔赚钱也照样扣分，这是设计要求。
- **它准确测量的是「是否违反了你声明的可量化纪律」，不是「这笔交易的质量」。** 这两句话必须分开说：高分只说明没违反当前规则集，不说明这笔交易做得好。
- **规则只看数字，不看环境。** 「追涨 6.8%」在牛市启动和熊市反弹里含义不同，当前版本不区分。
- **必须在下单时抓快照。** 事后补录的 `day_change` / `day_high` / `day_low` 会引入未来函数，`intraday_pos` 更是完全失真。
- **`recent` 必须完整。** 调用方需提供「当日全部交易」和「前 24 小时同标的所有交易」，否则 `overtrade` 和 `revenge_trade` 会漏判。
- **`late_stop_loss` 是代理指标。** 单笔数据无法证明你「持有期间早就穿线了」，只能证明「穿了还拿着」。
- **数值保留 2 位小数。** 四舍五入采用 `ROUND_HALF_UP`（不是内置 `round` 的二进制舍入），边界比较严格大于/小于。
- **内置规则只覆盖追高、仓位频率、卖出纪律、反手、记录五类典型问题**，不追求覆盖所有风格。分批计划、加减仓节奏、计划外止盈止损都不在 v1 内。

---

## 开发

```bash
git clone https://github.com/Mosuka-mi/trade-discipline
cd trade-discipline
pip install -e ".[dev]"
pytest
```

测试全部离线，`pytest` 秒级完成。`src/` 布局保证测试的是打包后的真实形态，避免「本地能跑、装完报错」。

---

## 相关项目

- [stock-discipline-agent](https://github.com/Mosuka-mi/stock-discipline-agent)：把本库接进对话 Agent 的参考实现——A 股数据、MCP 双接法、复盘 UI 与「合规 vs 违纪」对照。

---

## License

MIT
