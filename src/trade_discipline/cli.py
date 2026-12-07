"""命令行入口：只做 I/O 与退出码，不含任何判定。

判定全走 `evaluate()`，渲染全走 `Review` 的方法。
如果这里出现 `if day_change > ...`，说明分层破了。

退出码：0 = ok/risky，1 = violation，2 = 输入解析失败。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from trade_discipline.engine import evaluate
from trade_discipline.schema import Context, Trade, Verdict

__all__ = ["main"]

_EXIT_CODES = {Verdict.ok: 0, Verdict.risky: 0, Verdict.violation: 1}

_BODY_HINT = '顶层必须是 {"trade": {...}, "context": {...}}'


def _force_utf8() -> None:
    """Windows 控制台默认 cp936，打印 ✗ / ─ 会 UnicodeEncodeError。

    pytest 会把 sys.stdout 换成不一定带 reconfigure 的捕获对象，
    所以要逐个判而不是直接调。
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="trade-discipline",
        description="对一笔交易出一张可复现的交易纪律评分卡。",
    )
    parser.add_argument("input", help="输入 JSON 路径；用 - 表示从 stdin 读")
    parser.add_argument(
        "--json", dest="as_json", action="store_true", help="输出机器可读的 Review JSON"
    )
    parser.add_argument(
        "--context", metavar="FILE", help="用外部文件覆盖输入里的 context"
    )
    return parser


def _read_text(path: str) -> str:
    # 一律 utf-8-sig：Windows 上 Notepad / PowerShell 写出的 UTF-8 默认带 BOM，
    # 用 utf-8 解码会把 \ufeff 留在字符串里，json.loads 直接报错。
    if path == "-":
        # 走 buffer 而不是 sys.stdin.read()：后者会用 shell 的代码页解码
        return sys.stdin.buffer.read().decode("utf-8-sig")
    return Path(path).read_text(encoding="utf-8-sig")


def _fail(message: str) -> int:
    print(f"输入解析失败：{message}", file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    _force_utf8()
    args = _build_parser().parse_args(argv)

    try:
        payload = json.loads(_read_text(args.input))
    except OSError as exc:
        return _fail(f"读不到 {args.input}：{exc}")
    except json.JSONDecodeError as exc:
        return _fail(f"不是合法 JSON：{exc}")

    if not isinstance(payload, dict) or "trade" not in payload:
        return _fail(_BODY_HINT)

    try:
        trade = Trade.model_validate(payload["trade"])
        raw_ctx = (
            Path(args.context).read_text(encoding="utf-8-sig")
            if args.context
            else json.dumps(payload.get("context") or {})
        )
        ctx = Context.model_validate_json(raw_ctx)
    except OSError as exc:
        return _fail(f"读不到 {args.context}：{exc}")
    except ValidationError as exc:
        return _fail(str(exc))

    review = evaluate(trade, ctx)
    print(review.model_dump_json(indent=2) if args.as_json else review.to_markdown())
    return _EXIT_CODES[review.verdict]
