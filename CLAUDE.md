# 项目约定

## 目录结构

- `app/`：FastAPI 应用代码。
- `app/api/`：HTTP 路由。
- `app/core/`：应用配置等基础能力。
- `app/db/`：数据库连接、会话和 FastAPI 依赖。
- `README.md`：安装、启动和接口文档说明。
- `ROADMAP.md`：项目阶段、进度和最近验证记录。

新增功能放在对应目录中，避免把业务代码堆进应用入口。

## 开发与验证

- Python 代码使用 4 空格缩进，模块和变量使用 `snake_case`。
- 本项目依赖记录在 `requirements.txt`，不提交虚拟环境和密钥。
- 本地启动并监视应用代码：`uvicorn app.main:app --host 127.0.0.1 --port 6660 --reload --reload-dir app`。
- 语法验证：`python -m compileall -q app`。
- 完成开发后更新 `ROADMAP.md`，只将已实现且验证通过的事项记为完成。
