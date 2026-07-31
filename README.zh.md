# Deep Research Platform 深度研究平台

基于自有文档与互联网的证据驱动深度研究 ——
**LangGraph + FastAPI + Next.js + PostgreSQL + Milvus + Redis + Celery**。

[English version](README.md)

本仓库包含两个部分：

1. **SaaS 平台**（`backend/api/` + `frontend/`）：多租户深度研究产品，包含工作区、文档接入
   （PDF/DOCX/MD/TXT/CSV/XLSX/HTML/图片 OCR）、混合检索、带引用的对话、
   需人工批准的深度研究运行、报告导出（MD/JSON/HTML/PDF/DOCX）、RBAC、
   配额、计费方案、审计日志，以及 Next.js 前端。
2. **研究核心**（`backend/src/`）：原始的 LangGraph 流水线 —— 混合检索、并行研究
   Agent、确定性引用校验、人工在环审核 —— 被平台复用为研究引擎，并可
   通过 CLI（`backend/src/cli`）独立运行。

## 仓库结构

```
frontend/        Next.js 15 前端（TypeScript，Tailwind，shadcn 风格 UI）
backend/
  api/           SaaS FastAPI 后端（REST /api/v1，JWT+RBAC，Alembic，Celery）
  src/           LangGraph 研究核心（图、节点、检索、校验）
  tests/         研究核心 pytest 测试套件
  api/tests/     SaaS API pytest 测试套件
  scripts/       构建/校验辅助脚本
infra/nginx/     反向代理（支持 HTTPS）
docs/            API 契约（docs/api-contract.md）与规格说明
```

## 使用 Docker 运行平台（推荐）

```bash
cp .env.example .env
# 编辑 .env：设置 API_JWT_SECRET、LLM_* / API_LLM_CATALOG_JSON 和
# EMBEDDING_*（生成命令见 .env 中的注释）。

# 首次启动前（以及升级后）先运行数据库迁移：
docker compose --profile migrate up migrate

docker compose up -d
```

服务包括：PostgreSQL、Redis、Milvus（+etcd/minio）、Ollama（embedding）、
`api`（FastAPI，端口 :8001）、`worker-ingestion` + `worker-research`（Celery）、
`web`（Next.js，端口 :3000）、`nginx`（端口 :80）。打开 **http://localhost**。

生产部署（已内置重启策略，默认仅 nginx 暴露端口——默认 80，
可在 .env 中用 `NGINX_HOST_PORT` 覆盖）。在服务器上进行完整的
生产部署或更新时，建议使用封装脚本（自动处理 .env 初始化、镜像构建、
数据库迁移、启动顺序和就绪检查）：

```bash
bash scripts/deploy.sh    # 首次部署
bash scripts/upgrade.sh   # 拉取代码、重新构建、迁移、滚动重启
```

水平扩容（`--scale` + nginx DNS 轮询）、Kubernetes 清单（`infra/k8s/`）
以及高可用路线图，请参见 **[docs/ha.md](docs/ha.md)**。

## 不使用 Docker 运行平台

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r backend/requirements.txt -r backend/api/requirements.txt

# 后端（需要可访问的 PostgreSQL + Redis；开发环境可用 sqlite：
#   API_DATABASE_URL=sqlite+aiosqlite:///./dev.db  CELERY_TASK_ALWAYS_EAGER=true）
cd backend/api
alembic upgrade head
uvicorn app.main:app --port 8001
# Worker（另开一个终端，同样在 backend/api 目录下）：
celery -A app.worker.celery_app:celery_app worker -Q ingestion,research,celery

# 前端（另开一个终端）
cd frontend && npm install && npm run dev   # http://localhost:3000
```

## 研究核心（独立运行）

研究核心可以不依赖平台、直接通过 CLI 运行：

```bash
cd backend
python -m src.cli.main setup -d materials
python -m src.cli.main run -q "..." -d materials
python -m src.cli.main resume --thread-id <tid> --approve
```

`cd backend && python -m src.cli.main serve`（或一键启动器 `cd backend && python run.py`）会启动
SaaS API（`backend/api`，`uvicorn app.main:app`），并将 `backend/api` 与
`backend/` 加入 `PYTHONPATH`。

## 配置说明

复制 `.env.example` 为 `.env`，并至少填写以下项：

| 变量 | 说明 |
|------|------|
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | 平台默认 LLM（OpenAI 兼容） |
| `LLM_PROVIDER` | `openai`、`ollama`、`openrouter`、`grok`、`anthropic`、`gemini`、`deepseek`、`groq`、`mistral` |
| `EMBEDDING_BASE_URL` / `EMBEDDING_API_KEY` / `EMBEDDING_MODEL` | 平台托管的 embedding |
| `API_DATABASE_URL` | 异步 SQLAlchemy URL（asyncpg / aiosqlite） |
| `API_JWT_SECRET` | JWT 签名密钥 |
| `API_SECRET_ENCRYPTION_KEY` | 用于加密存储用户 LLM API 密钥的 Fernet 密钥 |
| `API_REDIS_URL` | Redis（限流、Celery、SSE 发布/订阅） |

终端用户在 **Settings** 页面配置自己的 LLM 提供商/模型/密钥（BYO-LLM）；
embedding 模型由平台统一管理。其余配置项的说明见 `.env.example`。

## 运行测试

```bash
cd backend && python -m pytest tests/ -q            # 研究核心（70 个测试）
cd backend/api && python -m pytest tests/ -q        # SaaS API（104 个测试）
cd frontend && npm test && npm run build            # 前端
```

## 注意事项

- 不要提交 API 密钥，只保存在 `.env` 中。
- 默认 Docker 配置仅在本地 Ollama 容器中运行 embedding；LLM 调用使用 `.env` 中配置的提供商（或用户自己的密钥）。
- 研究核心的架构、Agent 角色与工具定义请参见 `AGENTS.md`。
- REST API 接口规格见 `docs/api-contract.md`。
