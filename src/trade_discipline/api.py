"""可选 HTTP 入口：只做一层薄壳，判定仍然只有 `evaluate()` 一份实现。

只在内网用，不内置鉴权。需要暴露公网请自行加网关。

依赖通过 `pip install "trade-discipline[api]"` 安装。本模块不在包的 `__init__`
里，所以没装 fastapi 也不影响主库使用。
"""

from __future__ import annotations

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field

from trade_discipline.engine import evaluate
from trade_discipline.schema import Context, Review, Trade

__all__ = ["app", "EvaluateRequest"]

API_VERSION = "0.1.0"


class EvaluateRequest(BaseModel):
    """与 CLI 的输入文件格式一致：同一份 JSON 两处复用，可以直接 curl。"""

    model_config = ConfigDict(extra="forbid")

    trade: Trade
    context: Context = Field(default_factory=Context)


app = FastAPI(
    title="trade-discipline",
    version=API_VERSION,
    description="输入一笔交易和当时的行情快照，返回可复现的纪律评分卡。规则判定，LLM 不参与打分。",
)


@app.post("/evaluate", response_model=Review, summary="对一笔交易出评分卡")
def evaluate_endpoint(request: EvaluateRequest) -> Review:
    """422 由 pydantic 自动返回：字段缺失、时区缺失、成交价越界都在这里拦住。"""
    return evaluate(request.trade, request.context)
