﻿# 为什么不让 LLM 判断情绪

本文不是观点文。第一部分是**本机实测**，第二部分是一个**你可以自己跑**的实验。

测量环境：Python 3.13.1 / pydantic 2.9.0 / Windows，`examples/` 下三个样例。

---

## 一、实测：规则判定是纯函数

同一笔交易、同一份 `Context`，连续调用 10,000 次，对 `to_prompt_text()` 的输出取 SHA-256：

| 样例 | 分值 | 唯一结果数 | 吞吐 |
|---|---|---|---|
| `chase_high`（追涨） | 65 | **1** | 49,835 次/秒 |
| `panic_sell`（恐慌） | 75 | **1** | 57,918 次/秒 |
| `disciplined`（合规） | 100 | **1** | 83,121 次/秒 |

10,000 次调用、3 笔交易，共 30,000 次，产生 **3 种输出**——每种输入对应一种。

这不是"我们很小心所以没出偏差"，而是结构性的：`evaluate()` 里没有随机源、没有 I/O、没有时间依赖。它拿到的浮点已经过 `ROUND_HALF_UP` 规范化，`datetime` 必须带时区，"当日"的归属由 `ctx.tz` 固定。**同一份输入不可能产生第二份输出。**

LLM 做不到这一点，原因不在能力，在机制：采样。即使 `temperature=0`，不同批次、不同模型版本、不同的上下文长度也会让输出漂移；而浮动温度下，同一个 prompt 得到不同结论是设计目标，不是缺陷。

> 对复盘工具的致命之处在于：如果你的评分会漂，就没法做**趋势对比**——上个月 65 分、这个月 72 分，你无法判断是行为变好了，还是模型这次心情好。

---

## 二、实测：喂给模型的是结论，不是流水

| 样例 | `to_prompt_text()` | 原始 Trade JSON | 压缩比 |
|---|---|---|---|
| `chase_high` | 259 字符 | 375 字符 | 1.4× |
| `panic_sell` | 222 字符 | 369 字符 | 1.7× |
| `disciplined` | 139 字符 | 393 字符 | 2.8× |

**先说实话：压缩比只有 1.5–2.8 倍，不算惊艳。** 单笔交易的原始流水本来就不长，省下的这点 token 单独看没有说服力。

真正的差别在内容结构：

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

这段文本里**每一个数字都是算好的**，模型的任务只剩"把它讲成人话"。而喂原始流水时，模型必须先自己判定——那一步才是不可复现的源头。

一句话：省 token 是副产品，**把判定从模型手里拿走**才是目的。

---

## 三、你可以自己验证：LLM 判定的方差

上面讲的是机制，机制要靠数据支撑。下面这个实验大约 5 分钟，需要你自己有 API key。

### 实验脚本

存为 `examples/llm_variance.py`，**不进依赖**（`openai` 只在你自己环境里装）。

```python
"""同一笔交易，同一个 prompt，问 N 次，看结论会不会漂。"""

import json
import os
import sys
from collections import Counter
from pathlib import Path

from openai import OpenAI

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from trade_discipline import Context, Trade, evaluate  # noqa: E402

N = 20
TEMPERATURE = 1.0
MODEL = os.environ.get("MODEL", "gpt-4o-mini")

payload = json.loads(Path("examples/chase_high.json").read_text(encoding="utf-8-sig"))
trade = Trade.model_validate(payload["trade"])
review = evaluate(trade, Context())

client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])

SYSTEM = (
    "你是交易复盘助手。只根据给定数据解释，不预测涨跌，不给买卖指令。"
    "最终必须只输出一行 JSON：{\"score\": <0-100 的整数>, \"verdict\": \"ok|risky|violation\"}"
)

results = []
for i in range(N):
    resp = client.chat.completions.create(
        model=MODEL,
        temperature=TEMPERATURE,
        messages=[
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": f"{review.to_prompt_text()}\n\n请给出你的评分。"},
        ],
    )
    text = resp.choices[0].message.content.strip()
    try:
        results.append(json.loads(text))
    except json.JSONDecodeError:
        print(f"[{i}] 输出不是合法 JSON，已跳过：{text[:60]}")
        print("    ^ 这本身也是一条发现：连输出格式都不能稳定保证")

scores = Counter(r["score"] for r in results)
verdicts = Counter(r["verdict"] for r in results)

print(f"\n模型 {MODEL}  temperature={TEMPERATURE}  N={len(results)}")
print(f"确定性基准：score=65  verdict=risky")
print(f"不同分值：{len(scores)} 种 -> {dict(sorted(scores.items()))}")
print(f"不同定级：{len(verdicts)} 种 -> {dict(verdicts)}")
print(f"偏离基准的次数：{sum(1 for r in results if r['score'] != 65)}/{len(results)}")
```

### 结果记录

跑完把输出填进这张表。**如果结果与本文预期相反，也照实写进来**——这份文档的价值在方法，不在结论。

| 模型 | temperature | N | 不同分值 | 偏离基准次数 |
|---|---|---|---|---|
| （待填） | 1.0 | 20 | | |
| （待填） | 0.0 | 20 | | |

预期看到的现象（**未经本文验证，需要你实测确认**）：

- `temperature=1.0` 时出现多个不同分值，可能跨越多条定级边界；
- `temperature=0.0` 时方差显著收窄，但不同模型版本之间仍会漂；
- 偶尔出现不符合 JSON 格式的输出，需要额外写重试逻辑。

---

## 四、LLM 在这套架构里该干什么

把判定拿走后，LLM 的位置反而清楚了：**它负责把已经确定的事实讲成人能接受的话**。

喂给模型的 prompt 有三条硬约束：

1. 只能引用给定数据，不得新增事实；
2. 不得预测涨跌；
3. 不得给出买入/卖出指令，改为「按你的规则，下一步应……」。

同一个 `Review` 的两种消费方式：

| 场景 | 消费者 | 产出 |
|---|---|---|
| CI / 告警 / 趋势图 | 程序 | `review.score`、`review.verdict`、退出码 |
| 复盘日记 / 聊天 | LLM | 一段解释，基于 `to_prompt_text()` |

这两条链路共享同一份**已经算好的**事实。模型换了、挂了、涨价了，评分卡一个字都不会变。

---

## 五、这个结论的边界

规则引擎不是万能的，下面这些事它做不了，也不该假装能做：

| 做不了 | 为什么 | 该谁做 |
|---|---|---|
| "我最近三个月是不是越来越急躁" | 单笔判定看不到跨时间的模式 | LLM 读一批 `Review` 后的总结 |
| "这笔亏损的主因是板块还是个股" | 输入里没有板块和指数数据 | 需要行情数据，超出本项目边界 |
| "我的规则本身合不合理" | 本库判定"你是否执行了自己的规则"，不判定规则对不对 | 人 |

也就是说：**越靠近「事实与一致性」的部分越该用规则，越靠近「叙述与模式」的部分越该用 LLM。**

本库只做左边那一半。这也是它敢承诺"同一笔交易永远同一分"的原因——它压根没打算做右边那一半。

---

## 附：可复现性由哪些断言守着

上面所有"确定性"的说法，都有对应的测试兜底：

| 断言 | 位置 |
|---|---|
| 同一输入两次，`to_prompt_text()` 输出字节相同 | `tests/test_engine.py::test_review_is_deterministic` |
| 每条 `evidence` 必须含数字 | `tests/test_engine.py::test_every_evidence_has_number` |
| `score` 恒在 0~100 | `tests/test_engine.py::test_score_always_in_range` |
| 浮点舍入同量级同方向 | `tests/test_schema.py::test_rounding_consistent_across_magnitudes` |
| 快照与成交必须同一时点（成交价落在振幅内） | `tests/test_schema.py::test_price_outside_range_rejected` |

没有这些断言，"可复现"就只是一句宣传语。
