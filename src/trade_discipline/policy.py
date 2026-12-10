"""密封策略：把一次评分实际生效的阈值集封成有身份的文档。

阈值本来就随每份 Review 快照（`Review.thresholds`），但「两次评分是不是同一套
规则」只能逐个数 18 个阈值。这里给这份快照一个哈希身份：同一个 hash 就是同一套
规则，改任何一个阈值/预算/规则集版本都会换 hash。

应用侧把策略存成带版本号的不可变行（每次修改插入新版本），历史流水记录当时生效的
版本与 hash——「当时的规则是什么」从推断变成可引用的事实。

不在指纹里的两样东西：
- `Context.tz`：部署级常量，本库不支持 per-user 时区；将来若开放，必须并入本文档，
  否则同一 hash 可能对应不同判定。
- `Context.recent`：这是输入数据不是规则，完整性由调用方契约保证（rules-v1 §5）。
"""

from __future__ import annotations

import hashlib
from typing import Any

from trade_discipline.audit import canonical_json
from trade_discipline.schema import Context

__all__ = ["policy_document", "policy_hash"]


def policy_document(ctx: Context) -> dict[str, Any]:
    """参与策略指纹的全部内容：规则集版本 + 本次生效的完整阈值快照。"""
    return {
        "ruleset_version": ctx.ruleset_version,
        "thresholds": ctx.threshold_snapshot(),
    }


def policy_hash(ctx: Context) -> str:
    """策略指纹（小写 hex）。与默认值相同则不会产生新版本。"""
    return hashlib.sha256(canonical_json(policy_document(ctx)).encode("utf-8")).hexdigest()