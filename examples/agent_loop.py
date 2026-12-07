"""完整的 function-calling 循环，含「模型参数错 → 看错误 → 自我纠正」。

默认用脚本化的假模型，不需要 API key 也能跑通全流程：

    python examples/agent_loop.py

接真模型（任何 OpenAI 兼容端点）：

    set TRADE_LLM_API_KEY=sk-xxx
    python examples/agent_loop.py --real

假模型不是把过程写死，它**真的读上一轮的工具返回**再决定下一步：
第一次故意漏掉时区，看到报错后补上，最后一轮把分数讲成人话。
这样能证明「结构化错误让模型自我纠正」这件事真的成立，而不只是理论上成立。
"""

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from trade_discipline import TOOL_SCHEMA, run_tool  # noqa: E402

USER_TURN = (
    "我今早 10:15 追了 600519，10.46 买了 300 股，占了 30% 仓位，"
    "当时涨了 6.8%、距 MA20 高 9.2%，日内最高 10.5 最低 9.5。帮我看看这笔做得怎么样。"
)

GOOD_ARGS = {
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


# ---------------------------------------------------------------- 假模型
def _tool_call(call_id: str, args: dict) -> SimpleNamespace:
    return SimpleNamespace(
        id=call_id,
        function=SimpleNamespace(
            name="check_trade_discipline",
            arguments=json.dumps(args, ensure_ascii=False),
        ),
    )


def _reply(content=None, tool_calls=None) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=tool_calls))]
    )


def fake_model(messages: list[dict]) -> SimpleNamespace:
    """脚本化模型：只根据「上一轮工具返回了什么」决定下一步。"""
    tool_msgs = [m for m in messages if m.get("role") == "tool"]

    if not tool_msgs:                                    # 第一次：故意漏时区
        bad = {**GOOD_ARGS, "ts": "2026-03-02T10:15:00"}
        return _reply(tool_calls=[_tool_call("call_1", bad)])

    last = json.loads(tool_msgs[-1]["content"])
    if last.get("ok") is False:                          # 看到报错 → 照提示修正
        return _reply(tool_calls=[_tool_call(f"call_{len(tool_msgs) + 1}", GOOD_ARGS)])

    # 拿到结果 → 只复述工具给的数字，不自己发挥
    top = last["hits"][0]
    return _reply(
        content=(
            f"这笔 40/100，属于违规级别。最重的一条是 {top['rule']}：{top['evidence']}。"
            f"其余 {len(last['hits']) - 1} 条分别是："
            + "；".join(f"{h['rule']}（{h['evidence']}）" for h in last["hits"][1:])
            + "。建议：" + top["advice"]
        )
    )


# ---------------------------------------------------------------- 循环
def run_loop(responder, messages: list[dict], max_turns: int = 5, verbose: bool = True) -> str:
    """标准 agent 循环：模型要工具 → 执行 → 把结果塞回去 → 直到它不再要。"""
    for turn in range(1, max_turns + 1):
        resp = responder(messages)
        message = resp.choices[0].message

        # 统一成 dict 再入栈：真模型返回的是 pydantic 对象，假模型是 SimpleNamespace
        messages.append(
            {
                "role": "assistant",
                "content": message.content,
                "tool_calls": [
                    {
                        "id": c.id,
                        "type": "function",
                        "function": {"name": c.function.name, "arguments": c.function.arguments},
                    }
                    for c in (message.tool_calls or [])
                ],
            }
        )

        if not message.tool_calls:
            return message.content

        for call in message.tool_calls:
            args = json.loads(call.function.arguments)
            result = run_tool(call.function.arguments)

            if verbose:
                print(f"\n--- 第 {turn} 轮 · 模型调用 {call.function.name} ---")
                print(f"  入参 ts = {args.get('ts')}")
                if result["ok"]:
                    print(f"  → ok  score={result['score']}  verdict={result['verdict']}")
                else:
                    print(f"  → ok=False")
                    print(f"    error: {result['error']}")
                    print(f"    hint : {result['hint'][:48]}…")

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )

    raise RuntimeError(f"{max_turns} 轮内模型没有收敛——真实场景下要设上限，防止死循环")


# ---------------------------------------------------------------- 入口
def main() -> int:
    messages = [
        {
            "role": "system",
            "content": (
                "你是交易复盘助手。涉及评分时必须调用 check_trade_discipline，不得自己估分。"
                "向用户解释时只引用工具返回的数字和证据，不预测涨跌，不给买卖指令。"
            ),
        },
        {"role": "user", "content": USER_TURN},
    ]

    print("=" * 70)
    print(f"tools=[{TOOL_SCHEMA['function']['name']}]   参数数："
          f"{len(TOOL_SCHEMA['function']['parameters']['properties'])}")
    print(f"用户：{USER_TURN}")
    print("=" * 70)

    if "--real" in sys.argv:
        key = os.environ.get("TRADE_LLM_API_KEY") or os.environ.get("DASHSCOPE_API_KEY")
        if not key:
            print("--real 需要 TRADE_LLM_API_KEY 或 DASHSCOPE_API_KEY")
            return 2
        from openai import OpenAI

        base_url = os.environ.get("TRADE_LLM_BASE_URL")
        if not base_url:
            base_url = (
                "https://dashscope.aliyuncs.com/compatible-mode/v1"
                if os.environ.get("DASHSCOPE_API_KEY")
                else "https://api.deepseek.com"
            )
        model = os.environ.get("TRADE_LLM_MODEL") or (
            "qwen-max" if "dashscope" in base_url else "deepseek-chat"
        )
        client = OpenAI(api_key=key, base_url=base_url)

        def responder(msgs):
            return client.chat.completions.create(
                model=model, messages=msgs, tools=[TOOL_SCHEMA], temperature=0.3
            )

        print(f"真模型：{model} @ {base_url}")
    else:
        responder = fake_model
        print("假模型（脚本化）：演示参数错 → 自我纠正")

    answer = run_loop(responder, messages)

    print("\n" + "=" * 70)
    print("最终回复：")
    print(" " + answer)
    print("=" * 70)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
