import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.api import router as api_router
from app.core.config import settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import setup_logging
from app.core.middleware import RequestContextMiddleware
from app.db.session import Base, SessionLocal, engine
from app.modules import Expense  # noqa: F401  导入模型以注册表结构

setup_logging(settings.log_level)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用启动时建表。

    放在生命周期里而不是模块导入时，避免导入 app 就连接数据库，
    测试可以完全使用 SQLite，不依赖 MySQL。
    """
    Base.metadata.create_all(engine)

    # 演示数据：仅在账本为空时写入，重复启动不会重复插入
    if settings.seed_demo:
        from scripts.seed_demo import seed_demo_data

        with SessionLocal() as db:
            summary = seed_demo_data(db)
        if summary["skipped"] == 0:
            logger.info("演示数据已写入：%s", summary)
    yield


app = FastAPI(title=settings.app_name, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 最后添加的中间件位于最外层，保证每个请求（含 CORS 预检）都有请求 ID 和访问日志
app.add_middleware(RequestContextMiddleware)

register_exception_handlers(app)

app.include_router(api_router)


@app.get("/health")
def health() -> dict[str, str]:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        db_status = "ok"
    except Exception:
        db_status = "error"
    return {"status": "ok", "db": db_status}
