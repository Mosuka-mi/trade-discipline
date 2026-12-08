"""HTTP 契约测试。

fastapi 是可选依赖，没装时整个文件跳过，不影响主库测试。
"""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from trade_discipline.api import app  # noqa: E402

client = TestClient(app)

SNAPSHOT = {
    "day_change": 6.8,
    "ma20_dev": 9.2,
    "day_high": 10.5,
    "day_low": 9.5,
    "captured_at": "2026-03-02T10:00:00+08:00",
}

TRADE = {
    "trade_id": "T-001",
    "ts": "2026-03-02T10:00:00+08:00",
    "code": "600519",
    "side": "buy",
    "price": 10.46,
    "qty": 100,
    "reason": "突破前高且放量，担心踏空",
    "snapshot": SNAPSHOT,
}


def test_evaluate_returns_review():
    resp = client.post("/evaluate", json={"trade": TRADE})
    assert resp.status_code == 200

    body = resp.json()
    assert body["score"] == 70
    assert body["verdict"] == "risky"
    assert [h["rule"] for h in body["hits"]] == [
        "chase_top",
        "chase_day_surge",
        "far_above_ma20",
    ]
    assert body["trade_id"] == "T-001"
    assert body["ruleset_version"] == "v1"


def test_rule_audit_in_response():
    body = client.post("/evaluate", json={"trade": TRADE}).json()
    assert len(body["rule_audit"]) == 10
    assert body["rule_audit"][0]["rule"] == "chase_day_surge"
    # 通过项带读数：没传 ma250_dev，年线规则不适用，读数是 null
    year_line = body["rule_audit"][2]
    assert (year_line["rule"], year_line["outcome"]) == ("far_above_year_line", "pass")
    assert year_line["actual"] is None
    overtrade = body["rule_audit"][8]
    assert (overtrade["rule"], overtrade["outcome"]) == ("overtrade", "pass")
    assert (overtrade["actual"], overtrade["limit"]) == (1.0, 2.0)


def test_context_defaults_when_absent():
    """不传 context 时按默认阈值算，而不是 422。"""
    assert client.post("/evaluate", json={"trade": TRADE}).status_code == 200


def test_context_thresholds_applied():
    resp = client.post(
        "/evaluate",
        json={"trade": TRADE, "context": {"chase_day_change_pct": 10.0, "chase_ma20_dev_pct": 20.0}},
    )
    assert resp.status_code == 200
    assert [h["rule"] for h in resp.json()["hits"]] == ["chase_top"]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.pop("trade"),
        lambda p: p["trade"].update(ts="2026-03-02T10:00:00"),
        lambda p: p["trade"]["snapshot"].update(day_high=9.0, day_low=10.0),
        lambda p: p["trade"].update(price=11.0),
        lambda p: p.update(unexpected=1),
    ],
    ids=["missing_trade", "naive_ts", "inverted_range", "price_out_of_range", "extra_field"],
)
def test_invalid_payload_422(mutate):
    payload = {"trade": {**TRADE, "snapshot": {**SNAPSHOT}}}
    mutate(payload)
    assert client.post("/evaluate", json=payload).status_code == 422
