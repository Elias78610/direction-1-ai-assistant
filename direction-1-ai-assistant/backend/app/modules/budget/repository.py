from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.budget.models import Budget, CategoryBudget
from app.modules.expense.models import Expense


class BudgetRepository:
    """预算数据访问层：预算读写与当月支出汇总。"""

    def __init__(self, db: Session):
        self.db = db

    def get(self, month: str) -> Budget | None:
        """按月份查询预算，不存在返回 None。"""
        return self.db.scalar(select(Budget).where(Budget.month == month))

    def create(self, month: str, amount: Decimal) -> Budget:
        """新增一条预算记录，事务由 service 提交。"""
        budget = Budget(month=month, amount=amount)
        self.db.add(budget)
        return budget

    def update(self, budget: Budget, amount: Decimal) -> Budget:
        """覆盖已有预算金额，事务由 service 提交。"""
        budget.amount = amount
        return budget

    def delete(self, budget: Budget) -> None:
        """删除预算记录，事务由 service 提交。"""
        self.db.delete(budget)

    def get_category_budget(self, month: str, category: str) -> CategoryBudget | None:
        """按月份和类别查询分类预算，不存在返回 None。"""
        stmt = select(CategoryBudget).where(
            CategoryBudget.month == month,
            CategoryBudget.category == category,
        )
        return self.db.scalar(stmt)

    def list_category_budgets(self, month: str) -> list[CategoryBudget]:
        """查询某月已设置的全部分类预算。"""
        stmt = (
            select(CategoryBudget)
            .where(CategoryBudget.month == month)
            .order_by(CategoryBudget.category)
        )
        return list(self.db.scalars(stmt))

    def create_category_budget(
        self, month: str, category: str, amount: Decimal
    ) -> CategoryBudget:
        """新增分类预算，事务由 service 提交。"""
        budget = CategoryBudget(month=month, category=category, amount=amount)
        self.db.add(budget)
        return budget

    def update_category_budget(
        self, budget: CategoryBudget, amount: Decimal
    ) -> CategoryBudget:
        """覆盖分类预算金额，事务由 service 提交。"""
        budget.amount = amount
        return budget

    def delete_category_budget(self, budget: CategoryBudget) -> None:
        """删除分类预算，事务由 service 提交。"""
        self.db.delete(budget)

    def sum_spent(
        self, start: datetime, end: datetime, category: str | None = None
    ) -> Decimal:
        """统计时间范围内的支出总额；传 category 时只统计该类别。"""
        stmt = select(func.sum(Expense.amount)).where(
            Expense.spent_at >= start,
            Expense.spent_at <= end,
        )
        if category is not None:
            stmt = stmt.where(Expense.category == category)
        value = self.db.scalar(stmt)
        # SQLite 下 SUM 可能返回 float，统一转成 Decimal 并保留两位小数
        return Decimal(str(value or 0)).quantize(Decimal("0.01"))
