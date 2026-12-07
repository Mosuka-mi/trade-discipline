"""MCP 服务器：把评分卡暴露成一个 MCP 工具，供 Claude Desktop / Cursor / 任意 MCP 客户端调用。

启动（stdio，MCP 客户端的标准接法）：

    python -m trade_discipline.mcp_server

或装好 `[mcp]` extra 之后：

    trade-discipline-mcp

客户端配置（以 Claude Desktop 的 claude_desktop_config.json 为例）：

    {
      "mcpServers": {
        "trade-discipline": {
          "command": "python",
          "args": ["-m", "trade_discipline.mcp_server"]
        }
      }
    }

设计上的两条约束：

1. **schema 只有一个来源**。MCP 的工具描述直接来自 `TOOL_SCHEMA`，
   所以接 HTTP / function calling / MCP 三种方式永远不会描述出不同的参数。
2. **永不抛异常**。`run_tool` 已经把参数错误变成结构化返回，这里原样转成文本内容，
   让模型能读懂并自我纠正，而不是让 MCP 会话中断。
"""

import asyncio
import json
from typing import Any

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from trade_discipline.tool import TOOL_SCHEMA, run_tool

_TOOL = TOOL_SCHEMA["function"]
_TOOL_NAME = _TOOL["name"]


async def _list_tools(_ctx: Any, _params: Any) -> types.ListToolsResult:
    return types.ListToolsResult(
        tools=[
            types.Tool(
                name=_TOOL_NAME,
                description=_TOOL["description"],
                input_schema=_TOOL["parameters"],
            )
        ]
    )


async def _call_tool(_ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
    if params.name != _TOOL_NAME:
        return types.CallToolResult(
            is_error=True,
            content=[
                types.TextContent(
                    type="text",
                    text=json.dumps({"ok": False, "error": f"未知工具 {params.name}"},
                                    ensure_ascii=False),
                )
            ],
        )

    result = run_tool(params.arguments or {})
    return types.CallToolResult(
        is_error=not result["ok"],
        content=[
            types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))
        ],
    )


server: Server = Server(
    "trade-discipline",
    instructions=(
        "交易纪律评分。用户提到自己买入或卖出了某只股票、或要求复盘某笔交易时，"
        "调用 check_trade_discipline。评分由固定规则算出，不要自己估算分数。"
    ),
    on_list_tools=_list_tools,
    on_call_tool=_call_tool,
)


async def _serve() -> None:
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main() -> None:
    asyncio.run(_serve())


if __name__ == "__main__":
    main()
