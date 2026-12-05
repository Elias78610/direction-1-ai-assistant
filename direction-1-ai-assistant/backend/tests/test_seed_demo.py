"""演示账单导入：日期覆盖、幂等与重建。"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import delete, func, select

from app.modules.budget.models import Budget, CategoryBudget
from app.modules.expense.models import Expense
from app.modules.seed_marker import SeedMarker
from scripts.seed_demo import seed_demo_data

# 51 笔示例账单 + 2 笔票据（seed/demo_receipts.csv）
EXPECTED_EXPENSES = 53


def _month_key(moment: datetime, months_ago: int) -> str:
    index = moment.year * 12 + moment.month - 1 - months_ago
    year, month_zero_based = divmod(index, 12)
    return f"{year:04d}-{month_zero_based + 1:02d}"


def test_seed_demo_is_idempotent_and_resettable(db_session):
    now = datetime(2026, 12, 5, 12, 0, 0)

    first = seed_demo_data(db_session, now=now)
    assert first["expenses"] == EXPECTED_EXPENSES
    assert first["budgets"] > 0
    assert first["skipped"] == 0

    rows = db_session.scalars(select(Expense)).all()
    assert len(rows) == EXPECTED_EXPENSES
    assert {row.spent_at.strftime("%Y-%m") for row in rows} == {
        _month_key(now, offset) for offset in range(3)
    }
    assert all(row.spent_at <= now for row in rows)

    # 票据要落成 source=ocr 的账目，并带上 data/uploads/ 下的图片路径
    ocr_rows = [row for row in rows if row.source == "ocr"]
    assert len(ocr_rows) == 2
    assert all(
        row.image_path and row.image_path.startswith("data/uploads/demo/")
        for row in ocr_rows
    )

    total_budget = db_session.scalar(select(Budget))
    assert total_budget is not None
    assert db_session.scalar(select(func.count()).select_from(Budget)) == 1
    assert db_session.scalar(select(func.count()).select_from(CategoryBudget)) > 0

    month_rows = [row for row in rows if row.spent_at.strftime("%Y-%m") == _month_key(now, 0)]
    total_spent = sum((row.amount for row in month_rows), start=0)
    assert total_budget.amount * Decimal("0.8") <= total_spent <= total_budget.amount
    category_budgets = {
        row.category: row
        for row in db_session.scalars(select(CategoryBudget)).all()
    }
    spent_by_category = {}
    for row in month_rows:
        spent_by_category[row.category] = spent_by_category.get(row.category, 0) + row.amount
    assert Decimal("0.8") <= (
        spent_by_category["餐饮"] / category_budgets["餐饮"].amount
    ) <= Decimal("1")
    assert spent_by_category["娱乐"] > category_budgets["娱乐"].amount

    # 当月账单要铺开在多个日期上，而不是全部堆在“今天”
    assert len({row.spent_at.day for row in month_rows}) > 1

    repeated = seed_demo_data(db_session, now=now)
    assert repeated == {"expenses": 0, "budgets": 0, "skipped": 1}
    assert db_session.scalar(select(func.count()).select_from(Expense)) == EXPECTED_EXPENSES
    assert db_session.scalar(
        select(SeedMarker).where(SeedMarker.name == "demo_expenses")
    ) is not None

    rebuilt = seed_demo_data(db_session, reset=True, now=now)
    assert rebuilt["expenses"] == EXPECTED_EXPENSES
    assert rebuilt["skipped"] == 0
    assert db_session.scalar(select(func.count()).select_from(Expense)) == EXPECTED_EXPENSES


def test_seed_demo_fills_expenses_when_only_budget_exists(db_session):
    """库里残留一条预算时，账单仍然要补进来，不能被整体跳过。"""
    now = datetime(2026, 12, 5, 12, 0, 0)
    db_session.add(Budget(month=_month_key(now, 0), amount=Decimal("1000.00")))
    db_session.commit()

    summary = seed_demo_data(db_session, now=now)

    assert summary["expenses"] == EXPECTED_EXPENSES
    assert summary["budgets"] == 0  # 当月预算已存在，不重复写
    assert summary["skipped"] == 0
    assert db_session.scalar(select(func.count()).select_from(Expense)) == EXPECTED_EXPENSES


def test_seed_demo_skips_when_foreign_expenses_exist(db_session):
    """库里有非演示账目且没有当月预算时，不拿这些账目反推预算。"""
    now = datetime(2026, 12, 5, 12, 0, 0)
    db_session.add(
        Expense(
            amount=Decimal("88.00"),
            category="餐饮",
            spent_at=now.replace(day=1),
            note="手工录入",
            source="manual",
        )
    )
    db_session.commit()

    summary = seed_demo_data(db_session, now=now)

    assert summary == {"expenses": 0, "budgets": 0, "skipped": 1}
    assert db_session.scalar(select(func.count()).select_from(Expense)) == 1
    assert db_session.scalar(select(func.count()).select_from(Budget)) == 0
    assert db_session.scalar(
        select(SeedMarker).where(SeedMarker.name == "demo_expenses")
    ) is None


def test_seed_demo_reseeds_when_rows_deleted_but_marker_remains(db_session):
    """账目被删空但标记还在时，应重新导入，而不是当成“已完成”。"""
    now = datetime(2026, 12, 5, 12, 0, 0)
    seed_demo_data(db_session, now=now)

    db_session.execute(delete(Expense))
    db_session.commit()

    summary = seed_demo_data(db_session, now=now)

    assert summary["expenses"] == EXPECTED_EXPENSES
    assert summary["skipped"] == 0
    assert db_session.scalar(select(func.count()).select_from(Expense)) == EXPECTED_EXPENSES


def test_seed_demo_repairs_budget_when_only_budget_deleted(db_session):
    """账目和标记都在、只删了预算时，应把预算补回来。"""
    now = datetime(2026, 12, 5, 12, 0, 0)
    seed_demo_data(db_session, now=now)

    db_session.execute(delete(CategoryBudget))
    db_session.execute(delete(Budget))
    db_session.commit()

    summary = seed_demo_data(db_session, now=now)

    assert summary["expenses"] == 0  # 账目不动
    assert summary["budgets"] == 6   # 1 条总预算 + 5 条分类预算
    assert summary["skipped"] == 0
    assert db_session.scalar(select(func.count()).select_from(Budget)) == 1
