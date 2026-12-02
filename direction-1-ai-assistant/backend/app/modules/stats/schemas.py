"""统计接口响应模型。

金额统一为「元、两位小数字符串」，与账目接口口径一致；占比为 0~1 的小数，
保留四位小数，避免前端拿百分比字符串再解析。
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class StatsSummaryOut(BaseModel):
    """总览：时间范围内的总支出、笔数、笔均。"""

    start: datetime = Field(description="统计开始时间（含）")
    end: datetime = Field(description="统计结束时间（含）")
    total_amount: str = Field(description="总支出，单位元，固定两位小数")
    count: int = Field(description="消费笔数")
    avg_amount: str = Field(description="笔均金额，单位元，固定两位小数")


class CategoryStatOut(BaseModel):
    """单个类别的统计结果。"""

    category: str = Field(description="消费类别，取值见 CATEGORIES")
    amount: str = Field(description="该类支出合计，单位元")
    count: int = Field(description="该类笔数")
    ratio: float = Field(description="金额占比，0~1，保留四位小数")


class StatsCategoriesOut(BaseModel):
    """分类占比：按金额降序，仅返回有数据的类别。"""

    start: datetime
    end: datetime
    total_amount: str = Field(description="全部分类合计，单位元")
    items: list[CategoryStatOut]


class TrendPointOut(BaseModel):
    """趋势上的一个点。"""

    period: str = Field(description="统计周期：day 为 YYYY-MM-DD，month 为 YYYY-MM")
    amount: str = Field(description="该周期支出合计，单位元")
    count: int = Field(description="该周期笔数")


class StatsTrendOut(BaseModel):
    """趋势：缺失周期补 0，保证前端可以直接连成折线。"""

    granularity: Literal["day", "month"]
    start: datetime
    end: datetime
    points: list[TrendPointOut]


class StatsRangeOut(BaseModel):
    """统计区间。"""

    start: datetime
    end: datetime


class ExpenseAlertOut(BaseModel):
    """单个类别的异常支出提示。"""

    category: str = Field(description="消费类别")
    current_amount: str = Field(description="本期该类支出，单位元")
    mom_amount: str | None = Field(None, description="上月同期该类支出；基期为 0 时为 null")
    yoy_amount: str | None = Field(None, description="去年同月同期该类支出；基期为 0 时为 null")
    mom_change_rate: float | None = Field(None, description="环比增长率 0~1；基期为 0 时为 null")
    yoy_change_rate: float | None = Field(None, description="同比增长率 0~1；基期为 0 时为 null")
    triggers: list[Literal["mom", "yoy"]] = Field(description="触发维度：mom 环比 / yoy 同比")
    message: str = Field(description="可直接展示的中文提示")


class StatsAlertsOut(BaseModel):
    """异常支出提示：按类别对比本月、上月同期与去年同月同期。"""

    month: str = Field(description="统计月份 YYYY-MM")
    as_of: datetime = Field(description="计算截止时间")
    threshold: float = Field(description="触发阈值，0.5 表示 50%")
    current_range: StatsRangeOut
    mom_range: StatsRangeOut
    yoy_range: StatsRangeOut
    count: int
    alerts: list[ExpenseAlertOut]
