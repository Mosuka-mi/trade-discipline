"""编排层：跑规则 → 排序 → 打分 → 定级。

本文件不含任何业务判断：所有阈值比较都在 `rules.py`，分数怎么算在 `scoring.py`，
这里只负责把两者接起来。如果这个文件超过 100 行，说明有判定漏了进来。
"""

from __future__ import annotations

from trade_discipline.policy import policy_hash as compute_policy_hash
from trade_discipline.rules import RULES, today_trade_count
from trade_discipline.schema import (
    Context,
    Hit,
    Level,
    Reading,
    Review,
    RuleAudit,
    Trade,
    Verdict,
)
from trade_discipline.scoring import apply_budget

__all__ = ["evaluate"]

# 定级门槛。与 docs/rules-v1.md 第 3 节一致。
_OK_MIN = 85
_RISKY_MIN = 60


def _verdict(score: int, hits: list[Hit]) -> Verdict:
    """分数 → 定级，外加一道护栏。

    护栏：只要存在 violation 级命中，就不给 ok。
    当前数值下不可达（最低的 violation 扣 20 分，含 violation 时 score 最高 80），
    但它是**故意的死代码**——将来出现低扣分的 violation 级规则时不必回头改引擎。
    """
    if score >= _OK_MIN:
        verdict = Verdict.ok
    elif score >= _RISKY_MIN:
        verdict = Verdict.risky
    else:
        verdict = Verdict.violation

    if verdict is Verdict.ok and any(h.level is Level.violation for h in hits):
        return Verdict.risky
    return verdict


def _metrics(trade: Trade, ctx: Context) -> dict[str, float]:
    """实际参与计算的指标。

    放**全部非 None 的输入指标**，而不只是导致命中的那几个——复盘要看全景。
    key 自带单位，避免 day_change 到底是 6.8 还是 0.068 的歧义。
    """
    pairs = {
        "day_change_pct": trade.snapshot.day_change,
        "ma20_dev_pct": trade.snapshot.ma20_dev,
        "ma250_dev_pct": trade.snapshot.ma250_dev,
        # 派生值必须和判定时用的一致：rules-v1 §0 规定按 4 位小数比较，
        # 否则 (10.46-9.5)/1.0 = 0.9600000000000009 会把浮点噪声写进评分卡
        "intraday_pos": None if trade.intraday_pos is None else round(trade.intraday_pos, 4),
        "position_pct_after": trade.position_pct_after,
        "pnl_pct": trade.pnl_pct,
        "hold_days": trade.hold_days,
    }
    metrics = {k: float(v) for k, v in pairs.items() if v is not None}
    metrics["today_trade_count"] = float(today_trade_count(trade, ctx))
    return metrics


def evaluate(trade: Trade, ctx: Context) -> Review:
    """对一笔交易出评分卡。

    纯函数：同一份 (trade, ctx) 永远返回同一份 Review。
    """
    # 一条规则三种结果：Hit 是命中，Reading 是没越线但带读数，None 是不适用/缺数据
    outcomes = [(rule.__name__, rule(trade, ctx)) for rule in RULES]

    # 排序而不是保留执行顺序：输出顺序本身是可复现性的一部分，
    # 且评分卡应当先显示最严重的那条（人只看前三行）。
    hits = [outcome for _, outcome in outcomes if isinstance(outcome, Hit)]
    ordered = sorted(hits, key=lambda h: (-h.penalty, h.rule))

    score, raw_penalty, category_penalty = apply_budget(ordered, ctx)

    # 全规则留痕：命中与通过都记，顺序固定为 RULES 注册顺序。
    # 通过项也带 actual/limit，这样才能统计「某项离阈值多近」，而不只是「有没有命中」。
    rule_audit: list[RuleAudit] = []
    for name, outcome in outcomes:
        if isinstance(outcome, Hit):
            rule_audit.append(
                RuleAudit(
                    rule=name,
                    outcome="hit",
                    level=outcome.level,
                    penalty=outcome.penalty,
                    actual=outcome.actual,
                    limit=outcome.limit,
                    subjects=outcome.subjects,
                    evidence=outcome.evidence,
                )
            )
        elif isinstance(outcome, Reading):
            rule_audit.append(
                RuleAudit(
                    rule=name,
                    outcome="pass",
                    actual=outcome.actual,
                    limit=outcome.limit,
                    subjects=outcome.subjects,
                    measured=outcome.measured,
                )
            )
        else:
            rule_audit.append(RuleAudit(rule=name, outcome="pass"))

    return Review(
        score=score,
        verdict=_verdict(score, ordered),
        hits=ordered,
        rule_audit=rule_audit,
        raw_penalty=raw_penalty,
        category_penalty=category_penalty,
        metrics=_metrics(trade, ctx),
        trade_id=trade.trade_id,
        ruleset_version=ctx.ruleset_version,
        thresholds=ctx.threshold_snapshot(),
        # 策略指纹：同一套阈值/预算/规则集版本永远同一个 hash
        policy_hash=compute_policy_hash(ctx),
    )
