"""引擎测试：聚合规则、评分封顶、定级跃迁，以及三条性质断言。

性质断言比穷举用例更值钱——它们一次抓住一整类 bug。
"""

from __future__ import annotations

import re

import pytest

from trade_discipline.advice import ADVICE
from trade_discipline.engine import _verdict, evaluate
from trade_discipline.rules import CATEGORY, RULES
from trade_discipline.schema import Hit, Level, Verdict

from conftest import make_brief, make_context, make_trade


def _clean_trade():
    """无反例：低涨幅、日内中部、理由充分、当日唯一一笔。"""
    return make_trade(day_change=1.2, reason="跌破 MA20 且量能萎缩，按计划减半仓")


def _all_hit_trade():
    """尽量多的规则同时命中，扣分合计超过 100——用来验证 0 分地板。"""
    return make_trade(
        day_change=6.8,
        ma20_dev=9.2,
        ma250_dev=34.2,
        price=10.46,                       # 日内位置 0.96
        position_pct_after=30.0,
        reason=None,
    )


ALL_HIT_CTX = {
    "recent": [
        make_brief(hours_ago=1.0, side="sell"),
        make_brief(hours_ago=2.0, side="sell"),
        make_brief(hours_ago=3.0, side="sell"),
    ]
}

# 关掉分类封顶，用来单独验证 0 分地板
NO_CAP = {category: 1000 for category in ("chase", "position", "exit", "behavior", "record")}


# ------------------------------------------------------------------ 完整性
def test_advice_covers_all_rules():
    """新增第 9 条规则却忘了补文案时，KeyError 会在用户手里炸——提前在这里炸。"""
    assert set(ADVICE) == {rule.__name__ for rule in RULES}


def test_rule_ids_unique():
    assert len(RULES) == len({rule.__name__ for rule in RULES}) == 10


def test_category_covers_all_rules():
    """新规则忘了归类别 → 落进不封顶的 other，分类预算就白设了。"""
    assert set(CATEGORY) == {rule.__name__ for rule in RULES}


# -------------------------------------------------------------- 打分与定级
def test_clean_trade_scores_100():
    review = evaluate(_clean_trade(), make_context())
    assert review.hits == []
    assert review.score == 100
    assert review.verdict is Verdict.ok


def test_score_floor_is_zero():
    review = evaluate(_all_hit_trade(), make_context(**ALL_HIT_CTX, category_budget=NO_CAP))
    assert sum(h.penalty for h in review.hits) >= 100
    assert review.score == 0
    assert review.score >= 0
    assert review.verdict is Verdict.violation


# ------------------------------------------------------- 分类预算与原始扣分
def test_raw_penalty_is_uncapped_sum():
    review = evaluate(_all_hit_trade(), make_context(**ALL_HIT_CTX))
    assert review.raw_penalty == sum(h.penalty for h in review.hits) == 110
    # 有封顶时原始扣分必须大于实际扣分，否则这个字段没有存在意义
    assert review.raw_penalty > 100 - review.score


def test_category_budget_caps_each_category():
    """追高四条合计 45 分，默认预算 30；仓位 35 分压到 25。"""
    review = evaluate(_all_hit_trade(), make_context(**ALL_HIT_CTX))
    assert review.category_penalty == {
        "behavior": 25,
        "chase": 30,
        "position": 25,
        "record": 5,
    }
    assert review.score == 100 - sum(review.category_penalty.values()) == 15


def test_budget_is_configurable_per_category():
    """放宽追高预算后，分数随之下移——预算不是写死的常量。"""
    ctx = make_context(
        **ALL_HIT_CTX,
        category_budget={"chase": 45, "position": 25, "exit": 25, "behavior": 25, "record": 5},
    )
    review = evaluate(_all_hit_trade(), ctx)
    assert review.raw_penalty == 110
    assert review.category_penalty["chase"] == 45
    assert review.score == 0


def test_render_mentions_raw_penalty_only_when_capped():
    capped = evaluate(_all_hit_trade(), make_context(**ALL_HIT_CTX))
    assert "原始扣分 110" in capped.to_markdown()
    assert "原始扣分 110" in capped.to_prompt_text()

    clean = evaluate(_clean_trade(), make_context())
    assert "原始扣分" not in clean.to_markdown()
    assert "原始扣分" not in clean.to_prompt_text()


@pytest.mark.parametrize(
    "score,expected",
    [
        (100, Verdict.ok),
        (85, Verdict.ok),
        (84, Verdict.risky),
        (60, Verdict.risky),
        (59, Verdict.violation),
        (0, Verdict.violation),
    ],
)
def test_verdict_thresholds(score, expected):
    assert _verdict(score, []) is expected


def test_verdict_guard_not_ok():
    """护栏是故意的死代码，用构造函数直接验证它没写错。

    evaluate 走不到这条分支（最低的 violation 扣 20 分 → 含 violation 时最高 80 分），
    所以只能这样测。
    """
    violation = Hit(
        rule="chase_day_surge",
        level=Level.violation,
        penalty=5,
        evidence="当日涨幅 6.8%",
        advice="x",
    )
    assert _verdict(100, [violation]) is Verdict.risky
    note = violation.model_copy(update={"level": Level.note})
    assert _verdict(100, [note]) is Verdict.ok


# ------------------------------------------------------------------ 排序
def test_hits_sorted_by_penalty_then_rule():
    """同分时按 rule id 字母序，避免输出依赖 RULES 的注册顺序。"""
    review = evaluate(_all_hit_trade(), make_context(**ALL_HIT_CTX))
    names = [h.rule for h in review.hits]
    penalties = [h.penalty for h in review.hits]

    assert penalties == sorted(penalties, reverse=True)
    assert names[:2] == ["over_position", "revenge_trade"]   # 同为 25，按字母序
    assert names[-1] == "no_reason"


def test_tie_break_independent_of_registry_order():
    review = evaluate(_all_hit_trade(), make_context(**ALL_HIT_CTX))
    tie_block = [h.rule for h in review.hits if h.penalty == 25]
    assert tie_block == sorted(tie_block)


# ---------------------------------------------------------------- 全规则留痕
def test_rule_audit_covers_every_rule_in_order():
    review = evaluate(_clean_trade(), make_context())
    assert [a.rule for a in review.rule_audit] == [r.__name__ for r in RULES]
    assert all(a.outcome == "pass" for a in review.rule_audit)


def test_pass_records_how_close():
    """通过项带 actual/limit：「差多少才命中」从留痕里直接能算，不用解析 evidence。"""
    review = evaluate(_clean_trade(), make_context())          # day_change=1.2
    by_rule = {a.rule: a for a in review.rule_audit}

    surge = by_rule["chase_day_surge"]
    assert (surge.actual, surge.limit, surge.subjects) == (1.2, 5.0, ["day_change"])
    assert surge.measured == {}                                # 单值规则不重复记
    assert by_rule["chase_top"].actual == 0.5                  # (10.0-9.5)/1.0
    assert by_rule["chase_top"].limit == 0.9
    assert by_rule["overtrade"].actual == 1.0                  # 含本笔
    assert by_rule["no_reason"].actual == 20.0


def test_pass_has_no_reading_when_rule_does_not_apply():
    """方向不对或缺数据：读数是 null 而不是 0——否则会被算成「离阈值很远」。"""
    review = evaluate(_clean_trade(), make_context())
    by_rule = {a.rule: a for a in review.rule_audit}

    for rule in (
        "far_above_ma20",        # 没传 ma20_dev
        "far_above_year_line",   # 没传 ma250_dev
        "panic_sell",            # 买入不适用
        "over_position",         # 没传 position_pct_after
        "late_stop_loss",        # 买入不适用
        "revenge_trade",         # recent 为空，没有反向操作
    ):
        audit = by_rule[rule]
        assert audit.outcome == "pass"
        assert (audit.actual, audit.limit, audit.subjects) == (None, None, [])


def test_two_condition_pass_shows_which_condition_blocked():
    """看两个值的规则：跌幅越线但拿得久，通过是对的。只留 actual/limit 会被误读成命中。"""
    review = evaluate(
        make_trade(side="sell", day_change=-9.0, hold_days=10, pnl_pct=-9.0,
                   reason="跌破 MA20 且量能萎缩，按计划减半仓"),
        make_context(),
    )
    by_rule = {a.rule: a for a in review.rule_audit}

    panic = by_rule["panic_sell"]
    assert panic.outcome == "pass"
    assert (panic.actual, panic.limit) == (9.0, 4.0)
    assert panic.measured == {"drop_pct": 9.0, "hold_days": 10.0}

    # 同一笔里止损拖延命中了：命中项的第二维度在 evidence 里，measured 只属于通过项
    stop = by_rule["late_stop_loss"]
    assert stop.outcome == "hit"
    assert "持有 10 天" in stop.evidence
    assert stop.measured == {}


def test_hit_carries_actual_and_limit():
    review = evaluate(_all_hit_trade(), make_context(**ALL_HIT_CTX))
    by_rule = {a.rule: a for a in review.rule_audit}

    surge = by_rule["chase_day_surge"]
    assert surge.outcome == "hit"
    assert surge.actual == 6.8
    assert surge.limit == 5.0
    assert surge.subjects == ["day_change"]

    top = by_rule["chase_top"]
    assert top.actual == 0.96
    assert top.limit == 0.9


def test_rule_audit_hits_match_hits_list():
    review = evaluate(_all_hit_trade(), make_context(**ALL_HIT_CTX))
    hit_rules = {h.rule for h in review.hits}
    audit_hit_rules = {a.rule for a in review.rule_audit if a.outcome == "hit"}
    assert audit_hit_rules == hit_rules


# ---------------------------------------------------------------- audit_summary
def test_audit_summary_clean():
    review = evaluate(_clean_trade(), make_context())
    assert review.audit_summary == "命中 0 条；通过 10 条"


def test_audit_summary_lists_hits_in_card_order():
    """命中项与评分卡同序（penalty 降序、同分按 id），模型复述才不会自相矛盾。"""
    review = evaluate(_all_hit_trade(), make_context(**ALL_HIT_CTX))
    summary = review.audit_summary
    assert summary.startswith(
        "命中 8 条：over_position(扣25)、revenge_trade(扣25)、chase_top(扣15)"
    )
    assert "通过 2 条" in summary
    # 买入侧的双条件规则没有读数，不触发多条件提示
    assert "measured" not in summary


def test_audit_summary_flags_multi_condition_pass():
    """跌幅越线但持有够久的通过项必须被点名，否则模型会把 actual/limit 读成命中。"""
    review = evaluate(
        make_trade(side="sell", day_change=-9.0, hold_days=10, pnl_pct=-9.0,
                   reason="跌破 MA20 且量能萎缩，按计划减半仓"),
        make_context(),
    )
    assert review.audit_summary == (
        "命中 1 条：late_stop_loss(扣20)；通过 9 条；"
        "panic_sell 的通过由多条件共同决定（见 measured），actual/limit 仅为其中一个条件"
    )


# ---------------------------------------------------------------- metrics
def test_metrics_units_and_absent_when_none():
    metrics = evaluate(_clean_trade(), make_context()).metrics
    assert metrics["day_change_pct"] == 1.2
    assert metrics["intraday_pos"] == 0.5
    assert metrics["today_trade_count"] == 1.0
    assert "ma20_dev_pct" not in metrics
    assert "pnl_pct" not in metrics
    assert "hold_days" not in metrics


def test_metrics_covers_every_snapshot_field():
    """Snapshot 加了字段却忘了在 engine 导出，值会静默消失——这条守住它。"""
    review = evaluate(make_trade(ma20_dev=9.2, ma250_dev=34.2), make_context())
    assert review.metrics["ma20_dev_pct"] == 9.2
    assert review.metrics["ma250_dev_pct"] == 34.2


def test_intraday_pos_rounded_in_metrics():
    """(10.46-9.5)/1.0 = 0.9600000000000009，浮点噪声不能进评分卡。"""
    metrics = evaluate(make_trade(price=10.46), make_context()).metrics
    assert metrics["intraday_pos"] == 0.96


def test_metrics_include_sell_fields():
    review = evaluate(
        make_trade(side="sell", day_change=-5.2, hold_days=2, pnl_pct=-9.0,
                   reason="跌破 MA20 且量能萎缩，按计划减半仓"),
        make_context(),
    )
    assert review.metrics["pnl_pct"] == -9.0
    assert review.metrics["hold_days"] == 2.0


# --------------------------------------------------------------- 透传字段
def test_trade_id_and_thresholds_propagated():
    ctx = make_context(max_single_pct=15.0)
    review = evaluate(make_trade(trade_id="T-001"), ctx)
    assert review.trade_id == "T-001"
    assert review.ruleset_version == "v1"
    assert review.thresholds == ctx.threshold_snapshot()
    assert review.thresholds["max_single_pct"] == 15.0


# ------------------------------------------------------------ 性质断言
FIXTURES = [
    (_clean_trade(), make_context()),
    (_all_hit_trade(), make_context(**ALL_HIT_CTX)),
    (make_trade(side="sell", day_change=-5.2, hold_days=2, pnl_pct=-12.0),
     make_context()),
    (make_trade(day_change=6.8, ma20_dev=9.2, position_pct_after=88.0), make_context()),
]


@pytest.mark.parametrize("trade,ctx", FIXTURES)
def test_score_always_in_range(trade, ctx):
    assert 0 <= evaluate(trade, ctx).score <= 100


@pytest.mark.parametrize("trade,ctx", FIXTURES)
def test_every_evidence_has_number(trade, ctx):
    """文档说 evidence 必须可核对 —— 这是它的可执行版本。"""
    for hit in evaluate(trade, ctx).hits:
        assert re.search(r"\d", hit.evidence), f"{hit.rule} 的 evidence 没有数字"
        assert hit.advice.strip()
        assert hit.penalty > 0


@pytest.mark.parametrize("trade,ctx", FIXTURES)
def test_review_is_deterministic(trade, ctx):
    """同一份输入跑两遍，连渲染文本都必须一模一样。"""
    first, second = evaluate(trade, ctx), evaluate(trade, ctx)
    assert first == second
    assert first.to_prompt_text() == second.to_prompt_text()
    assert first.to_markdown() == second.to_markdown()
