# Agnes Harness 八二原则 Demo

本目录用 Python 教学复现 Agnes Harness（AGH）最值得学习的架构边界。它不是官方 AGH SDK，也不是 TypeScript 源码移植；Demo 沿用 PyAgent 已有的 FastAPI + LangChain + DeepSeek 环境，只复现最重要的运行时思想。

> 安全提示：审批接口没有用户身份认证，只适合本机学习环境。不要将服务暴露到公网，也不要直接接入真实业务写工具。

## 1. 先建立正确的心智模型

AGH 不只是“模型 + 工具 + Agent Loop”。它把业务执行、运行时控制和能力装配拆开：

- Host：装配模型、工具、审批、持久化和运行环境。
- Core：掌握执行权威，负责状态推进、工具授权、审批、事件事实和恢复。
- Loop：可替换的业务执行策略，决定当前任务下一步做什么。
- Tool Runtime：统一执行入口，处理工具策略、并发/取消、审批和结果记录。
- Ledger / Checkpoint：保存已经发生的事实和可恢复的执行位置。
- Plugin / Provider：把 Loop、工具、模型适配器等能力接入 Host。

最重要的一句话：**Loop 可以决定业务怎么走，但不能绕过 Core 自己决定工具有没有权限、状态是否持久化、失败后能不能重放。**

## 2. 核心架构图

    用户 / FastAPI
          |
          v
    Host（组装入口）
      |-- Plugin Registry：注册 Loop 与 Tools
      |-- Model Provider：DeepSeek
      |-- Tool Registry：声明工具与 effect
      |
      v
    Core Runtime（控制权威）
      |-- Run State / Checkpoint
      |-- Event Journal
      |-- Decision / Approval
      |-- Tool Runtime（策略、审批、执行、结果记录）
      |
      v
    Selected Loop（本 Demo: Workflow Loop）
      |-- 读取模拟业务证据
      |-- 生成分析报告
      |-- 请求发布审批
      |-- 恢复并发布报告
      |
      v
    Tool Handlers（只允许注册的工具）

    SQLite：Run / Events / Decisions / Effects
    本地文件：生成的报告

## 3. 一次任务如何执行

1. Host 安装 Demo Plugin，注册 Workflow Loop 和两个工具。
2. Core 创建 Run，记录所选 Loop 的 id/version 和初始状态。
3. Workflow Loop 读取模拟业务数据，Core 通过 Tool Runtime 调用只读工具。
4. Loop 调用模型生成报告，并把阶段结果写入 Checkpoint。
5. Loop 准备 publish_report 调用，先持久化 invocation_id、工具名和参数。
6. Tool Runtime 发现这是写操作且没有审批，返回 approval_required；Run 进入 waiting_approval。
7. 用户批准后，Core 记录 Decision，再从同一个 Checkpoint 恢复。
8. Tool Runtime 只执行原来那一次 invocation；结果进入 Effects，Loop 继续到 completed。

注意：用户批准的是一个精确的工具调用，不是给 Agent 永久开放写权限。审批通过也不代表模型可以改参数后再执行另一个调用。

## 4. 必须掌握的五个设计

### 4.1 Loop 与 Core 分离

Loop 是可替换的业务策略，例如默认对话 Loop、固定 Workflow Loop 或领域专用 Loop。Core 不需要理解每种 Loop 的业务步骤，只要求它遵守统一的创建、推进、Checkpoint 和恢复合同。

为什么这样做：业务执行方式变化时，不必重写工具授权、事件记录和恢复机制。

### 4.2 Host 是组合根，不是业务 Agent

Host 根据配置把 Loop Provider、Model Provider、Tool Runtime、Approval Seam、Persistence Provider 等装配成运行环境。会话选择哪个 Loop，应固定记录 id/version，恢复时不能悄悄换成另一个版本。

为什么这样做：同一个运行时可以服务不同业务；插件可以替换能力，但不能因此获得 Core 的控制权。

### 4.3 Tool Runtime 是副作用边界

Loop 不直接调用工具函数。所有工具调用都经过统一 Runtime：

- 先检查工具是否注册。
- 根据 effect 元数据区分只读和写操作。
- 写操作按策略要求审批。
- 执行后记录结果，使用 invocation_id 做幂等关联。

为什么这样做：模型只提出候选调用，不能靠生成一段文本就获得执行权限。

### 4.4 Checkpoint + Event Journal

Checkpoint 保存“下一步从哪里继续”；Event Journal 保存“之前实际发生了什么”。

例如：阶段完成、审批请求、审批答复、工具开始、工具完成、Run 结束。恢复时读取 Checkpoint 继续推进，而不是把整段对话重新发给模型猜测当前进度。

两者不能互相替代：只有事件没有可恢复状态，重建成本高；只有状态没有事件，难以审计和定位故障。

### 4.5 Extension 与 Seam 不一样

- Extension：可选扩展，例如工具、Hook、Skill、UI 贡献。
- Seam：运行时必需能力的实现边界，例如审批、持久化、沙箱、计费。

缺少必需 Seam 应明确失败，不能静默跳过审批或持久化。插件注册一个工具，也不代表它可以替换 Core 的授权机制。

## 5. 本 Demo 实现了什么

| 文件 | 职责 | 学习重点 |
| --- | --- | --- |
| runtime.py | Host、Plugin、Loop Registry、Core Runtime、Workflow Loop | 装配与执行权分离 |
| tools.py | Tool Registry、Tool Runtime、工具 effect 和审批策略 | 所有副作用统一过 Runtime |
| store.py | SQLite Run、Checkpoint、Event、Decision、Effect | 持久化与恢复 |
| demo.py | FastAPI 接口 | 启动、审批、恢复、查看事件 |
| README.md | 架构地图、运行说明和源码阅读路线 | 建立整体认知 |

当前 Workflow 是固定阶段：collect_evidence → draft_analysis → publish_report → completed。业务数据是本地模拟数据，不会连接真实电商系统。报告只写入项目的 .tmp/agnes-demo/reports/ 目录。

## 6. 运行方式

沿用项目根目录 .env 中的 DeepSeek 配置：

- DEEPSEEK_API_KEY：必填。
- DEEPSEEK_BASE_URL：可选。
- DEEPSEEK_MODEL：可选，默认 deepseek-chat。

启动：

    uvicorn app.main:app --host 127.0.0.1 --port 6660 --reload --reload-dir app

### 启动任务

调用 POST /api/v1/agnes/run：

    {
      "query": "分析示例店铺本周销售额下降的原因，整理证据和建议，并生成一份待审核报告。"
    }

正常情况下，接口会返回 waiting_approval，并带有 run_id。此时报告还没有写入。

### 审批并恢复

调用 POST /api/v1/agnes/runs/{run_id}/approve：

    {
      "approve": true
    }

审批通过后，Core 恢复原来的 Workflow Loop，执行原先准备好的 publish_report 调用。若拒绝则 Run 进入 cancelled。

### 查看执行轨迹

调用 GET /api/v1/agnes/runs/{run_id}，重点观察：

- status：running / waiting_approval / completed / cancelled / failed。
- state.index：当前 Workflow 阶段。
- state.pending_tool_call：等待审批的原始调用。
- events：阶段、Checkpoint、审批和工具执行事件。
- state.data.published：报告输出路径。

如果服务重启，可调用 POST /api/v1/agnes/runs/{run_id}/resume 从持久化状态继续。数据库位于 .tmp/agnes-demo/runtime.sqlite3，生成文件位于 .tmp/agnes-demo/reports/。

## 7. 与 Pi、DeepAgents 的区别

| 维度 | Pi | DeepAgents | Agnes Harness |
| --- | --- | --- | --- |
| 核心关注 | 精简 Agent Loop 与可扩展 Coding Agent | 复杂任务规划、委派与中间状态 | 可插拔运行时、Core 控制权与可恢复交付 |
| 执行策略 | 模型驱动工具循环 | Agent Loop + Middleware / Graph 能力 | Loop Provider 可替换：默认 Loop 或业务 Workflow |
| 扩展方式 | Tools、Extensions、Skills | Middleware、Backend、Subagents、Skills | Plugin / Provider / Seam |
| 状态重点 | Session Tree 与 Context | Graph State / Checkpointer | Event Ledger + Checkpoint + Decision |
| 权限边界 | Harness 工具与扩展机制 | Middleware / Backend 等能力边界 | Core 授权 + Tool Runtime + Approval Seam |
| 适用重点 | 轻量、可定制的 Agent Runtime | 复杂多步骤 Agent 任务 | 多业务、多 Loop、可审计和可恢复的生产运行时 |

不是谁替代谁：Pi 更适合学习精简 Loop；DeepAgents 更适合学习复杂任务编排；Agnes 更值得学习 Host/Core/Loop 的边界、工具副作用治理和可恢复执行。

## 8. 本 Demo 没有复刻的部分

为了控制在最重要的 20%，这里没有实现：

- 完整 Daemon / Worker / SDK / WebSocket 多客户端体系。
- Cordis 完整插件生命周期、热更新和包信任治理。
- 多种 Model Provider、Tool Runtime Provider、Persistence Provider。
- 完整账本完整性校验、并发写入租约、未知副作用结果核对。
- Child Agent 的独立 Session、预算、事件通知和生命周期管理。
- Sandbox、MCP、Skills、Billing、Verifier 等生产能力。

SQLite 和本地文件只是教学适配，不等同于 AGH 官方 Ledger 或生产 Persistence Provider。真实外部写操作还需要幂等键、超时后的结果核对、权限审计和人工 reconciliation；不能因为 Checkpoint 回滚就假设外部副作用也回滚。

## 9. 官方源码阅读顺序

1. [架构：从请求到可恢复执行](https://github.com/AgnesAI-Labs/agnes-harness/blob/main/docs/develop/architecture.zh-CN.md)：先理解 Client、Daemon、Host、Core 的职责。
2. [Loop 合同](https://github.com/AgnesAI-Labs/agnes-harness/blob/main/packages/extension-api/src/loop.ts)：理解 Loop 如何被 Core 调度。
3. [默认 Loop](https://github.com/AgnesAI-Labs/agnes-harness/blob/main/packages/loop-default/src/index.ts)：看默认循环如何通过 Core 端口推进阶段。
4. [Workflow Loop](https://github.com/AgnesAI-Labs/agnes-harness/blob/main/packages/plugin-runtime/src/workflow/index.ts)：看业务阶段如何被封装成可恢复 Loop。
5. [Workflow Driver](https://github.com/AgnesAI-Labs/agnes-harness/blob/main/packages/plugin-runtime/src/workflow/driver.ts)：看 Checkpoint、审批、恢复如何协作。
6. [Tool Runtime 合同](https://github.com/AgnesAI-Labs/agnes-harness/blob/main/packages/extension-api/src/tool-runtime.ts)：理解 Loop 与工具执行之间的边界。
7. [Core 工具执行](https://github.com/AgnesAI-Labs/agnes-harness/blob/main/packages/core/src/execution/turn/tools.ts)：看授权、审批和工具结果如何由 Core 控制。
8. [持久化账本](https://github.com/AgnesAI-Labs/agnes-harness/blob/main/packages/core-ledger/src/log/session-log.ts)：理解事件记录和持久化事实。

## 10. 主动回忆：先回答这一题

假设 Workflow Loop 认为用户已经同意了，它能不能直接调用 publish_report 的 Python 函数？

请解释：**为什么工具调用必须经过 Core 的 Tool Runtime？如果 Loop 可以绕过它，会破坏哪几条生产级保障？**
