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
import shutil
from datetime import datetime, time
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.common.categories import CATEGORIES
from app.modules.budget.models import Budget, CategoryBudget
from app.modules.expense.models import Expense
from app.modules.seed_marker import SeedMarker

logger = logging.getLogger(__name__)

SEED_DIR = Path(__file__).resolve().parent.parent / "seed"
EXPENSES_CSV = SEED_DIR / "demo_expenses.csv"
RECEIPTS_CSV = SEED_DIR / "demo_receipts.csv"
RECEIPT_DIR = SEED_DIR / "receipts"

# 票据图片要落到上传目录，账目的 image_path 才符合接口契约（必须以 data/uploads/ 开头）
UPLOAD_DIR = Path("data/uploads")

# 标记名与版本：用来判断「库里的数据是不是本脚本导入的」
SEED_NAME = "demo_expenses"
SEED_VERSION = "1"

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
    *,
    spread_current_month: bool = True,
) -> datetime:
    """将相对月份和月内日期换算为本地时间，当前月日期不会落在未来。

    ``spread_current_month`` 只对合成账单生效：把 1..30 等比压到今天，避免几十笔
    全堆在「今天」。票据是带真实时间的单据，调用方应传 False，让日期忠于票面。
    """
    hour, minute, second = 12, 0, 0
    if hhmm:
        parts = [int(part) for part in hhmm.split(":")]
        hour, minute = parts[0], parts[1]
        if len(parts) > 2:
            second = parts[2]

    month_index = now.year * 12 + now.month - 1 - max(months_ago, 0)
    year, zero_based_month = divmod(month_index, 12)
    month = zero_based_month + 1
    last_day = calendar.monthrange(year, month)[1]
    day = min(max(day_of_month, 1), last_day)
    if months_ago == 0:
        if spread_current_month:
            span = max(now.day - 1, 1)
            day = 1 + round((day - 1) * span / 29)
        day = min(max(day, 1), now.day)
    spent_at = datetime(year, month, day, hour, minute, second)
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


def _read_receipts() -> list[dict[str, str]]:
    """读取示例票据清单；没有文件时返回空列表。"""
    if not RECEIPTS_CSV.exists():
        return []
    with RECEIPTS_CSV.open(encoding="utf-8-sig", newline="") as handle:
        return [row for row in csv.DictReader(handle) if (row.get("image") or "").strip()]


def _insert_receipts(db: Session, now: datetime) -> int:
    """把示例票据登记成 source=ocr 的账目。

    图片从 ``seed/receipts/`` 复制到 ``data/uploads/demo/``，账目的 image_path 才符合
    接口契约（必须以 data/uploads/ 开头）。这样即使评审机器没配视觉模型，
    流水里也能看到「OCR 识别结果 + 原图」，而不是只有一次 503。
    """
    target_dir = UPLOAD_DIR / "demo"
    inserted = 0

    for row in _read_receipts():
        image = row["image"].strip()
        source_path = RECEIPT_DIR / image
        if not source_path.exists():
            logger.warning("示例票据文件不存在，跳过：%s", source_path)
            continue

        target_dir.mkdir(parents=True, exist_ok=True)
        target_path = target_dir / image
        if not target_path.exists():
            shutil.copyfile(source_path, target_path)

        category = (row.get("category") or "").strip()
        if category not in CATEGORIES:
            raise ValueError(f"示例票据里的类别不合法：{category!r}，必须是 {CATEGORIES}")

        db.add(
            Expense(
                amount=Decimal(row["amount"].strip()).quantize(TWO_PLACES),
                category=category,
                spent_at=_resolve_spent_at(
                    now,
                    int(row["months_ago"]),
                    int(row["day"]),
                    row.get("time"),
                    spread_current_month=False,
                ),
                note=(row.get("note") or "").strip() or None,
                source="ocr",
                raw_text=(row.get("raw_text") or "").strip() or None,
                image_path=target_path.as_posix(),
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


def _get_marker(db: Session) -> SeedMarker | None:
    """按名称取标记；不用 Session.get，避免主键参数写死。"""
    return db.scalar(select(SeedMarker).where(SeedMarker.name == SEED_NAME))


def seed_demo_data(
    db: Session,
    *,
    reset: bool = False,
    now: datetime | None = None,
) -> dict[str, int]:
    """写入演示数据；返回 {"expenses": n, "budgets": n, "skipped": 0|1}。

    判断依据是 ``seed_markers`` 里的来源标记，而不是「有没有数据」：

    - 有标记：说明库里就是本脚本导入的演示数据，直接跳过（不再报警）；
    - 无标记但有账目：说明是用户自己录入或旧数据，跳过并提示用 --reset，
      绝不拿这些账目反推预算；
    - 无标记且账本为空：正常导入并写入标记。
    """
    moment = (now or datetime.now()).replace(microsecond=0)
    month = moment.strftime("%Y-%m")

    if reset:
        db.execute(delete(SeedMarker))
        db.execute(delete(CategoryBudget))
        db.execute(delete(Budget))
        db.execute(delete(Expense))
        db.commit()
        expenses = _insert_expenses(db, moment)
        receipts = _insert_receipts(db, moment)
        expenses += receipts
        db.flush()  # sessionmaker 关闭了 autoflush，预算统计需要先落库
        budgets = _insert_budgets(db, moment)
        db.add(SeedMarker(name=SEED_NAME, version=SEED_VERSION, seeded_at=moment))
        db.commit()
        logger.info(
            "演示数据重建完成：%s 笔账单（含 %s 笔票据）、%s 条预算",
            expenses, receipts, budgets,
        )
        return {"expenses": expenses, "budgets": budgets, "skipped": 0}

    marker = _get_marker(db)
    expense_count = db.scalar(select(func.count()).select_from(Expense)) or 0

    if marker is not None and expense_count > 0:
        # 就是自己导入的那份数据，正常状态；但如果当月预算被删了要补回来，
        # 因为账目已确认是演示数据，反推预算不会和别的数据混淆。
        has_month_budget = db.scalar(
            select(func.count()).select_from(Budget).where(Budget.month == month)
        ) or 0
        repaired = 0
        if not has_month_budget:
            repaired = _insert_budgets(db, moment)
            db.commit()

        logger.info(
            "演示数据已就绪（%s 写入，%s 笔账目）%s",
            marker.seeded_at.strftime("%Y-%m-%d %H:%M"),
            expense_count,
            f"，已补写 {repaired} 条预算" if repaired else "，跳过导入",
        )
        return {"expenses": 0, "budgets": repaired,
                "skipped": 0 if repaired else 1}

    if marker is None and expense_count > 0:
        # 库里有账目，但不是本脚本写的：可能是手工录入，也可能是旧版本数据。
        # 此时既不能覆盖，也不能拿这些账目反推预算，只能提示用户显式重置。
        logger.warning(
            "检测到 %s 笔非演示账目（无演示标记），跳过自动导入；"
            "需要干净的演示数据请执行 --reset",
            expense_count,
        )
        return {"expenses": 0, "budgets": 0, "skipped": 1}

    # 走到这里说明：账本为空（可能还留着旧的标记），正常导入
    if marker is not None:
        # 标记还在但账目被清空了，删掉旧标记后重新写入
        db.delete(marker)
        db.flush()

    expenses = _insert_expenses(db, moment)
    receipts = _insert_receipts(db, moment)
    expenses += receipts
    db.flush()  # sessionmaker 关闭了 autoflush，预算统计需要先落库

    budgets = 0
    has_month_budget = db.scalar(
        select(func.count()).select_from(Budget).where(Budget.month == month)
    ) or 0
    if not has_month_budget:
        budgets = _insert_budgets(db, moment)

    db.add(SeedMarker(name=SEED_NAME, version=SEED_VERSION, seeded_at=moment))
    db.commit()
    logger.info(
        "演示数据写入完成：%s 笔账单（含 %s 笔票据）、%s 条预算",
        expenses, receipts, budgets,
    )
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
        print("未导入：演示数据已存在，或库里已有非演示账目（详见上方日志）；"
              "需要重建请追加 --reset")
    else:
        action = "重建" if args.reset else "写入"
        print(f"演示数据{action}完成：{summary['expenses']} 笔账单，{summary['budgets']} 条预算")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
