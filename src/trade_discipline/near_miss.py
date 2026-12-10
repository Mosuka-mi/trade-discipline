"""near-miss：通过项离触发还有多近。

把一个规则的通过项折算成 0~1 的接近度（1 = 正踩在阈值上），用来跨交易统计
「差一点就违规」。纯函数，不做 I/O。

方向来自 `rules.DIRECTION`：
- above（actual > limit 命中）：接近度 = actual / limit；
- below（actual < limit 命中）：接近度 = limit / actual。

返回 None 的三种情况：
- 没有读数（规则不适用 / 缺数据），或 limit <= 0；
- 规则没登记方向（新规则忘了同步 `DIRECTION`）；
- 通过项的主读数已经越线——双条件规则被第二个条件拦下时会出现，
  单看主读数判断不了「离阈值多近」，不要硬算（口径见 rules-v1 §3.1）。
"""

from __future__ import annotations

from trade_discipline.rules import DIRECTION

__all__ = ["proximity"]


def proximity(rule: str, actual: float | None, limit: float | None) -> float | None:
    """通过项的接近度（0~1）；判断不了时返回 None，绝不猜。"""
    if actual is None or limit is None or limit <= 0:
        return None
    direction = DIRECTION.get(rule)
    if direction is None:
        return None

    if direction == "above":
        if actual > limit:          # 越线却通过：第二条件拦下的，主读数不够判断
            return None
        ratio = actual / limit
    else:
        if actual < limit:          # below 方向越线却通过，同样不给接近度
            return None
        if actual <= 0:
            return None
        ratio = limit / actual
    return max(0.0, min(1.0, ratio))