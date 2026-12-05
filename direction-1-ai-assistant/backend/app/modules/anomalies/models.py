"""异常支出标记与自动检测设置表。"""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class AnomalyFlag(Base):
    """账目异常标记。

    自动检测结果不落表，读取时实时计算；
    这里只保存人工标记和「已忽略自动异常」的记录。
    """

    __tablename__ = "anomaly_flags"
    __table_args__ = {"comment": "异常支出标记表"}

    expense_id: Mapped[int] = mapped_column(
        nullable=False, unique=True, index=True,
        comment="关联的账目 id")
    # manual：人工标记；auto_dismissed：用户忽略了自动检测
    source: Mapped[str] = mapped_column(
        String(20), nullable=False,
        comment="标记来源：manual / auto_dismissed")
    reason: Mapped[str | None] = mapped_column(
        String(255), nullable=True,
        comment="异常原因")
    marked_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.now,
        comment="标记时间")


class AnomalySettings(Base):
    """异常支出自动检测设置；当前单用户应用只使用第一行。"""

    __tablename__ = "anomaly_settings"
    __table_args__ = {"comment": "异常支出检测设置表"}

    auto_detect_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True,
        comment="是否开启自动异常检测")
