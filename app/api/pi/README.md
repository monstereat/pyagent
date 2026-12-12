# Pi Harness 八二原则 Demo

本目录用 Python 复现 Pi 的关键架构思路，供学习和调试。**它不是官方 Pi SDK，也没有把 Pi 的 TypeScript 源码移植过来**：Pi 上游是 TypeScript Monorepo，本 Demo 沿用 pyagent 已有的 FastAPI + LangChain + DeepSeek 环境，重点复现 Agent Loop、工具生命周期、Session Tree、Context 组装、Skills 和 Extensions。

## 1. 先建立整体认知

Pi 的核心不是一个复杂的 Planner，而是一个精简、可扩展的 Agent Harness：

- pi-ai：统一模型/provider 接口，处理模型目录、认证和流式请求。
- pi-agent-core：维护 Agent 状态，执行 Agent Loop、工具调用和生命周期事件。
- pi-coding-agent：把 Agent Core 组装成可用的 Coding Agent，提供文件/命令工具、Session、Context、Compaction、Skills、Extensions，以及 CLI/TUI/RPC。
- 关键装配层是 AgentSession：把 Agent、SessionManager、SettingsManager、ResourceLoader 和 ModelRuntime 组合起来；交互式 CLI、Print/JSON、RPC 与 TypeScript SDK 共用底层 Agent/Session 机制。
- pi-tui：终端界面组件。
- pi-durable：仓库中另一个独立的实验性 Durable Harness，重点是原子提交、任务状态机和进程重启恢复；不要把它和基础 pi-agent-core Agent Loop 混成一个概念。

~~~mermaid
flowchart TD
    U[用户输入] --> S[Session Manager]
    S --> C[Context Builder]
    C --> A[Agent Core / Agent Loop]
    A --> M[pi-ai Provider]
    M --> A
    A --> T[Tool Registry]
    T --> R[工具执行结果]
    R --> S
    A --> E[Lifecycle Events]
    E --> UI[CLI / TUI / RPC / SDK]
    X[Skills / Extensions] --> C
    X --> T
~~~

## 2. 一次请求到底怎么跑

~~~mermaid
flowchart TD
    A[接收用户消息] --> B[追加到当前 Session 分支]
    B --> C[重建模型上下文]
    C --> D[调用模型并接收流式事件]
    D --> E{Assistant 是否包含 Tool Call?}
    E -- 否 --> F[保存 Assistant 最终消息]
    F --> G[Agent End]
    E -- 是 --> H[校验工具参数 / Before Hook]
    H --> I[执行工具]
    I --> J[After Hook / 记录 Tool Result]
    J --> K[追加 Tool Result 到 Session]
    K --> C
~~~

记住一个核心点：**一个 Turn 通常是一次模型响应加上这一批工具执行；一个 Run 是从用户输入开始，到 Agent 最终停止为止。** 只要模型继续请求工具，Loop 就继续；没有工具调用时才自然结束。

Pi 的 Agent Core 还支持 steering（当前执行过程中插入指令）、follow-up（当前 Run 完成后排队追加任务）、abort、before/after tool hooks 和事件订阅。本 Demo 展示主要 Loop 与事件，不实现完整队列调度。

## 3. 最重要的五个设计

### 3.1 Agent Loop：用最小循环完成工具闭环

核心流程：

1. 从 Session 重建当前模型上下文。
2. 把 system prompt、messages、tools 交给模型。
3. 接收 Assistant 消息。
4. 如果有 Tool Call，校验并执行工具。
5. 把 Tool Result 作为新消息追加到上下文。
6. 再次请求模型，直到没有 Tool Call 或达到轮数上限。

它不是固定 DAG。下一步做什么由模型根据工具结果决定，Harness 负责执行、记录和控制边界。

### 3.2 Session Tree：历史不是一条会被覆盖的消息数组

Pi 的 Session 使用 append-only JSONL 记录。每个 entry 有自己的 id 和 parentId：

- 正常对话：新 entry 的 parentId 指向当前 leaf。
- 回到历史节点：移动 active leaf。
- 从旧节点继续：新 entry 成为旧节点的子节点，形成新分支。
- 原有分支不删除，切换分支只是改变当前上下文投影。

本 Demo 额外用一个 .state.json 侧车文件保存 active leaf，便于展示重启后如何恢复当前分支；上游 Pi 的 SessionManager 有自己的文件状态管理实现。

### 3.3 Context：Session 全量历史不等于模型输入

模型请求前，从 active branch 还原上下文，再叠加：

- System Prompt：基础指令、当前工具说明、项目上下文。
- Active Branch：当前分支的 user / assistant / tool result。
- Skills：默认只注入 Skill 的名称、描述和路径；相关时再读取完整 SKILL.md。
- Extensions：每轮请求在 Session 投影完成后调用 `augment_context()`。示例在系统提示中加入扩展能力说明，提示只用于当轮模型请求。

因此，Session 保存的是长期记录，Context 是本轮真正交给模型的内容，两者不能混为一谈。

### 3.4 Compaction：摘要替代模型上下文，不删除原始历史

当上下文接近窗口上限时，Pi 可以生成 Compaction Entry：

- 选择一个保留边界 firstKeptEntryId。
- 把较早对话总结成摘要。
- 后续请求使用“摘要 + 保留边界之后的消息”。
- 原始 Session Entries 仍保留，可以用于审计、分支和历史查看。

本 Demo 的 /compact 是教学简化版：总结当前分支较早的历史，保留最近一轮用户消息。

### 3.5 Extensions 与 Skills：扩展行为和扩展知识是两回事

- Extension 是可执行代码。本 Demo 支持工具注册、上下文调整、生命周期事件监听及工具前后置 Hook。
- `register_tools()` 提供的工具会在 Runtime 初始化时与内置工具合并，同名工具会报错。在 `POST /api/v1/pi/run` 中询问「请调用 inspect_pi_extension 并说明它的结果」，可在 `tool_calls` 和 `extension_audit` 中观察调用。
- CLI 命令注册属于上游 Pi 的扩展能力，当前 HTTP Demo 的扩展入口是模型工具与 hooks。
- Skill 是按需加载的说明文档：启动时只暴露 name/description/path，模型需要时再读取完整指令。

安全边界要特别注意：Pi 的 Extension 在 Pi 进程内运行，拥有宿主进程权限。Pi 本身不提供完整的文件、进程、网络权限隔离；需要时应在外部使用容器或 Sandbox。本 Demo 不提供 shell 工具，文件读写仅限制在 skills 和独立 workspace。

## 4. 本 Demo 目录

| 文件 | 职责 | 对照 Pi 上游 |
|---|---|---|
| runtime.py | Agent 状态、流式模型响应、Agent Loop、工具执行和事件 | packages/agent/src/agent.ts、agent-loop.ts |
| session.py | JSONL 追加记录、parentId 树、active branch、Context 重建、Compaction | packages/coding-agent/src/core/session-manager.ts |
| resources.py | Skill 元数据发现、System Prompt 组装 | packages/coding-agent/src/core/skills.ts、system-prompt.ts |
| tools.py | 工具定义、参数 Schema、受限文件读写 | packages/coding-agent/src/core/tools/ |
| extensions.py | 工具注册、上下文调整、事件 Hook、工具前后置 Hook | packages/coding-agent/src/core/extensions/ |
| demo.py | FastAPI 接口与各模块装配 | packages/coding-agent/src/core/agent-session.ts |
| assets/skills/pi-core/SKILL.md | 按需加载的架构技能 | Pi Agent Skills |

## 5. 运行方式

项目根目录配置已有的 DeepSeek 环境变量：

- DEEPSEEK_API_KEY：必填。
- DEEPSEEK_BASE_URL：可选。
- DEEPSEEK_MODEL：可选，默认 deepseek-chat。

启动服务：

~~~bash
uvicorn app.main:app --host 127.0.0.1 --port 6660 --reload --reload-dir app
~~~

### 运行 Agent Loop

调用 POST /api/v1/pi/run，请求体可留空使用默认任务：

~~~json
{
  "query": "先读取 skills/pi-core/SKILL.md，再查询 agent-loop 和 session-tree。把总结写到 workspace/pi-summary.md，最后读回并总结。"
}
~~~

返回内容重点看：

- events：agent_start、turn_start、message_update、tool_execution_start/end、turn_end、agent_end。
- tool_calls：模型实际调用了哪些工具、参数和结果摘要。
- session：所有 entry、当前 leaf 和 active branch。
- extension_audit：Extension 实际收到的事件与工具调用记录。

### 查看与切换 Session

- GET /api/v1/pi/sessions/{session_id}：查看 Session Tree。
- POST /api/v1/pi/sessions/{session_id}/branch：把 active leaf 切到指定 entry，后续新消息会创建新分支。

请求体：

~~~json
{
  "entry_id": "要切换到的 entry id"
}
~~~

### 压缩历史

- POST /api/v1/pi/sessions/{session_id}/compact：生成摘要 entry，保留最近一轮用户消息。

Session 文件位于项目根目录 .tmp/pi-demo/sessions/，工具写入的文件位于 .tmp/pi-demo/workspace/。.tmp/ 已被 Git 忽略。

## 6. Pi 和 DeepAgents 的关键区别

| 对比项 | Pi | DeepAgents |
|---|---|---|
| 核心定位 | 精简、可扩展的 Agent Harness | 面向复杂任务的 Agent Harness |
| 默认执行方式 | Agent Loop + Tool Calling | Agent Loop + Middleware / LangGraph 能力 |
| 规划能力 | 不内置 Plan Mode、Todo 或 Subagent | 提供 Todo、Subagent、任务委派等能力 |
| 状态记录 | Session JSONL Tree，支持分支 | LangGraph State / Checkpointer |
| 上下文 | Active Branch + Compaction + Skills | Middleware、摘要、Backend 等 |
| 扩展方式 | Extensions、Tools、Skills、Prompt Templates | Middleware、Backend、Subagents、Skills |
| 适合重点 | 可控、轻量、可定制的 Coding Agent Runtime | 复杂、多步骤、需要规划和委派的任务 |

不要简单理解成谁更强：Pi 把更多决定权留给使用者；DeepAgents 把复杂任务常见能力封装成现成组件。

## 7. 当前 Demo 没有实现的部分

为了把学习重点控制在核心 20%，这里没有完整复刻：

- Pi 的 TypeScript SDK、pi-ai 多 Provider/OAuth/模型目录。
- 完整 CLI、TUI、RPC 和 Extension 热加载。
- steering/follow-up 队列、abort 的全部调度语义。
- Pi 完整的 Session 版本迁移、Context Edit、Branch Summary 和溢出恢复。
- 原生 bash/edit 等全部 Coding Tools。
- Pi 没有默认内置的 Plan Mode 和 Subagent。
- 独立的 pi-durable 原子事务、Durable Task 和崩溃恢复机制。

本 Demo 使用 LangChain 的 DeepSeek 模型适配器，演示 Pi 的架构模式，不代表 Pi 上游的实现细节或兼容格式。

## 8. 源码阅读顺序

建议按这个顺序读上游源码：

1. [How Pi Works](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/how-pi-works.md)：先看全局请求链路。
2. [Agent Loop](https://github.com/earendil-works/pi/blob/main/packages/agent/src/agent-loop.ts)：看模型响应、工具调用和下一轮如何衔接。
3. [Agent](https://github.com/earendil-works/pi/blob/main/packages/agent/src/agent.ts)：看状态、事件订阅、steer/followUp 和生命周期。
4. [Session Manager](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/src/core/session-manager.ts)：看 JSONL、parentId、分支和上下文投影。
5. [Agent Session](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/src/core/agent-session.ts)：看 Agent Core 如何和 Session、资源、工具、Compaction 组合。
6. [Compaction](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/src/core/compaction/compaction.ts)：看上下文压缩。
7. [Extensions](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/extensions.md) 和 [Skills](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/skills.md)：看扩展机制。

如果要继续研究进程崩溃后的持久执行，再单独阅读 [pi-durable](https://github.com/earendil-works/pi/tree/main/packages/durable)；它是另一套更强调原子提交和 Durable Task 的实验性运行时。

## 9. 自测问题

1. 为什么 Pi 把 Agent Loop 和 Session Manager 分开，而不是把全部历史都放在 Agent 对象里？
2. 模型调用工具后，为什么必须把 Tool Result 写回消息上下文再请求模型？
3. Session Tree 回到旧节点后继续写，为什么不能直接覆盖后续历史？
4. Compaction 为什么要保留 firstKeptEntryId，而不是只存一个摘要？
5. Skills 和 Extensions 的本质区别是什么？为什么 Extension 需要信任边界？
