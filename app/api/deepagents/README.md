# DeepAgents 学习 Demo

用一组可运行的 FastAPI 接口，逐层拆解 DeepAgents（当前 0.7.44）的核心机制。先把它看成一个 **Agent harness**：模型负责决策，`middleware` 给模型加能力，`backend` 保存文件，`task` 把独立工作交给子 Agent。一次 `create_deep_agent` 装配成 LangGraph 图，再由 `invoke` 运行。

## 从这里开始

新手按三步走：先跑通，再拆核心，最后按需深入。

### 第 1 步 · 跑通一条完整链路（约 5 分钟）

启动服务后，调 `POST /api/v1/deepagents/run`，用默认请求即可：

```json
{"query":"调用 task 委派 concept-researcher 分析规划；把结论写入 /notes/summary.md，再读回并总结。"}
```

看返回的三个字段：`tool_calls`（模型实际调了哪些工具）、`todos`（规划状态）、`files`（本次虚拟文件）。

然后打开 `demo.py` 的 `build_agent`，看一次 `create_deep_agent` 怎么同时装配模型、规划、虚拟文件、两个子 Agent。

**学完能答**：`model / middleware / backend / subagent` 四个角色各负责什么。

### 第 2 步 · 拆解四个核心机制（约 20 分钟）

按下面顺序学，每个都是「看文件 → 调接口 → 自测」：

| # | 机制 | 看哪里 | 调接口 | 学完能答 |
| --- | --- | --- | --- | --- |
| 1 | 规划 | `demo.py` 的 `TodoListMiddleware` | `/run` | 0.7 起 `write_todos` 为何不再默认启用？ |
| 2 | 虚拟文件 | `demo.py` 的 `StateBackend` | `/run` | 文件存在哪？为何不落盘、不跨请求？ |
| 3 | 子 Agent 委派 | `demo.py` 的 `subagents` | `/run` | `task` 委派和连续调工具，上下文差在哪？ |
| 4 | 上下文压缩 | `quality.py` 的 `run_summarization`、`run_compact` | `/summarization/run`、`/compact/run` | 被动触发与主动 `compact_conversation` 有何不同？ |

前三个机制都集中在 `demo.py`，是 DeepAgents 最重要的任务链路；第四个单独在 `quality.py`，因为它需要长输入才能触发。

### 第 3 步 · 按需深入进阶能力

核心四件套学完后，按下面顺序挑着学，每个都给「文件 + 接口 + 一句话要点」：

1. **验收闭环** — `quality.py` 的 `run_rubric` → `/rubric/run`。先学它，因为它补上「怎么算做完」。
2. **模型 Profile** — `quality.py` 的 `_profile_agent` → `/profile/run`。理解「按模型定制行为」。
3. **技能 + 记忆 + 权限审批 + 结构化输出 + 持久化** — `advanced.py` → `/advanced/start`、`/advanced/resume`。这是「扩展与运行边界」的一组。
4. **Store 跨会话 + 自定义状态** — `patterns.py` → `/store/run`、`/state/run`。
5. **执行与异步** — `extra.py` → `/sandbox/run`、`/local-execute/run`、`/async-subagent/run`。

## 能力地图

按学习阶段分层，方便随时回来查：

**核心四件套**（第 2 步，都在 `demo.py` + `quality.py`）

- 规划：`TodoListMiddleware` 暴露 `write_todos`。
- 虚拟文件：`StateBackend` 提供 `ls / read_file / write_file` 等，文件只在本次图状态里。
- 子 Agent 委派：主 Agent 用 `task` 选子 Agent，子 Agent 内部过程不进主上下文。
- 上下文压缩：`SummarizationMiddleware` 被动触发；`SummarizationToolMiddleware` 给模型 `compact_conversation` 主动压缩。

**验收与定制**（`quality.py`）

- Rubric 自评：`RubricMiddleware` 按验收标准打分，不满足就回炉，直到 `satisfied` 或到迭代上限。
- 模型 Profile：`HarnessProfile` 改 `base_system_prompt`、`excluded_tools`、`tool_description_overrides`。

**扩展与运行边界**（`advanced.py`）

- 技能：`skills=` 注册 `SKILL.md`，命中才读正文。
- 记忆：`memory=` 加载 `AGENTS.md`，跨请求保留。
- 权限审批：写 `/protected/**` 拒绝、写 `/notes/**` 中断，`/advanced/resume` 批准或拒绝。
- 结构化输出：`ToolStrategy` 约束最终返回 `summary` 与 `concepts`。
- 持久化：SQLite checkpointer 按 `thread_id` 断点恢复；`FilesystemBackend` 落盘到 `.tmp/`。

**跨会话与自定义状态**（`patterns.py`）

- `StoreBackend` + `store=`：不同 `thread_id` 共享 Store 文件；示例用 `InMemoryStore`，进程重启不保留。
- 自定义状态：继承 `DeepAgentState` 加字段，编译子 Agent 回写。

**执行与远程**（`extra.py`）

- Docker 隔离执行：`sandbox_execute` 是自定义工具，禁网络、只读、无宿主挂载。
- 官方 `execute` 路径：`LocalShellBackend.execute`，宿主机无沙箱，接口只跑固定命令。
- 异步子 Agent：`AsyncSubAgent` 调已部署图，需环境变量，未配置返回 503。

## 接口索引

所有接口都是 `POST`，前缀 `/api/v1/deepagents`：

| 路径 | 学习目标 | 所属文件 |
| --- | --- | --- |
| `/run` | 规划、虚拟文件、同步委派 | `demo.py` |
| `/rubric/run` | 验收评分与自动修订 | `quality.py` |
| `/profile/run` | 模型 Profile 装配 | `quality.py` |
| `/summarization/run` | 被动触发压缩 | `quality.py` |
| `/compact/run` | 主动 `compact_conversation` | `quality.py` |
| `/advanced/start`、`/advanced/resume` | 技能、记忆、审批、结构化输出、断点恢复 | `advanced.py` |
| `/store/run` | Store 跨会话文件 | `patterns.py` |
| `/state/run` | 子 Agent 回写自定义状态 | `patterns.py` |
| `/sandbox/run` | Docker 隔离执行 | `extra.py` |
| `/local-execute/run` | 官方 `execute` 路径（宿主机） | `extra.py` |
| `/async-subagent/run` | 远程异步子 Agent | `extra.py` |

## 运行前提

- 模型接口需要项目 `.env` 里的 `DEEPSEEK_API_KEY`。
- `/sandbox/run` 需要 Docker 和本机已有的 `postgres:16-alpine` 镜像。
- `/async-subagent/run` 需要 `DEEPAGENTS_ASYNC_GRAPH_ID` 和 `DEEPAGENTS_ASYNC_URL`，未配置返回 503。

运行 `/advanced/start` 后，产物落在 `.tmp/deepagents-demo/`：`files/` 存记忆和笔记，`checkpoints.sqlite` 存断点。清理前确认不再需要，不要直接清空整个 `.tmp/`。

## 自测题

按阶段分组，答得出才算学完：

**核心机制**

1. `StateBackend` 的文件与 SQLite checkpoint 分别解决什么问题？为什么复用 Agent 对象不能代替持久化？
2. `task` 委派与在主 Agent 内连续调用工具，最大的上下文差异是什么？

**验收与上下文**

3. Rubric 判为 `needs_revision` 后，反馈怎样进入下一轮？达到迭代上限又会返回什么？
4. 被动摘要和主动 `compact_conversation` 各适合什么场景？

**扩展边界**

5. 写 `/protected/**` 和写 `/notes/**` 的差异在哪里？审批靠什么恢复执行？
