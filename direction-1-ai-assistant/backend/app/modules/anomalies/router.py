from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy.orm import Session

from app.core.params import EndDatetime, StartDatetime
from app.db.session import get_db
from app.modules.anomalies.repository import AnomalyRepository
from app.modules.anomalies.schemas import (
    AnomalyItemOut,
    AnomalyListOut,
    AnomalyMarkIn,
    AnomalySettingsIn,
    AnomalySettingsOut,
)
from app.modules.anomalies.service import AnomalyService

router = APIRouter(prefix="/anomalies", tags=["异常支出"])

ExpenseId = Annotated[int, Path(ge=1, description="账目 id")]


def get_service(db: Annotated[Session, Depends(get_db)]) -> AnomalyService:
    return AnomalyService(AnomalyRepository(db), db)


@router.get("/settings", response_model=AnomalySettingsOut,
            summary="查询异常检测设置")
def get_settings(
    service: Annotated[AnomalyService, Depends(get_service)],
):
    return service.get_settings()


@router.put("/settings", response_model=AnomalySettingsOut,
            summary="更新异常检测设置")
def save_settings(
    data: AnomalySettingsIn,
    service: Annotated[AnomalyService, Depends(get_service)],
):
    return service.save_settings(data.auto_detect_enabled)


@router.get("", response_model=AnomalyListOut, summary="查询异常支出清单")
def list_anomalies(
    service: Annotated[AnomalyService, Depends(get_service)],
    start: Annotated[StartDatetime, Query(
        description="消费时间下限（含），不能带时区")] = None,
    end: Annotated[EndDatetime, Query(
        description="消费时间上限（含），传日期时包含当天")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    # 与账目列表保持一致：时间范围传反时直接报错，避免空列表被误认为没有异常
    if start and end and start > end:
        raise HTTPException(status_code=400, detail="开始时间不能晚于结束时间")
    return service.list(start, end, limit, offset)


@router.post("/{expense_id}", response_model=AnomalyItemOut,
             summary="手动标记异常")
def mark_anomaly(
    expense_id: ExpenseId,
    service: Annotated[AnomalyService, Depends(get_service)],
    data: AnomalyMarkIn | None = None,
):
    return service.mark(expense_id, data.reason if data else None)


@router.delete("/{expense_id}", status_code=204, summary="取消异常标记")
def unmark_anomaly(
    expense_id: ExpenseId,
    service: Annotated[AnomalyService, Depends(get_service)],
) -> None:
    service.unmark(expense_id)
