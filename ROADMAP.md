# Roadmap

## 当前阶段

FastAPI、AI 框架与 RAG PostgreSQL 接入，以及主流 Agent Harness 架构学习 Demo。

## 已完成

- 2026-12-13 22:54 DSH 主流程改用上游对应的函数名，新增 session.create、session.prompt、session.page 三个本地教学入口，保留原有六条请求路径。
- 2026-12-13 22:29 DSH 新增团队简报实验，用 Profile 和 Bundle 组合插件，展示工具计时和子 Agent 权限分工，修复工具执行权限和新建任务通知。
- 2026-12-13 16:12 DeepAgents 学习 Demo 增加销售周报、分角色文件权限、异步任务管理和缓存对照实验，Swagger 操作步骤见模块 README。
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
- 按源码审查补齐 Agnes 与 DSH 两个 Demo 的核心架构缺口：Agnes 侧（事件回放单一状态权威 + 账本哈希链、ToolRuntime 调度/授权分层、副作用三态 + 未知结果人工核对、审批 revision/consumption/授权粒度、缺 seam 报错、stop-gate verifier、checkpointMode）；DSH 侧（inject/Config/嵌套 scope、工具 value/content 输出契约 + restrict、guard + 审批 seam + executor seam + 取消信号、turn/step + inbox、pre-step/request-error、factory + initiator、system-prompt 组装、sandbox/fs 守卫、surface 投影 + 版本 + fork、事件多模式分发）。

## 进行中

- 无。

## 待办

- 按后续业务需求添加接口与基础能力。

## 阻塞

- 无。

## 最近验证

- 2026-12-13 22:54 DSH 编译、6 组离线测试、OpenAPI 9 个接口和 README 校验通过。验证同一请求去重、等待审批时追加要求及原有审批继续执行，未连接官方服务。
  2026-12-13 22:29 DSH 编译及 5 组离线测试通过，覆盖插件开关、分工与越权、错误配置、事件通知和审批。已核对 OpenAPI 6 个接口及模块 README，未请求真实模型。
- 2026-12-13 18:43 Pi 四个接口简化后，编译和 OpenAPI 检查通过。两组离线测试覆盖工具回传、重复压缩、切换分支、错误编号和单轮压缩，未请求真实模型。
  2026-12-13 18:38 Pi、DSH、Agnes 简化主流程和学习说明。编译通过，OpenAPI 保留 14 个操作，TestClient 离线验证 Pi 工具回传、分支与压缩，DSH 和 Agnes 审批同意与拒绝，以及 Agnes 等待审批时拒绝直接恢复。未请求真实模型。
- 2026-12-13 16:12 DeepAgents 模块编译、导入及 8 组离线测试通过。OpenAPI 中 23 个操作均可在模块 README 找到，审批恢复、搜索过滤、周报修订、后台任务和缓存已测。远端使用替身，未请求真实模型或已部署图。
- 2026-12-12 15:47：Agnes 与 DSH 两个 Demo 的源码审查缺口补齐通过离线验证。Agnes：`compileall` + 模型替身完整流程（start→waiting_approval→approve→completed）、缺 seam 抛 SeamMissingError、reconcile 两条路径（happened=True→completed / False→cancelled）、账本篡改触发 LedgerIntegrityError、verifier 阻断空报告。DSH：`compileall` + FakeLLM 完整流程、`restrict` 作用域、事件多模式（parallel/serial/waterfall）、输出契约 value/content、`agent/request-error` 重试恢复。均未发真实 DeepSeek 请求。
- 2026-12-12 15:39：按 DeepAgents 0.7.44 源码核对本地教学实现。脚本模型通过文件分页、覆盖与检索、子 Agent 共享文件回写、自动和主动压缩、历史工具调用修补及审批恢复。编译和 diff 检查通过，未调用真实模型。
- 2026-12-12 15:25：DeepAgents 学习模块改用本地装配和中间件。禁止导入官方 SDK 后模块仍可加载，OpenAPI 保留 12 个路由。脚本模型通过核心工具链、两种压缩、Rubric 修订、子图回写、审批通过与拒绝、共享 Store、Profile 与模拟远端提交。未调用真实模型或已部署图。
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
