# Roadmap

## 当前阶段

FastAPI、AI 框架与 RAG PostgreSQL 接入。

## 已完成

- 项目目录与开发约定已记录在 `CLAUDE.md`。
- FastAPI 应用入口、`/api/v1/health` 路由和 Swagger UI 文档入口已搭建。
- `/api/v1/main` 示例路由已添加。
- LangChain、LangGraph、DeepAgents 依赖已加入并通过安装与导入验证。
- `app/db/` 已封装 RAG PostgreSQL 异步连接、会话依赖和连接检查。
- `/api/v1/database/health` 已通过只读 `SELECT 1` 连通性验证。

## 进行中

- 无。

## 待办

- 按后续业务需求添加接口与基础能力。

## 阻塞

- 无。

## 最近验证

- `python -m compileall -q app` 通过。
- `.venv` 内 LangChain 1.5.2、LangGraph 1.2.25、DeepAgents 0.7.44 可导入，`pip check` 无依赖冲突。
- `.venv` 内 SQLAlchemy 2.1.9、asyncpg 0.32.0 已安装，`pip check` 无依赖冲突。
- 本地 HTTP 冒烟检查通过：健康检查、`/api/v1/main`、`/api/v1/database/health` 和 `/docs` 均返回 200；数据库检查执行 `SELECT 1`。
- RAG 开发 PostgreSQL 容器使用已有数据卷启动；未执行迁移或改表。
