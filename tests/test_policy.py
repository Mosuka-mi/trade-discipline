"""密封策略的纯函数测试：文档形状、指纹稳定性、任何阈值变动都换 hash。"""

from __future__ import annotations

from trade_discipline.policy import policy_document, policy_hash
from trade_discipline.schema import Context


def test_document_holds_version_and_full_snapshot():
    ctx = Context()
    doc = policy_document(ctx)
    assert doc["ruleset_version"] == "v1"
    assert doc["thresholds"] == ctx.threshold_snapshot()
    # 预算也在快照里，改预算必须换 hash
    assert "budget_chase" in doc["thresholds"]


def test_hash_is_stable_for_same_policy():
    assert policy_hash(Context()) == policy_hash(Context())
    assert len(policy_hash(Context())) == 64


def test_hash_changes_with_any_threshold():
    base = policy_hash(Context())
    assert policy_hash(Context(chase_day_change_pct=6.0)) != base
    assert policy_hash(Context(max_single_pct=15.0)) != base
    assert policy_hash(Context(category_budget={"chase": 45})) != base
    assert policy_hash(Context(ruleset_version="v2")) != base


def test_default_budgets_equal_explicit_defaults():
    """显式传默认预算与不传必须是同一套策略，否则会凭空多出版本。"""
    assert policy_hash(Context()) == policy_hash(
        Context(category_budget={"chase": 30, "position": 25, "exit": 25,
                                 "behavior": 25, "record": 5})
    )


def test_review_carries_policy_hash():
    from trade_discipline import evaluate
    from trade_discipline.schema import Snapshot, Trade

    ctx = Context(chase_day_change_pct=6.0)
    trade = Trade(
        ts="2026-03-02T10:00:00+08:00", code="600519", side="buy",
        price=10.46, qty=100,
        snapshot=Snapshot(day_change=6.8, day_high=10.5, day_low=9.5,
                          captured_at="2026-03-02T10:00:00+08:00"),
    )
    review = evaluate(trade, ctx)
    assert review.policy_hash == policy_hash(ctx)
    assert review.policy_hash != policy_hash(Context())


def test_run_tool_exposes_policy_hash():
    import json

    from trade_discipline import run_tool

    args = {
        "ts": "2026-03-02T10:15:00+08:00", "code": "600519", "side": "buy",
        "price": 10.46, "qty": 100, "day_change": 6.8, "day_high": 10.5, "day_low": 9.5,
        "context": {"chase_day_change_pct": 7.0},
    }
    result = run_tool(json.dumps(args))
    assert result["ok"] is True
    assert result["policy_hash"] == policy_hash(Context(chase_day_change_pct=7.0))