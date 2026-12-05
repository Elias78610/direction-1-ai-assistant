"""异常支出接口的请求 / 响应结构。"""

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

AnomalySource = Literal["manual", "auto"]


class AnomalyMarkIn(BaseModel):
    """手动标记异常请求。"""

    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(
        None, max_length=255, description="可选的异常原因")


class AnomalySettingsIn(BaseModel):
    """更新自动检测设置请求。"""

    model_config = ConfigDict(extra="forbid")

    auto_detect_enabled: bool = Field(
        ..., description="是否开启自动异常检测")


class AnomalySettingsOut(BaseModel):
    """自动检测设置响应。"""

    auto_detect_enabled: bool = Field(description="是否开启自动异常检测")
    updated_time: datetime | None = Field(
        None, description="最后更新时间，未初始化时为 null")


class AnomalyItemOut(BaseModel):
    """一笔异常支出。"""

    id: int = Field(description="账目 id")
    amount: Decimal = Field(description="账目金额，单位元")
    category: str = Field(description="消费类别")
    spent_at: datetime = Field(description="消费时间")
    note: str | None = Field(None, description="备注")
    source: str = Field(description="账目来源：manual / nlp / ocr")
    raw_text: str | None = Field(None, description="原始输入或 OCR 文本")
    image_path: str | None = Field(None, description="小票图片相对路径")
    anomaly_reason: str = Field(description="异常原因")
    anomaly_source: AnomalySource = Field(
        description="异常来源：manual 人工标记 / auto 自动检测")
    marked_at: datetime | None = Field(
        None, description="人工标记时间；自动检测为 null")


class AnomalyListOut(BaseModel):
    """异常支出清单。"""

    start: str = Field(description="查询开始时间，未传时为空字符串")
    end: str = Field(description="查询结束时间，未传时为空字符串")
    total: int = Field(description="异常总笔数")
    auto_detect_enabled: bool = Field(description="自动检测是否开启")
    manual_count: int = Field(description="人工标记笔数")
    auto_count: int = Field(description="自动检测笔数")
    items: list[AnomalyItemOut] = Field(default_factory=list)
