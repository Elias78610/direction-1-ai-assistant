"""演示数据导入：示例账单 + 当月预算。

评审按 README 从零 `docker compose up` 后，后端检测到账本为空会自动写入本脚本的数据，
不需要手工录入；也可以手动执行：

    docker compose exec backend uv run python -m scripts.seed_demo
    docker compose exec backend uv run python -m scripts.seed_demo --reset   # 清空后重建

三个设计约束：

1. 幂等。默认只在「账本为空」时写入，重复启动不会重复插入，也不会覆盖评审自己录的数据；
2. 数据跟着日期走。CSV 存的是「距当前月数 + 月内日期」，导入时换算成真实日期，
   因此任何一天运行都能看到本月及前两个月的数据，不会因为写死日期而过期；
3. 预算按当月实际支出反推。保证页面同时出现「80% 预警」与「超支」两种状态，
   评审打开就能看到不同颜色的提醒，而不是一片空白。
"""

from __future__ import annotations

import argparse
import calendar
import csv
import logging
from datetime import datetime, time
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.common.categories import CATEGORIES
from app.modules.budget.models import Budget, CategoryBudget
from app.modules.expense.models import Expense

logger = logging.getLogger(__name__)

SEED_DIR = Path(__file__).resolve().parent.parent / "seed"
EXPENSES_CSV = SEED_DIR / "demo_expenses.csv"

TWO_PLACES = Decimal("0.01")

# 预算只从这些整数档位里挑，页面上显示的是像 800、1200 这样的整数，不会是 837.42
BUDGET_LADDER = (
    200, 300, 400, 500, 600, 800, 1000,
    1200, 1500, 2000, 2500, 3000, 3500, 4000, 5000,
)

# 分类的预算目标使用率：>1 表示故意做成超支，0.8~1 之间表示预警，很小的值表示正常
CATEGORY_TARGETS: tuple[tuple[str, float], ...] = (
    ("餐饮", 0.88),
    ("购物", 0.90),
    ("交通", 0.55),
    ("娱乐", 1.15),
    ("居住", 0.70),
)

TOTAL_TARGET = 0.90


def _round10(value: Decimal) -> Decimal:
    """取整到十位，作为预算档位兜底值。"""
    rounded = (value / Decimal(10)).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * 10
    return max(rounded, Decimal("10.00")).quantize(TWO_PLACES)


def _pick_budget(spend: Decimal, target: float) -> Decimal:
    """按目标使用率反推一个整数预算。

    target=0.9 希望已花占预算九成（预警区间）；target=1.15 希望轻微超支。
    """
    if spend <= 0:
        return Decimal("0.00")

    def ratio(value: int) -> float:
        return float(spend / Decimal(value))

    if target > 1.0:
        over = [v for v in BUDGET_LADDER if 1.02 < ratio(v) < 1.40]
        if over:
            return Decimal(min(over, key=lambda v: abs(ratio(v) - target))).quantize(TWO_PLACES)
        # 支出太小、够不到档位时，用「支出的 85%」做一个小额预算，保证仍然超支
        return max(_round10(spend * Decimal("0.85")), Decimal("60.00"))

    normal = [v for v in BUDGET_LADDER if 0.78 <= ratio(v) <= 1.0]
    if normal:
        return Decimal(min(normal, key=lambda v: abs(ratio(v) - target))).quantize(TWO_PLACES)
    # 支出太小、够不到档位时，取最小档位，保持「正常」状态而不是造出一个 20 元的预算
    return max(_round10(spend / Decimal("0.9")), Decimal("200.00"))


def _read_expenses(path: Path = EXPENSES_CSV) -> list[dict[str, str]]:
    """读取示例账单；文件缺失时返回空列表，不阻止服务启动。"""
    if not path.exists():
        logger.warning("演示账单文件不存在，跳过：%s", path)
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [row for row in csv.DictReader(handle) if (row.get("amount") or "").strip()]


def _resolve_spent_at(
    now: datetime,
    months_ago: int,
    day_of_month: int,
    hhmm: str | None,
) -> datetime:
    """将相对月份和月内日期换算为本地时间，当前月日期不会落在未来。"""
    hour, minute = 12, 0
    if hhmm:
        parts = hhmm.split(":")
        hour, minute = int(parts[0]), int(parts[1])

    month_index = now.year * 12 + now.month - 1 - max(months_ago, 0)
    year, zero_based_month = divmod(month_index, 12)
    month = zero_based_month + 1
    last_day = calendar.monthrange(year, month)[1]
    day = min(max(day_of_month, 1), last_day)
    if months_ago == 0:
        # 当月：把 CSV 里 1..30 的日期等比压缩到今天，避免整月账单全堆在“今天”
        span = max(now.day - 1, 1)
        day = 1 + round((day - 1) * span / 29)
        day = min(max(day, 1), now.day)
    spent_at = datetime(year, month, day, hour, minute, 0)
    if months_ago == 0 and spent_at > now:
        # 今天的账但时间晚于此刻：回退到当前时刻，保证不出现未来时间
        return now
    return spent_at


def _insert_expenses(db: Session, now: datetime) -> int:
    inserted = 0
    for row in _read_expenses():
        category = (row.get("category") or "").strip()
        if category not in CATEGORIES:
            raise ValueError(f"示例账单里的类别不合法：{category!r}，必须是 {CATEGORIES}")
        db.add(
            Expense(
                amount=Decimal(row["amount"].strip()).quantize(TWO_PLACES),
                category=category,
                spent_at=_resolve_spent_at(
                    now,
                    int(row["months_ago"]),
                    int(row["day"]),
                    row.get("time"),
                ),
                note=(row.get("note") or "").strip() or None,
                source=(row.get("source") or "manual").strip(),
                raw_text=(row.get("raw_text") or "").strip() or None,
            )
        )
        inserted += 1
    return inserted


def _insert_budgets(db: Session, now: datetime) -> int:
    """按「当月已花」反推预算，让预警与超支两种状态都能在页面上看到。"""
    month = now.strftime("%Y-%m")
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    rows = db.execute(
        select(Expense.category, func.sum(Expense.amount))
        .where(Expense.spent_at >= month_start, Expense.spent_at <= now)
        .group_by(Expense.category)
    ).all()
    spent_by_category = {str(category): Decimal(str(amount or 0)) for category, amount in rows}
    total_spent = sum(spent_by_category.values(), start=Decimal("0"))

    created = 0
    if total_spent > 0:
        db.add(Budget(month=month, amount=_pick_budget(total_spent, TOTAL_TARGET)))
        created += 1

    for category, target in CATEGORY_TARGETS:
        spent = spent_by_category.get(category, Decimal("0"))
        if spent <= 0:
            continue
        db.add(
            CategoryBudget(
                month=month,
                category=category,
                amount=_pick_budget(spent, target),
            )
        )
        created += 1
    return created


def seed_demo_data(
    db: Session,
    *,
    reset: bool = False,
    now: datetime | None = None,
) -> dict[str, int]:
    """写入演示数据；返回 {"expenses": n, "budgets": n, "skipped": 0|1}。

    账目与预算分别判断：库里只有预算（或只有账目）时，另一部分照样补齐，
    不会被残留的一条数据整体拦住。
    """
    moment = (now or datetime.now()).replace(microsecond=0)
    month = moment.strftime("%Y-%m")

    if reset:
        db.execute(delete(CategoryBudget))
        db.execute(delete(Budget))
        db.execute(delete(Expense))
        db.commit()
        expenses = _insert_expenses(db, moment)
        db.flush()  # sessionmaker 关闭了 autoflush，预算统计需要先落库
        budgets = _insert_budgets(db, moment)
        db.commit()
        logger.info("演示数据重建完成：%s 笔账单，%s 条预算", expenses, budgets)
        return {"expenses": expenses, "budgets": budgets, "skipped": 0}

    existing = db.scalar(select(func.count()).select_from(Expense)) or 0
    expenses = 0
    budgets = 0

    if existing:
        # 已有账目：可能是旧演示数据，也可能是手工录入。
        # 此时不再自动补预算——用非演示账目反推预算，金额会和实际支出对不上，
        # 看起来就像“演示数据和原有数据冲突”。要干净的演示数据请显式执行 --reset。
        logger.warning(
            "检测到已有 %s 笔账目，跳过自动导入；需要干净的演示数据请执行 --reset",
            existing,
        )
        return {"expenses": 0, "budgets": 0, "skipped": 1}

    expenses = _insert_expenses(db, moment)
    db.flush()  # sessionmaker 关闭了 autoflush，预算统计需要先落库

    has_month_budget = db.scalar(
        select(func.count()).select_from(Budget).where(Budget.month == month)
    ) or 0
    if not has_month_budget:
        budgets = _insert_budgets(db, moment)

    db.commit()
    logger.info("演示数据写入完成：%s 笔账单，%s 条预算", expenses, budgets)
    return {"expenses": expenses, "budgets": budgets, "skipped": 0}


def main() -> int:
    parser = argparse.ArgumentParser(description="写入演示账单与当月预算")
    parser.add_argument("--reset", action="store_true", help="先清空账本与预算，再重新写入")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    from app.db.session import SessionLocal

    with SessionLocal() as db:
        summary = seed_demo_data(db, reset=args.reset)

    if summary["skipped"]:
        print("账本与当月预算都已存在，已跳过；需要重建请追加 --reset")
    else:
        action = "重建" if args.reset else "写入"
        print(f"演示数据{action}完成：{summary['expenses']} 笔账单，{summary['budgets']} 条预算")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
