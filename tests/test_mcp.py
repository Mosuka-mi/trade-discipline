"""真·端到端：起一个 stdio 子进程当 MCP 服务器，用官方客户端连上去调工具。

不 mock 任何一层——包括 JSON-RPC 握手、tools/list、tools/call 和错误分支。
用法：python -m pytest tests/test_mcp.py -q

没装 mcp 时整个文件跳过，主库的测试不受影响。
"""

import asyncio
import json

import pytest

pytest.importorskip("mcp")

from mcp import ClientSession  # noqa: E402
from mcp.client.stdio import StdioServerParameters, stdio_client  # noqa: E402

PARAMS = StdioServerParameters(command="python", args=["-m", "trade_discipline.mcp_server"])

GOOD = {
    "ts": "2026-03-02T10:15:00+08:00",
    "code": "600519",
    "side": "buy",
    "price": 10.46,
    "qty": 300,
    "reason": "今天大涨怕踏空，直接追进去",
    "day_change": 6.8,
    "ma20_dev": 9.2,
    "day_high": 10.5,
    "day_low": 9.5,
    "position_pct_after": 30.0,
}


def _run(scenario):
    async def _main():
        async with stdio_client(PARAMS) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await scenario(session)

    return asyncio.run(_main())


def test_lists_exactly_one_tool():
    async def scenario(session):
        return await session.list_tools()

    tools = _run(scenario).tools
    assert [t.name for t in tools] == ["check_trade_discipline"]
    props = tools[0].input_schema["properties"]
    assert "price" in props and "day_high" in props and "day_change" in props
    assert tools[0].input_schema["required"] == [
        "ts", "code", "side", "price", "day_change", "day_high", "day_low"
    ]


def test_call_returns_scorecard():
    async def scenario(session):
        return await session.call_tool("check_trade_discipline", GOOD)

    result = _run(scenario)
    assert result.is_error is False
    payload = json.loads(result.content[0].text)
    assert payload["ok"] is True
    assert payload["score"] == 45
    assert payload["verdict"] == "violation"
    assert [h["rule"] for h in payload["hits"]] == [
        "over_position", "chase_top", "chase_day_surge", "far_above_ma20"
    ]
    assert "markdown" in payload and "prompt_text" in payload


def test_bad_arguments_return_error_not_crash():
    """参数错时 MCP 会话必须活着——返回 is_error 而不是断开连接。"""
    async def scenario(session):
        bad = {**GOOD, "ts": "2026-03-02T10:15:00"}   # 漏时区
        return await session.call_tool("check_trade_discipline", bad)

    result = _run(scenario)
    assert result.is_error is True
    payload = json.loads(result.content[0].text)
    assert payload["ok"] is False
    assert "timezone" in payload["error"].lower()


def test_session_survives_failure():
    """先失败一次再成功：证明错误不会污染后续调用。"""

    async def scenario(session):
        bad = await session.call_tool("check_trade_discipline", {})
        good = await session.call_tool("check_trade_discipline", GOOD)
        return bad, good

    bad, good = _run(scenario)
    assert bad.is_error is True
    assert good.is_error is False
    assert json.loads(good.content[0].text)["score"] == 45
