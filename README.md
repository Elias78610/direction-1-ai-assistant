# AI 记账与消费分析助手

面向个人用户的智能记账应用：用一句话或一张小票完成记账，用一句话查账，系统自动完成分类、统计与预算提醒。

> 2026 GDUF AI Studio 考核 · 方向一（个人记账与消费分析 AI 助手）

## 功能状态

| 功能 | 状态 |
|---|---|
| 自然语言记账 + 小票 / 截图 OCR 录入 | 已完成（优先大模型，失败回退规则；OCR 需配置视觉模型，金额结构化待完善） |
| 消费自动分类与统计 | 统计已完成；自然语言记账支持自动分类，OCR 分类待完善 |
| 异常支出提示（环比 / 同比突增 50%） | 后端接口 + 前端横幅已完成 |
| 异常支出管理（自动检测 / 人工标记） | 已完成（后端 + 前端流水页） |
| 自然语言查账（时间范围 + 类别解析） | 已完成（后端接口 + 前端流水页 / 聊天入口） |
| 月度预算设定与超支提醒 | 已完成（总预算 + 分类预算，后端 + 前端） |
| 账目管理 | 已完成（后端 CRUD + 前端流水编辑 / 删除） |
| 环境搭建（前后端 + MySQL + Docker） | 已完成 |
| 后端回归测试 | 已完成 104 条（pytest + 内存 SQLite） |
| 演示数据（示例账单 + 预算，启动自动写入） | 已完成 |

接口契约见 [docs/api.md](direction-1-ai-assistant/docs/api.md)。

## 技术栈

| 层 | 技术 |
|---|---|
| 前端 | Streamlit |
| 后端 | FastAPI + Uvicorn，SQLAlchemy 2.x |
| 数据库 | MySQL 8.0（utf8mb4） |
| AI 能力 | OpenAI 兼容接口（DeepSeek 文本 / 通义多模态 OCR）；LangChain 依赖已预留 |
| 依赖管理 | uv（Python 3.12，锁文件锁定版本） |
| 部署 | Docker Compose |

## 架构

```
浏览器
  │ HTTP
  ▼
Streamlit 前端 (:8501)
  │ HTTP（容器内网 backend:8000）
  ▼
FastAPI 后端 (:8000) ── OpenAI 兼容接口 ──► LLM / 多模态 OCR 服务
  │
  ▼
MySQL 8.0 (:3306，主机映射 13306)
```

## 目录结构

```
.
├── README.md                     # 本文件
└── direction-1-ai-assistant/
    ├── docker-compose.yml        # mysql + backend + frontend 编排
    ├── .env.example              # 环境变量模板（复制为 .env 后填写）
    ├── docs/
    │   ├── api.md                # 前后端接口契约（唯一约定）
    │   ├── development.md        # 开发环境与常用命令
    │   └── demo-scenarios.md     # 评审演示场景与操作步骤
    ├── backend/                  # FastAPI 服务，uv 管理依赖
    │   ├── Dockerfile
    │   ├── scripts/              # 演示数据导入脚本
    │   ├── seed/                 # 演示账单 CSV
    │   ├── tests/                # pytest 回归测试（内存 SQLite）
    │   └── app/
    │       ├── main.py           # 应用入口与健康检查
    │       ├── core/             # 配置、异常、日志、参数校验、LLM 客户端
    │       ├── db/session.py     # 数据库连接
    │       └── modules/          # 业务模块（账目、统计、预算、查账、OCR、异常支出）
    ├── frontend/                 # Streamlit 前端，uv 管理依赖
    │   ├── Dockerfile
    │   ├── app.py                # 页面入口
    │   ├── config.py             # 后端地址与常量
    │   ├── components/           # 侧边栏、图表等组件
    │   ├── services/             # 接口封装与演示数据
    │   └── docs/                 # 前端部署与接口说明
    └── data/uploads/             # 小票 / 截图上传目录
```

## 快速开始

```bash
cd direction-1-ai-assistant
cp .env.example .env        # 填写数据库密码、LLM Key 与 OCR 视觉模型配置
docker compose up -d --build
```

启动后：

- 前端：http://localhost:8501
- 后端接口文档：http://localhost:8000/docs
- 健康检查：http://localhost:8000/health（期望 `{"status":"ok","db":"ok"}`）

> 主机 3306 端口可能已被占用，MySQL 容器默认映射到 **13306**，可在 `.env` 中通过 `MYSQL_HOST_PORT` 调整。

更多命令（日志、重启、新增依赖等）见 [docs/development.md](direction-1-ai-assistant/docs/development.md)。

## 端口与数据持久化

### 端口

| 服务 | 容器内 | 宿主机 |
|---|---|---|
| 前端 | `8501` | `8501` |
| 后端 | `8000` | `8000` |
| MySQL | `3306` | `127.0.0.1:13306` |

MySQL 只绑定本机 `127.0.0.1`，局域网其他机器不能直接连接。

### 持久化路径

| 数据 | 宿主机 | 容器内 |
|---|---|---|
| MySQL 数据 | Docker 命名卷 `mysql_data` | `/var/lib/mysql` |
| 小票 / 截图 | `direction-1-ai-assistant/data/uploads/` | `/app/data/uploads/` |

- `docker compose down` 会停止容器，但**保留** MySQL 命名卷和 `data/uploads/`
- `docker compose down -v` 会删除 `mysql_data` 命名卷，数据库数据会丢失
- 删除或重建 `data/uploads/` 会丢失已上传的小票图片，但不会影响账目记录

### 环境变量

环境变量统一写在 `direction-1-ai-assistant/.env`，模板见 `.env.example`。修改后需要重建对应容器：

```bash
docker compose up -d --force-recreate backend
```

## 运行测试

```bash
docker compose exec -T backend uv run pytest -q
```

预期：`104 passed`。

## 演示数据（开箱即用）

评审不需要手工造数据：首次 `docker compose up` 时，后端检测到账本为空，会自动写入
**53 笔覆盖本月及前两个月的示例账单（含 2 笔票据识别结果）+ 当月预算**，打开页面就能看到流水、分类统计、查账结果与预算提醒。

- 数据文件：[`backend/seed/demo_expenses.csv`](direction-1-ai-assistant/backend/seed/demo_expenses.csv)。
  每行记录「距当前月数 + 月内日期 + 时分」，导入时换算成真实日期；当前月日期会限制在今天及以前，因此任何一天运行都能看到本月及前两个月的数据，不会出现未来账单或因日期写死而过期。
- 示例票据：[`backend/seed/demo_receipts.csv`](direction-1-ai-assistant/backend/seed/demo_receipts.csv)
  与 [`backend/seed/receipts/`](direction-1-ai-assistant/backend/seed/receipts/)。两张图会复制进 `data/uploads/demo/`，
  并登记成 `source=ocr` 的账目，因此**没配视觉模型也能在流水里看到 OCR 识别结果**；配了模型则可以现场上传同一张图重跑识别。
- 预算按当月示例支出反推，同屏可见 **正常 / 80% 预警 / 超支** 三种状态，不需要自己再设一遍；日期会随启动月份平移。
- 手动重建：`docker compose exec backend uv run python -m scripts.seed_demo --reset`
- 关闭自动写入：`.env` 里设 `SEED_DEMO=0`

幂等说明：导入后会在 `seed_markers` 表写一条来源标记。重启时——**有标记**说明就是演示数据，会做基础检查；**没有标记但库里有账目**说明是你自己录的或旧数据，跳过并打一条 warning，既不覆盖、也不拿它反推预算。手动改过预算或账目后，推荐直接执行 `--reset` 重建完整演示数据，不要依赖自动修复。

建议评审按 [演示场景清单](direction-1-ai-assistant/docs/demo-scenarios.md) 操作：先看预置流水和统计，再试自然语言记账、缺字段提示、自然语言查账与非法账单校验。文档里的预期日期会随运行日期动态变化；查询结果由已导入的真实账单聚合得出。

## 环境变量

| 变量 | 说明 |
|---|---|
| `MYSQL_*` | 数据库账号、密码、库名、主机映射端口 |
| `DATABASE_URL` | 后端连接串（容器内由 compose 自动覆盖为 mysql 服务地址） |
| `LLM_API_KEY` / `LLM_API_BASE` / `LLM_MODEL` | 文本模型；默认 DeepSeek `deepseek-chat`，也可用通义 `qwen-plus` |
| `VISION_API_KEY` / `VISION_API_BASE` / `VISION_MODEL` | 小票 OCR 视觉模型；推荐通义 `qwen3-vl-plus`，Base 为 `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| `SEED_DEMO` | 启动时是否自动写入演示数据；`1` 开启（默认），`0` 关闭 |
| `CORS_ORIGINS` | 允许跨域的前端地址，多个用逗号分隔 |

模型选择注意：

- `VISION_MODEL` 必须是支持图片输入的模型，纯文本模型不能做 OCR
- 未配置模型时，自然语言记账/查账会回退规则，OCR 返回 503 并降级手动录入

**不要提交 `.env` 或任何真实 API Key。** 仓库只包含 `.env.example` 模板。

## 团队分工

共 5 人，分工待补充：

| 成员 | 负责模块 |
|---|---|
| 钟文博 | 账目 + 预算模块：expenses 表与 5 个接口；月度总预算、分类预算两套表 |
| 吴溢涛 | LLM 结构化输出链路；演示数据体系（seed 账单 + 示例票据); PPT设计 |
| 李思婷 | 消费分类与统计后端（总览 / 分类占比 / 趋势）；异常支出提示 |
| 郑海帆 | 小票识别与解析后端；LLM 解析与规则回退；前端草稿金额联动 |
| 余彦彤 | Streamlit 页面与组件开发；页面交互、状态管理与统一 UI 样式 |

## 提交方式

- 公开仓库地址：https://github.com/Elias78610/direction-1-ai-assistant
- 提交方式与截止时间：以官方考核通知为准

## 项目文档

- 接口契约：[docs/api.md](direction-1-ai-assistant/docs/api.md)
- 开发环境说明：[docs/development.md](direction-1-ai-assistant/docs/development.md)
- 演示场景清单：[docs/demo-scenarios.md](direction-1-ai-assistant/docs/demo-scenarios.md)

---

## 前端模块

- 代码位于 `direction-1-ai-assistant/frontend/`，基于 **Streamlit**
- 功能：自然语言记账、小票 OCR 上传（多笔确认）、手动补录、确认卡片、日历视图、统计图表、环比 / 同比突增提示、异常支出清单 / 标记、总预算 / 分类预算提醒、自然语言查账、流水筛选 / 编辑 / 删除
- 演示模式：设置 `LEDGER_DEMO_MODE=1` 时使用内置 Mock 数据；关闭后按接口契约调用后端
- 后端地址：容器内由 `BACKEND_URL` 注入（`http://backend:8000`），本地可用 `LEDGER_API_BASE_URL` 覆盖
- 接口契约：[docs/api.md](direction-1-ai-assistant/docs/api.md)

### 前端接口

前端通过 `frontend/services/api_client.py` 统一封装请求，调用路径与契约 v1 一致：

| 用途 | 接口 |
|---|---|
| 健康检查 / 分类 | `GET /health`、`GET /api/v1/categories` |
| 自然语言解析 / 入库 | `POST /api/v1/expenses/parse`、`POST /api/v1/expenses` |
| 小票 OCR | `POST /api/v1/receipts/ocr` |
| 自然语言查账 | `POST /api/v1/query` |
| 流水 / 预算 | `GET /api/v1/expenses`、`GET/PUT/DELETE /api/v1/budgets/{month}` |
| 分类预算 | `GET/PUT/DELETE /api/v1/budgets/{month}/categories[/{category}]` |
| 统计 | `GET /api/v1/stats/summary`、`GET /api/v1/stats/categories`、`GET /api/v1/stats/trend` |
| 环比 / 同比提示 | `GET /api/v1/stats/alerts` |
| 异常支出 | `GET /api/v1/anomalies`、`POST/DELETE /api/v1/anomalies/{expense_id}`、`GET/PUT /api/v1/anomalies/settings` |
