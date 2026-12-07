"""schema 的契约测试。

这些用例不是在验证「对错」，是在把行为钉死：
第 6、11 条写下来之后，任何人改都得先看到它。
"""

from __future__ import annotations

from datetime import datetime

import pytest
from pydantic import ValidationError

from trade_discipline.schema import DEFAULT_CATEGORY_BUDGET, Hit, Level, Review, Verdict

from conftest import make_context, make_trade


# 1. 序列化必须能往返：派生属性若用 @computed_field，这里会炸
def test_roundtrip():
    trade = make_trade(day_change=6.8, ma20_dev=9.2, pnl_pct=-9.1, hold_days=7)
    assert trade.model_dump()["snapshot"]["day_change"] == 6.8
    assert make_trade(**{}) == make_trade()
    assert trade.__class__(**trade.model_dump()) == trade


# 2. naive datetime 必须被拒：否则「当日」的归属漂移
def test_naive_ts_rejected():
    with pytest.raises(ValidationError):
        make_trade(ts=datetime(2026, 3, 2, 10, 0))


# 3. 振幅区间倒置是物理上不可能
def test_high_below_low_rejected():
    with pytest.raises(ValidationError, match="振幅区间倒置"):
        make_trade(day_high=9.0, day_low=10.0)


# 4. 成交价落在振幅外 = 快照抓错时点
def test_price_outside_range_rejected():
    with pytest.raises(ValidationError, match="不在当日振幅"):
        make_trade(price=11.0)


# 5. 一字板 / 停牌是合法输入，不是错误
def test_flat_range_gives_none_pos():
    trade = make_trade(price=10.0, day_high=10.0, day_low=10.0)
    assert trade.intraday_pos is None


def test_intraday_pos_computed():
    trade = make_trade(price=10.46, day_high=10.5, day_low=9.5)
    assert trade.intraday_pos == pytest.approx(0.96)


# 6. 四舍五入保留 2 位，且同量级必须同方向
#    （内置 round 会 10.005→10.01 而 5.005→5.0，在阈值边界上无法解释）
def test_price_rounded_half_up():
    assert make_trade(price=10.005).price == 10.01


def test_rounding_consistent_across_magnitudes():
    assert make_trade(day_change=5.005).snapshot.day_change == 5.01
    assert make_trade(day_change=5.004).snapshot.day_change == 5.0


# 6b. 规范化的真实用途：5.004 不该命中 chase_day_surge 的 5.0 阈值
def test_day_change_normalized_before_compare():
    assert make_trade(day_change=5.004).snapshot.day_change == 5.0


# 6c. nan / inf 必须是干净的 ValidationError，不能漏出 decimal.InvalidOperation
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_nan_inf_rejected(bad):
    with pytest.raises(ValidationError):
        make_trade(day_change=bad)


# 7. 拼错字段名必须炸，不能静默忽略
def test_unknown_field_rejected():
    with pytest.raises(ValidationError, match="ma20dev"):
        make_trade(ma20dev=5.0)


# 8-9. 时区在构造时校验，而不是拖到规则执行时才炸
@pytest.mark.parametrize("tz", ["Asia/Shanghia", "", "Mars/Olympus"])
def test_invalid_tz_rejected(tz):
    with pytest.raises(ValidationError, match="无效时区"):
        make_context(tz=tz)


def test_valid_tz_accepted():
    assert make_context(tz="Asia/Shanghai").tz == "Asia/Shanghai"


# 10. 股票代码格式
@pytest.mark.parametrize("code", ["60051", "60051a", "6005190", "SH600519"])
def test_bad_code_rejected(code):
    with pytest.raises(ValidationError):
        make_trade(code=code)


# 11. 枚举大小写敏感，钉死
def test_side_case_sensitive():
    with pytest.raises(ValidationError):
        make_trade(side="BUY")


# 12. Context 的区间约束
@pytest.mark.parametrize(
    "kw",
    [
        {"max_single_pct": -5},
        {"max_single_pct": 120},
        {"chase_intraday_pos": 1.0},
        {"max_daily_trades": 0},
        {"min_reason_chars": 0},
        {"stop_loss_pct": 0},
    ],
)
def test_context_bounds_rejected(kw):
    with pytest.raises(ValidationError):
        make_context(**kw)


def test_unknown_category_budget_rejected():
    """类别名打错会静默丢掉封顶，比报错难查得多。"""
    with pytest.raises(ValidationError):
        make_context(category_budget={"chase": 30, "chse": 10})

    with pytest.raises(ValidationError):
        make_context(category_budget={"chase": -1})


# 13. 阈值快照必须覆盖全部可配阈值 —— 少一个，历史复盘就少一份审计依据
def test_threshold_snapshot_complete():
    keys = set(make_context().threshold_snapshot())
    assert keys == {
        *(f"budget_{c}" for c in DEFAULT_CATEGORY_BUDGET),
        "max_single_pct",
        "max_daily_trades",
        "chase_day_change_pct",
        "chase_ma20_dev_pct",
        "chase_ma250_dev_pct",
        "chase_intraday_pos",
        "panic_day_change_pct",
        "panic_max_hold_days",
        "stop_loss_pct",
        "stop_loss_late_days",
        "revenge_rebuy_window_hours",
        "revenge_flip_window_hours",
        "min_reason_chars",
    }
    assert make_context(max_single_pct=10.0).threshold_snapshot()["max_single_pct"] == 10.0


# 14. Review 的分值有类型约束，不靠测试兜
def test_score_bounds_enforced():
    with pytest.raises(ValidationError):
        Review(score=101, verdict=Verdict.ok, ruleset_version="v1")


def _review(hits=None, **kw) -> Review:
    kwargs = {
        "score": 72,
        "verdict": Verdict.risky,
        "hits": hits or [],
        "metrics": {"day_change_pct": 6.8, "ma20_dev_pct": 9.2, "intraday_pos": 0.96},
        "ruleset_version": "v1",
    }
    kwargs.update(kw)
    return Review(**kwargs)


def _hit() -> Hit:
    return Hit(
        rule="chase_day_surge",
        level=Level.violation,
        penalty=20,
        evidence="当日涨幅 6.8%，距 MA20 9.2%",
        advice="下次买入前先写下触发条件",
    )


# 15. 喂给 LLM 的文本是契约，逐字钉死
def test_prompt_text_exact():
    assert _review([_hit()]).to_prompt_text() == (
        "评分 72/100 (risky)\n"
        "命中规则：\n"
        "- chase_day_surge (扣20): 当日涨幅 6.8%，距 MA20 9.2%\n"
        "指标：day_change_pct=6.8, intraday_pos=0.96, ma20_dev_pct=9.2\n"
        "规则版本：v1"
    )


def test_prompt_text_no_hits():
    text = _review([], score=100, verdict=Verdict.ok, metrics={}).to_prompt_text()
    assert "- 无" in text
    assert "指标：" not in text


# 16. 评分卡结构
def test_markdown_structure():
    text = _review([_hit()]).to_markdown()
    lines = text.splitlines()
    assert lines[0] == "交易纪律评分：72 / 100  (risky)"
    assert "✗ chase_day_surge" in text
    assert "当日涨幅 6.8%，距 MA20 9.2%" in text
    assert "建议：下次买入前先写下触发条件" in text
    assert "指标：day_change_pct=6.8" in text
    assert lines[1] == lines[-1] == "─" * 28


def test_markdown_no_hits():
    assert "未命中任何规则" in _review([], score=100, verdict=Verdict.ok).to_markdown()
