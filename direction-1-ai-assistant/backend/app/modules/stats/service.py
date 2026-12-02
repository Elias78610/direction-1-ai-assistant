"""统计业务逻辑：时间范围解析、金额格式化、占比与补零。"""

import calendar
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from app.core.exceptions import AppException
from app.modules.stats.repository import StatsRepository
from app.modules.stats.schemas import (
    CategoryStatOut,
    ExpenseAlertOut,
    StatsAlertsOut,
    StatsCategoriesOut,
    StatsRangeOut,
    StatsSummaryOut,
    StatsTrendOut,
    TrendPointOut,
)

# 趋势点的上限：按天最多一年，按月最多十年，避免一次请求生成超大数组
MAX_TREND_DAYS = 366
MAX_TREND_MONTHS = 120

TWO_PLACES = Decimal("0.01")
RATIO_QUANT = Decimal("0.0001")
ALERT_RATE_QUANT = Decimal("0.0001")


def _now() -> datetime:
    """当前本地时间；单独抽成函数，测试可以固定时间。"""
    return datetime.now().replace(microsecond=0)


def format_amount(value: Decimal) -> str:
    """金额转成固定两位小数的字符串，四舍五入。"""
    return str(value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP))


def _ratio(amount: Decimal, total: Decimal) -> float:
    """占比 0~1，保留四位小数；总金额为 0 时返回 0。"""
    if total <= 0:
        return 0.0
    return float((amount / total).quantize(RATIO_QUANT, rounding=ROUND_HALF_UP))


def _month_last_day(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) + delta
    return total // 12, total % 12 + 1


def _period(year: int, month: int, days: int) -> tuple[datetime, datetime]:
    """某月 1 日到第 days 天（不超过月末）的闭区间。"""
    last = min(days, _month_last_day(year, month))
    return datetime(year, month, 1), datetime(year, month, last, 23, 59, 59)


def _change_rate(current: Decimal, base: Decimal) -> float | None:
    """(本期 - 基期) / 基期；基期为 0 时无法计算，返回 None。"""
    if base <= 0:
        return None
    return float(
        ((current - base) / base).quantize(ALERT_RATE_QUANT, rounding=ROUND_HALF_UP)
    )


def _alert_message(
    category: str,
    current: Decimal,
    mom_amount: Decimal,
    yoy_amount: Decimal,
    triggers: list[str],
    mom_rate: float | None,
    yoy_rate: float | None,
) -> str:
    parts = []
    if "mom" in triggers:
        parts.append(
            f"较上月同期（{format_amount(mom_amount)} 元）增长 {mom_rate * 100:.1f}%"
        )
    if "yoy" in triggers:
        parts.append(
            f"较去年同期（{format_amount(yoy_amount)} 元）增长 {yoy_rate * 100:.1f}%"
        )
    return (
        f"{category}本月支出 {format_amount(current)} 元，"
        + "；".join(parts)
        + "，请留意是否异常。"
    )


def _month_span(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + (end.month - start.month) + 1


def _iter_months(start: date, end: date) -> Iterator[date]:
    current = date(start.year, start.month, 1)
    last = date(end.year, end.month, 1)
    while current <= last:
        yield current
        current = date(
            current.year + current.month // 12,
            current.month % 12 + 1,
            1,
        )


@dataclass(frozen=True)
class TimeRange:
    start: datetime
    end: datetime


class StatsService:
    def __init__(self, repo: StatsRepository) -> None:
        self.repo = repo

    def resolve_range(
        self, start: datetime | None, end: datetime | None
    ) -> TimeRange:
        """按契约解析时间范围。

        - 都不传：本月 1 日 00:00:00 至当前时间
        - 只传 start：end 取当前时间
        - 只传 end：start 取 end 所在月 1 日 00:00:00
        - start > end：400 BAD_REQUEST
        """
        now = _now()
        if start is None and end is None:
            start = datetime(now.year, now.month, 1)
            end = now
        elif start is None:
            assert end is not None  # 供类型检查使用
            start = datetime(end.year, end.month, 1)
        elif end is None:
            end = now

        if start > end:
            raise AppException(
                code="BAD_REQUEST",
                message="开始时间不能晚于结束时间",
                status_code=400,
            )
        return TimeRange(start=start, end=end)

    def summary(
        self, start: datetime | None, end: datetime | None
    ) -> StatsSummaryOut:
        rng = self.resolve_range(start, end)
        count, total = self.repo.summary(rng.start, rng.end)
        average = total / count if count else Decimal("0")
        return StatsSummaryOut(
            start=rng.start,
            end=rng.end,
            total_amount=format_amount(total),
            count=count,
            avg_amount=format_amount(average),
        )

    def categories(
        self, start: datetime | None, end: datetime | None
    ) -> StatsCategoriesOut:
        rng = self.resolve_range(start, end)
        rows = self.repo.by_category(rng.start, rng.end)
        total = sum((amount for _, amount, _ in rows), start=Decimal("0"))
        items = [
            CategoryStatOut(
                category=category,
                amount=format_amount(amount),
                count=count,
                ratio=_ratio(amount, total),
            )
            for category, amount, count in rows
        ]
        return StatsCategoriesOut(
            start=rng.start,
            end=rng.end,
            total_amount=format_amount(total),
            items=items,
        )

    def trend(
        self,
        start: datetime | None,
        end: datetime | None,
        granularity: Literal["day", "month"],
    ) -> StatsTrendOut:
        rng = self.resolve_range(start, end)
        if granularity == "day":
            self._check_day_span(rng)
            rows = self.repo.trend_by_day(rng.start, rng.end)
            by_period = {period: (amount, count) for period, amount, count in rows}
            points = []
            current = rng.start.date()
            last = rng.end.date()
            while current <= last:
                period = current.isoformat()
                amount, count = by_period.get(period, (Decimal("0"), 0))
                points.append(
                    TrendPointOut(
                        period=period,
                        amount=format_amount(amount),
                        count=count,
                    )
                )
                current += timedelta(days=1)
        else:
            self._check_month_span(rng)
            rows = self.repo.trend_by_month(rng.start, rng.end)
            by_period = {period: (amount, count) for period, amount, count in rows}
            points = []
            for month in _iter_months(rng.start.date(), rng.end.date()):
                period = month.strftime("%Y-%m")
                amount, count = by_period.get(period, (Decimal("0"), 0))
                points.append(
                    TrendPointOut(
                        period=period,
                        amount=format_amount(amount),
                        count=count,
                    )
                )

        return StatsTrendOut(
            granularity=granularity,
            start=rng.start,
            end=rng.end,
            points=points,
        )

    def alerts(self, month: str | None, threshold: float) -> StatsAlertsOut:
        """按类别对比上月同期与去年同月同期，返回增长超过阈值的类别。

        本期：当前月取 1 日 00:00:00 至当前时间，历史月取整月；
        基期：同月第 1~N 天（N 为本期天数，超过基期月末时取月末）。
        """
        now = _now()
        if month:
            year, month_num = int(month[:4]), int(month[5:7])
        else:
            year, month_num = now.year, now.month
        month_key = f"{year:04d}-{month_num:02d}"

        if (year, month_num) == (now.year, now.month):
            current_end = now
        else:
            current_end = datetime(
                year, month_num, _month_last_day(year, month_num), 23, 59, 59
            )
        current_start = datetime(year, month_num, 1)
        days = (current_end.date() - current_start.date()).days + 1

        prev_year, prev_month = _shift_month(year, month_num, -1)
        mom_start, mom_end = _period(prev_year, prev_month, days)
        yoy_start, yoy_end = _period(year - 1, month_num, days)

        current_rows = {
            category: amount
            for category, amount, _ in self.repo.by_category(current_start, current_end)
        }
        mom_rows = {
            category: amount
            for category, amount, _ in self.repo.by_category(mom_start, mom_end)
        }
        yoy_rows = {
            category: amount
            for category, amount, _ in self.repo.by_category(yoy_start, yoy_end)
        }

        ranked: list[tuple[float, Decimal, ExpenseAlertOut]] = []
        for category, amount in current_rows.items():
            if amount <= 0:
                continue
            mom_amount = mom_rows.get(category, Decimal("0"))
            yoy_amount = yoy_rows.get(category, Decimal("0"))
            mom_rate = _change_rate(amount, mom_amount)
            yoy_rate = _change_rate(amount, yoy_amount)

            triggers: list[Literal["mom", "yoy"]] = []
            if mom_rate is not None and mom_rate >= threshold:
                triggers.append("mom")
            if yoy_rate is not None and yoy_rate >= threshold:
                triggers.append("yoy")
            if not triggers:
                continue

            strength = max(
                rate
                for rate in (mom_rate, yoy_rate)
                if rate is not None and rate >= threshold
            )
            ranked.append(
                (
                    strength,
                    amount,
                    ExpenseAlertOut(
                        category=category,
                        current_amount=format_amount(amount),
                        mom_amount=format_amount(mom_amount) if mom_amount > 0 else None,
                        yoy_amount=format_amount(yoy_amount) if yoy_amount > 0 else None,
                        mom_change_rate=mom_rate,
                        yoy_change_rate=yoy_rate,
                        triggers=triggers,
                        message=_alert_message(
                            category,
                            amount,
                            mom_amount,
                            yoy_amount,
                            triggers,
                            mom_rate,
                            yoy_rate,
                        ),
                    ),
                )
            )

        ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
        alerts = [item[2] for item in ranked]
        return StatsAlertsOut(
            month=month_key,
            as_of=now,
            threshold=threshold,
            current_range=StatsRangeOut(start=current_start, end=current_end),
            mom_range=StatsRangeOut(start=mom_start, end=mom_end),
            yoy_range=StatsRangeOut(start=yoy_start, end=yoy_end),
            count=len(alerts),
            alerts=alerts,
        )

    @staticmethod
    def _check_day_span(rng: TimeRange) -> None:
        days = (rng.end.date() - rng.start.date()).days + 1
        if days > MAX_TREND_DAYS:
            raise AppException(
                code="BAD_REQUEST",
                message=(
                    f"按天统计的时间范围不能超过 {MAX_TREND_DAYS} 天，"
                    "请缩短范围或改用 granularity=month"
                ),
                status_code=400,
            )

    @staticmethod
    def _check_month_span(rng: TimeRange) -> None:
        months = _month_span(rng.start.date(), rng.end.date())
        if months > MAX_TREND_MONTHS:
            raise AppException(
                code="BAD_REQUEST",
                message=f"按月统计的时间范围不能超过 {MAX_TREND_MONTHS} 个月",
                status_code=400,
            )
