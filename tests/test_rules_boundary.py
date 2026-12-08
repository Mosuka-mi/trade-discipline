"""8 条规则的边界测试。

每张表对应 `docs/rules-v1.md` 里的边界值表，逐行抄过来即可。
一条规则一个函数、一张表，而不是四十个函数——
`pytest -v` 的输出就是文档。
"""

from __future__ import annotations

import re
from datetime import datetime

import pytest

from trade_discipline.rules import (
    chase_day_surge,
    chase_top,
    far_above_ma20,
    far_above_year_line,
    late_stop_loss,
    no_reason,
    over_position,
    overtrade,
    panic_sell,
    revenge_trade,
)

from conftest import TZ, BASE_TS, make_brief, make_context, make_trade

# id / expect / ctx / contains / excludes 是表的保留键，其余全部透传给 make_trade
RESERVED = frozenset({"id", "expect", "ctx", "contains", "excludes"})


def _check(rule, case) -> None:
    trade_kw = {k: v for k, v in case.items() if k not in RESERVED}
    hit = rule(make_trade(**trade_kw), make_context(**case.get("ctx", {})))

    assert (hit.penalty if hit else None) == case["expect"]
    if hit is None:
        return

    assert hit.rule == rule.__name__
    assert hit.advice
    assert hit.actual is not None and hit.limit is not None
    assert hit.subjects
    assert re.search(r"\d", hit.evidence), f"{hit.rule} 的 evidence 没有数字"
    for token in case.get("contains", ()):
        assert token in hit.evidence
    for token in case.get("excludes", ()):
        assert token not in hit.evidence


# ------------------------------------------------------------ chase_day_surge
CHASE_DAY_SURGE = [
    dict(id="hit", day_change=6.8, expect=10, contains=["当日涨幅 6.8%", "5.0% 阈值"]),
    dict(id="boundary_at", day_change=5.0, expect=None),
    dict(id="boundary_over", day_change=5.01, expect=10),
    dict(id="boundary_under", day_change=4.99, expect=None),
    dict(id="not_affected_by_ma20", day_change=3.0, ma20_dev=9.2, expect=None),
    dict(id="wrong_side", side="sell", day_change=6.8, expect=None),
    dict(id="suspended", day_change=6.8, suspended=True, expect=None),
]


@pytest.mark.parametrize("case", CHASE_DAY_SURGE, ids=[c["id"] for c in CHASE_DAY_SURGE])
def test_chase_day_surge(case):
    _check(chase_day_surge, case)


# --------------------------------------------------------------- far_above_ma20
FAR_ABOVE_MA20 = [
    dict(id="hit", ma20_dev=9.2, expect=10, contains=["距 MA20 +9.2%", "8.0% 阈值"]),
    dict(id="boundary_at", ma20_dev=8.0, expect=None),
    dict(id="boundary_over", ma20_dev=8.01, expect=10),
    dict(id="boundary_under", ma20_dev=7.99, expect=None),
    dict(id="none", day_change=3.0, ma20_dev=None, expect=None),
    dict(id="not_affected_by_day_change", day_change=6.8, expect=None),
    dict(id="wrong_side", side="sell", ma20_dev=9.2, expect=None),
    dict(id="suspended", ma20_dev=9.2, suspended=True, expect=None),
]


@pytest.mark.parametrize("case", FAR_ABOVE_MA20, ids=[c["id"] for c in FAR_ABOVE_MA20])
def test_far_above_ma20(case):
    _check(far_above_ma20, case)


# ---------------------------------------------------------- far_above_year_line
FAR_ABOVE_YEAR_LINE = [
    dict(id="hit", ma250_dev=34.2, expect=10, contains=["距年线 +34.2%", "30.0% 阈值"]),
    dict(id="boundary_at", ma250_dev=30.0, expect=None),
    dict(id="boundary_over", ma250_dev=30.01, expect=10),
    dict(id="ma20_threshold_not_reused", ma250_dev=9.0, expect=None),
    dict(id="none", ma250_dev=None, expect=None),
    dict(id="wrong_side", side="sell", ma250_dev=34.2, expect=None),
    dict(id="suspended", ma250_dev=34.2, suspended=True, expect=None),
]


@pytest.mark.parametrize(
    "case", FAR_ABOVE_YEAR_LINE, ids=[c["id"] for c in FAR_ABOVE_YEAR_LINE]
)
def test_far_above_year_line(case):
    _check(far_above_year_line, case)


# ------------------------------------------------------------------ panic_sell
PANIC_SELL = [
    dict(id="boundary_at", side="sell", day_change=-4.0, hold_days=1, expect=None),
    dict(id="boundary_over", side="sell", day_change=-4.01, hold_days=1, expect=20),
    dict(id="boundary_under", side="sell", day_change=-3.99, hold_days=1, expect=None),
    dict(
        id="hit",
        side="sell",
        day_change=-5.2,
        hold_days=2,
        expect=20,
        contains=["跌幅 5.2%", "仅持有 2 天"],
    ),
    dict(id="hold_at", side="sell", day_change=-5.2, hold_days=3, expect=None),
    dict(id="hold_zero", side="sell", day_change=-5.2, hold_days=0, expect=20),
    dict(id="hold_none", side="sell", day_change=-5.2, expect=None),
    dict(id="wrong_side", side="buy", day_change=-5.2, hold_days=1, expect=None),
]


@pytest.mark.parametrize("case", PANIC_SELL, ids=[c["id"] for c in PANIC_SELL])
def test_panic_sell(case):
    _check(panic_sell, case)


# -------------------------------------------------------------------- chase_top
CHASE_TOP = [
    dict(id="hit", price=10.46, expect=15, contains=["96%"]),
    dict(id="just_over", price=10.41, expect=15, contains=["91%"]),
    # 10.40 → (10.4-9.5)/1.0 = 0.9000000000000004，round 后 0.9，不该命中
    dict(id="boundary", price=10.40, expect=None),
    dict(id="flat_range", price=10.0, day_high=10.0, day_low=10.0, expect=None),
    dict(id="wrong_side", side="sell", price=10.46, expect=None),
]


@pytest.mark.parametrize("case", CHASE_TOP, ids=[c["id"] for c in CHASE_TOP])
def test_chase_top(case):
    _check(chase_top, case)


# --------------------------------------------------------------- over_position
OVER_POSITION = [
    dict(id="at", position_pct_after=20.0, expect=None),
    dict(id="over", position_pct_after=20.01, expect=25, contains=["20.01%", "20.0%"]),
    dict(id="full", position_pct_after=100.0, expect=25),
    dict(id="none", expect=None),
]


@pytest.mark.parametrize("case", OVER_POSITION, ids=[c["id"] for c in OVER_POSITION])
def test_over_position(case):
    _check(over_position, case)


# -------------------------------------------------------------- late_stop_loss
LATE_STOP_LOSS = [
    dict(id="pnl_at", side="sell", pnl_pct=-8.0, hold_days=6, expect=None),
    dict(
        id="pnl_over",
        side="sell",
        pnl_pct=-8.01,
        hold_days=6,
        expect=20,
        contains=["亏损 8.01%"],
    ),
    dict(id="hold_at", side="sell", pnl_pct=-9.0, hold_days=5, expect=None),
    dict(id="hit", side="sell", pnl_pct=-9.0, hold_days=6, expect=20),
    # v1 已知盲区：3 天亏 20% 不命中，这条规则抓的是「拖延」不是全部止损违规
    dict(id="blind_spot", side="sell", pnl_pct=-20.0, hold_days=3, expect=None),
    dict(id="pnl_none", side="sell", hold_days=6, expect=None),
    dict(id="wrong_side", side="buy", pnl_pct=-9.0, hold_days=6, expect=None),
]


@pytest.mark.parametrize("case", LATE_STOP_LOSS, ids=[c["id"] for c in LATE_STOP_LOSS])
def test_late_stop_loss(case):
    _check(late_stop_loss, case)


# --------------------------------------------------------------- revenge_trade
REVENGE_TRADE = [
    dict(
        id="window_at",
        ctx={"recent": [make_brief(hours_ago=24.0, side="sell")]},
        expect=25,
    ),
    dict(
        id="window_over",
        ctx={"recent": [make_brief(hours_ago=24.1, side="sell")]},
        expect=None,
    ),
    dict(
        id="window_in",
        ctx={"recent": [make_brief(hours_ago=23.9, side="sell")]},
        expect=25,
    ),
    dict(id="same_side", ctx={"recent": [make_brief(hours_ago=1.0, side="buy")]}, expect=None),
    dict(
        id="other_code",
        ctx={"recent": [make_brief(hours_ago=1.0, side="sell", code="000001")]},
        expect=None,
    ),
    dict(id="same_ts", ctx={"recent": [make_brief(ts=BASE_TS, side="sell")]}, expect=None),
    dict(id="empty", ctx={"recent": []}, expect=None),
    dict(
        id="nearest",
        ctx={
            "recent": [
                make_brief(hours_ago=20.0, side="sell"),
                make_brief(hours_ago=1.0, side="sell"),
                make_brief(hours_ago=5.0, side="sell"),
            ]
        },
        expect=25,
        contains=["03-02 09:00", "1.0 小时"],
    ),
    # 买入后又卖出：窗口只有 2 小时（买入后反悔），不是 24 小时
    dict(id="flip_at", side="sell", ctx={"recent": [make_brief(hours_ago=2.0, side="buy")]}, expect=25),
    dict(id="flip_within", side="sell", ctx={"recent": [make_brief(hours_ago=1.9, side="buy")]}, expect=25),
    dict(id="flip_over", side="sell", ctx={"recent": [make_brief(hours_ago=2.1, side="buy")]}, expect=None),
    # 回归：A 股 T+1 下「尾盘买、次日冲高卖」是常规短线，不该判反手
    dict(id="t1_next_day_19h", side="sell", ctx={"recent": [make_brief(hours_ago=19.0, side="buy")]}, expect=None),
]


@pytest.mark.parametrize("case", REVENGE_TRADE, ids=[c["id"] for c in REVENGE_TRADE])
def test_revenge_trade(case):
    _check(revenge_trade, case)


# ------------------------------------------------------------------ overtrade
OVERTRADE = [
    dict(id="one_today", ctx={"recent": [make_brief(hours_ago=1.0)]}, expect=None),
    dict(
        id="two_today",
        ctx={"recent": [make_brief(hours_ago=1.0), make_brief(hours_ago=2.0)]},
        expect=10,
        contains=["当日第 3 笔"],
    ),
    dict(
        id="three_today",
        ctx={
            "recent": [
                make_brief(hours_ago=1.0),
                make_brief(hours_ago=2.0),
                make_brief(hours_ago=3.0),
            ]
        },
        expect=10,
    ),
    dict(
        id="cross_day",
        ts=datetime(2026, 3, 2, 0, 1, tzinfo=TZ),
        ctx={"recent": [make_brief(ts=datetime(2026, 3, 1, 23, 59, tzinfo=TZ))]},
        expect=None,
    ),
    dict(id="empty", ctx={"recent": []}, expect=None),
]


@pytest.mark.parametrize("case", OVERTRADE, ids=[c["id"] for c in OVERTRADE])
def test_overtrade(case):
    _check(overtrade, case)


# ------------------------------------------------------------------ no_reason
NO_REASON = [
    dict(id="none", expect=5, contains=["0 字"]),
    dict(id="spaces", reason="        ", expect=5, contains=["0 字"]),
    dict(id="two_chars", reason="看好", expect=5),
    dict(id="seven", reason="一二三四五六七", expect=5),
    dict(id="eight", reason="一二三四五六七八", expect=None),
    dict(id="long", reason="跌破 MA20 且量能萎缩，按计划减半仓", expect=None),
]


@pytest.mark.parametrize("case", NO_REASON, ids=[c["id"] for c in NO_REASON])
def test_no_reason(case):
    _check(no_reason, case)
