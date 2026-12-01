from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.db.session import get_db
from app.modules.budget.repository import BudgetRepository
from app.modules.budget.schemas import (
    MONTH_PATTERN,
    BudgetOut,
    BudgetSet,
    CategoryBudgetListOut,
    CategoryBudgetOut,
)
from app.modules.budget.service import BudgetService

router = APIRouter(prefix="/budgets", tags=["预算"])

# 路径参数校验：只接受 1900-2099 年的 YYYY-MM，例如 2026-11。
# 限制年份是为了避免 0000 这类 Python date 不支持的年份进入 service。
MonthPath = Annotated[
    str,
    Path(
        pattern=MONTH_PATTERN,
        description="预算月份，格式 YYYY-MM，年份范围 1900-2099",
    ),
]

CategoryPath = Annotated[
    str,
    Path(
        min_length=1,
        max_length=50,
        description="固定消费类别，如餐饮、交通、购物",
    ),
]


def get_service(db: Annotated[Session, Depends(get_db)]) -> BudgetService:
    """依赖注入：每次请求创建独立的预算 service。"""
    return BudgetService(BudgetRepository(db), db)


@router.put("/{month}", response_model=BudgetOut, summary="设置或修改月度预算")
def set_budget(
    month: MonthPath,
    data: BudgetSet,
    service: Annotated[BudgetService, Depends(get_service)],
):
    """按月设置预算，重复设置视为更新。"""
    return service.set_budget(month, data.amount)


@router.get("/{month}", response_model=BudgetOut, summary="查询月度预算")
def get_budget(
    month: MonthPath,
    service: Annotated[BudgetService, Depends(get_service)],
):
    """查询预算与执行情况，未设置预算返回 404。"""
    result = service.get_status(month)
    if result is None:
        raise NotFoundError("该月未设置预算")
    return result


@router.delete("/{month}", status_code=204, summary="取消月度预算")
def delete_budget(
    month: MonthPath,
    service: Annotated[BudgetService, Depends(get_service)],
) -> None:
    """取消某月预算，未设置预算返回 404。"""
    if not service.delete_budget(month):
        raise NotFoundError("该月未设置预算")


@router.get(
    "/{month}/categories",
    response_model=CategoryBudgetListOut,
    summary="查询分类预算列表",
)
def list_category_budgets(
    month: MonthPath,
    service: Annotated[BudgetService, Depends(get_service)],
    include_all: Annotated[
        bool,
        Query(description="是否返回全部固定类别；未设置预算的类别金额为 0"),
    ] = False,
):
    """查询某月分类预算列表与汇总；include_all 控制是否包含未设置类别。"""
    return service.list_category_status(month, include_all=include_all)


@router.put(
    "/{month}/categories/{category}",
    response_model=CategoryBudgetOut,
    summary="设置或修改分类预算",
)
def set_category_budget(
    month: MonthPath,
    category: CategoryPath,
    data: BudgetSet,
    service: Annotated[BudgetService, Depends(get_service)],
):
    """按月、按类别设置预算，重复设置视为更新。"""
    return service.set_category_budget(month, category, data.amount)


@router.get(
    "/{month}/categories/{category}",
    response_model=CategoryBudgetOut,
    summary="查询单个分类预算",
)
def get_category_budget(
    month: MonthPath,
    category: CategoryPath,
    service: Annotated[BudgetService, Depends(get_service)],
):
    """查询某月某个类别的预算与执行情况，未设置返回 404。"""
    result = service.get_category_status(month, category)
    if result is None:
        raise NotFoundError("该月未设置该分类预算")
    return result


@router.delete(
    "/{month}/categories/{category}",
    status_code=204,
    summary="取消分类预算",
)
def delete_category_budget(
    month: MonthPath,
    category: CategoryPath,
    service: Annotated[BudgetService, Depends(get_service)],
) -> None:
    """取消某月某个类别的预算，未设置返回 404。"""
    if not service.delete_category_budget(month, category):
        raise NotFoundError("该月未设置该分类预算")
