# PyAgent API

基于 FastAPI 的 Python API 起步项目，Swagger UI 已由 FastAPI 自动提供。

## AI 框架

- `langchain`：模型与工具调用的开发接口。
- `langgraph`：状态化图工作流运行时。
- `deepagents`：供 LangChain 课程中的多 Agent 示例使用。DeepAgents 学习 Demo 使用本地教学实现，底层依赖 LangChain 和 LangGraph。
- Pi Harness Demo：用 Python 教学复现 Pi 的 Agent Loop、工具生命周期、Session Tree、Compaction、Skills 和 Extensions。说明见 app/api/pi/README.md；这是架构学习 Demo，不是官方 Pi SDK。
- Agnes Harness Demo：用 Python 教学复现 Host/Core/Loop 边界、Tool Runtime、审批和可恢复 Workflow。说明见 app/api/agnes/README.md；这是架构学习 Demo，不是官方 AGH SDK。
- DeepSeek Harness Demo：用 Python 教学复现 Everything is a Plugin、Cordis Context、AgentLoop、Session Event Log 和 Tool Execution Pipeline。说明见 app/api/deepseek_harness/README.md；这是架构学习 Demo，不是官方 DSH SDK。

模型示例统一使用 DeepSeek，配置项目根目录 `.env` 中的 `DEEPSEEK_API_KEY`，并可选设置 `DEEPSEEK_BASE_URL` 和 `DEEPSEEK_MODEL`。
人机协同示例只演示 LangGraph 中断与恢复，不调用模型。DeepSeek Harness Demo 使用确定性的 FakeLLM，不需要 API Key。

## 环境准备

建议使用 Python 3.11 或更高版本。

~~~bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
~~~

Windows PowerShell 激活虚拟环境：

~~~powershell
.venv\Scripts\Activate.ps1
~~~

## 启动

~~~bash
uvicorn app.main:app --host 127.0.0.1 --port 6660 --reload --reload-dir app
~~~

服务启动后：

- Swagger UI：<http://127.0.0.1:6660/docs>
- ReDoc：<http://127.0.0.1:6660/redoc>
- OpenAPI JSON：<http://127.0.0.1:6660/openapi.json>

## 示例接口

- `GET /api/v1/health`：返回服务健康状态。
- `GET /api/v1/database/health`：通过只读 SELECT 1 检查 RAG PostgreSQL 连接。
- `POST /api/v1/langchain/ask`：运行 ReAct Agent。
- `POST /api/v1/langchain/lesson/react/run`：运行 LangGraph 显式节点编排的 ReAct Agent。
- `POST /api/v1/deepagents/run`：运行本地复现的规划、虚拟文件与子 Agent 委派示例。其他接口和源码阅读顺序见 [DeepAgents 学习指南](app/api/deepagents/README.md)。
- `POST /api/v1/pi/run`：运行 Pi Agent Loop Demo，返回事件轨迹、工具调用和 Session Tree。
- `GET /api/v1/pi/sessions/{session_id}`：查看 Pi Session Tree 和当前 active branch。
- `POST /api/v1/pi/sessions/{session_id}/branch`：从历史 entry 切换分支。
- `POST /api/v1/pi/sessions/{session_id}/compact`：摘要较早的历史并保留最近一轮。
- `POST /api/v1/agnes/run`：运行 Agnes Harness 的可插拔 Workflow Loop Demo；审批、恢复和架构说明见 app/api/agnes/README.md。
- `POST /api/v1/agnes/runs/{run_id}/approve`：审批写工具调用并恢复执行。
- `GET /api/v1/agnes/runs/{run_id}`：查看 Run 状态、Checkpoint 和事件轨迹。
- `POST /api/v1/agnes/runs/{run_id}/resume`：从持久化 Checkpoint 恢复运行。
- `GET /api/v1/deepseek-harness/plugins`：查看 DSH Demo 当前装配的插件和服务。
- `POST /api/v1/deepseek-harness/run`：运行插件化 Agent Loop；写报告前会暂停等待审批。
- `POST /api/v1/deepseek-harness/runs/{session_id}/approval`：批准或拒绝一次具体的写工具调用。
- `GET /api/v1/deepseek-harness/runs/{session_id}`：查看 DSH Session 事件日志和模型上下文投影。
- `POST /api/v1/langchain/lesson/workflow/run`：运行固定工作流。
- `POST /api/v1/langchain/lesson/routing/run`：运行意图路由。
- `POST /api/v1/langchain/lesson/routing-methods/rules/run`：关键词规则路由。
- `POST /api/v1/langchain/lesson/routing-methods/llm-python/run`：LLM 分类后由 Python 分支。
- `POST /api/v1/langchain/lesson/routing-methods/graph/run`：LangGraph 条件边路由。
- `POST /api/v1/langchain/lesson/plan-execute/run`：运行规划与执行。
- `POST /api/v1/langchain/lesson/reflection/run`：运行生成与反思。
- `POST /api/v1/langchain/lesson/multi-agent/run`：运行多智能体协作。
- `POST /api/v1/langchain/lesson/hitl/start` 和 `/resume`：启动与恢复人工审批流程。
- `GET /api/v1/langchain/lesson/task-pause/demo`：打开可点击的任务暂停演示；接口与限制见 [任务暂停说明](app/api/langchain/lesson/07_task_pause/README.md)。

数据库连接封装在 `app/db/`：`get_db_session` 可作为 FastAPI 依赖注入异步 SQLAlchemy 会话。配置读取项目根目录 `.env` 中的 `RELATIONAL_DB_PROVIDER` 和 `POSTGRES_URL`；当前本地 `.env` 复制自 RAG API，且不会提交到 Git。模块不会自动建表或执行迁移。

## 语法验证

~~~bash
python -m compileall -q app
~~~
