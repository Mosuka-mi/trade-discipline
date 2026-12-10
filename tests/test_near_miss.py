"""near-miss 接近度的纯函数测试：方向、边界、不该算的情况。"""

from __future__ import annotations

import pytest

from trade_discipline.near_miss import proximity
from trade_discipline.rules import DIRECTION, RULES


def test_above_rules_ratio():
    assert proximity("chase_day_surge", 4.8, 5.0) == pytest.approx(0.96)
    assert proximity("chase_day_surge", 5.0, 5.0) == pytest.approx(1.0)
    assert proximity("chase_day_surge", 4.0, 5.0) == pytest.approx(0.8)


def test_above_rule_exact_multiplier_rules():
    """chase_top 的 limit 是 0~1 的比率，接近度仍然按 actual/limit。"""
    assert proximity("chase_top", 0.88, 0.9) == pytest.approx(0.9778, rel=1e-3)


def test_below_rules_ratio():
    assert proximity("no_reason", 8, 8) == 1.0
    assert proximity("no_reason", 10, 8) == pytest.approx(0.8)
    assert proximity("revenge_trade", 24.5, 24.0) == pytest.approx(24.0 / 24.5)


def test_negative_actual_is_far_not_negative():
    """当日下跌时买入（actual 为负）：离追高线很远，接近度是 0。"""
    assert proximity("chase_day_surge", -3.2, 5.0) == 0.0


def test_cross_primary_pass_has_no_proximity():
    """跌 9% 但拿了 10 天：panic_sell 通过是持有天数拦下的，主读数不能算 near-miss。"""
    assert proximity("panic_sell", 9.0, 4.0) is None


def test_no_reading_or_bad_limit():
    assert proximity("chase_day_surge", None, 5.0) is None
    assert proximity("chase_day_surge", 4.0, None) is None
    assert proximity("chase_day_surge", 4.0, 0.0) is None
    assert proximity("unknown_rule", 1.0, 2.0) is None


def test_direction_covers_every_rule():
    """新规则忘了登记方向，near-miss 会静默变成 None——在这里炸。"""
    assert set(DIRECTION) == {rule.__name__ for rule in RULES}
    assert set(DIRECTION.values()) == {"above", "below"}