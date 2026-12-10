# 规则规格 v1

`Context.ruleset_version = "v1"` 指向本文档。**本文档是冻结契约**：实现必须逐条对齐，改动流程见最后一节。

---

## 0. 通用约定

以下六条对全部 10 条规则生效，不再逐条重复。

| # | 约定 |
|---|---|
| 1 | **守卫顺序**：先 `side`，再「必需字段是否为空」，最后 `suspended`。任一守卫不满足即 `return None`，不产出任何降级的 note |
| 2 | **一条规则最多产出一个 `Hit`**。需要同时表达两件事时拆成两条规则，不要返回列表 |
| 3 | **阈值只从 `Context` 读**。规则函数内出现比较用的字面量即视为实现缺陷 |
| 4 | **`evidence` 禁形容词，必须含具体数字**。措辞全部放 `advice.py` |
| 5 | 边界比较一律**严格不等号**：等于阈值不算命中 |
| 6 | 百分比字段保留 2 位小数，`ROUND_HALF_UP`；`intraday_pos` 比较前先 `round(x, 4)`；「当日」用 `ctx.tz` |

### 跨字段口径

| 概念 | 定义 |
|---|---|
| 卖出时跌幅 | `abs(pnl_pct)`、`abs(day_change)`，配合文案中的「跌幅」二字 |
| 日内位置 | `Trade.intraday_pos`，由「成交价」在 `[day_low, day_high]` 中的相对位置算出，不是行情最新价 |
| 当日 | `trade.ts.astimezone(ctx.tz).date()` |

---

## 1. 规则清单

| id | 级别 | 扣分 | 类别 | 一句话 |
|---|---|---|---|---|
| `chase_day_surge` | violation | 10 | chase | 追当日暴涨 |
| `far_above_ma20` | violation | 10 | chase | 远离 20 日线仍买入 |
| `far_above_year_line` | warn | 10 | chase | 远离年线仍买入 |
| `panic_sell` | violation | 20 | exit | 当天下跌且持有不足 3 天就卖 |
| `chase_top` | warn | 15 | chase | 买在当日振幅顶部 |
| `over_position` | violation | 25 | position | 成交后单票仓位超上限 |
| `late_stop_loss` | violation | 20 | exit | 亏损超止损线且拖到 5 天后才卖 |
| `revenge_trade` | violation | 25 | behavior | 窗口内同标的反向操作 |
| `overtrade` | warn | 10 | position | 当日交易笔数超上限 |
| `no_reason` | note | 5 | record | 下单理由缺失或过短 |

产出顺序不依赖本表顺序，按第 3 节排序。

---

## 2. 逐条规格

### 2.1 追高：三条独立规则

原本只有一条 `chase_high`（`day_change > 5` **或** `ma20_dev > 8`，扣 20）。实测发现它有两个问题：

```text
7 只 A 股 / 4789 个真实交易日（尾盘买入口径）

  day_change > 5 单独命中        117 天   2.4%
  ma20_dev   > 8 单独命中        344 天   7.2%
  并集（原 chase_high）          388 天   8.1%

  精确分解：只被均线命中 271 天(5.7%) / 只被涨幅命中 44 天(0.9%) / 两者都中 73 天
```

1. **语义漂移**：这条叫「追涨」的规则，70% 的命中来自「股价远离均线」，而不是「当日暴涨」。两者是完全不同的行为——前者可能已经涨了一个月，后者是当日情绪。
2. **证据说不清**：合并证据是 `当日涨幅 6.8%，距 MA20 9.2%`，读的人分不清到底哪一条才是问题。

拆成三条后：只追当日暴涨扣 10，只买在均线高位扣 10，两条都犯扣 20（与原来一致）。**只犯一半的错，就只扣一半的分。**

#### 2.1.1 `chase_day_surge`

**级别** violation　**扣分** 10

**守卫**

```python
if trade.side is not Side.buy:        return None
if trade.snapshot.suspended:          return None
```

**触发**

```python
snapshot.day_change > ctx.chase_day_change_pct      # 默认 5.0
```

**evidence**：`当日涨幅 {dc}%，高于 {阈值}% 阈值`

**advice**：当日涨幅过大时，把买入推迟到次日开盘后重新判断

#### 2.1.2 `far_above_ma20`

**级别** violation　**扣分** 10

**守卫**：同 2.1.1

**触发**

```python
snapshot.ma20_dev is not None and snapshot.ma20_dev > ctx.chase_ma20_dev_pct   # 默认 8.0
```

**evidence**：`距 MA20 +{dev}%，高于 {阈值}% 阈值`

**advice**：远离 20 日线时改用回踩加仓，不要在偏离最大的时候一次买满

#### 2.1.3 `far_above_year_line`

**级别** warn　**扣分** 10

**守卫**：同 2.1.1

**触发**

```python
snapshot.ma250_dev is not None and snapshot.ma250_dev > ctx.chase_ma250_dev_pct   # 默认 30.0
```

**evidence**：`距年线 +{dev}%，高于 {阈值}% 阈值`

**advice**：股价远离年线时先确认这不是长期高位的尾部，再决定是否加仓

> **为什么它不能当 `far_above_ma20` 的守卫。** 实测：MA20 偏离 > 8% 的 430 天里，只有 13%（57 天）长期仍在年线下方，加这个守卫只让命中率从 6.5% 降到 5.7%，收益很小。真正的价值在另一个方向：**「MA250 偏离 > 8% 而 MA20 偏离 ≤ 0」的交易日占 13.6%**，这批「长期在山顶、短期回踩」的买入，MA20 完全看不见。所以它是独立维度，不是补丁。
>
> **为什么阈值不能是 8%。** 同一份样本里，MA250 偏离 > 8% 的交易日占 **36.7%**。用 8% 会让这条规则在三分之一的交易日里亮灯，等于没有判定力。默认值 30.0 是按已知分布（中位 2.27%、最大 103.62%）推算的 p94~p96 量级，**完整标定因数据源限流未完成，请按自己的标的池复核**。
>
> MA20 偏离与 MA250 偏离的相关系数只有 **0.44**（对比 MA5 与 MA20 的 0.67），确实是两个维度。


| day_change | ma20_dev | side | suspended | 期望 |
|---|---|---|---|---|
| 5.0 | None | buy | 否 | 不命中（等于不算） |
| 5.01 | None | buy | 否 | 命中 |
| 4.99 | None | buy | 否 | 不命中 |
| 0.0 | 8.0 | buy | 否 | 不命中 |
| 0.0 | 8.01 | buy | 否 | 命中 |
| 3.0 | 9.2 | buy | 否 | 命中，evidence 含「MA20」不含「None」 |
| 3.0 | None | buy | 否 | 不命中，且不抛错 |
| 6.8 | None | sell | 否 | 不命中（守卫） |
| 6.8 | None | buy | 是 | 不命中（守卫） |

---

### 2.2 `panic_sell`

**级别** violation　**扣分** 20

**守卫**

```python
if trade.side is not Side.sell:       return None
if trade.hold_days is None:           return None    # 数据不足，不猜
```

**触发**

```python
dc < -ctx.panic_day_change_pct                        # 默认 -4.0
and trade.hold_days < ctx.panic_max_hold_days         # 默认 3
```

**evidence**

```python
"卖出时当日跌幅 {abs(dc)}%，仅持有 {hold_days} 天"
```

**advice**：大跌当天卖出前，先确认卖出理由是否在盘前就写好了

| day_change | hold_days | side | 期望 |
|---|---|---|---|
| -4.0 | 1 | sell | 不命中 |
| -4.01 | 1 | sell | 命中 |
| -3.99 | 1 | sell | 不命中 |
| -5.2 | 2 | sell | 命中 |
| -5.2 | 3 | sell | 不命中（等于不算） |
| -5.2 | 0 | sell | 命中 |
| -5.2 | None | sell | 不命中 |
| -5.2 | 1 | buy | 不命中 |

---

### 2.3 `chase_top`

**级别** warn　**扣分** 15

**守卫**

```python
if trade.side is not Side.buy:        return None
if trade.snapshot.suspended:          return None
pos = trade.intraday_pos
if pos is None:                       return None    # 一字板 / 停牌，分母为 0
```

**触发**

```python
round(pos, 4) > ctx.chase_intraday_pos                # 默认 0.9
```

> 必须先 `round(x, 4)`。原因：`(10.9 - 10.0) / (11.0 - 10.0)` 在浮点下等于 `0.9000000000000004`，直接比 `> 0.9` 会命中一个「正好 90%」的成交，与直觉相悖。

**evidence**

```python
"成交价位于当日振幅 {round(pos * 100)}% 位置"
```

**advice**：追高时把委托价下移到 VWAP 附近

| price | day_high | day_low | 期望 |
|---|---|---|---|
| 10.46 | 10.5 | 9.5 | 命中（pos=0.96） |
| 10.41 | 10.5 | 9.5 | 命中（pos=0.91） |
| 10.40 | 10.5 | 9.5 | 不命中（pos=0.9000…04，round 后 0.9） |
| 10.00 | 10.0 | 10.0 | 不命中（pos 为 None，零除） |
| 10.46 | 10.5 | 9.5 | 不命中（side=sell） |

---

### 2.4 `over_position`

**级别** violation　**扣分** 25

**守卫**

```python
if trade.position_pct_after is None:  return None
```

**触发**

```python
trade.position_pct_after > ctx.max_single_pct         # 默认 20.0
```

**evidence**

```python
"该票占仓位 {position_pct_after}%，上限 {max_single_pct}%"
```

**advice**：单票仓位先按上限倒推可买数量，再下单

> 该规则不区分买卖方向：卖出后仓位通常下降，若仍超上限说明是真实问题。也不设「成交前仓位」字段——`before` 可由 `after` 减去本笔增量推出，而「加仓后超仓」正是要抓的情形。

| position_pct_after | 期望 |
|---|---|
| 20.0 | 不命中 |
| 20.01 | 命中 |
| 100.0 | 命中 |
| None | 不命中 |

---

### 2.5 `late_stop_loss`

**级别** violation　**扣分** 20

**守卫**

```python
if trade.side is not Side.sell:       return None
if trade.pnl_pct is None:             return None
if trade.hold_days is None:           return None
```

**触发**

```python
trade.pnl_pct < -ctx.stop_loss_pct                    # 默认 -8.0
and trade.hold_days > ctx.stop_loss_late_days         # 默认 5
```

**evidence**

```python
"亏损 {abs(pnl_pct)}% 已超止损线 {stop_loss_pct}%，持有 {hold_days} 天才卖出"
```

**advice**：跌破止损线当天就执行，不要留到「回本再说」

| pnl_pct | hold_days | side | 期望 |
|---|---|---|---|
| -8.0 | 6 | sell | 不命中 |
| -8.01 | 6 | sell | 命中 |
| -9.0 | 5 | sell | 不命中（等于不算） |
| -9.0 | 6 | sell | 命中 |
| -20.0 | 3 | sell | 不命中（见下方已知盲区） |
| -9.0 | None | sell | 不命中 |
| -9.0 | 6 | buy | 不命中 |

> **已知盲区（v1 有意保留）**：持有 3 天亏 20% 才卖出不命中此规则。单笔数据无法证明你「持有期间早就穿线了」，只能证明「穿了还拿着」——所以这条规则抓的是**拖延**，不是全部止损违规。该盲区写入 README 的已知限制。

---

### 2.6 `revenge_trade`

**级别** violation　**扣分** 25

**守卫**

```python
if not ctx.recent:                    return None
```

**候选集**（五个条件同时满足）

```python
window = (ctx.revenge_flip_window_hours   if trade.side is Side.sell   # 本笔卖出
          else ctx.revenge_rebuy_window_hours)                          # 本笔买入

b.code == trade.code
and b.side is not trade.side
and b.ts < trade.ts                                        # 严格小于，排除自身
and (trade.ts - b.ts).total_seconds() / 3600 <= window
and not (b.trade_id and trade.trade_id and b.trade_id == trade.trade_id)
```

**窗口按方向分化**，因为两个方向是两种行为：

| 方向 | 抓什么 | 窗口 | 默认 |
|---|---|---|---|
| 卖出后又买回（本笔 `buy`） | 卖飞了追回来 | `revenge_rebuy_window_hours` | 24.0 |
| 买入后又卖出（本笔 `sell`） | 买完就反悔 | `revenge_flip_window_hours` | 2.0 |

> 这个分化不是在调参，是修 bug。A 股 T+1 下 `buy → sell` 的最小合法间隔就是隔夜（约 18~24 小时），若两个方向共用一个 24 小时窗口，「尾盘买、次日冲高卖」这种最常规的短线会被全部误判成反手，每次扣 25 分——与超仓同档。实测：14:50 买入、次日任意时刻（09:35 至 14:50）卖出，间隔 18.75~24.00 小时，全部命中。

**取哪一条**：候选集中 `ts` **最大**（最近）的一条。多条候选时证据必须唯一确定，不能依赖 `recent` 的排列顺序。

**evidence**

```python
"与 {b.ts:%m-%d %H:%M} 的{买|卖}相隔 {hours:.1f} 小时反向操作"
```

其中 `{买|卖}` 由 `b.side` 决定，`hours = (trade.ts - b.ts).total_seconds() / 3600`。

**advice**：反手前先写下一句「上一笔为什么错了」，写不出来就不要下单

| 场景 | 期望 |
|---|---|
| **卖出后买回**，间隔 24.0h | 命中（窗口含端点） |
| **卖出后买回**，间隔 23.9h | 命中 |
| **卖出后买回**，间隔 24.1h | 不命中 |
| **买入后卖出**，间隔 2.0h | 命中 |
| **买入后卖出**，间隔 1.9h | 命中 |
| **买入后卖出**，间隔 2.1h | 不命中 |
| **买入后卖出**，间隔 19.0h | 不命中（T+1 回归用例） |
| 同 code、同向 | 不命中 |
| 不同 code、反向 | 不命中 |
| `b.ts == trade.ts` | 不命中（严格小于） |
| `recent` 为空 | 不命中 |
| 三条候选（1h / 5h / 20h） | 命中，evidence 取 1h 那条 |

---

### 2.7 `overtrade`

**级别** warn　**扣分** 10

**守卫**：无

**计数**

```python
n = 1 + sum(
    1 for b in ctx.recent
    if b.ts < trade.ts
    and b.ts.astimezone(ctx.tz).date() == trade.ts.astimezone(ctx.tz).date()
    and not (b.trade_id and trade.trade_id and b.trade_id == trade.trade_id)
)
```

`n` **包含本笔**。写成 `n = len(...)` 会永远差 1，而「上限 2 时第 3 笔命中」这个用例恰好能抓住它。

**触发**

```python
n > ctx.max_daily_trades                              # 默认 2
```

**evidence**

```python
"当日第 {n} 笔交易，上限 {max_daily_trades}"
```

**advice**：当日已到上限，把剩下的想法记进观察清单，明天再执行

| 场景 | n | 期望 |
|---|---|---|
| 当日已有 1 笔 | 2 | 不命中 |
| 当日已有 2 笔 | 3 | 命中 |
| 当日已有 3 笔 | 4 | 命中 |
| 昨日 23:59 + 今日 00:01 | 1 | 不命中（按 `ctx.tz` 分属两天） |
| `recent` 为空 | 1 | 不命中 |

---

### 2.8 `no_reason`

**级别** note　**扣分** 5

**守卫**：无

**触发**

```python
text = (trade.reason or "").strip()
len(text) < ctx.min_reason_chars                      # 默认 8
```

> 必须先 `strip()`。否则 `reason="        "`（8 个空格）能通过——这是「填写理由」这条规则唯一的作弊路径。

**evidence**

```python
"下单理由 {len(text)} 字，低于下限 {min_reason_chars} 字"
```

> 注意 evidence 必须含数字。`"下单理由为空或过短"` 会被性质断言 `re.search(r"\d", evidence)` 直接判失败。

**advice**：理由要指向盘前就存在的触发条件，否则这笔事后无法复盘

| reason | 期望 |
|---|---|
| `None` | 命中（0 字） |
| `"        "`（8 空格） | 命中（strip 后 0 字） |
| `"看好"`（2 字） | 命中 |
| 7 字 | 命中 |
| 8 字 | 不命中 |
| 20 字 | 不命中 |

字数按 Python `len()` 计（码点），中文 1 字 = 1。少于下限即命中，等于不命中。

---

## 3. 打分、定级与排序

分数拆成两个，分别回答两个问题：

```python
raw_penalty = sum(hit.penalty for hit in hits)                 # 不封顶：违反了多少条

category_penalty = {                                           # 每类别的预算上限
    类别: min(sum(h.penalty for h in hits if CATEGORY[h.rule] == 类别),
              ctx.category_budget.get(类别, 无穷))
    for 类别 in {CATEGORY[h.rule] for h in hits}
}
score = max(0, 100 - sum(category_penalty.values()))           # 这次违规有多重

verdict = "ok"        if score >= 85 else \
          "risky"     if score >= 60 else \
          "violation"
```

**为什么 `raw_penalty` 不封顶**：`score` 有 0 分地板，扣 110 分和扣 200 分都会显示 0。`raw_penalty` 保留原始合计，让「刚好触底」和「错得离谱」仍然可区分。两者必须分开说：`score` 是这次有多重，`raw_penalty` 是违反了多少条。

**为什么要按类别封顶**：不封顶时追高四条最多扣 45 分，而记录只有 5 分——分数实际在测「你会不会追高」，不是「整体纪律」。按类别封顶后，单一类别的错误再密集也不能独自把分数吃光：

| 类别 | 含哪些规则 | 原始上限 | 默认预算 |
|---|---|---|---|
| `chase` | 4 条追高 | 45 | 30 |
| `position` | `over_position` + `overtrade` | 35 | 25 |
| `exit` | `panic_sell` + `late_stop_loss` | 40 | 25 |
| `behavior` | `revenge_trade` | 25 | 25 |
| `record` | `no_reason` | 5 | 5 |

预算通过 `Context.category_budget` 覆盖，key 必须是上表类别名；未知 key 直接 `ValidationError`——静默失效的配置比报错难查一个数量级。缺省的类别不封顶，设为 0 表示该类别不参与扣分。

**护栏**：只要存在任意 `level == "violation"` 的命中，`verdict` 不取 `"ok"`。

> 该护栏在 v1 数值下不可达（最低的 violation 扣 20 分，含 violation 时 score 最高 80 < 85）。保留它是为了将来出现低扣分的 violation 级规则时不必回头改引擎。它是**故意的死代码**，实现时不要删。

**排序**：`hits` 按 `(-penalty, rule_id)` 升序输出。

理由有二：输出顺序本身是可复现性的一部分；评分卡应当先显示最严重的那条（人只看前三行）。**不要依赖 `RULES` 列表的注册顺序**——增删规则时它会悄悄改变输出。

### 3.1 `rule_audit`：全规则留痕

`hits` 只含命中项；要看全景用 `Review.rule_audit`：全部规则按 `RULES` 注册顺序各记一条，`outcome` 取 `"hit"` 或 `"pass"`。

两类项的字段口径一致，可以放进同一张表比较：

| 字段 | hit | pass | null 的含义 |
|---|---|---|---|
| `actual` / `limit` | 实际值与阈值，可算超出多少 | 同口径读数，可算离阈值多近 | 规则不适用（卖出不算追高）或缺数据 |
| `subjects` | 涉及的指标字段 | 同 | |
| `level` / `penalty` / `evidence` | 从对应 `Hit` 复制 | `None` / `0` / `None` | |
| `measured` | 空 | 规则读了不止一个值时的全部读数 | |

两条双条件规则（`panic_sell` 看「跌幅 + 持有天数」，`late_stop_loss` 看「亏损 + 持有天数」）的 pass 项**必须**带 `measured`：跌幅越线但持有够久时通过是正确结果，只看 `actual / limit` 会被误读成命中。

`actual` 的符号约定：**与命中侧同号**。`panic_sell` / `late_stop_loss` 的 `actual` 是跌幅/亏损幅度（`-day_change` / `-pnl_pct`），命中时等于 `Hit.actual`；当日上涨或盈利卖出时读数为负——取绝对值会把「上涨卖出」记成一次大跌。

`Review.audit_summary` 是同一份留痕的**一行确定性摘要**：命中 N 条（按评分卡顺序）、通过 M 条、有 `measured` 的双条件通过项点名提示。工具层把它放进返回给模型的结果里，让模型复述摘要而不是自己解读 10 条数字——事实全部来自本 Review，没有留给模型自由发挥的空隙。它是派生属性，不进版本快照、不落库。

历史注意：发布后最初一版 `rule_audit` 的 pass 项没有 `actual / limit`（只记 outcome）；补读数的变更不升版本，因为它不改变任何分数与命中。

### 3.2 `policy_hash`：策略指纹

`Review.policy_hash = SHA256(canonical_json({ruleset_version, thresholds}))`，由 `trade_discipline.policy` 计算。

同一套阈值/预算/规则集版本永远同一个 hash；改任何一个都会变。宿主据此给每个用户的策略封版本（修改 = 插入新版本），历史流水记录当时生效的版本与 hash——「当时的规则是什么」从推断变成可引用的事实。`Context.tz` 与 `recent` 不进指纹：前者是部署常量，后者是输入数据。

### 3.3 near-miss 接近度

`trade_discipline.near_miss.proximity(rule, actual, limit)` 把通过项折算成 0~1 的接近度（1 = 正踩在阈值上），用于跨交易统计「差一点就违规」。

- 方向来自 `rules.DIRECTION`：`above`（actual > limit 命中）取 `actual/limit`；`below`（actual < limit 命中）取 `limit/actual`。
- 返回 `None`：没有读数、`limit <= 0`、规则未登记方向，或**通过项主读数已越线**（双条件规则被第二个条件拦下，单看主读数判断不了）。
- 接近度只是分析量，不参与打分，也不改变任何 `Review` 字段。

---

## 4. `metrics` 的键与单位

只放本次**非 `None`** 的输入指标（复盘要看全景，不只是导致命中的那几个）。键自带单位，避免 `day_change` 到底是 `6.8` 还是 `0.068` 的歧义。

| key | 来源 | 单位 |
|---|---|---|
| `day_change_pct` | `snapshot.day_change` | 百分比 |
| `ma20_dev_pct` | `snapshot.ma20_dev` | 百分比 |
| `intraday_pos` | `trade.intraday_pos` | 比率 0~1 |
| `position_pct_after` | `trade.position_pct_after` | 百分比 |
| `pnl_pct` | `trade.pnl_pct` | 百分比 |
| `hold_days` | `trade.hold_days` | 天 |
| `today_trade_count` | `overtrade` 的 `n` | 笔 |

命名规则：百分比字段后缀 `_pct`，比率字段无后缀。

---

## 5. 输入契约（调用方责任）

库是纯函数，无法验证输入完整性，只能声明：

`Context.recent` **必须**包含

1. `trade.ts` 所在自然日（按 `ctx.tz`）的全部交易；
2. `[trade.ts - 24h, trade.ts)` 内**同 code** 的全部交易；
3. **不得**包含本笔交易自身。

违反 1 → `overtrade` 少算；违反 2 → `revenge_trade` 漏判；违反 3 → 即使有 `b.ts < trade.ts` 兜底，`trade_id` 相同也会被二次排除，但证据可能指向自己。

`recent` 只应包含 24 小时窗口，不要塞入全量历史：每条规则对它是线性扫描。

---

## 6. 冻结与变更流程

| 变更 | 是否升版本 | 说明 |
|---|---|---|
| 改守卫、触发条件、扣分、级别、evidence 模板 | **必须** 新建 `rules-v2.md` | 同一笔交易会得到不同分数，历史不可比 |
| 增删规则 | **必须** 升版本 | 同上 |
| 只改 `Context` 里的**默认阈值** | 不必 | `Review.thresholds` 已记录每次实际生效的值，历史记录自证 |
| 只改 `advice.py` 的措辞 | 不必 | 不影响分数 |
| 改 `metrics` 的键 | **必须** 升版本 | 下游按 key 取值，改键等于改接口 |
| 给 `Review` / `rule_audit` **新增**输出字段 | 不必 | 加字段不影响旧消费者；改键名或删字段等于改接口，必须升版本 |

升版本时：新建 `docs/rules-v2.md`（不要覆盖本文档），同步 `Context.ruleset_version` 与 `RULES` 注册表，并在 README 的规则表中标注差异。

---

## 7. 为什么没有 MACD / KDJ / RSI / 布林带

这是最常被问到的问题。答案是分层的，依据是可测量的，不是偏好。

### 7.1 判据

每想加一个指标，先问三个问题：

1. **它能用来核对一个已发生的事实，还是预测一个未发生的结果？** 前者可以进 `evidence`，后者不行——第 0 节第 4 条要求证据「必须含具体数字、禁形容词」，本质上是排除了预测型证据。
2. **它能抓住现有指标抓不到的纪律问题吗？** 抓不到就是冗余字段，只会增加调用方负担和测试面。
3. **算它需要多少历史？** 单时点快照能算的（位置、偏离、振幅）优先。

### 7.2 长周期均线：实测下来的取舍

| 周期 | 偏离中位数 | >8% 占比 | 与 MA20 相关性 | 结论 |
|---|---|---|---|---|
| MA5 | -0.09% | 0.8% | **0.67** | 不加：与 MA20 高度冗余，几乎不产生新信息 |
| MA20 | -0.15% | 6.5% | — | 已在用 |
| MA60 | +0.22% | 17.1% | 0.58 | 暂不加 |
| MA250 | +2.27% | **36.7%** | **0.44** | **已加**（2.1.3）：独立维度，能抓到 MA20 看不见的 13.6% |

样本：7 只 A 股，6574 个交易日，2022-01 至今。

**「周线、月线」在这个层面等于 MA5、MA20。** 周线收盘 ≈ 5 日均线，月线收盘 ≈ 20 日均线——已经在用了。真正不同的只有「周线 MACD / 月线 MACD」，那属于下一节。

### 7.3 MACD 这类指标的架构障碍

计算 MACD 需要 26 + 9 ≈ 35 根 K 线序列，而 `Trade.snapshot` 是**单时点的 6 个字段，不含任何历史序列**。要内置 MACD，只有两条路：

| 做法 | 后果 |
|---|---|
| 库自己抓行情、缓存序列 | 违背「不抓行情」的边界：要依赖数据源、处理复权、停牌、补数据 |
| 要求调用方传 35 天 K 线 | `Snapshot` 从「单笔自包含」变成「带一段历史」，schema 语义崩溃 |

更根本的是第 7.1 节第 1 条：**MACD 是择时信号，不是可核对的事实。** `DIF = 1.23` 是事实，但规则一旦写成「死叉所以不该买」，推出的就是预测。那会让这个项目从「纪律监督」滑向「策略评判」——后者它明确说过不做。

### 7.4 什么情况下该加

**当它是你自己写下的纪律，而不是库替你做的判断时。**

如果你的规则是「MACD 死叉后不买入」，那么正确做法是：

1. 调用方在快照里传入 `macd_hist`（自己算，库不碰行情）；
2. 加一条规则检查「本笔买入是否发生在你自己声明的禁买条件下」。

这时候 MACD 不是在预测，而是在**核对你写下的承诺**——完全符合项目定位。

这也是本项目加指标的唯一入口：**先有你的承诺，再有检查它的规则。**

---

## 8. 变更记录

| 日期 | 变更 | 是否升版本 |
|---|---|---|
| 初版 | 8 条规则 | v1 |
| 发布前修订 | `revenge_trade` 窗口按方向分化（卖出后买回 24h / 买入后卖出 2h）。原因：A 股 T+1 下 buy→sell 的最小间隔就是隔夜，统一 24h 窗口会把「尾盘买、次日冲高卖」全部误判成反手 | 仍为 v1 |
| 发布前修订 | `chase_high` 拆为 `chase_day_surge` + `far_above_ma20`，新增 `far_above_year_line` | 仍为 v1 |
| 发布前修订 | 新增分类预算（`Context.category_budget`）与 `Review.raw_penalty` / `category_penalty`；`score` 改为按类别封顶后计算 | 仍为 v1 |
| 发布后 | 新增 `Review.rule_audit`：全部规则按注册顺序记录 hit/pass，命中项带 `actual/limit/evidence`（当时 pass 项不带读数） | 不升版本 |
| 发布后 | `rule_audit` 的 pass 项也带 `actual/limit`（规则新增 `Reading` 返回值），双条件规则附 `measured`；不适用/缺数据时为 `null`。分数与命中完全不变 | 不升版本 |
| 发布后 | 新增 `Review.audit_summary`（派生属性）：一行确定性摘要随工具返回喂给模型，防止把通过项误读成命中；`rule_audit` 全量照给 | 不升版本 |
| 发布后 | 新增 `Review.policy_hash`（策略指纹）与 `trade_discipline.policy`；分数与命中不变 | 不升版本 |
| 发布后 | 新增 `rules.DIRECTION` 与 `trade_discipline.near_miss.proximity`（通过项接近度，只读分析量）；分数与命中不变 | 不升版本 |

两次修订都发生在**发布之前**，不存在任何已产生的历史分数，因此没有升到 v2——第 6 节的升版本要求服务于「保证历史分数可比」，而当时没有历史可比。发布之后任何同类改动都必须升 v2。

