from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# 预算月份格式：1900-2099 年，月份两位补零。
# 路由和 service 共用，避免两处规则不一致。
MONTH_PATTERN = r"^(19|20)\d{2}-(0[1-9]|1[0-2])$"

BudgetStatus = Literal["normal", "warning", "exceeded"]


class BudgetSet(BaseModel):
    """设置月度预算请求。"""

    # 严格模式：未定义字段直接返回 422，避免前端字段拼错被静默忽略
    model_config = ConfigDict(extra="forbid")

    amount: Decimal = Field(
        ..., gt=0, max_digits=12, decimal_places=2,
        description="当月预算金额，单位：元，必须大于 0", examples=[1000.00])


class BudgetOut(BaseModel):
    """预算与执行情况。

    amount / spent / remaining 均为元字符串，usage_percent 为 0-100 的数字。
    """

    month: str                                   # 预算月份 YYYY-MM
    amount: Decimal                              # 预算金额
    spent: Decimal                               # 当月已花
    remaining: Decimal                           # 剩余，超支时为负数
    usage_percent: float                         # 使用率，如 85.6 表示 85.6%
    status: BudgetStatus                         # 状态
    message: str                                 # 给前端直接展示的提示文案


class CategoryBudgetOut(BaseModel):
    """单个分类的月度预算与执行情况。"""

    month: str                                   # 预算月份 YYYY-MM
    category: str                                # 固定消费类别
    amount: Decimal                              # 该类别预算金额
    spent: Decimal                               # 该类别当月已花
    remaining: Decimal                           # 剩余，超支时为负数
    usage_percent: float                         # 使用率，如 85.6 表示 85.6%
    status: BudgetStatus                         # 状态
    message: str                                 # 给前端直接展示的提示文案
    exceeded: bool = False                       # 是否已超过预算


class CategoryBudgetSummaryOut(BaseModel):
    """分类预算汇总，供统计页卡片展示。"""

    month: str
    total_budget: Decimal                        # 已设置分类预算之和
    total_spent: Decimal                         # 已设置预算分类的支出之和
    remaining: Decimal                           # 剩余，超支时为负数
    usage_percent: float                         # 使用率
    status: BudgetStatus                         # 汇总状态
    category_count: int                          # 已设置预算的分类数
    exceeded_count: int                          # 超支分类数
    unbudgeted_spent: Decimal                    # 未设置预算分类的支出


class CategoryBudgetListOut(BaseModel):
    """某月分类预算列表与汇总。"""

    month: str
    summary: CategoryBudgetSummaryOut
    items: list[CategoryBudgetOut]
