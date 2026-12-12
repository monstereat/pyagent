# DeepAgents 学习 Demo

用一组可运行的 FastAPI 接口，逐层拆解 DeepAgents（当前 0.7.44）的核心机制。先把它看成一个 **Agent harness**：模型负责决策，`middleware` 给模型加能力，`backend` 保存文件，`task` 把独立工作交给子 Agent。一次 `create_deep_agent` 装配成 LangGraph 图，再由 `invoke` 运行。

## 从这里开始

新手按三步走：先跑通，再拆核心，最后按需深入。

### 第 1 步 · 跑通一条完整链路（约 5 分钟）

按下文的[启动方式](#启动与运行前提)打开 Swagger，向 `POST /api/v1/deepagents/run` 发送：

```json
{"query":"先调用 write_todos 列出步骤，再用 task 委派 concept-researcher 分析规划。用 write_file 把结论写入 /notes/summary.md，再用 read_file 读回。更新待办状态，最后用一句话总结。"}
```

- `tool_calls` 应出现 `write_todos`、`task`、`write_file` 和 `read_file`。展开每项的 `args` 和 `result`，检查委派对象、文件路径和工具是否报错。
- `todos` 用来核对最终待办状态，`files` 应包含 `/notes/summary.md`。

工具由模型选择。如果返回 200 但少了某个工具，先看轨迹里缺哪一步，再在请求中明确要求完成它。

然后打开 `demo.py` 的 `build_agent`，看一次 `create_deep_agent` 怎么同时装配模型、规划、虚拟文件、两个子 Agent。

**学完能答**：`model / middleware / backend / subagent` 四个角色各负责什么。

### 第 2 步 · 拆解四个核心机制（约 20 分钟）

按下面顺序学，每个都是「看文件 → 调接口 → 自测」：

| # | 机制 | 看哪里 | 调接口 | 学完能答 |
| --- | --- | --- | --- | --- |
| 1 | 规划 | `demo.py` 的 `TodoListMiddleware` | `/run` | 待办为什么要写进图状态？ |
| 2 | 虚拟文件 | `demo.py` 的 `StateBackend` | `/run` | 文件存在哪？为何不落盘、不跨请求？ |
| 3 | 子 Agent 委派 | `demo.py` 的 `subagents` | `/run` | `task` 委派和连续调工具，上下文差在哪？ |
| 4 | 上下文压缩 | `quality.py` 的 `run_summarization`、`run_compact` | `/summarization/run`、`/compact/run` | 被动触发与主动 `compact_conversation` 有何不同？ |

前三个机制都集中在 `demo.py`。想看第四项如何触发，跑下面的对照实验。

#### 对照实验 A · 被动摘要与主动压缩

| 调用 | 怎么跑 | 看什么 |
| --- | --- | --- |
| `POST /summarization/run` | 无需请求体。示例内置长历史与 300 token 教学阈值 | `history_files` 应包含 `/conversation_history/` 下的归档路径。 |
| `POST /compact/run` | 传 `{}` 使用教学门槛，让模型调用 `compact_conversation` | `tool_calls` 中出现该工具表示发起调用，`history_files` 非空才说明本次产生了归档。 |

主动压缩可用 `{"teaching_threshold":false}` 再跑一次，体验框架工厂使用的模型默认门槛。内置短历史可能达不到门槛。被动摘要返回的 `raw_message_count` 是原始消息数，不能当作压缩后送入模型的消息数。

### 第 3 步 · 按需深入进阶能力

核心四件套学完后，按下面顺序挑着学，每个都给「文件 + 接口 + 一句话要点」：

1. **验收闭环** — `quality.py` 的 `run_rubric` → `/rubric/run`。先学它，因为它补上「怎么算做完」。
2. **模型 Profile** — `quality.py` 的 `_profile_agent` → `/profile/run`。理解「按模型定制行为」。
3. **技能 + 记忆 + 权限审批 + 结构化输出 + 持久化** — `advanced.py` → `/advanced/start`、`/advanced/resume`。这是「扩展与运行边界」的一组。
4. **Store 跨会话 + 自定义状态** — `patterns.py` → `/store/run`、`/state/run`。
5. **执行与异步** — `extra.py` → `/sandbox/run`、`/local-execute/run`、`/async-subagent/run`。

#### 对照实验 B · 恢复执行与共享资料

**Checkpoint**。向 `/advanced/start` 发送下面的请求。重做时换一个文件名。

```json
{"query":"调用 write_file，把“审批实验”写入 /notes/checkpoint-lesson.md。批准后返回结构化结论。"}
```

看到 `status: approval_required` 后，向 `/advanced/resume` 提交 `{"thread_id":"替换为上一步返回的 ID","approve":true}`。观察状态变为 `completed`，检查 `output.summary`、`output.concepts` 和本地生成的笔记。这里的 `thread_id` 用于定位 SQLite 中暂停的那次图执行。

**StoreBackend**。在同一个服务进程里，依次向 `/store/run` 发送下列两个请求。第二个请求刻意不带第一步保存的内容，便于核对是否读回。

```json
{"thread_id":"store-writer","query":"用文件工具将学习标记 PI-STORE-7F3A 保存到 /memory/notes.md。如果文件已存在，用编辑工具更新学习标记。"}
```

```json
{"thread_id":"store-reader","query":"用 read_file 读取 /memory/notes.md，只返回文件里的学习标记。"}
```

如果第二次 `reply` 返回标记，说明不同 `thread_id` 可以访问同一个 Store 命名空间。本接口只返回回答和 ID，不提供工具轨迹。若看到旧值，先换一个新标记重试写入。

`InMemoryStore` 随进程退出而清空。相比之下，进阶接口用 `FilesystemBackend` 把记忆与笔记写到磁盘，用 SQLite 保存执行检查点。文件后端负责文件内容，checkpointer 负责执行恢复。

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

## 启动与运行前提

按[项目 README](../../../README.md) 安装依赖，从项目根目录启动：

```bash
uvicorn app.main:app --host 127.0.0.1 --port 6660 --reload --reload-dir app
```

打开 [Swagger UI](http://127.0.0.1:6660/docs)，找到「DeepAgents 学习 Demo」。

- 除 `/sandbox/run` 和 `/local-execute/run` 外，各示例路径可以触发真实 DeepSeek 调用，需要项目 `.env` 里的 `DEEPSEEK_API_KEY`，请按需运行。
- `/sandbox/run` 需要 Docker 和本机已有的 `postgres:16-alpine` 镜像。
- `/async-subagent/run` 需要 `DEEPAGENTS_ASYNC_GRAPH_ID` 和 `DEEPAGENTS_ASYNC_URL`，未配置返回 503。

运行 `/advanced/start` 后，产物落在 `.tmp/deepagents-demo/`：`files/` 存记忆和笔记，`checkpoints.sqlite` 存断点。清理前确认不再需要，不要直接清空整个 `.tmp/`。

此前已用真实模型跑通核心链路、审批恢复、Rubric 和被动摘要。主动压缩与子 Agent 状态回写此前验证到本地装配，尚无真实模型端到端结果。远程异步子 Agent 的成功路径需要已部署图。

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
