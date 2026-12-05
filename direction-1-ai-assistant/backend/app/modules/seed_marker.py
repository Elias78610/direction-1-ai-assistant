"""演示数据写入标记。

用途：区分「库里的账目是 seed_demo 导入的演示数据」还是「用户自己录入/旧版本留下的数据」。
没有这个标记时，只能靠「有没有数据」判断，会把演示数据本身误判成外来数据，
也会把外来数据误当成演示数据。

表结构由 ``Base.metadata.create_all`` 在应用启动时自动创建，不需要迁移脚本。
"""

from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class SeedMarker(Base):
    """演示数据标记：每个数据集一条记录。

    主键沿用 Base 提供的自增 id，``name`` 只做唯一约束——
    避免和 Base.id 组成复合主键，导致 ``Session.get`` 需要传两个值。
    """

    __tablename__ = "seed_markers"
    __table_args__ = {"comment": "演示数据写入标记表"}

    name: Mapped[str] = mapped_column(
        String(50), nullable=False, unique=True, index=True,
        comment="数据集名称，如 demo_expenses")
    version: Mapped[str] = mapped_column(
        String(20), nullable=False, default="1", comment="数据集版本")
    seeded_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.now, comment="写入时间（本地时间）")
