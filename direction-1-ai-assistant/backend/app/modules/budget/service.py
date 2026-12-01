import calendar
import logging
import re
from datetime import date, datetime, time
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.common.categories import CATEGORIES
from app.core.exceptions import AppException
from app.modules.budget.repository import BudgetRepository
from app.modules.budget.schemas import (
    MONTH_PATTERN,
    BudgetOut,
    CategoryBudgetListOut,
    CategoryBudgetOut,
    CategoryBudgetSummaryOut,
)

# 使用率达到 80% 进入预警；超过 100% 才算超支
WARNING_RATIO = Decimal("0.8")
PERCENT = Decimal("0.01")

logger = logging.getLogger(__name__)

MONTH_RE = re.compile(MONTH_PATTERN)


class BudgetService:
    """预算业务层：月份边界、使用比例、状态与提示文案。"""

    def __init__(self, repo: BudgetRepository, db: Session):
        self.repo = repo
        self.db = db

    def set_budget(self, month: str, amount: Decimal) -> BudgetOut:
        """设置预算，同月重复设置视为更新。"""
        # 先校验月份再写库：非法月份必须在产生任何写入之前失败，
        # 否则 commit 后再计算状态会留下脏数据
        self._month_range(month)

        budget = self.repo.get(month)
        if budget is None:
            # 首次设置：新增。并发下两个请求可能同时读到 None，
            # 后提交的一方会触发 month 唯一索引冲突，此时回滚并改为更新。
            self.repo.create(month, amount)
            try:
                self.db.commit()
            except IntegrityError:
                self.db.rollback()
                budget = self.repo.get(month)
                if budget is None:
                    raise
                logger.info("预算并发写入冲突，已转为更新：month=%s", month)
                self.repo.update(budget, amount)
                self.db.commit()
        else:
            self.repo.update(budget, amount)  # 已存在：覆盖金额
            self.db.commit()

        # 写入后统一走查询逻辑，返回同样的执行情况结构
        result = self.get_status(month)
        # 刚写入的预算一定存在
        assert result is not None
        return result

    def delete_budget(self, month: str) -> bool:
        """取消预算：成功返回 True，该月未设置预算返回 False。"""
        # 与设置接口一致，先校验月份，避免非法月份走到数据库
        self._month_range(month)

        budget = self.repo.get(month)
        if budget is None:
            return False
        self.repo.delete(budget)
        self.db.commit()
        return True

    def set_category_budget(
        self, month: str, category: str, amount: Decimal
    ) -> CategoryBudgetOut:
        """设置某月某个类别的预算，重复设置视为更新。"""
        self._month_range(month)
        category = self._validate_category(category)

        budget = self.repo.get_category_budget(month, category)
        if budget is None:
            # 与总预算相同的并发处理：唯一索引冲突后回滚并改为更新
            self.repo.create_category_budget(month, category, amount)
            try:
                self.db.commit()
            except IntegrityError:
                self.db.rollback()
                budget = self.repo.get_category_budget(month, category)
                if budget is None:
                    raise
                logger.info(
                    "分类预算并发写入冲突，已转为更新：month=%s category=%s",
                    month, category,
                )
                self.repo.update_category_budget(budget, amount)
                self.db.commit()
        else:
            self.repo.update_category_budget(budget, amount)
            self.db.commit()

        result = self.get_category_status(month, category)
        assert result is not None
        return result

    def delete_category_budget(self, month: str, category: str) -> bool:
        """取消分类预算：成功返回 True，未设置返回 False。"""
        self._month_range(month)
        category = self._validate_category(category)

        budget = self.repo.get_category_budget(month, category)
        if budget is None:
            return False
        self.repo.delete_category_budget(budget)
        self.db.commit()
        return True

    def get_category_status(
        self, month: str, category: str
    ) -> CategoryBudgetOut | None:
        """查询单个分类预算与执行情况，未设置返回 None。"""
        self._month_range(month)
        category = self._validate_category(category)

        budget = self.repo.get_category_budget(month, category)
        if budget is None:
            return None

        start, end = self._month_range(month)
        spent = self.repo.sum_spent(start, end, category)
        fields = self._status_fields(budget.amount, spent, f"本月{category}")
        return CategoryBudgetOut(
            month=month,
            category=category,
            amount=budget.amount,
            spent=spent,
            **fields,
        )

    def list_category_status(
        self, month: str, include_all: bool = False
    ) -> CategoryBudgetListOut:
        """查询某月分类预算列表与汇总。

        include_all=True 时返回全部固定类别，未设置预算的类别金额为 0，
        用于前端预算设置面板回填每个分类的实际支出。
        """
        start, end = self._month_range(month)
        budgets = self.repo.list_category_budgets(month)
        budget_map = {budget.category: budget for budget in budgets}

        categories = list(CATEGORIES) if include_all else list(budget_map)
        for category in budget_map:
            if category not in categories:
                categories.append(category)

        all_categories = list(CATEGORIES) + [
            category for category in budget_map if category not in CATEGORIES
        ]
        spent_by_category = {
            category: self.repo.sum_spent(start, end, category)
            for category in all_categories
        }

        items: list[CategoryBudgetOut] = []
        for category in categories:
            budget = budget_map.get(category)
            spent = spent_by_category.get(category, Decimal("0.00"))
            if budget is None:
                fields = {
                    "remaining": -spent,
                    "usage_percent": 0.0,
                    "status": "normal",
                    "message": f"本月{category}未设置预算",
                    "exceeded": False,
                }
                amount = Decimal("0.00")
            else:
                amount = budget.amount
                fields = self._status_fields(
                    amount, spent, f"本月{category}")
                fields["exceeded"] = fields["status"] == "exceeded"
            items.append(
                CategoryBudgetOut(
                    month=month,
                    category=category,
                    amount=amount,
                    spent=spent,
                    **fields,
                )
            )

        total_budget = sum(
            (budget.amount for budget in budgets), Decimal("0.00"))
        total_spent = sum(
            (spent_by_category.get(category, Decimal("0.00"))
             for category in budget_map),
            Decimal("0.00"),
        )
        unbudgeted_spent = sum(
            (spent for category, spent in spent_by_category.items()
             if category not in budget_map),
            Decimal("0.00"),
        )

        if total_budget > 0:
            summary_fields = self._status_fields(
                total_budget, total_spent, "本月分类预算")
            summary_status = summary_fields["status"]
            summary_usage = summary_fields["usage_percent"]
            summary_remaining = summary_fields["remaining"]
        else:
            summary_status = "normal"
            summary_usage = 0.0
            summary_remaining = -total_spent

        summary = CategoryBudgetSummaryOut(
            month=month,
            total_budget=total_budget,
            total_spent=total_spent,
            remaining=summary_remaining,
            usage_percent=summary_usage,
            status=summary_status,
            category_count=len(budgets),
            exceeded_count=sum(
                1 for category, budget in budget_map.items()
                if spent_by_category.get(category, Decimal("0.00")) > budget.amount
            ),
            unbudgeted_spent=unbudgeted_spent,
        )
        return CategoryBudgetListOut(month=month, summary=summary, items=items)

    def get_status(self, month: str) -> BudgetOut | None:
        """查询预算与执行情况，未设置预算返回 None。"""
        budget = self.repo.get(month)
        if budget is None:
            return None

        # 按自然月统计，包含最后一天 23:59:59
        start, end = self._month_range(month)
        spent = self.repo.sum_spent(start, end)
        amount = budget.amount
        fields = self._status_fields(amount, spent, "本月")

        return BudgetOut(
            month=month,
            amount=amount,
            spent=spent,
            **fields,
        )

    @staticmethod
    def _status_fields(
        amount: Decimal, spent: Decimal, label: str
    ) -> dict:
        """按金额、支出和展示名称计算剩余、使用率、状态与提示文案。"""
        remaining = amount - spent
        # 使用率保留两位小数，避免前端看到 85.59999
        usage = (spent / amount * 100).quantize(PERCENT, rounding=ROUND_HALF_UP)

        if spent > amount:
            status = "exceeded"
            message = f"{label}已超支 {(-remaining):.2f} 元"
        elif spent >= amount * WARNING_RATIO:
            status = "warning"
            message = f"{label}预算已使用 {usage:.2f}%，注意控制支出"
        else:
            status = "normal"
            message = f"{label}预算剩余 {remaining:.2f} 元"

        return {
            "remaining": remaining,
            "usage_percent": float(usage),
            "status": status,
            "message": message,
        }

    @staticmethod
    def _validate_category(category: str) -> str:
        """类别必须来自固定列表，返回去除首尾空白后的名称。"""
        candidate = str(category).strip()
        if candidate not in CATEGORIES:
            raise AppException(
                code="BAD_REQUEST",
                message=f"类别必须是以下之一：{'、'.join(CATEGORIES)}",
                status_code=400,
            )
        return candidate

    @staticmethod
    def _month_range(month: str) -> tuple[datetime, datetime]:
        """YYYY-MM → 当月第一天 00:00:00 到月末 23:59:59。

        路由层已经用正则限制格式，这里再做一层防御，
        即使 service 被直接调用也不会因为非法年份抛 500。
        """
        if not isinstance(month, str) or not MONTH_RE.fullmatch(month):
            raise AppException(
                code="BAD_REQUEST",
                message="预算月份不合法，格式应为 YYYY-MM",
                status_code=400,
            )

        try:
            year, mon = int(month[:4]), int(month[5:7])
            first = date(year, mon, 1)
            last_day = calendar.monthrange(year, mon)[1]
        except (TypeError, ValueError) as exc:
            raise AppException(
                code="BAD_REQUEST",
                message="预算月份不合法，格式应为 YYYY-MM",
                status_code=400,
            ) from exc

        return (
            datetime.combine(first, time.min),
            datetime.combine(date(year, mon, last_day), time(23, 59, 59)),
        )
