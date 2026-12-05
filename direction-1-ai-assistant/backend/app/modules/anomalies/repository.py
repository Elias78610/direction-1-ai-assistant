"""异常支出数据访问层。"""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.anomalies.models import AnomalyFlag, AnomalySettings
from app.modules.budget.models import CategoryBudget
from app.modules.expense.models import Expense


class AnomalyRepository:
    """异常支出相关的查询与写入。"""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_expense(self, expense_id: int) -> Expense | None:
        """按 id 查询账目。"""
        return self.db.get(Expense, expense_id)

    def list_expenses(
        self, start: datetime | None, end: datetime | None
    ) -> list[Expense]:
        """查询时间范围内的账目，按消费时间倒序。"""
        stmt = select(Expense)
        if start is not None:
            stmt = stmt.where(Expense.spent_at >= start)
        if end is not None:
            stmt = stmt.where(Expense.spent_at <= end)
        stmt = stmt.order_by(Expense.spent_at.desc(), Expense.id.desc())
        return list(self.db.scalars(stmt))

    def get_flag(self, expense_id: int) -> AnomalyFlag | None:
        """查询某笔账目的异常标记。"""
        return self.db.scalar(
            select(AnomalyFlag).where(AnomalyFlag.expense_id == expense_id)
        )

    def list_flags(self, expense_ids: list[int]) -> list[AnomalyFlag]:
        """批量查询多笔账目的异常标记。"""
        if not expense_ids:
            return []
        stmt = select(AnomalyFlag).where(
            AnomalyFlag.expense_id.in_(expense_ids))
        return list(self.db.scalars(stmt))

    def create_flag(
        self, expense_id: int, source: str, reason: str | None
    ) -> AnomalyFlag:
        """新增异常标记，事务由 service 提交。"""
        flag = AnomalyFlag(
            expense_id=expense_id, source=source, reason=reason)
        self.db.add(flag)
        return flag

    def delete_flag(self, flag: AnomalyFlag) -> None:
        """删除异常标记，事务由 service 提交。"""
        self.db.delete(flag)

    def get_settings(self) -> AnomalySettings | None:
        """读取单例设置。"""
        return self.db.scalar(
            select(AnomalySettings).order_by(AnomalySettings.id).limit(1)
        )

    def create_settings(self) -> AnomalySettings:
        """创建默认设置，事务由 service 提交。"""
        settings = AnomalySettings(auto_detect_enabled=True)
        self.db.add(settings)
        return settings

    def list_category_budgets(self, months: set[str]) -> list[CategoryBudget]:
        """查询涉及月份的预算，用于自动检测。"""
        if not months:
            return []
        stmt = select(CategoryBudget).where(CategoryBudget.month.in_(months))
        return list(self.db.scalars(stmt))
