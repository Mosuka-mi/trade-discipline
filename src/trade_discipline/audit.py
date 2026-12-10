"""审计链：给冻结的评分记录加一条可验证的哈希链。

纯函数，不做 I/O。宿主（app）自己存 `ChainLink`，事后重放 `verify_chain`
即可发现三类篡改：改过某条记录的字段、删过中间的记录、直接改链接字段。

链的定义（思路来自 tradememory 的 audit/chain.py，砍掉 Merkle 根与 TSA）：

    content_hash = SHA256(canonical_json(payload))
    record_hash  = SHA256(prev_hash + content_hash)

- `payload` 是宿主选定的冻结字段，必须能被 JSON 表示（float/int/str/None/list/dict）。
- `prev_hash` 取上一条的 `record_hash`；第一条叫创世，取 64 个 0。
- 链只能证明「从第一条到当前头没有被改动」；删掉最后一条无法被链本身发现，
  这是哈希链的固有边界，需要条数/头哈希另行锚定。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "GENESIS_HASH",
    "ChainLink",
    "canonical_json",
    "content_hash",
    "link_hash",
    "record_hash",
    "verify_chain",
]

# 创世前一跳：64 个 0，与 record_hash 同长度，防止把 None 误写进链接字段
GENESIS_HASH = "0" * 64


def canonical_json(payload: Mapping[str, Any]) -> str:
    """键排序、紧凑分隔符、不转义中文：同一份 payload 永远同一段字节。

    浮点数按 Python 的 repr 序列化（json 的默认行为），同一数值跨进程稳定；
    调用方必须传 JSON 原生值（float/int/str/None/list/dict），Decimal 要在
    入口先转 float，否则这里会直接 TypeError——宁可失败，不要两种表示。
    """
    return json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )


def content_hash(payload: Mapping[str, Any]) -> str:
    """payload 的 SHA256（小写 hex）。任何字段变动都会改变它。"""
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def link_hash(prev_hash: str, content: str) -> str:
    """把上一条的 hash 与本条的 content_hash 串起来。"""
    raw = (prev_hash.lower() + content.lower()).encode("ascii")
    return hashlib.sha256(raw).hexdigest()


def record_hash(prev_hash: str, payload: Mapping[str, Any]) -> str:
    """宿主写入一行时要存的链式指纹。"""
    return link_hash(prev_hash, content_hash(payload))


@dataclass(frozen=True)
class ChainLink:
    """链上的一条：序号、冻结字段、上一跳、本条的链式指纹。"""

    seq: int
    payload: Mapping[str, Any]
    prev_hash: str
    record_hash: str


def verify_chain(links: Iterable[ChainLink]) -> dict[str, Any]:
    """重放整条链，返回 verified / checked_count / first_break_at / reason。

    `payload` 必须由宿主从库里的行重新构造（不是直接信任行上存的指纹），
    这样「字段被改」与「指纹被改」都能被发现。
    """
    ordered = sorted(links, key=lambda link: link.seq)
    if not ordered:
        return {"verified": True, "checked_count": 0, "first_break_at": None, "reason": None}

    expected_prev = GENESIS_HASH
    checked = 0
    for link in ordered:
        if link.seq != checked + 1:
            return {
                "verified": False,
                "checked_count": checked,
                "first_break_at": link.seq,
                "reason": f"序号不连续：期望 {checked + 1}，实际 {link.seq}",
            }
        if link.prev_hash != expected_prev:
            return {
                "verified": False,
                "checked_count": checked,
                "first_break_at": link.seq,
                "reason": "prev_hash 与上一条的 record_hash 不一致（中间有记录被删或被重指）",
            }
        if link.record_hash != record_hash(link.prev_hash, link.payload):
            return {
                "verified": False,
                "checked_count": checked,
                "first_break_at": link.seq,
                "reason": "record_hash 与 payload 重算结果不一致（字段被改动）",
            }
        expected_prev = link.record_hash
        checked += 1

    return {"verified": True, "checked_count": checked, "first_break_at": None, "reason": None}