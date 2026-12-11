# DeepSeek Harness 八二原则 Demo

本目录用 Python 教学复现 DeepSeek Harness（DSH）最值得学习的架构思想。它不是官方 DSH SDK，也不是 TypeScript 源码移植；只复现插件装配、服务依赖、Agent Loop、Session Event Log 和工具执行边界。

> DSH 官方 Runtime 主要使用 TypeScript + Cordis。官方 Python SDK 是 Runtime 的客户端接入方式，不代表 Harness 本身由 Python 实现。本 Demo 使用 Python 还原设计思路。

## 1. 先建立正确的心智模型

DSH 的重点不是“内置了多少工具”，而是：

**整个 Harness 是一棵由插件组成的运行时能力树。插件向共享 Context 注册服务、事件监听器和可撤销的副作用。**

- Plugin：提供一项能力，或扩展已有能力。
- Context：共享服务容器，服务通过稳定 key 暴露。
- Dependency：插件声明依赖哪些服务，依赖就绪后再挂载。
- Event：模块之间通过事件观察、拦截或包装行为。
- Seam：把能力的接口、提供方和消费方分开，提供方可以替换。
- Profile / Bundle：按用途组合一组插件，并通过分层配置调整运行时。

## 2. 核心架构图

    Host / Profile
         |
         v
    Plugin Manager
      |-- 读取插件组合
      |-- 检查服务依赖
      |-- 按依赖挂载插件
      |-- 记录 disposer，卸载时逆序清理
         |
         v
    Cordis-style Context
      |-- ctx.llm       -> Model Provider
      |-- ctx.tools     -> Tool Registry / Tool Runtime
      |-- ctx.sessions  -> Session Store
      |-- ctx.agents    -> Agent Registry
      |-- ctx.approval  -> Approval Provider
         |
         +-------------------------------+
         |                               |
    Agent API Plugin              AgentLoop Plugin
    提供 ctx.agents                注册默认执行驱动器
         |                               |
         +---------------+---------------+
                         |
                      AgentLoop
                         |
                Model -> Tool -> Model
                         |
                Append-only Session Log
                JSONL events -> messages projection

## 3. 六个必须掌握的设计

### 3.1 Everything is a Plugin

模型适配器、工具注册表、Session Store、Agent Loop 等都可以通过插件装配。

为什么这样做：

- 不同部署可以装配不同能力。
- 同一能力可以替换 Provider。
- 扩展行为不必修改核心循环。
- 插件卸载时可以撤销自己注册的服务和监听器。

不要理解成“所有代码都必须写成插件”。纯类型、纯函数和普通工具库仍然可以是普通模块；需要参与运行时装配、提供能力或扩展行为时，才适合做成插件。

### 3.2 Context + Dependency Injection

插件不直接 import 另一个插件的具体实现，而是通过 Context 读取服务：

    ctx.llm
    ctx.tools
    ctx.sessions
    ctx.agents

插件声明自己需要哪些服务。服务没有就绪时，插件不能提前启动。

本 Demo 用 requires / provide / require 模拟这一机制，并故意打乱插件列表顺序，观察 PluginManager 如何根据服务依赖完成装配。这是 Cordis inject / Context 的教学简化，不是官方 API 的逐项移植。

### 3.3 Agent 与 AgentLoop 分离

- Agent Registry：提供创建、查找和管理 Agent 的公共服务接口。
- AgentLoop Plugin：向 Agent Registry 注册一个执行驱动器。
- AgentLoop：负责实际的模型请求、工具调用和下一步推进。

为什么要分离：

如果以后把默认对话 Loop 换成 Plan-Execute Loop，或者增加一个专用 Workflow Loop，不应该重写 Agent 的公共管理接口。驱动器插件可以替换，Agent API 不需要知道内部如何执行。

### 3.4 Session Event Log 与 Context Projection

Session 保存已经发生的事件，采用追加记录：

    user/message
    assistant/message
    tool/call
    approval/requested
    approval/decided
    tool/result
    turn/end

模型请求前，再从这些事件投影出当前对话消息。

要区分：

- Session Log：长期记录、审计和恢复依据。
- Model Context：本次请求实际交给模型的消息。
- Agent Runtime State：当前执行过程中的临时状态。

不能把全量 Session 历史直接等同于模型上下文。

### 3.5 Capability Seam：接口、Provider、Consumer

以模型为例：

    Model Service Definition
              |
        Model Provider
              |
          AgentLoop

以文件系统为例，工具消费方只依赖统一的文件系统服务；底层可以接本地文件系统，也可以接沙箱文件系统。

替换 Provider 时，尽量不修改 Consumer。这是 DSH 可组合架构的关键。

### 3.6 Tool Execution Pipeline

模型提出 Tool Call，不代表工具可以直接执行。

本 Demo 展示：

    Tool Call
       |
    tools/pre-execute
       |
    Permission / Approval
       |
    tools/execute
       |
    Tool Handler
       |
    tools/post-execute
       |
    tools/result
       |
    Session tool/result

写操作需要对具体 invocation id 做一次性审批。批准某次调用，不等于永久开放该工具，也不代表参数变化后的新调用自动获得授权。

## 4. 一次请求的完整过程

1. PluginManager 装配 Model、Tools、Session、Approval 和 Agent 插件。
2. Agent API Plugin 提供 ctx.agents；AgentLoop Plugin 将执行驱动器注册到该服务。
3. 用户发起任务，Agent Registry 创建 Session。
4. AgentLoop 从 Session Log 投影出模型上下文。
5. FakeLLM 返回 read_sales_data 工具调用。
6. Tool Runtime 执行只读工具，将结果追加到 Session。
7. FakeLLM 再提出 write_report 调用。
8. 前置策略发现这是写操作，暂停执行并要求审批。
9. 用户批准后，系统只授权这一个 invocation id。
10. AgentLoop 恢复，Tool Runtime 执行原调用。
11. 结果追加到 Session，模型继续执行并返回最终答案。

## 5. 文件职责

| 文件 | 职责 | 对应的 DSH 思想 |
| --- | --- | --- |
| context.py | Context、Plugin、PluginManager、依赖装配和卸载 | Cordis Plugin / Context / inject / effect |
| events.py | emit、异步 waterfall 事件分发 | Cordis Event 的教学简化 |
| session.py | JSONL 追加日志、消息投影、待执行工具恢复 | Session Event Log |
| tools.py | Tool Registry、Tool Runtime、一次性审批凭证 | Tool Registry / Execution Pipeline |
| runtime.py | Provider 插件、Agent Registry、AgentLoop 驱动器 | LLM / Tools / Agent / AgentLoop |
| demo.py | FastAPI 接口 | Demo Host |
| README.md | 架构地图、源码阅读路线和自测 | 学习入口 |

## 6. 运行方式

不需要配置 DeepSeek API Key。Demo 使用确定性的 FakeLLM，目的是观察 Runtime 架构，而不是测试模型回答质量。

启动项目：

    uvicorn app.main:app --host 127.0.0.1 --port 6660 --reload --reload-dir app

### 查看插件装配结果

GET /api/v1/deepseek-harness/plugins

重点观察 plugins 和 services。插件传入顺序是打乱的，但仍然会根据依赖完成挂载。

### 启动 Agent

POST /api/v1/deepseek-harness/run

请求：

    {
      "query": "分析本周销售额下降的原因，并生成一份报告。"
    }

第一次运行会执行只读销售数据工具，然后在写报告前返回 waiting_approval。

### 审批并恢复

POST /api/v1/deepseek-harness/runs/{session_id}/approval

批准：

    {
      "approve": true
    }

拒绝：

    {
      "approve": false
    }

批准后会执行原来的工具调用；拒绝后不会写文件，Agent 会收到拒绝结果并结束分析。

### 查看 Session

GET /api/v1/deepseek-harness/runs/{session_id}

重点看：

- events：按顺序追加的事件。
- messages：从 Session 事件投影出的模型上下文。
- pending_tool_calls：尚未产生结果的工具调用。

报告只写入项目根目录下的 .tmp/deepseek-harness-demo/reports/。Session JSONL 文件位于 .tmp/deepseek-harness-demo/sessions/。

## 7. 和现有几个 Harness 的区别

| 维度 | Pi | DeepAgents | Agnes Harness | DeepSeek Harness |
| --- | --- | --- | --- | --- |
| 核心关注 | 精简 Agent Loop、Session Tree、Extensions | 复杂任务规划、Middleware、Backend、Subagents | Host / Core / Loop 边界与可恢复执行 | Everything is a Plugin、服务组合与能力 Seam |
| 扩展方式 | Tools、Extensions、Skills | Middleware、Backend、Subagents、Skills | Plugin / Provider / Seam | Cordis Plugin / Context / Event |
| 执行循环 | 模型驱动 Tool Calling | Agent Loop + LangGraph 能力 | 可替换 Loop，由 Core 控制执行 | Agent API 与 AgentLoop 驱动器分离 |
| 状态重点 | JSONL Session Tree、Compaction | Graph State / Checkpointer | Event Ledger + Checkpoint | Session Event Log + Context Projection |
| 最值得学习 | Loop 简洁性与会话分支 | 复杂任务能力封装 | 权限、审批和故障恢复 | 插件生命周期、依赖装配和横向扩展 |

不要简单理解为谁替代谁：

- 学轻量 Agent Runtime，重点看 Pi。
- 学复杂任务规划和委派，重点看 DeepAgents。
- 学可恢复执行和副作用治理，重点看 Agnes。
- 学大规模插件化 Harness、能力替换和模块解耦，重点看 DSH。

## 8. 本 Demo 没有复刻的部分

为了控制在最重要的 20%，这里没有实现：

- 完整 Cordis API、TypeScript 类型系统与插件热更新。
- DSH 的 Profile、Bundle、多层 Patch 和插件市场。
- 原生 / PTC 两种完整 Tool Registry。
- 完整 LLM 流式协议、Provider 路由、重试和 Token Meter。
- Session 的完整事件类型、版本迁移、Fork 和持久化并发控制。
- 工具并发调度、取消、沙箱、文件系统守卫和 MCP。
- Subagent、Agent Teams、Workflow、Web UI、Desktop 和 SDK Server。

本 Demo 的 EventBus 只实现 emit 与异步 waterfall 两种模式。它只模拟 Waterfall 的顺序包装和短路思想；为了配合 Python 异步工具执行，这里的 waterfall 使用 async/await，并不等同于 Cordis 的完整事件分发语义。官方 Cordis 还提供 parallel、serial 和 bail 等分发模式。

本 Demo 的 Session 与 Tool Pipeline 是教学简化实现，不代表官方协议兼容。审批接口没有用户身份认证，只适合本机学习环境。不要将服务暴露到公网，也不要把真实业务写操作接入这个 Demo。

## 9. 官方源码阅读顺序

1. [总体架构](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/architecture.zh.md)：理解插件树、Profile、Bundle、Agent Loop 和 Session。
2. [Cordis 入门](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/cordis-primer.zh.md)：理解 Plugin、Context、inject、Event 和 effect。
3. [Agent 接口](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/agent/README.zh.md)：理解 Agent Registry 和 Agent Handle。
4. [AgentLoop](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/agent-loop/README.zh.md)：理解模型请求、工具调用和轮次推进。
5. [工具注册表](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/tools/README.zh.md)：理解工具声明、作用域和执行策略。
6. [Session](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/session/README.zh.md)：理解事件日志、模型上下文投影和持久化。
7. [工具执行流水线](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/tool-execution-pipeline.zh.md)：理解前置策略、审批、执行、后置处理和结果记录。
8. [Subagent](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/subagent/README.zh.md)：理解进程内、进程外子 Agent 的可替换 Provider。

## 10. 自测问题

假设你要给 DSH 增加一个远程 Sandbox Provider：

为什么应该把它注册为统一的能力 Provider，而不是让 Bash、文件工具、编辑工具分别直接调用远程 Sandbox API？

请从 Service Seam、Provider / Consumer 解耦、工具执行策略和替换成本四个角度回答。
