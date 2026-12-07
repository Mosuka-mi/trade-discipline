"""打分：把命中聚合成两个分数，并解释每个分类扣了多少。

为什么不是一个数：

- `raw_penalty` 是全部命中的扣分之和，不封顶。它回答「违反了多少条纪律」，
  用来区分「刚好扣到 0」和「扣了两倍」。
- `score` 从 100 里扣掉**按类别封顶后**的扣分。它回答「这次违规有多重」，
  防止「追高」这一类单独把分数吃光——追高最多 45 分，记录最多 5 分，
  不封顶的话分数只反映你会不会追高，不反映整体纪律。

封顶按类别做，不按单条做：同一天连追两次高的边际严重性低于「追高 + 超仓」。
"""

from __future__ import annotations

from trade_discipline.rules import CATEGORY
from trade_discipline.schema import Context, Hit

__all__ = ["OTHER", "category_of", "apply_budget"]

OTHER = "other"


def category_of(rule: str) -> str:
    """未登记的规则归入 other，且 other 不封顶——新增规则忘了分类时不会被静默削分。"""
    return CATEGORY.get(rule, OTHER)


def apply_budget(hits: list[Hit], ctx: Context) -> tuple[int, int, dict[str, int]]:
    """返回 (score, raw_penalty, 各类别实际扣分)。

    `category_penalty` 按类别名排序，保证同一份输入渲染出同一段文本。
    """
    raw_penalty = sum(h.penalty for h in hits)

    by_category: dict[str, int] = {}
    for hit in hits:
        category = category_of(hit.rule)
        by_category[category] = by_category.get(category, 0) + hit.penalty

    applied = {
        category: min(penalty, ctx.category_budget.get(category, penalty))
        for category, penalty in sorted(by_category.items())
    }
    return max(0, 100 - sum(applied.values())), raw_penalty, applied
