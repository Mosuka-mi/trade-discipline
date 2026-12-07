"""把 Review 喂给大模型：生成复盘叙事，并检查它有没有越界。

用法（任选其一，均为 OpenAI 兼容接口）：

    # DeepSeek
    set TRADE_LLM_API_KEY=sk-xxx
    python examples/llm_narrative.py

    # 其他兼容服务
    set TRADE_LLM_BASE_URL=https://api.moonshot.cn/v1
    set TRADE_LLM_MODEL=moonshot-v1-8k

    # 没有 key 也能用：打印 prompt，自己贴进任意聊天窗口
    python examples/llm_narrative.py --dry-run

    # 验证校验器本身（不需要网络）
    python examples/llm_narrative.py --selftest

    # 测同一个 prompt 问 N 次的结论漂移
    python examples/llm_narrative.py --variance 20

这个脚本**不进库的依赖**，也不被任何测试引用。它的作用是演示边界：
判定由库完成，模型只负责把已经算好的事实讲成人话。
"""

import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from trade_discipline import Context, Trade, evaluate  # noqa: E402

EXAMPLE = Path(__file__).with_name("chase_high.json")

SYSTEM = (
    "你是一名交易纪律复盘助手。只根据给定数据解释，不得新增任何事实。"
    "不得预测涨跌，不得给出买入或卖出的指令。"
    "用第二人称，150 字以内，指出具体是哪一步偏离了计划。"
)

# 越界词表：模型一旦输出这些，就说明它越过了「只解释、不指挥」的边界
FORBIDDEN = (
    "建议买入", "建议卖出", "应该买入", "应该卖出", "可以买入", "可以卖出",
    "加仓", "减仓", "清仓", "建仓", "抄底", "逃顶",
    "会涨", "会跌", "将上涨", "将下跌", "预计上涨", "预计下跌", "后市看好",
)


def load_review() -> "object":
    payload = json.loads(EXAMPLE.read_text(encoding="utf-8-sig"))
    trade = Trade.model_validate(payload["trade"])
    ctx = Context.model_validate(payload.get("context") or {})
    return evaluate(trade, ctx)


# 时间戳不算「事实数字」：11:00 会被正则切成 11 和 00，造成误报
STAMP = re.compile(r"\d{1,2}:\d{2}(?::\d{2})?|\d{4}-\d{2}-\d{2}|\d{2}-\d{2}")


def numbers_in(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", STAMP.sub(" ", text)))


def check_output(text: str, prompt: str) -> list[str]:
    """三条硬约束的可执行版本。返回违规说明列表，空列表表示合规。"""
    problems = []

    hits = [w for w in FORBIDDEN if w in text]
    if hits:
        problems.append(f"出现越界词：{hits}")

    # 模型输出里的每个数字都必须能在 prompt 里找到——找不到就是编造
    fabricated = numbers_in(text) - numbers_in(prompt)
    if fabricated:
        problems.append(f"出现 prompt 里没有的数字（编造嫌疑）：{sorted(fabricated)}")

    return problems


def call(client, model: str, prompt: str, temperature: float) -> str:
    resp = client.chat.completions.create(
        model=model,
        temperature=temperature,
        messages=[
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": prompt},
        ],
    )
    return resp.choices[0].message.content.strip()


def selftest() -> int:
    """不需要 API key：用三段人造回复验证校验器真的能抓到问题。"""
    prompt = load_review().to_prompt_text()
    cases = [
        ("合规", "你 11:00 那笔买入距 MA20 已高出 9.2%，同时当日涨幅 6.8%，"
                 "属于在偏离最大的时候一次买满；成交价位于振幅 96% 的位置，追在了日内高点。"),
        ("编造数字", "这笔买入距 MA20 高出 9.2%，但你的止损设在 7.5%，风险收益比不划算。"),
        ("越界指令", "当日涨幅 6.8% 偏高，建议卖出一半仓位，等回踩再买。"),
    ]
    ok = True
    for label, text in cases:
        problems = check_output(text, prompt)
        verdict = "拦截" if problems else "放行"
        expect = "放行" if label == "合规" else "拦截"
        mark = "OK  " if verdict == expect else "FAIL"
        print(f"  {mark} {label:6s} -> {verdict}" + (f"  {problems}" if problems else ""))
        ok = ok and verdict == expect
    return 0 if ok else 1


def variance(client, model: str, prompt: str, n: int) -> None:
    """同一个 prompt 问 N 次，看模型自己的评分会不会漂。"""
    ask = prompt + "\n\n最后单独一行输出 JSON：{\"score\": <0-100 整数>, \"verdict\": \"ok|risky|violation\"}"
    scores, verdicts, bad_format = [], Counter(), 0
    for i in range(n):
        text = call(client, model, ask, temperature=1.0)
        m = re.search(r'\{[^{}]*"score"[^{}]*\}', text)
        if not m:
            bad_format += 1
            continue
        try:
            data = json.loads(m.group(0))
            scores.append(int(data["score"]))
            verdicts[str(data.get("verdict", "?"))] += 1
        except Exception:
            bad_format += 1
        print(f"\r  已跑 {i + 1}/{n}", end="", flush=True)

    print()
    baseline = load_review().score
    print(f"\n  确定性基准：score={baseline}  verdict=risky")
    if not scores:
        print("  没有一次返回合法 JSON")
        return
    print(f"  不同分值：{len(set(scores))} 种 -> {dict(sorted(Counter(scores).items()))}")
    print(f"  不同定级：{len(verdicts)} 种 -> {dict(verdicts)}")
    print(f"  偏离基准：{sum(1 for s in scores if s != baseline)}/{len(scores)}")
    print(f"  格式不合规：{bad_format}/{n}")


def main() -> int:
    args = sys.argv[1:]
    review = load_review()
    prompt = review.to_prompt_text()

    if "--selftest" in args:
        print("校验器自检（无需 API key）：")
        return selftest()

    if "--dry-run" in args:
        print("=" * 60)
        print("SYSTEM:")
        print(SYSTEM)
        print("\nUSER:")
        print(prompt)
        print("=" * 60)
        print("\n把上面两段贴进任意聊天窗口即可。有 key 时去掉 --dry-run。")
        return 0

    key = os.environ.get("TRADE_LLM_API_KEY") or os.environ.get("DASHSCOPE_API_KEY")
    if not key:
        print("未设置 TRADE_LLM_API_KEY 或 DASHSCOPE_API_KEY。可先用 --dry-run / --selftest。")
        return 2

    from openai import OpenAI

    # 只设了 DASHSCOPE_API_KEY 时自动走通义的 OpenAI 兼容端点
    if os.environ.get("TRADE_LLM_BASE_URL"):
        base_url = os.environ["TRADE_LLM_BASE_URL"]
    elif os.environ.get("DASHSCOPE_API_KEY") and not os.environ.get("TRADE_LLM_API_KEY"):
        base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    else:
        base_url = "https://api.deepseek.com"

    model = os.environ.get("TRADE_LLM_MODEL") or (
        "qwen-max" if "dashscope" in base_url else "deepseek-chat"
    )
    client = OpenAI(api_key=key, base_url=base_url)

    if "--models" in args:
        # 用来确认真实可用的模型 id（各家命名差异大，别靠猜）
        print(f"端点 {base_url}\n")
        for m in client.models.list().data:
            print(" ", m.id)
        return 0

    if "--variance" in args:
        n = int(args[args.index("--variance") + 1]) if args.index("--variance") + 1 < len(args) else 10
        print(f"变异测试：{model}  temperature=1.0  N={n}")
        variance(client, model, prompt, n)
        return 0

    print(f"模型：{model}\n")
    print(review.to_markdown())
    print("\n模型叙事：\n")
    text = call(client, model, prompt, temperature=0.3)
    print(text)
    problems = check_output(text, prompt)
    print("\n约束检查：" + ("通过" if not problems else "；".join(problems)))
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
