# Roadmap

## 当前阶段

FastAPI 基础骨架。

## 已完成

- 项目目录与开发约定已记录在 `CLAUDE.md`。
- FastAPI 应用入口、`/api/v1/health` 路由和 Swagger UI 文档入口已搭建。

## 进行中

- 无。

## 待办

- 按后续业务需求添加接口与基础能力。

## 阻塞

- 无。

## 最近验证

- `.venv/bin/python -m compileall -q app` 通过。
- 本地 HTTP 冒烟检查通过：健康检查返回 `{"status":"ok"}`，`/docs` 和 `/openapi.json` 返回 200。
