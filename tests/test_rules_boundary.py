"""8 条规则的边界测试。

每张表对应 `docs/rules-v1.md` 里的边界值表，逐行抄过来即可。
一条规则一个函数、一张表，而不是四十个函数——
`pytest -v` 的输出就是文档。

未命中的用例要写 `actual`：规则读到了几就填几，规则不适用填 None。
"""

from __future__ import annotations

import re
from datetime import datetime

import pytest

from trade_discipline.rules import (
    RULES,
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
from trade_discipline.schema import Context, Hit, Reading, Side

from conftest import TZ, BASE_TS, make_brief, make_context, make_trade

# id / expect / ctx / actual / measured / contains / excludes 是表的保留键，
# 其余全部透传给 make_trade
RESERVED = frozenset({"id", "expect", "ctx", "actual", "measured", "contains", "excludes"})


def _check(rule, case) -> None:
    trade_kw = {k: v for k, v in case.items() if k not in RESERVED}
    ctx = make_context(**case.get("ctx", {}))
    trade = make_trade(**trade_kw)
    outcome = rule(trade, ctx)
    hit = outcome if isinstance(outcome, Hit) else None

    assert (hit.penalty if hit else None) == case["expect"]
    if outcome is not None:
        assert outcome.subjects == SUBJECTS[rule]

    if hit is None:
        # 不写就测不到通过项——「差多少才命中」正是靠这些用例守着的
        assert "actual" in case, f"{rule.__name__}/{case['id']} 未命中却没写 actual"
        if case["actual"] is None:
            assert outcome is None
            return
        assert isinstance(outcome, Reading)
        assert outcome.actual == pytest.approx(case["actual"])
        assert outcome.measured == case.get("measured", {})
        _assert_on_safe_side(rule, trade, ctx, outcome)
        return

    assert hit.rule == rule.__name__
    assert hit.advice
    assert hit.actual is not None and hit.limit is not None
    assert re.search(r"\d", hit.evidence), f"{hit.rule} 的 evidence 没有数字"
    for token in case.get("contains", ()):
        assert token in hit.evidence
    for token in case.get("excludes", ()):
        assert token not in hit.evidence


def _limit_field(rule, trade) -> str:
    """规则比较的是 Context 里的哪个阈值。"""
    if rule is revenge_trade:
        # 窗口按本笔方向二选一：卖出后买回 24 小时，买入后卖出 2 小时
        return (
            "revenge_flip_window_hours"
            if trade.side is Side.sell
            else "revenge_rebuy_window_hours"
        )
    return LIMIT_FIELD[rule]


def _assert_on_safe_side(rule, trade, ctx: Context, reading: Reading) -> None:
    """通过项的读数必须落在不命中的一侧，否则「离阈值多近」会算反。"""
    limit = ctx.threshold_snapshot()[_limit_field(rule, trade)]
    assert reading.limit == limit
    if rule in ABOVE:
        assert reading.actual <= limit
    elif rule in WITHIN:
        assert reading.actual >= limit
    elif reading.actual > limit:
        # 双条件规则：跌幅/亏损已越线却通过，只能是持有天数这一维把命中拦下的
        assert BLOCKED_BY_HOLD[rule](reading, ctx)


def _subjects(outcome) -> list[str]:
    return [] if outcome is None else outcome.subjects


# ------------------------------------------------------------ chase_day_surge
CHASE_DAY_SURGE = [
    dict(id="hit", day_change=6.8, expect=10, contains=["当日涨幅 6.8%", "5.0% 阈值"]),
    dict(id="boundary_at", day_change=5.0, expect=None, actual=5.0),
    dict(id="boundary_over", day_change=5.01, expect=10),
    dict(id="boundary_under", day_change=4.99, expect=None, actual=4.99),
    # 当日下跌时买入：读数是负的涨幅，不截成 0
    dict(id="down_day", day_change=-3.2, expect=None, actual=-3.2),
    dict(id="not_affected_by_ma20", day_change=3.0, ma20_dev=9.2, expect=None, actual=3.0),
    dict(id="wrong_side", side="sell", day_change=6.8, expect=None, actual=None),
    dict(id="suspended", day_change=6.8, suspended=True, expect=None, actual=None),
]


@pytest.mark.parametrize("case", CHASE_DAY_SURGE, ids=[c["id"] for c in CHASE_DAY_SURGE])
def test_chase_day_surge(case):
    _check(chase_day_surge, case)


# --------------------------------------------------------------- far_above_ma20
FAR_ABOVE_MA20 = [
    dict(id="hit", ma20_dev=9.2, expect=10, contains=["距 MA20 +9.2%", "8.0% 阈值"]),
    dict(id="boundary_at", ma20_dev=8.0, expect=None, actual=8.0),
    dict(id="boundary_over", ma20_dev=8.01, expect=10),
    dict(id="boundary_under", ma20_dev=7.99, expect=None, actual=7.99),
    # 跌破均线：读数是负的偏离
    dict(id="below", ma20_dev=-4.5, expect=None, actual=-4.5),
    dict(id="none", day_change=3.0, ma20_dev=None, expect=None, actual=None),
    dict(id="not_affected_by_day_change", day_change=6.8, expect=None, actual=None),
    dict(id="wrong_side", side="sell", ma20_dev=9.2, expect=None, actual=None),
    dict(id="suspended", ma20_dev=9.2, suspended=True, expect=None, actual=None),
]


@pytest.mark.parametrize("case", FAR_ABOVE_MA20, ids=[c["id"] for c in FAR_ABOVE_MA20])
def test_far_above_ma20(case):
    _check(far_above_ma20, case)


# ---------------------------------------------------------- far_above_year_line
FAR_ABOVE_YEAR_LINE = [
    dict(id="hit", ma250_dev=34.2, expect=10, contains=["距年线 +34.2%", "30.0% 阈值"]),
    dict(id="boundary_at", ma250_dev=30.0, expect=None, actual=30.0),
    dict(id="boundary_over", ma250_dev=30.01, expect=10),
    dict(id="ma20_threshold_not_reused", ma250_dev=9.0, expect=None, actual=9.0),
    dict(id="none", ma250_dev=None, expect=None, actual=None),
    dict(id="wrong_side", side="sell", ma250_dev=34.2, expect=None, actual=None),
    dict(id="suspended", ma250_dev=34.2, suspended=True, expect=None, actual=None),
]


@pytest.mark.parametrize(
    "case", FAR_ABOVE_YEAR_LINE, ids=[c["id"] for c in FAR_ABOVE_YEAR_LINE]
)
def test_far_above_year_line(case):
    _check(far_above_year_line, case)


# ------------------------------------------------------------------ panic_sell
PANIC_SELL = [
    # 看两个值的规则：actual 是跌幅，measured 里另有持有天数
    dict(
        id="boundary_at",
        side="sell",
        day_change=-4.0,
        hold_days=1,
        expect=None,
        actual=4.0,
        measured={"drop_pct": 4.0, "hold_days": 1.0},
    ),
    dict(id="boundary_over", side="sell", day_change=-4.01, hold_days=1, expect=20),
    dict(
        id="boundary_under",
        side="sell",
        day_change=-3.99,
        hold_days=1,
        expect=None,
        actual=3.99,
        measured={"drop_pct": 3.99, "hold_days": 1.0},
    ),
    dict(
        id="hit",
        side="sell",
        day_change=-5.2,
        hold_days=2,
        expect=20,
        contains=["跌幅 5.2%", "仅持有 2 天"],
    ),
    # 跌幅越线、持有够久：通过是对的，读数上要能看出是持有天数拦下的
    dict(
        id="hold_at",
        side="sell",
        day_change=-5.2,
        hold_days=3,
        expect=None,
        actual=5.2,
        measured={"drop_pct": 5.2, "hold_days": 3.0},
    ),
    dict(id="hold_zero", side="sell", day_change=-5.2, hold_days=0, expect=20),
    dict(id="hold_none", side="sell", day_change=-5.2, expect=None, actual=None),
    # 当日上涨：读数是负的跌幅。取绝对值会把这次卖出记成大跌
    dict(
        id="up_day",
        side="sell",
        day_change=3.0,
        hold_days=1,
        expect=None,
        actual=-3.0,
        measured={"drop_pct": -3.0, "hold_days": 1.0},
    ),
    dict(id="wrong_side", side="buy", day_change=-5.2, hold_days=1, expect=None, actual=None),
]


@pytest.mark.parametrize("case", PANIC_SELL, ids=[c["id"] for c in PANIC_SELL])
def test_panic_sell(case):
    _check(panic_sell, case)


# -------------------------------------------------------------------- chase_top
CHASE_TOP = [
    dict(id="hit", price=10.46, expect=15, contains=["96%"]),
    dict(id="just_over", price=10.41, expect=15, contains=["91%"]),
    # 10.40 → (10.4-9.5)/1.0 = 0.9000000000000004，round 后 0.9，不该命中
    dict(id="boundary", price=10.40, expect=None, actual=0.9),
    dict(id="mid_range", expect=None, actual=0.5),
    dict(id="at_low", price=9.5, expect=None, actual=0.0),
    dict(id="flat_range", price=10.0, day_high=10.0, day_low=10.0, expect=None, actual=None),
    dict(id="wrong_side", side="sell", price=10.46, expect=None, actual=None),
]


@pytest.mark.parametrize("case", CHASE_TOP, ids=[c["id"] for c in CHASE_TOP])
def test_chase_top(case):
    _check(chase_top, case)


# --------------------------------------------------------------- over_position
OVER_POSITION = [
    dict(id="at", position_pct_after=20.0, expect=None, actual=20.0),
    dict(id="over", position_pct_after=20.01, expect=25, contains=["20.01%", "20.0%"]),
    dict(id="full", position_pct_after=100.0, expect=25),
    dict(id="none", expect=None, actual=None),
]


@pytest.mark.parametrize("case", OVER_POSITION, ids=[c["id"] for c in OVER_POSITION])
def test_over_position(case):
    _check(over_position, case)


# -------------------------------------------------------------- late_stop_loss
LATE_STOP_LOSS = [
    dict(
        id="pnl_at",
        side="sell",
        pnl_pct=-8.0,
        hold_days=6,
        expect=None,
        actual=8.0,
        measured={"loss_pct": 8.0, "hold_days": 6.0},
    ),
    dict(
        id="pnl_over",
        side="sell",
        pnl_pct=-8.01,
        hold_days=6,
        expect=20,
        contains=["亏损 8.01%"],
    ),
    # 亏穿止损线、持有没超过下限：通过，读数上要能看出是持有天数拦下的
    dict(
        id="hold_at",
        side="sell",
        pnl_pct=-9.0,
        hold_days=5,
        expect=None,
        actual=9.0,
        measured={"loss_pct": 9.0, "hold_days": 5.0},
    ),
    dict(id="hit", side="sell", pnl_pct=-9.0, hold_days=6, expect=20),
    # v1 已知盲区：3 天亏 20% 不命中，这条规则抓的是「拖延」不是全部止损违规
    dict(
        id="blind_spot",
        side="sell",
        pnl_pct=-20.0,
        hold_days=3,
        expect=None,
        actual=20.0,
        measured={"loss_pct": 20.0, "hold_days": 3.0},
    ),
    # 盈利卖出：读数是负的亏损幅度
    dict(
        id="profit",
        side="sell",
        pnl_pct=5.0,
        hold_days=10,
        expect=None,
        actual=-5.0,
        measured={"loss_pct": -5.0, "hold_days": 10.0},
    ),
    dict(id="pnl_none", side="sell", hold_days=6, expect=None, actual=None),
    dict(id="hold_none", side="sell", pnl_pct=-9.0, expect=None, actual=None),
    dict(id="wrong_side", side="buy", pnl_pct=-9.0, hold_days=6, expect=None, actual=None),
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
        actual=24.1,
    ),
    dict(
        id="window_in",
        ctx={"recent": [make_brief(hours_ago=23.9, side="sell")]},
        expect=25,
    ),
    dict(
        id="same_side",
        ctx={"recent": [make_brief(hours_ago=1.0, side="buy")]},
        expect=None,
        actual=None,
    ),
    dict(
        id="other_code",
        ctx={"recent": [make_brief(hours_ago=1.0, side="sell", code="000001")]},
        expect=None,
        actual=None,
    ),
    dict(
        id="same_ts",
        ctx={"recent": [make_brief(ts=BASE_TS, side="sell")]},
        expect=None,
        actual=None,
    ),
    dict(id="empty", ctx={"recent": []}, expect=None, actual=None),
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
    # 窗口外有多笔反向操作：读数取最近的那一笔，与 recent 的排列顺序无关
    dict(
        id="window_over_nearest",
        ctx={
            "recent": [
                make_brief(hours_ago=40.0, side="sell"),
                make_brief(hours_ago=26.0, side="sell"),
                make_brief(hours_ago=30.0, side="buy"),
            ]
        },
        expect=None,
        actual=26.0,
    ),
    # 买入后又卖出：窗口只有 2 小时（买入后反悔），不是 24 小时
    dict(id="flip_at", side="sell", ctx={"recent": [make_brief(hours_ago=2.0, side="buy")]}, expect=25),
    dict(id="flip_within", side="sell", ctx={"recent": [make_brief(hours_ago=1.9, side="buy")]}, expect=25),
    dict(
        id="flip_over",
        side="sell",
        ctx={"recent": [make_brief(hours_ago=2.1, side="buy")]},
        expect=None,
        actual=2.1,
    ),
    # 回归：A 股 T+1 下「尾盘买、次日冲高卖」是常规短线，不该判反手
    dict(
        id="t1_next_day_19h",
        side="sell",
        ctx={"recent": [make_brief(hours_ago=19.0, side="buy")]},
        expect=None,
        actual=19.0,
    ),
]


@pytest.mark.parametrize("case", REVENGE_TRADE, ids=[c["id"] for c in REVENGE_TRADE])
def test_revenge_trade(case):
    _check(revenge_trade, case)


# ------------------------------------------------------------------ overtrade
OVERTRADE = [
    dict(id="one_today", ctx={"recent": [make_brief(hours_ago=1.0)]}, expect=None, actual=2.0),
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
        actual=1.0,
    ),
    dict(id="empty", ctx={"recent": []}, expect=None, actual=1.0),
    # 阈值可配：上限提到 4，当日第 4 笔不命中
    dict(
        id="under_custom_limit",
        ctx={
            "max_daily_trades": 4,
            "recent": [
                make_brief(hours_ago=1.0),
                make_brief(hours_ago=2.0),
                make_brief(hours_ago=3.0),
            ],
        },
        expect=None,
        actual=4.0,
    ),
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
    dict(id="eight", reason="一二三四五六七八", expect=None, actual=8.0),
    # strip 后再数：首尾空格不算字数
    dict(id="padded", reason="  一二三四五六七八  ", expect=None, actual=8.0),
    dict(id="long", reason="跌破 MA20 且量能萎缩，按计划减半仓", expect=None, actual=20.0),
    # 阈值可配：下限降到 4，4 个字不命中
    dict(id="at_custom_limit", reason="一二三四", ctx={"min_reason_chars": 4}, expect=None, actual=4.0),
]


@pytest.mark.parametrize("case", NO_REASON, ids=[c["id"] for c in NO_REASON])
def test_no_reason(case):
    _check(no_reason, case)


# ------------------------------------------------------------------ 性质断言
# 「离阈值多近」要按规则的命中方向判。新规则必须在这里登记，否则最后一条测试直接失败。

# 命中条件是 actual > limit 的规则
ABOVE = frozenset(
    {chase_day_surge, far_above_ma20, far_above_year_line, chase_top, over_position, overtrade}
)
# 命中条件是 actual 不低于下限才算通过：revenge_trade 的命中是 <=，no_reason 是 <
WITHIN = frozenset({revenge_trade, no_reason})
# 看两个值的规则：actual 越线时，必须是 measured 里的持有天数把命中拦下的
BLOCKED_BY_HOLD = {
    panic_sell: lambda reading, ctx: reading.measured["hold_days"] >= ctx.panic_max_hold_days,
    late_stop_loss: lambda reading, ctx: reading.measured["hold_days"] <= ctx.stop_loss_late_days,
}
# 规则比较的是 Context 里的哪个阈值；revenge_trade 按方向二选一，见 _limit_field
LIMIT_FIELD = {
    chase_day_surge: "chase_day_change_pct",
    far_above_ma20: "chase_ma20_dev_pct",
    far_above_year_line: "chase_ma250_dev_pct",
    panic_sell: "panic_day_change_pct",
    chase_top: "chase_intraday_pos",
    over_position: "max_single_pct",
    late_stop_loss: "stop_loss_pct",
    overtrade: "max_daily_trades",
    no_reason: "min_reason_chars",
}
SUBJECTS = {
    chase_day_surge: ["day_change"],
    far_above_ma20: ["ma20_dev"],
    far_above_year_line: ["ma250_dev"],
    panic_sell: ["day_change", "hold_days"],
    chase_top: ["intraday_pos"],
    over_position: ["position_pct_after"],
    late_stop_loss: ["pnl_pct", "hold_days"],
    revenge_trade: ["recent"],
    overtrade: ["recent"],
    no_reason: ["reason"],
}
TABLES = {
    chase_day_surge: CHASE_DAY_SURGE,
    far_above_ma20: FAR_ABOVE_MA20,
    far_above_year_line: FAR_ABOVE_YEAR_LINE,
    panic_sell: PANIC_SELL,
    chase_top: CHASE_TOP,
    over_position: OVER_POSITION,
    late_stop_loss: LATE_STOP_LOSS,
    revenge_trade: REVENGE_TRADE,
    overtrade: OVERTRADE,
    no_reason: NO_REASON,
}


def test_every_rule_is_classified():
    """新规则忘了登记命中方向或阈值字段，通过项的读数就没有方向可判——在这里炸。"""
    assert set(TABLES) == set(RULES)
    assert set(ABOVE) | set(WITHIN) | set(BLOCKED_BY_HOLD) == set(RULES)
    assert set(SUBJECTS) == set(RULES)
    assert set(LIMIT_FIELD) | {revenge_trade} == set(RULES)
