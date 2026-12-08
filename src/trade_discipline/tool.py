"""把评分卡包装成 agent 可调用的工具。

任何支持 function calling 的框架，接入只需要两步：

    from trade_discipline.tool import TOOL_SCHEMA, run_tool

    TOOL_SCHEMA                      # 塞进 tools=[...]
    run_tool(arguments)              # 模型返回的 arguments 原样传进去

`run_tool` 永不抛异常：参数错误、时区缺失、成交价越界都返回
`{"ok": False, "error": ...}`，让模型能读懂并自我纠正，而不是让整个对话崩掉。

参数是**扁平**的：Trade 字段和 Snapshot 字段写在同一个对象里，`context` 单独一层。
扁平对模型更友好——让它填嵌套 JSON 的失败率明显更高。
"""

import json
import re
from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from trade_discipline.engine import evaluate
from trade_discipline.schema import Context, Review, Snapshot, Trade

SNAPSHOT_KEYS = set(Snapshot.model_fields)

TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "check_trade_discipline",
        "description": (
            "对一笔已发生的买卖做交易纪律评分（0-100），返回命中的违规项、具体证据和改进建议。"
            "当用户提到自己买入或卖出了某只股票、或要求复盘某笔交易时调用。"
            "评分完全由固定规则算出，不要自己估算分数，必须以本工具返回为准。"
            "行情快照必须取自下单当时；盘后复述历史交易时，用成交日的收盘数据即可。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "ts": {
                    "type": "string",
                    "description": "成交时间，ISO 8601 且必须带时区，如 2026-03-02T10:15:00+08:00",
                },
                "code": {"type": "string", "description": "6 位股票代码"},
                "side": {"type": "string", "enum": ["buy", "sell"], "description": "买入或卖出"},
                "price": {"type": "number", "description": "成交价"},
                "qty": {"type": "integer", "description": "成交数量（股），默认 100"},
                "reason": {"type": "string", "description": "用户当时的下单理由，尽量用原话"},
                "hold_days": {"type": "integer", "description": "持有天数，卖出时填"},
                "pnl_pct": {"type": "number", "description": "本笔盈亏百分比，卖出时填，如 -6.5"},
                "position_pct_after": {
                    "type": "number",
                    "description": "成交后该股占总仓位的百分比，如 30",
                },
                "day_change": {
                    "type": "number",
                    "description": "成交当日涨跌幅 %（必填），如 6.8；用当日收盘与昨收计算，或取行情源现成字段",
                },
                "ma20_dev": {"type": "number", "description": "收盘价距 20 日均线偏离 %"},
                "ma250_dev": {"type": "number", "description": "收盘价距 250 日均线（年线）偏离 %"},
                "day_high": {"type": "number", "description": "当日最高价"},
                "day_low": {"type": "number", "description": "当日最低价"},
                "captured_at": {
                    "type": "string",
                    "description": "行情快照抓取时刻（ISO 8601 带时区）。不填则用 ts",
                },
                "suspended": {"type": "boolean", "description": "当日是否停牌/一字板"},
                "context": {
                    "type": "object",
                    "description": "可选的纪律配置，如 max_single_pct、max_daily_trades、tz",
                },
            },
            "required": ["ts", "code", "side", "price", "day_change", "day_high", "day_low"],
        },
    },
}


def _split(payload: dict[str, Any]) -> tuple[dict, dict, dict]:
    """扁平参数拆成 (Trade 字段, Snapshot 字段, Context 字段)。"""
    data = dict(payload)
    ctx = data.pop("context", None) or {}

    snap: dict[str, Any] = {}
    explicit = data.pop("snapshot", None)
    if isinstance(explicit, dict):
        snap.update(explicit)
    for key in [k for k in data if k in SNAPSHOT_KEYS]:
        snap[key] = data.pop(key)

    return data, snap, ctx


def run_tool(arguments: str | dict[str, Any]) -> dict[str, Any]:
    """执行一次评分。**永不抛异常**：失败也返回结构化结果，供模型自我修正。"""
    if isinstance(arguments, str):
        try:
            payload = json.loads(arguments)
        except json.JSONDecodeError as exc:
            return {
                "ok": False,
                "error": f"参数不是合法的 JSON：{exc}",
                "hint": "传一个 JSON 对象，字段见工具 schema",
            }
    elif isinstance(arguments, Mapping):
        payload = dict(arguments)
    else:
        return {
            "ok": False,
            "error": f"参数必须是 JSON 字符串或对象，收到 {type(arguments).__name__}",
            "hint": "把模型返回的 arguments 原样传进来即可",
        }

    if not isinstance(payload, dict):
        return {
            "ok": False,
            "error": f"参数需要是对象，收到 {type(payload).__name__}",
            "hint": "顶层必须是 {...}，不是数组或标量",
        }

    trade_raw, snap_raw, ctx_raw = _split(payload)
    # schema 里对模型承诺过 qty 默认 100，这里必须兑现，否则模型省掉就报错
    trade_raw.setdefault("qty", 100)
    # captured_at 缺省时取 ts；记下这件事，好把报错里的字段名映射回 ts
    from_ts = "captured_at" not in snap_raw
    snap_raw.setdefault("captured_at", trade_raw.get("ts"))

    try:
        trade = Trade(
            **trade_raw,
            snapshot=Snapshot(**snap_raw),
        )
        ctx = Context(**ctx_raw)
    except ValidationError as exc:
        parts = []
        for e in exc.errors()[:3]:
            loc = ".".join(str(x) for x in e["loc"])
            if from_ts and loc == "captured_at":
                loc = "ts"
            msg = re.sub(r"^Value error, ", "", e["msg"])
            parts.append(f"{loc}: {msg}" if loc else msg)
        return {
            "ok": False,
            "error": f"参数不合法 —— {'; '.join(parts)}",
            "hint": (
                "常见原因：ts 缺时区（要写 +08:00）、缺 day_change（当日涨跌幅 %）、"
                "成交价不在 day_high/day_low 区间内（说明快照与成交不是同一时点）、代码不是 6 位数字"
            ),
        }

    review: Review = evaluate(trade, ctx)
    result = review.model_dump(mode="json")
    result.update(
        {
            "ok": True,
            "markdown": review.to_markdown(),
            "prompt_text": review.to_prompt_text(),
            # 模型复述用的一行摘要；rule_audit 全量照给，落库/统计用
            "audit_summary": review.audit_summary,
        }
    )
    return result


__all__ = ["TOOL_SCHEMA", "run_tool"]
