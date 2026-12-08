"""工具层：agent 直接消费的入口。重点是「永不抛异常」。"""

import json

import pytest

from trade_discipline import TOOL_SCHEMA, run_tool
from trade_discipline.schema import Snapshot

BASE = {
    "ts": "2026-03-02T10:15:00+08:00",
    "code": "600519",
    "side": "buy",
    "price": 10.46,
    "qty": 100,
    "reason": "盘前计划内的分批建仓",
    "day_change": 6.8,
    "ma20_dev": 9.2,
    "day_high": 10.5,
    "day_low": 9.5,
}


def test_schema_is_json_serializable():
    """some 框架会把它先 dump 成 JSON 再塞进请求体。"""
    assert json.loads(json.dumps(TOOL_SCHEMA)) == TOOL_SCHEMA
    fn = TOOL_SCHEMA["function"]
    assert fn["name"] == "check_trade_discipline"
    assert set(fn["parameters"]["required"]) <= set(fn["parameters"]["properties"])


def test_accepts_dict():
    r = run_tool(dict(BASE))
    assert r["ok"] is True
    assert r["score"] == 70
    assert r["verdict"] == "risky"
    assert [h["rule"] for h in r["hits"]] == [
        "chase_top", "chase_day_surge", "far_above_ma20"
    ]


def test_rule_audit_in_result():
    r = run_tool(dict(BASE))
    assert len(r["rule_audit"]) == 10
    by_rule = {a["rule"]: a for a in r["rule_audit"]}
    assert by_rule["chase_day_surge"]["outcome"] == "hit"
    assert by_rule["chase_day_surge"]["actual"] == 6.8
    assert by_rule["chase_day_surge"]["limit"] == 5.0
    # 通过项也带读数：当日第 1 笔，上限 2
    overtrade = by_rule["overtrade"]
    assert overtrade["outcome"] == "pass"
    assert overtrade["actual"] == 1.0
    assert overtrade["limit"] == 2.0
    # 没传 position_pct_after：规则不适用，读数是 null 而不是 0
    over_position = by_rule["over_position"]
    assert over_position["outcome"] == "pass"
    assert over_position["actual"] is None
    assert over_position["limit"] is None


def test_audit_summary_in_result():
    r = run_tool(dict(BASE))
    assert r["audit_summary"] == (
        "命中 3 条：chase_top(扣15)、chase_day_surge(扣10)、far_above_ma20(扣10)；通过 7 条"
    )


def test_accepts_json_string():
    """模型返回的是字符串，不是 dict——这是最常见的调用形态。"""
    r = run_tool(json.dumps(BASE))
    assert r["ok"] is True
    assert r["score"] == 70


def test_captured_at_defaults_to_ts():
    r = run_tool(dict(BASE))
    assert r["ok"] is True


def test_flattens_snapshot_and_keeps_context_nested():
    r = run_tool({**BASE, "context": {"max_single_pct": 50.0}})
    assert r["metrics"]["today_trade_count"] == 1.0
    assert r["thresholds"]["max_single_pct"] == 50.0


def test_qty_defaults_to_100():
    """schema 里对模型承诺过「默认 100」，模型省掉就不能报错。"""
    payload = {k: v for k, v in BASE.items() if k != "qty"}
    assert run_tool(payload)["ok"] is True


def test_does_not_mutate_input():
    payload = dict(BASE)
    run_tool(payload)
    assert payload == BASE


def test_missing_field_returns_error_not_raise():
    bad = {k: v for k, v in BASE.items() if k != "day_high"}
    r = run_tool(bad)
    assert r["ok"] is False
    assert "day_high" in r["error"] or "Field required" in r["error"]
    assert "hint" in r


def test_naive_ts_explained():
    r = run_tool({**BASE, "ts": "2026-03-02T10:15:00"})
    assert r["ok"] is False
    assert "参数不合法" in r["error"]


def test_price_outside_range_explained():
    """快照与成交不同时点是最致命的输入错误，必须给可读的理由。"""
    r = run_tool({**BASE, "price": 99.0})
    assert r["ok"] is False
    assert "不在当日振幅" in r["error"]
    assert "同一时点" in r["hint"] or "时点" in r["hint"]


def test_invalid_json_string():
    r = run_tool("{not json")
    assert r["ok"] is False
    assert "JSON" in r["error"]


def test_invalid_side():
    r = run_tool({**BASE, "side": "BUY"})
    assert r["ok"] is False
    assert "side" in r["error"]


def test_unknown_key_rejected():
    """extra=forbid 生效：拼错字段名不能静默忽略。"""
    r = run_tool({**BASE, "ma20dev": 9.2})
    assert r["ok"] is False


def test_error_returns_are_json_serializable():
    for bad in ({}, {"ts": "x"}, {"ts": BASE["ts"], "code": "abc", "side": "buy",
                               "price": 1, "day_high": 2, "day_low": 0}):
        assert json.loads(json.dumps(run_tool(bad)))["ok"] is False


def test_deterministic():
    a, b = run_tool(dict(BASE)), run_tool(dict(BASE))
    assert a == b


@pytest.mark.parametrize("bad", [None, 42, [], ["x"]])
def test_wrong_argument_type(bad):
    r = run_tool(bad)
    assert r["ok"] is False


def test_required_covers_snapshot_mandatory_fields():
    """schema 的 required 必须覆盖 Snapshot 的全部必填字段。

    captured_at 除外：run_tool 缺省时兜底成 ts。
    防止「模型按 schema 填齐必填项，仍报 Field required」的契约漂移——
    day_change 曾漏在 required 之外，导致一次合法调用被校验层拒绝。
    """
    mandatory = {
        name for name, field in Snapshot.model_fields.items() if field.is_required()
    }
    mandatory.discard("captured_at")
    required = set(TOOL_SCHEMA["function"]["parameters"]["required"])
    assert mandatory <= required, f"required 缺少必填字段: {sorted(mandatory - required)}"
