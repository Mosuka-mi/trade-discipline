"""数据契约：字段定义与自洽性校验。

本模块只回答「这份输入是否自洽」，不回答「这笔交易好不好」。
任何业务阈值都属于 Context —— 换了用户就会变的数字，一律不进这里。
"""

from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

__all__ = [
    "Side",
    "Mood",
    "Level",
    "Category",
    "Verdict",
    "DEFAULT_CATEGORY_BUDGET",
    "Snapshot",
    "Trade",
    "TradeBrief",
    "Context",
    "Hit",
    "Reading",
    "RuleAudit",
    "Review",
]


class Side(str, Enum):
    """买卖方向。

    用 (str, Enum) 而非 StrEnum：StrEnum 需要 3.11，而本项目声明 >=3.10。
    """

    buy = "buy"
    sell = "sell"


class Mood(str, Enum):
    """下单时自评情绪。仅作为叙事材料传给 LLM。"""

    calm = "calm"
    anxious = "anxious"
    excited = "excited"
    fearful = "fearful"


class Level(str, Enum):
    note = "note"
    warn = "warn"
    violation = "violation"


class Category(str, Enum):
    """扣分类别。同类命中共享一个预算，防止单一类别把分数吃光。

    分法按「你哪里没做到」而不是按规则函数分组：追高四条归一类，
    因为「今天追了三次高」不应该比「追高一次 + 超仓一次」更严重。
    """

    chase = "chase"        # 追高：当日暴涨、远离 MA20、远离年线、买在振幅顶部
    position = "position"  # 仓位与频率：超仓、过度交易
    exit = "exit"          # 卖出纪律：恐慌卖出、拖延止损
    behavior = "behavior"  # 情绪化操作：反手
    record = "record"      # 记录：无计划


# 各类别默认预算。取值依据是「该类别的全部规则同时命中时，最多扣多少」：
# 追高原为 45，压低到 30；记录类只有一条 5 分，保持 5。
# 预算是 Context 字段，每个人可以按自己的标定结果改；缺省的类别不封顶。
DEFAULT_CATEGORY_BUDGET: dict[str, int] = {
    "chase": 30,
    "position": 25,
    "exit": 25,
    "behavior": 25,
    "record": 5,
}


class Verdict(str, Enum):
    ok = "ok"
    risky = "risky"
    violation = "violation"


def _round2(value: object) -> float | None:
    """价格与百分比统一四舍五入保留 2 位小数。

    不用内置 round()：它按二进制表示舍入，`round(10.005, 2)` 得 10.01
    而 `round(5.005, 2)` 得 5.0 —— 同量级不同方向，在阈值边界上会造成
    「5.005% 不算追涨，8.005% 算追涨」这种无法向用户解释的结果。
    走 Decimal(str(v)) 才是与平台无关的严格四舍五入。

    只能用 mode="before"：让 Field 的 gt/ge 作用在规范化之后的值上。
    若放 "after"，round 可能把 0.004 变成 0.0 而绕过 gt=0，产出非法实例却不报错。
    """
    if value is None:
        return None
    number = float(value)
    if not math.isfinite(number):
        return number  # 交给 allow_inf_nan=False 报 ValidationError，而非抛 InvalidOperation
    return float(Decimal(str(number)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


class Snapshot(BaseModel):
    """下单当时的行情形态。

    不含价格：成交价是 Trade 的属性（见 Trade.intraday_pos），
    行情快照只描述「当日形态」这一层，避免同一个价格存两份。
    """

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    day_change: float = Field(ge=-100, description="当日涨跌幅 %，6.8 表示 +6.8%")
    ma20_dev: float | None = Field(None, description="距 MA20 偏离 %，无均线时为 None")
    ma250_dev: float | None = Field(None, description="距 MA250（年线）偏离 %，无均线时为 None")
    day_high: float = Field(gt=0, description="抓取时刻的当日最高价")
    day_low: float = Field(gt=0, description="抓取时刻的当日最低价")
    suspended: bool = Field(False, description="停牌：整单短路，不产出任何命中")
    captured_at: AwareDatetime = Field(description="行情抓取时刻，必须与下单同时点")

    @field_validator("day_change", "ma20_dev", "ma250_dev", "day_high", "day_low", mode="before")
    @classmethod
    def _normalize(cls, value: object) -> float | None:
        return _round2(value)

    @model_validator(mode="after")
    def _range_ordered(self) -> Snapshot:
        if self.day_low > self.day_high:
            raise ValueError(
                f"day_low {self.day_low} 大于 day_high {self.day_high}，振幅区间倒置"
            )
        return self


class Trade(BaseModel):
    """一笔交易，连同它发生时的行情快照。"""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    trade_id: str | None = Field(None, description="调用方的流水 id，用于排除自身")
    ts: AwareDatetime = Field(description="成交时刻，必须带时区")
    code: str = Field(pattern=r"^\d{6}$")
    name: str | None = None
    side: Side
    price: float = Field(gt=0, description="成交价")
    qty: int = Field(gt=0)
    reason: str | None = Field(None, description="下单理由原文，不 strip；字数口径由规则决定")

    mood: Mood | None = Field(
        None,
        description=(
            "下单时自评情绪。仅作为叙事材料传给 LLM，不得被任何规则读取。"
            "若让规则读 mood（如『焦虑时买入不算追涨』），判定就退化为"
            "『自己说自己冷静即免罚』，与『规则判定、LLM 不参与打分』的核心承诺冲突。"
        ),
    )

    hold_days: int | None = Field(None, ge=0, description="仅卖出：持有天数")
    pnl_pct: float | None = Field(None, ge=-100, description="仅卖出：本次盈亏 %")
    position_pct_after: float | None = Field(
        None, ge=0, le=100, description="成交后该票占总仓位 %"
    )

    snapshot: Snapshot

    @field_validator("price", "pnl_pct", "position_pct_after", mode="before")
    @classmethod
    def _normalize(cls, value: object) -> float | None:
        return _round2(value)

    @model_validator(mode="after")
    def _price_within_range(self) -> Trade:
        """成交价必然落在当时振幅区间内。

        不判断对错，只判断内部矛盾：不成立说明快照和成交不是同一时点，
        而「快照抓错时点」是本项目最致命的输入错误。
        """
        low, high = self.snapshot.day_low, self.snapshot.day_high
        if not (low <= self.price <= high):
            raise ValueError(
                f"成交价 {self.price} 不在当日振幅 [{low}, {high}] 内，"
                "快照可能不是下单当时抓取的"
            )
        return self

    @property
    def intraday_pos(self) -> float | None:
        """成交价在当日振幅中的位置：0 = 最低点，1 = 最高点。

        一字板 / 停牌时 day_high == day_low，分母为 0，返回 None 由规则跳过。
        夹紧到 [0, 1] 是给脏数据兜底，不是业务逻辑。
        """
        span = self.snapshot.day_high - self.snapshot.day_low
        if span <= 0:
            return None
        return min(max((self.price - self.snapshot.day_low) / span, 0.0), 1.0)


class TradeBrief(BaseModel):
    """近期流水摘要，只保留规则判定需要的字段。"""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ts: AwareDatetime
    code: str = Field(pattern=r"^\d{6}$")
    side: Side
    trade_id: str | None = Field(None, description="有 id 时优先用 id 排除自身")


class Context(BaseModel):
    """规则参数与近期流水，全部由调用方提供，本库不查库不抓行情。"""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    ruleset_version: str = Field("v1", description="规则集版本，对应 docs/rules-v1.md")

    # 仓位与频率
    max_single_pct: float = Field(20.0, gt=0, le=100, description="单票最大仓位 %")
    max_daily_trades: int = Field(2, ge=1, description="单日最大交易次数")

    # 追涨（三条独立规则，阈值不可跨周期复用）
    chase_day_change_pct: float = Field(5.0, gt=0, description="追当日暴涨：当日涨幅阈值 %")
    chase_ma20_dev_pct: float = Field(8.0, gt=0, description="距 MA20 偏离阈值 %")
    chase_ma250_dev_pct: float = Field(
        30.0,
        gt=0,
        description="距年线偏离阈值 %。注意：8% 在 MA250 上对应 36.7% 的交易日，"
        "此值须按自己的标的池标定",
    )
    chase_intraday_pos: float = Field(0.9, gt=0, lt=1, description="追高：日内位置阈值")

    # 恐慌卖出
    panic_day_change_pct: float = Field(4.0, gt=0, description="恐慌：当日跌幅阈值 %")
    panic_max_hold_days: int = Field(3, ge=0, description="恐慌：持有天数上限")

    # 止损
    stop_loss_pct: float = Field(8.0, gt=0, le=100, description="止损线 %")
    stop_loss_late_days: int = Field(5, ge=0, description="拖延止损：持有天数下限")

    # 反手（窗口按方向分化，见 docs/rules-v1.md §2.6）
    revenge_rebuy_window_hours: float = Field(
        24.0, gt=0, description="卖出后又买回的窗口（小时），抓『卖飞了追回来』"
    )
    revenge_flip_window_hours: float = Field(
        2.0,
        gt=0,
        description="买入后又卖出的窗口（小时）。A 股 T+1 下最小间隔是隔夜，此分支不会触发",
    )

    # 理由
    min_reason_chars: int = Field(8, ge=1, description="下单理由最少字数")

    # 分类预算
    category_budget: dict[str, int] = Field(
        default_factory=lambda: dict(DEFAULT_CATEGORY_BUDGET),
        description=(
            "各类别累计扣分的上限（key 取 Category 的值）。只约束 score，不约束 raw_penalty。"
            "缺省的类别不封顶；设为 0 等于该类别不参与扣分"
        ),
    )

    tz: str = Field("Asia/Shanghai", description="『当日』的时区定义")

    recent: list[TradeBrief] = Field(
        default_factory=list,
        description=(
            "近期流水。调用方必须保证包含："
            "(a) ts 所在自然日的全部交易；"
            "(b) [ts-24h, ts) 内同 code 的全部交易；"
            "(c) 不得包含本笔交易自身。"
        ),
    )

    @field_validator("tz")
    @classmethod
    def _tz_exists(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except Exception as exc:  # ZoneInfoNotFoundError / ValueError
            raise ValueError(
                f"无效时区 {value!r}，需要 IANA 名称，如 'Asia/Shanghai'"
            ) from exc
        return value

    @field_validator("category_budget")
    @classmethod
    def _budget_keys(cls, value: dict[str, int]) -> dict[str, int]:
        """key 打错不会报错，只会静默失去封顶——那是最难查的一类配置 bug。"""
        allowed = {c.value for c in Category}
        unknown = set(value) - allowed
        if unknown:
            raise ValueError(f"未知扣分类别 {sorted(unknown)}，可用 {sorted(allowed)}")
        if any(v < 0 for v in value.values()):
            raise ValueError("扣分类别上限不能为负")
        return value

    def threshold_snapshot(self) -> dict[str, float]:
        """本次生效的阈值快照。

        只给 ruleset_version 是不够的：阈值可配，改了阈值历史评分就不可比。
        Review 里冗余这份快照，任何一条历史记录都能自证。
        """
        snapshot = {
            "max_single_pct": self.max_single_pct,
            "max_daily_trades": float(self.max_daily_trades),
            "chase_day_change_pct": self.chase_day_change_pct,
            "chase_ma20_dev_pct": self.chase_ma20_dev_pct,
            "chase_ma250_dev_pct": self.chase_ma250_dev_pct,
            "chase_intraday_pos": self.chase_intraday_pos,
            "panic_day_change_pct": self.panic_day_change_pct,
            "panic_max_hold_days": float(self.panic_max_hold_days),
            "stop_loss_pct": self.stop_loss_pct,
            "stop_loss_late_days": float(self.stop_loss_late_days),
            "revenge_rebuy_window_hours": self.revenge_rebuy_window_hours,
            "revenge_flip_window_hours": self.revenge_flip_window_hours,
            "min_reason_chars": float(self.min_reason_chars),
        }
        # 预算改了分数也会变，所以它和阈值一样必须进快照
        snapshot.update({f"budget_{k}": float(v) for k, v in self.category_budget.items()})
        return snapshot


class Hit(BaseModel):
    """一次命中。evidence 是事实，措辞在 advice。"""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    rule: str = Field(min_length=1)
    level: Level
    penalty: int = Field(gt=0)
    evidence: str = Field(min_length=1, description="必须含具体数字，禁止形容词")
    advice: str = Field(min_length=1)
    actual: float | None = Field(
        None, description="实际值（与 limit 同一口径）：机器化比较「离阈值多近」"
    )
    limit: float | None = Field(None, description="本次生效的阈值")
    subjects: list[str] = Field(
        default_factory=list, description="涉及的指标字段名，如 ['day_change']"
    )


class Reading(BaseModel):
    """未命中时规则读到的数。

    字段口径与 Hit 完全一致，命中和通过才能放进同一张表里比较。
    与 None 的区别：None 是规则不适用（方向不对、停牌）或缺数据，没有读数。
    """

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    actual: float = Field(description="实际值，与 limit 同口径")
    limit: float = Field(description="本次生效的阈值")
    subjects: list[str] = Field(min_length=1, description="涉及的指标字段名")
    measured: dict[str, float] = Field(
        default_factory=dict,
        description=(
            "规则读了不止一个值时记录全部读数，如 {'drop_pct': 5.2, 'hold_days': 3}。"
            "单值规则留空：actual/limit 已经是全部信息"
        ),
    )


class RuleAudit(BaseModel):
    """一条规则的执行留痕：命中和通过都记录。

    与 Hit 的区别：Hit 只保留命中项、按严重度排序（给人看）；
    RuleAudit 覆盖全部规则、按注册顺序。两类项都带 actual/limit：
    命中项能算超出多少，通过项能算离阈值多近。为 null 表示该规则不适用或缺数据。
    """

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    rule: str = Field(min_length=1)
    outcome: Literal["hit", "pass"]
    level: Level | None = None
    penalty: int = Field(0, ge=0)
    actual: float | None = None
    limit: float | None = None
    subjects: list[str] = Field(default_factory=list)
    measured: dict[str, float] = Field(
        default_factory=dict,
        description="只在通过项上填：规则读了不止一个值时的全部读数，口径见 Reading.measured",
    )
    evidence: str | None = None


_LEVEL_MARK = {Level.violation: "✗", Level.warn: "!", Level.note: "·"}


class Review(BaseModel):
    """评分卡。同一笔交易 + 同一份 Context，永远得到同一份 Review。"""

    model_config = ConfigDict(frozen=True, extra="forbid")

    score: int = Field(ge=0, le=100)
    verdict: Verdict
    hits: list[Hit] = Field(default_factory=list)
    rule_audit: list[RuleAudit] = Field(
        default_factory=list,
        description=(
            "全部规则（含未命中的）的执行留痕，顺序同 RULES 注册顺序。"
            "hits 只含命中项且按严重度排序；rule_audit 的通过项也带 actual/limit，"
            "能看出离阈值多近。两项为 null 表示该规则不适用或缺数据"
        ),
    )
    raw_penalty: int = Field(
        0,
        ge=0,
        description=(
            "所有命中的扣分之和，不封顶。score 到 0 时它仍能区分「70 分的错」和「120 分的错」；"
            "0 表示未经引擎计算"
        ),
    )
    category_penalty: dict[str, int] = Field(
        default_factory=dict, description="各类别封顶后实际扣分，score = 100 - 本表之和（下限 0）"
    )
    metrics: dict[str, float] = Field(
        default_factory=dict, description="实际参与计算的指标，key 必须自带单位"
    )
    trade_id: str | None = None
    ruleset_version: str
    thresholds: dict[str, float] = Field(
        default_factory=dict, description="本次生效的阈值快照，供历史审计"
    )
    policy_hash: str = Field(
        "",
        description=(
            "本次生效阈值集的指纹（policy_hash(context)）：同一套规则同一个 hash，"
            "改任何阈值/预算/规则集版本都会变。空串表示未经引擎计算"
        ),
    )

    def to_prompt_text(self) -> str:
        """固定格式文本块，调用方自行拼进 prompt。

        刻意不带 thresholds：喂给模型的是结论约 200 tokens，不是原始流水。
        metrics 排序而非按插入顺序，保证同一份 Review 永远输出同一段文本。
        """
        lines = [f"评分 {self.score}/100 ({self.verdict.value})"]
        # 只在扣分被类别预算或 0 分地板截断时补一行：没截断时它等于 100-score，是废话
        if self.raw_penalty > 100 - self.score:
            lines.append(f"原始扣分 {self.raw_penalty}（封顶后 {100 - self.score}）")
        lines.append("命中规则：")
        if self.hits:
            lines += [f"- {h.rule} (扣{h.penalty}): {h.evidence}" for h in self.hits]
        else:
            lines.append("- 无")
        if self.metrics:
            pairs = ", ".join(f"{k}={v}" for k, v in sorted(self.metrics.items()))
            lines.append(f"指标：{pairs}")
        lines.append(f"规则版本：{self.ruleset_version}")
        return "\n".join(lines)

    def to_markdown(self) -> str:
        """终端 / 前端渲染。排版是展示细节，事实仍以 evidence 为准。"""
        rule = "─" * 28
        body: list[str] = []
        for hit in self.hits:
            mark = _LEVEL_MARK[hit.level]
            body.append(f"{mark} {hit.rule:<16}-{hit.penalty:<3} {hit.evidence}")
            body.append(f"    建议：{hit.advice}")
        if not body:
            body.append("✓ 未命中任何规则")
        if self.metrics:
            pairs = "  ".join(f"{k}={v}" for k, v in sorted(self.metrics.items()))
            body.append(f"指标：{pairs}")
        head = f"交易纪律评分：{self.score} / 100  ({self.verdict.value})"
        if self.raw_penalty > 100 - self.score:
            head += f"  原始扣分 {self.raw_penalty}"
        return "\n".join([head, rule, *body, rule])

    @property
    def audit_summary(self) -> str:
        """一行确定性摘要，供模型复述，替代自己对 rule_audit 十条数字的解读。

        防两件实测会出错的事：把通过项复述成命中；把 panic_sell / late_stop_loss
        这类双条件通过项的 actual/limit 单独读成越线（真正的判定见 measured 与
        thresholds）。事实全部来自本 Review，没有留给模型自由发挥的空隙；
        与 to_prompt_text 一样，这是喂给模型的结论，不是给人看的评分卡。
        """
        if self.hits:
            hit_part = "、".join(f"{h.rule}(扣{h.penalty})" for h in self.hits)
            summary = f"命中 {len(self.hits)} 条：{hit_part}"
        else:
            summary = "命中 0 条"
        if self.rule_audit:
            passes = [a for a in self.rule_audit if a.outcome == "pass"]
            summary += f"；通过 {len(passes)} 条"
            multi = [a.rule for a in passes if a.measured]
            if multi:
                summary += (
                    f"；{'、'.join(multi)} 的通过由多条件共同决定"
                    "（见 measured），actual/limit 仅为其中一个条件"
                )
        return summary
