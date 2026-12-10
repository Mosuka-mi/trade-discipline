"""审计链的纯函数测试：规范化、哈希、篡改检测。"""

from __future__ import annotations

import pytest

from trade_discipline.audit import (
    GENESIS_HASH,
    ChainLink,
    canonical_json,
    content_hash,
    link_hash,
    record_hash,
    verify_chain,
)

PAYLOAD = {
    "id": 1,
    "score": 70,
    "verdict": "risky",
    "hits": [{"rule": "chase_top", "penalty": 15}],
    "rule_audit": [{"rule": "chase_top", "outcome": "hit", "actual": 0.96, "limit": 0.9}],
    "reason": None,
}


def _chain(payloads):
    links, prev = [], GENESIS_HASH
    for seq, payload in enumerate(payloads, 1):
        digest = record_hash(prev, payload)
        links.append(ChainLink(seq=seq, payload=payload, prev_hash=prev, record_hash=digest))
        prev = digest
    return links


def test_canonical_json_is_key_order_independent():
    """同一份数据，键的插入顺序不同，必须是同一段字节。"""
    a = canonical_json({"b": 2, "a": 1})
    b = canonical_json({"a": 1, "b": 2})
    assert a == b == '{"a":1,"b":2}'


def test_canonical_json_keeps_unicode_readable():
    assert canonical_json({"reason": "追高"}) == '{"reason":"追高"}'


def test_canonical_json_rejects_nan():
    """NaN 不在 JSON 里，混进 payload 会让哈希不可复现——直接炸。"""
    with pytest.raises(ValueError):
        canonical_json({"score": float("nan")})


def test_content_hash_changes_with_any_field():
    base = content_hash(PAYLOAD)
    assert content_hash({**PAYLOAD, "score": 69}) != base
    # 嵌套的 rule_audit 也算数：改一个 actual 就换 hash
    nested = {**PAYLOAD, "rule_audit": [{"rule": "chase_top", "outcome": "hit",
                                        "actual": 0.97, "limit": 0.9}]}
    assert content_hash(nested) != base


def test_content_hash_is_stable_for_same_values():
    assert content_hash(dict(reversed(list(PAYLOAD.items())))) == content_hash(PAYLOAD)


def test_link_hash_depends_on_both_inputs():
    a, b = content_hash(PAYLOAD), content_hash({**PAYLOAD, "score": 0})
    assert link_hash(GENESIS_HASH, a) != link_hash(GENESIS_HASH, b)
    assert link_hash(GENESIS_HASH, a) != link_hash("f" * 64, a)


def test_verify_chain_accepts_intact_chain():
    result = verify_chain(_chain([PAYLOAD, {**PAYLOAD, "id": 2}, {**PAYLOAD, "id": 3}]))
    assert result == {
        "verified": True,
        "checked_count": 3,
        "first_break_at": None,
        "reason": None,
    }


def test_verify_chain_accepts_unsorted_input():
    links = _chain([PAYLOAD, {**PAYLOAD, "id": 2}])
    assert verify_chain(list(reversed(links)))["verified"] is True


def test_verify_chain_empty():
    result = verify_chain([])
    assert result["verified"] is True
    assert result["checked_count"] == 0


def test_verify_detects_edited_payload():
    """字段被改而指纹没重算：在第 2 条炸。"""
    links = _chain([PAYLOAD, {**PAYLOAD, "id": 2}])
    forged = ChainLink(seq=2, payload={**links[1].payload, "score": 100},
                       prev_hash=links[1].prev_hash, record_hash=links[1].record_hash)
    result = verify_chain([links[0], forged])
    assert result["verified"] is False
    assert result["first_break_at"] == 2
    assert "record_hash" in result["reason"]


def test_verify_detects_removed_middle_row():
    """删掉中间一条：序号断档先暴露。"""
    links = _chain([PAYLOAD, {**PAYLOAD, "id": 2}, {**PAYLOAD, "id": 3}])
    result = verify_chain([links[0], links[2]])
    assert result["verified"] is False
    assert result["first_break_at"] == 3
    assert "序号" in result["reason"]


def test_verify_detects_repointed_link():
    """把第 2 条重指到创世并重算自己的指纹：它自己的 prev 先对不上。"""
    links = _chain([PAYLOAD, {**PAYLOAD, "id": 2}, {**PAYLOAD, "id": 3}])
    forged_hash = record_hash(GENESIS_HASH, links[1].payload)
    forged = ChainLink(seq=2, payload=links[1].payload,
                       prev_hash=GENESIS_HASH, record_hash=forged_hash)
    result = verify_chain([links[0], forged, links[2]])
    assert result["verified"] is False
    assert result["first_break_at"] == 2
    assert "prev_hash" in result["reason"]


def test_verify_requires_genesis_anchor():
    """第一条的 prev 必须是创世，否则整条链不知道从哪来。"""
    links = _chain([PAYLOAD])
    forged = ChainLink(seq=1, payload=links[0].payload,
                       prev_hash="f" * 64, record_hash=links[0].record_hash)
    result = verify_chain([forged])
    assert result["verified"] is False
    assert result["first_break_at"] == 1


def test_verify_detects_duplicate_seq():
    links = _chain([PAYLOAD, {**PAYLOAD, "id": 2}])
    dup = ChainLink(seq=1, payload=links[1].payload,
                    prev_hash=GENESIS_HASH, record_hash=links[1].record_hash)
    result = verify_chain([links[0], dup])
    assert result["verified"] is False
    assert "序号" in result["reason"]