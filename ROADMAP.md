# Roadmap

## 当前阶段

FastAPI 与 AI 框架依赖基础。

## 已完成

- 项目目录与开发约定已记录在 `CLAUDE.md`。
- FastAPI 应用入口、`/api/v1/health` 路由和 Swagger UI 文档入口已搭建。
- `/api/v1/main` 示例路由已添加。
- LangChain、LangGraph、DeepAgents 依赖已加入并通过安装与导入验证。

## 进行中

- 无。

## 待办

- 按后续业务需求添加接口与基础能力。

## 阻塞

- 无。

## 最近验证

- `python -m compileall -q app` 通过。
- `.venv` 内 LangChain 1.5.2、LangGraph 1.2.25、DeepAgents 0.7.44 可导入，`pip check` 无依赖冲突。
- 本地 HTTP 冒烟检查通过：健康检查、`/api/v1/main` 和 `/docs` 均返回 200。
