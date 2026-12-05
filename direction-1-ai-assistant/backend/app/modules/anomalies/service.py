"""异常支出业务层：自动检测、人工标记与设置。"""

from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.modules.anomalies.models import AnomalyFlag, AnomalySettings
from app.modules.anomalies.repository import AnomalyRepository
from app.modules.anomalies.schemas import (
    AnomalyItemOut,
    AnomalyListOut,
    AnomalySettingsOut,
)

TWO_PLACES = Decimal("0.01")
# 单笔超过分类预算的 80% 触发自动异常；刚好 80% 不触发
AUTO_ALERT_RATIO = Decimal("0.80")


class AnomalyService:
    """异常支出管理。"""

    def __init__(self, repo: AnomalyRepository, db: Session) -> None:
        self.repo = repo
        self.db = db

    def list(
        self,
        start: datetime | None,
        end: datetime | None,
        limit: int,
        offset: int,
    ) -> AnomalyListOut:
        """查询时间范围内的异常支出，包含人工标记和自动检测。"""
        settings = self._ensure_settings()
        expenses = self.repo.list_expenses(start, end)
        if not expenses:
            return self._empty_list(start, end, settings)

        flags = {
            flag.expense_id: flag
            for flag in self.repo.list_flags([expense.id for expense in expenses])
        }
        months = {expense.spent_at.strftime("%Y-%m") for expense in expenses}
        budgets = {
            (budget.month, budget.category): budget.amount
            for budget in self.repo.list_category_budgets(months)
        }

        all_items: list[AnomalyItemOut] = []
        manual_count = 0
        auto_count = 0
        for expense in expenses:
            flag = flags.get(expense.id)
            if flag is not None and flag.source == "manual":
                all_items.append(
                    self._item(
                        expense,
                        source="manual",
                        reason=flag.reason or self._default_manual_reason(expense),
                        marked_at=flag.marked_at,
                    )
                )
                manual_count += 1
                continue

            if flag is not None and flag.source == "auto_dismissed":
                continue

            if not settings.auto_detect_enabled:
                continue

            budget = budgets.get(
                (expense.spent_at.strftime("%Y-%m"), expense.category))
            reason = self._auto_reason(expense, budget)
            if reason is None:
                continue
            all_items.append(
                self._item(expense, source="auto", reason=reason))
            auto_count += 1

        total = len(all_items)
        page_items = all_items[offset:offset + limit]
        return AnomalyListOut(
            start=start.isoformat() if start is not None else "",
            end=end.isoformat() if end is not None else "",
            total=total,
            auto_detect_enabled=settings.auto_detect_enabled,
            manual_count=manual_count,
            auto_count=auto_count,
            items=page_items,
        )

    def mark(self, expense_id: int, reason: str | None) -> AnomalyItemOut:
        """人工标记某笔账目为异常；重复标记视为更新。"""
        expense = self.repo.get_expense(expense_id)
        if expense is None:
            raise NotFoundError("账目不存在")

        reason_text = (reason or "").strip() or None
        flag = self.repo.get_flag(expense_id)
        marked_at = datetime.now().replace(microsecond=0)
        if flag is None:
            flag = self.repo.create_flag(
                expense_id=expense_id, source="manual", reason=reason_text)
        else:
            flag.source = "manual"
            flag.reason = reason_text
            flag.marked_at = marked_at
        self.db.commit()
        self.db.refresh(flag)

        return self._item(
            expense,
            source="manual",
            reason=flag.reason or self._default_manual_reason(expense),
            marked_at=flag.marked_at,
        )

    def unmark(self, expense_id: int) -> None:
        """取消异常标记；自动异常会写入忽略记录，避免再次出现。"""
        expense = self.repo.get_expense(expense_id)
        if expense is None:
            raise NotFoundError("账目不存在")

        flag = self.repo.get_flag(expense_id)
        if flag is not None and flag.source == "manual":
            # 如果这笔账目本身也满足自动异常规则，取消人工标记后
            # 应写入忽略记录，否则下一次列表会立刻以自动异常重新出现。
            settings = self._ensure_settings()
            auto_reason = None
            if settings.auto_detect_enabled:
                auto_reason = self._auto_reason(
                    expense, self._budget_for(expense))
            if auto_reason is None:
                self.repo.delete_flag(flag)
            else:
                flag.source = "auto_dismissed"
                flag.reason = f"已忽略自动标记：{auto_reason}"
                flag.marked_at = datetime.now().replace(microsecond=0)
            self.db.commit()
            return

        if flag is not None and flag.source == "auto_dismissed":
            raise NotFoundError("该账单没有被标记为异常")

        settings = self._ensure_settings()
        if not settings.auto_detect_enabled:
            raise NotFoundError("该账单没有被标记为异常")

        budget = self._budget_for(expense)
        reason = self._auto_reason(expense, budget)
        if reason is None:
            raise NotFoundError("该账单没有被标记为异常")

        ignored = self.repo.create_flag(
            expense_id=expense_id,
            source="auto_dismissed",
            reason=f"已忽略自动标记：{reason}",
        )
        self.db.commit()
        self.db.refresh(ignored)

    def get_settings(self) -> AnomalySettingsOut:
        """查询自动检测设置。"""
        settings = self._ensure_settings()
        return self._settings_out(settings)

    def save_settings(self, enabled: bool) -> AnomalySettingsOut:
        """更新自动检测设置。"""
        settings = self._ensure_settings()
        settings.auto_detect_enabled = enabled
        self.db.commit()
        self.db.refresh(settings)
        return self._settings_out(settings)

    def _ensure_settings(self) -> AnomalySettings:
        """获取设置，不存在时创建默认值。"""
        settings = self.repo.get_settings()
        if settings is None:
            settings = self.repo.create_settings()
            self.db.commit()
            self.db.refresh(settings)
        return settings

    def _budget_for(self, expense) -> Decimal | None:
        """查询账目所属月份、分类的预算金额。"""
        month = expense.spent_at.strftime("%Y-%m")
        budgets = self.repo.list_category_budgets({month})
        for budget in budgets:
            if budget.category == expense.category:
                return budget.amount
        return None

    @staticmethod
    def _auto_reason(expense, budget: Decimal | None) -> str | None:
        """单笔支出超过分类预算 80% 时返回原因。"""
        if budget is None or budget <= 0:
            return None
        threshold = (budget * AUTO_ALERT_RATIO).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP)
        if expense.amount <= threshold:
            return None
        return (
            f"单笔 ¥{expense.amount:.2f} 超过「{expense.category}」"
            f"分类预算的 80%（阈值 ¥{threshold:.2f}）"
        )

    @staticmethod
    def _default_manual_reason(expense) -> str:
        return f"手动标记异常：{expense.category} ¥{expense.amount:.2f}"

    @staticmethod
    def _item(
        expense,
        *,
        source: str,
        reason: str,
        marked_at: datetime | None = None,
    ) -> AnomalyItemOut:
        """把账目 + 异常信息组装成响应条目。"""
        return AnomalyItemOut(
            id=expense.id,
            amount=expense.amount,
            category=expense.category,
            spent_at=expense.spent_at,
            note=expense.note,
            source=expense.source,
            raw_text=expense.raw_text,
            image_path=expense.image_path,
            anomaly_reason=reason,
            anomaly_source=source,
            marked_at=marked_at,
        )

    @staticmethod
    def _settings_out(settings: AnomalySettings) -> AnomalySettingsOut:
        return AnomalySettingsOut(
            auto_detect_enabled=settings.auto_detect_enabled,
            updated_time=settings.updated_time,
        )

    def _empty_list(
        self,
        start: datetime | None,
        end: datetime | None,
        settings: AnomalySettings,
    ) -> AnomalyListOut:
        return AnomalyListOut(
            start=start.isoformat() if start is not None else "",
            end=end.isoformat() if end is not None else "",
            total=0,
            auto_detect_enabled=settings.auto_detect_enabled,
            manual_count=0,
            auto_count=0,
            items=[],
        )
