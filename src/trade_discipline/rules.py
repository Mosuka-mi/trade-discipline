"""8 条规则，一条一个函数。

统一形状：**守卫 → 指标 → 判定 → 证据**。守卫永远在最前面，
schema 里那些「对某个 side 无意义」的字段才不会炸。

返回值三种：`Hit` 是命中；`Reading` 是看了数、没越线，把读数带出来；
`None` 是规则不适用（方向不对、停牌）或缺数据，没有读数。
后两者的区别不能省：否则「差 0.2% 追高」和「卖出时根本不看追高规则」分不开。

用列表注册而不是 if-else 链：新增规则不改引擎、便于单测、顺序明确。
规格见 `docs/rules-v1.md`，代码与文档必须逐条对齐——改规则先改文档。
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from zoneinfo import ZoneInfo

from trade_discipline.advice import ADVICE
from trade_discipline.schema import Context, Hit, Level, Reading, Side, Trade, TradeBrief

__all__ = [
    "Rule",
    "RULES",
    "CATEGORY",
    "chase_day_surge",
    "far_above_ma20",
    "far_above_year_line",
    "panic_sell",
    "chase_top",
    "over_position",
    "late_stop_loss",
    "revenge_trade",
    "overtrade",
    "no_reason",
    "today_trade_count",
]


# ---------------------------------------------------------------- 私有 helper
# 只做「取数」，不做「判定」。判定留在各自的规则函数里，便于单独读。


def _not_self(brief: TradeBrief, trade: Trade) -> bool:
    """recent 里出现本笔时排除掉。

    契约要求调用方不传自身，这里再兜一层：同时间戳的两笔批量录入很常见，
    只有 trade_id 能区分。
    """
    return not (brief.trade_id and trade.trade_id and brief.trade_id == trade.trade_id)


def _prior(trade: Trade, ctx: Context) -> list[TradeBrief]:
    """严格早于本笔的历史。

    用 `<` 而非 `<=`：本笔不能命中自己。有两条规则要用它，
    这个兜底写两遍，总有一天漏掉一遍。
    """
    return [b for b in ctx.recent if b.ts < trade.ts and _not_self(b, trade)]


def _hours_between(earlier: datetime, later: datetime) -> float:
    return (later - earlier).total_seconds() / 3600


def _same_local_day(a: datetime, b: datetime, tz: str) -> bool:
    """「当日」必须显式指定时区，否则同一笔交易在不同机器上分数不同。"""
    zone = ZoneInfo(tz)
    return a.astimezone(zone).date() == b.astimezone(zone).date()


def _side_label(side: Side) -> str:
    return "买入" if side is Side.buy else "卖出"


# --------------------------------------------------------------------- 规则


def chase_day_surge(trade: Trade, ctx: Context) -> Hit | None:
    """追当日暴涨：买入时当日涨幅已超阈值。

    与 `far_above_ma20` 拆开，因为它们抓的是两种不同的行为：这里是「今天涨疯了
    才追」，那里是「股价早就远离均线还在买」。合在一条规则里，70% 的命中会被
    MA20 分支吃掉，证据也说不清到底是哪一种。拆开后各扣一半分，只犯一半的错
    就只扣一半的分。
    """
    if trade.side is not Side.buy or trade.snapshot.suspended:
        return None

    day_change = trade.snapshot.day_change
    if day_change <= ctx.chase_day_change_pct:
        return Reading(
            actual=day_change,
            limit=ctx.chase_day_change_pct,
            subjects=["day_change"],
        )

    return Hit(
        rule="chase_day_surge",
        level=Level.violation,
        penalty=10,
        evidence=f"当日涨幅 {day_change}%，高于 {ctx.chase_day_change_pct}% 阈值",
        actual=day_change,
        limit=ctx.chase_day_change_pct,
        subjects=["day_change"],
        advice=ADVICE["chase_day_surge"],
    )


def far_above_ma20(trade: Trade, ctx: Context) -> Hit | None:
    """远离 MA20 仍买入：价格已显著高于 20 日均线。"""
    if trade.side is not Side.buy or trade.snapshot.suspended:
        return None

    ma20_dev = trade.snapshot.ma20_dev
    if ma20_dev is None:
        return None
    if ma20_dev <= ctx.chase_ma20_dev_pct:
        return Reading(
            actual=ma20_dev,
            limit=ctx.chase_ma20_dev_pct,
            subjects=["ma20_dev"],
        )

    return Hit(
        rule="far_above_ma20",
        level=Level.violation,
        penalty=10,
        evidence=f"距 MA20 +{ma20_dev}%，高于 {ctx.chase_ma20_dev_pct}% 阈值",
        actual=ma20_dev,
        limit=ctx.chase_ma20_dev_pct,
        subjects=["ma20_dev"],
        advice=ADVICE["far_above_ma20"],
    )


def far_above_year_line(trade: Trade, ctx: Context) -> Hit | None:
    """远离年线仍买入：长期高位，MA20 抓不到的那一类。

    与 `far_above_ma20` 是两个维度而非粗细关系。实测：MA250 偏离与 MA20 偏离的
    相关系数只有 0.44；「MA250 高于 8% 而 MA20 不高于 0」的交易日占 13.6%，这批
    「长期在山顶、短期回踩」的买入，MA20 完全看不见。

    注意阈值不能复用 MA20 的 8%——同一份样本里 MA250 偏离超 8% 的占 36.7%，
    那样这条规则会在三分之一的交易日里亮灯，等于没有判定力。
    """
    if trade.side is not Side.buy or trade.snapshot.suspended:
        return None

    ma250_dev = trade.snapshot.ma250_dev
    if ma250_dev is None:
        return None
    if ma250_dev <= ctx.chase_ma250_dev_pct:
        return Reading(
            actual=ma250_dev,
            limit=ctx.chase_ma250_dev_pct,
            subjects=["ma250_dev"],
        )

    return Hit(
        rule="far_above_year_line",
        level=Level.warn,
        penalty=10,
        evidence=f"距年线 +{ma250_dev}%，高于 {ctx.chase_ma250_dev_pct}% 阈值",
        actual=ma250_dev,
        limit=ctx.chase_ma250_dev_pct,
        subjects=["ma250_dev"],
        advice=ADVICE["far_above_year_line"],
    )


def panic_sell(trade: Trade, ctx: Context) -> Hit | None:
    """恐慌卖出：当天下跌且持有不足数日就卖。"""
    if trade.side is not Side.sell or trade.hold_days is None:
        return None

    dc = trade.snapshot.day_change
    if not (dc < -ctx.panic_day_change_pct and trade.hold_days < ctx.panic_max_hold_days):
        # Hit 记 abs(dc)：命中时 dc 必为负，两者相等。未命中时方向未定，
        # 不能取绝对值——否则「当日上涨」会被记成一次大跌
        return Reading(
            actual=-dc,
            limit=ctx.panic_day_change_pct,
            subjects=["day_change", "hold_days"],
            measured={"drop_pct": -dc, "hold_days": trade.hold_days},
        )

    return Hit(
        rule="panic_sell",
        level=Level.violation,
        penalty=20,
        evidence=f"卖出时当日跌幅 {abs(dc)}%，仅持有 {trade.hold_days} 天",
        actual=abs(dc),
        limit=ctx.panic_day_change_pct,
        subjects=["day_change", "hold_days"],
        advice=ADVICE["panic_sell"],
    )


def chase_top(trade: Trade, ctx: Context) -> Hit | None:
    """追高：成交价位于当日振幅顶部。"""
    if trade.side is not Side.buy or trade.snapshot.suspended:
        return None

    pos = trade.intraday_pos
    if pos is None:  # 一字板 / 停牌，分母为 0
        return None
    if round(pos, 4) <= ctx.chase_intraday_pos:
        # 必须 round：0.9000000000000004 > 0.9 会把「正好 90%」判成命中
        return Reading(
            actual=round(pos, 4),
            limit=ctx.chase_intraday_pos,
            subjects=["intraday_pos"],
        )

    return Hit(
        rule="chase_top",
        level=Level.warn,
        penalty=15,
        evidence=f"成交价位于当日振幅 {round(pos * 100)}% 位置",
        actual=round(pos, 4),
        limit=ctx.chase_intraday_pos,
        subjects=["intraday_pos"],
        advice=ADVICE["chase_top"],
    )


def over_position(trade: Trade, ctx: Context) -> Hit | None:
    """超仓：成交后单票仓位超上限。

    不区分买卖方向：卖出后仓位通常下降，若仍超上限说明是真实问题。
    """
    pct = trade.position_pct_after
    if pct is None:
        return None
    if pct <= ctx.max_single_pct:
        return Reading(
            actual=pct,
            limit=ctx.max_single_pct,
            subjects=["position_pct_after"],
        )

    return Hit(
        rule="over_position",
        level=Level.violation,
        penalty=25,
        evidence=f"该票占仓位 {pct}%，上限 {ctx.max_single_pct}%",
        actual=pct,
        limit=ctx.max_single_pct,
        subjects=["position_pct_after"],
        advice=ADVICE["over_position"],
    )


def late_stop_loss(trade: Trade, ctx: Context) -> Hit | None:
    """拖延止损：亏损超止损线且拖到多日之后才卖。

    抓的是「拖延」，不是全部止损违规——单笔数据无法证明你持有期间早就穿线了。
    持有 3 天亏 20% 不命中，是 v1 有意保留的盲区。
    """
    if trade.side is not Side.sell or trade.pnl_pct is None or trade.hold_days is None:
        return None

    if not (trade.pnl_pct < -ctx.stop_loss_pct and trade.hold_days > ctx.stop_loss_late_days):
        # 同 panic_sell：记亏损幅度 -pnl_pct，命中时等于 Hit 里的 abs(pnl_pct)
        return Reading(
            actual=-trade.pnl_pct,
            limit=ctx.stop_loss_pct,
            subjects=["pnl_pct", "hold_days"],
            measured={"loss_pct": -trade.pnl_pct, "hold_days": trade.hold_days},
        )

    return Hit(
        rule="late_stop_loss",
        level=Level.violation,
        penalty=20,
        evidence=(
            f"亏损 {abs(trade.pnl_pct)}% 已超止损线 {ctx.stop_loss_pct}%，"
            f"持有 {trade.hold_days} 天才卖出"
        ),
        actual=abs(trade.pnl_pct),
        limit=ctx.stop_loss_pct,
        subjects=["pnl_pct", "hold_days"],
        advice=ADVICE["late_stop_loss"],
    )


def revenge_trade(trade: Trade, ctx: Context) -> Hit | None:
    """反手：窗口内对同一标的做反向操作。

    窗口按方向分化，因为两个方向的行为不是一回事：

    - **卖出后又买回**（本笔是 buy）：抓「卖飞了追回来」，给 24 小时；
    - **买入后又卖出**（本笔是 sell）：抓「买完就反悔」，只给 2 小时。

    这个分化不是精细调参，是修 bug：A 股 T+1 下 buy→sell 的最小合法间隔就是隔夜
    （约 18~24 小时），若两个方向共用一个 24 小时窗口，「尾盘买、次日冲高卖」
    这种最常规的短线会被全部误判成反手，扣 25 分——和超仓同档。
    """
    window = (
        ctx.revenge_flip_window_hours
        if trade.side is Side.sell
        else ctx.revenge_rebuy_window_hours
    )
    opposite = [
        b
        for b in _prior(trade, ctx)
        if b.code == trade.code
        and b.side is not trade.side
    ]
    if not opposite:
        return None

    # 多条候选时证据必须唯一确定，不能依赖 recent 的排列顺序
    nearest = max(opposite, key=lambda b: b.ts)
    gap = _hours_between(nearest.ts, trade.ts)
    if gap > window:
        return Reading(actual=gap, limit=window, subjects=["recent"])

    stamp = nearest.ts.astimezone(ZoneInfo(ctx.tz))

    return Hit(
        rule="revenge_trade",
        level=Level.violation,
        penalty=25,
        evidence=(
            f"与 {stamp:%m-%d %H:%M} 的{_side_label(nearest.side)}"
            f"相隔 {gap:.1f} 小时反向操作"
        ),
        actual=gap,
        limit=window,
        subjects=["recent"],
        advice=ADVICE["revenge_trade"],
    )


def today_trade_count(trade: Trade, ctx: Context) -> int:
    """当日交易笔数（含本笔）。

    抽成独立函数的原因：engine 要把它写进 metrics，overtrade 要用它判上限。
    这个 `1 +` 若写两遍，总有一天有一遍漏掉。
    """
    same_day = sum(1 for b in _prior(trade, ctx) if _same_local_day(b.ts, trade.ts, ctx.tz))
    return 1 + same_day  # 含本笔；写成 len(...) 会永远差 1


def overtrade(trade: Trade, ctx: Context) -> Hit | None:
    """过度交易：当日笔数超上限。"""
    count = today_trade_count(trade, ctx)
    if count <= ctx.max_daily_trades:
        return Reading(
            actual=float(count),
            limit=float(ctx.max_daily_trades),
            subjects=["recent"],
        )

    return Hit(
        rule="overtrade",
        level=Level.warn,
        penalty=10,
        evidence=f"当日第 {count} 笔交易，上限 {ctx.max_daily_trades}",
        actual=float(count),
        limit=float(ctx.max_daily_trades),
        subjects=["recent"],
        advice=ADVICE["overtrade"],
    )


def no_reason(trade: Trade, ctx: Context) -> Hit | None:
    """无计划：下单理由缺失或过短。

    必须先 strip，否则 8 个空格能骗过这条规则——那是它唯一的作弊路径。
    """
    text = (trade.reason or "").strip()
    if len(text) >= ctx.min_reason_chars:
        return Reading(
            actual=float(len(text)),
            limit=float(ctx.min_reason_chars),
            subjects=["reason"],
        )

    return Hit(
        rule="no_reason",
        level=Level.note,
        penalty=5,
        evidence=f"下单理由 {len(text)} 字，低于下限 {ctx.min_reason_chars} 字",
        actual=float(len(text)),
        limit=float(ctx.min_reason_chars),
        subjects=["reason"],
        advice=ADVICE["no_reason"],
    )


Rule = Callable[[Trade, Context], Hit | Reading | None]

RULES: list[Rule] = [
    chase_day_surge,
    far_above_ma20,
    far_above_year_line,
    panic_sell,
    chase_top,
    over_position,
    late_stop_loss,
    revenge_trade,
    overtrade,
    no_reason,
]


# 规则 → 扣分类别（取值见 schema.Category）。类别决定「同类累计封顶」，
# 是打分层的概念，所以规则函数自己不感知它。
CATEGORY: dict[str, str] = {
    "chase_day_surge": "chase",
    "far_above_ma20": "chase",
    "far_above_year_line": "chase",
    "chase_top": "chase",
    "over_position": "position",
    "overtrade": "position",
    "panic_sell": "exit",
    "late_stop_loss": "exit",
    "revenge_trade": "behavior",
    "no_reason": "record",
}

# 规则 → 危险方向：near-miss 统计靠它判断「离阈值多近」。
# above = actual 越大越危险（追高/超仓/跌幅/亏损）；below = actual 越小越危险。
# 新规则必须在这里登记，有测试守着（trade_discipline.near_miss.proximity 依赖它）。
DIRECTION: dict[str, str] = {
    "chase_day_surge": "above",
    "far_above_ma20": "above",
    "far_above_year_line": "above",
    "panic_sell": "above",
    "chase_top": "above",
    "over_position": "above",
    "late_stop_loss": "above",
    "revenge_trade": "below",
    "overtrade": "above",
    "no_reason": "below",
}
