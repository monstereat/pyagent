# Roadmap

## 当前阶段

FastAPI、AI 框架与 RAG PostgreSQL 接入，以及主流 Agent Harness 架构学习 Demo。

## 已完成

- 项目目录与开发约定已记录在 `CLAUDE.md`。
- FastAPI 应用入口、`/api/v1/health` 路由和 Swagger UI 文档入口已搭建。
- `/api/v1/main` 示例路由已添加。
- LangChain、LangGraph、DeepAgents 依赖已加入并通过安装与导入验证。
- `app/db/` 已封装 RAG PostgreSQL 异步连接、会话依赖和连接检查。
- `/api/v1/database/health` 已通过只读 `SELECT 1` 连通性验证。
- `/api/v1/langchain/ask` LangChain demo 已实现：tools（calculator、current_time）、skill 指令注册表和 Pydantic 结构化输出。
- 模型已切换为 DeepSeek（`langchain-deepseek`，读取 `DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL`），已记入 `requirements.txt`。
- `lesson/` 下 6 个 LangGraph 示例路由已统一挂载，模型调用共用 DeepSeek 配置；ReAct 的 `/api/v1/langchain/ask` 路径保留。
- 新增 `/api/v1/langchain/lesson/react/run`，通过 LangGraph 节点与条件边实现独立 ReAct 工具循环。
- 新增 `02_routing_methods.py`，并列提供规则匹配、LLM 分类后 Python 分支、LangGraph 条件边三种路由示例；原 `02_routing.py` 保持不变。
- 新增 `app/api/deepagents/` 学习模块，提供核心机制、技能、记忆、审批、持久化、沙箱和异步子 Agent 示例。
- 新增 `app/api/pi/` 学习模块，以 Python 教学复现 Pi 的 Agent Loop、流式事件、并行工具执行、JSONL Session Tree、分支、Compaction、Skills 和 Extensions；不引入 Pi 的 TypeScript 运行时依赖。
- 新增 `/api/v1/pi/run`、Session 查看/分支/压缩接口，并在主应用和项目 README 中挂载说明。
- 新增 `app/api/deepseek_harness/` 学习模块，以 Python 教学复现 Cordis 风格插件装配、服务依赖、Agent API / AgentLoop 插件分离、JSONL Session Event Log、工具执行流水线和一次性审批。
- 新增 `/api/v1/deepseek-harness/run`、审批恢复、Session 查看和插件清单接口，并在主应用和项目 README 中挂载说明。

## 进行中

- 无。

## 待办

- 按后续业务需求添加接口与基础能力。

## 阻塞

- 无。

## 最近验证

- 2026-12-12 14:41：Pi Extension 工具注册和上下文 hook 已通过 FastAPI TestClient 离线验证，覆盖两轮 Agent Loop、工具审计、上下文不落盘与重名拒绝。使用模型替身，未调用 DeepSeek。
- 2026-12-12 14:32：DeepAgents 主动压缩工具、StoreBackend、自定义状态子 Agent 和 LocalShellBackend 固定命令示例完成；`compileall`、模块导入、OpenAPI 12 个路由及本地构建／读写检查通过。未发真实模型请求，主动压缩与子 Agent 回写尚未做模型端到端验证。
- 2026-12-11：Pi 模块的 session/resources/tools/extensions/runtime/demo、模块入口及 app/main.py 共 7 个 Python 文件通过独立语法编译检查；未执行应用导入、HTTP 冒烟或真实模型请求。
- 2026-12-11 22:05：`compileall`、应用导入及运行中 6660 `/openapi.json` 检查通过；DeepAgents 8 个、routing methods 3 个、ReAct 2 个路由已挂载，未调用模型或沙箱。
- 2026-12-11 19:42：`compileall` 通过，应用 OpenAPI 含新 routing methods 的 3 个接口；未发起真实模型请求。
- 2026-12-11 18:21：新增 LangGraph ReAct 图可编译，DeepSeek 工具绑定和服务端 OpenAPI 路由确认通过；未发起真实模型请求。
- 2026-12-11 17:56：`compileall`、DeepSeek 模型及两个 Agent 构建验证通过；本地 `/openapi.json` 已列出 6 个 lesson 示例接口和 ReAct 接口，未发起真实模型请求。
- `python -m compileall -q app` 通过。
- DeepSeek 真实调用冒烟通过：提问「计算 128 * 3 + 45，并告诉我现在几点」，agent 调用了 calculator 和 current_time 两个工具，返回符合 `Answer` 模型的结构化 JSON（结果 429、时间、置信度 high）。
- `.venv` 内 LangChain 1.5.2、LangGraph 1.2.25、DeepAgents 0.7.44 可导入，`pip check` 无依赖冲突。
- `.venv` 内 SQLAlchemy 2.1.9、asyncpg 0.32.0 已安装，`pip check` 无依赖冲突。
- 本地 HTTP 冒烟检查通过：健康检查、`/api/v1/main`、`/api/v1/database/health` 和 `/docs` 均返回 200；数据库检查执行 `SELECT 1`。
- RAG 开发 PostgreSQL 容器使用已有数据卷启动；未执行迁移或改表。
- 2026-12-12：在隔离 Python 环境中验证 DSH Demo 核心运行逻辑：插件依赖装配、Agent API 与 AgentLoop 驱动器注册、Session 事件追加、审批通过和拒绝两条恢复路径均通过；使用 FastAPI TestClient 验证 plugins / run / approval / session 四个接口均返回 200。尚未在目标仓库环境执行完整 compileall、应用导入、OpenAPI 路由或 HTTP 冒烟验证。
