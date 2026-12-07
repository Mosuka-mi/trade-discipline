"""测试工厂。

两条纪律：
1. 覆盖一律扁平 —— Snapshot 的字段和 Trade 的字段写在同一个 kw 里，
   按 Snapshot.model_fields 自动分流。加字段只改这一处。
2. 时间一律固定 —— 禁止 datetime.now()。overtrade / revenge_trade 最依赖时间，
   任何 now() 都会在某天凌晨变成偶发失败。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from trade_discipline.schema import Context, Snapshot, Trade, TradeBrief

TZ = ZoneInfo("Asia/Shanghai")
BASE_TS = datetime(2026, 3, 2, 10, 0, tzinfo=TZ)

SNAPSHOT_DEFAULTS: dict = {
    "day_change": 0.0,
    "ma20_dev": None,
    "day_high": 10.5,
    "day_low": 9.5,
    "suspended": False,
    "captured_at": BASE_TS,
}


def make_snapshot(**kw) -> Snapshot:
    return Snapshot(**{**SNAPSHOT_DEFAULTS, **kw})


def make_trade(side: str = "buy", **kw) -> Trade:
    snap_keys = set(Snapshot.model_fields)
    snap_kw = {k: kw.pop(k) for k in list(kw) if k in snap_keys}

    defaults: dict = {
        "ts": BASE_TS,
        "code": "600519",
        "side": side,
        "price": 10.0,
        "qty": 100,
    }
    return Trade(**{**defaults, **kw}, snapshot=make_snapshot(**snap_kw))


def make_context(**kw) -> Context:
    return Context(**kw)


def make_brief(hours_ago: float = 2.0, **kw) -> TradeBrief:
    defaults: dict = {
        "ts": BASE_TS - timedelta(hours=hours_ago),
        "code": "600519",
        "side": "buy",
    }
    return TradeBrief(**{**defaults, **kw})


@pytest.fixture
def trade_factory():
    return make_trade


@pytest.fixture
def context_factory():
    return make_context


@pytest.fixture
def brief_factory():
    return make_brief
