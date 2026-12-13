# Agnes Harness 与 DeepSeek Harness Demo 对照及补齐建议

> 状态：待实施。基于本机 `agnes-harness`、`deepseek-harness` 源码与 `pyagent/app/api/agnes/`、`pyagent/app/api/deepseek_harness/` 当前实现核对。本文是教学 Demo 的改造清单，不声称 Demo 已具备生产保障。

## 结论与边界

两个 Demo 已展示插件装配、Loop 与工具入口，但部分教学简化会让读者误把可替换接口当作执行权威。优先修正 Agnes 的账本权威、`ToolRuntime` 职责和 Loop 端口说明；DSH 优先补上作用域、可逆插件生命周期及工具结果契约。两者都应讲清：授权只是执行前提，外部副作用结果不确定时不能自动重试。

文中的「最小实现」是给 Python 教学 Demo 的建议，并非原项目 API 的逐项移植。新增代码按项目现有逐行注释风格编写；注释须解释真实语义，避免把逐字翻译代码当成解释。

## Agnes Harness：必须纠正的三处语义

### A1. 账本是权威，Checkpoint 是投影

**真实机制**：事件账本记录事实；寄存器和 Checkpoint 从账本归约，可重建。读取旧投影时须与事件对账。可保留缓存来加速读取，但不能让缓存成为第二份独立权威。

**Demo 现状**：`store.py` 的 `runs.state_json` 被 `save_checkpoint()` 原地更新，`get_run()` 直接读它；`runtime.py` 直接修改 `state`。README 4.4 将 Checkpoint 和 Event Journal 写成并列且不可替代，容易教成双权威。

**最小改法**：以事件中的 `run_created` 和完整的 `checkpoint_written` 载荷归约出运行状态。写入时在一个事务里追加事件；`runs` 表只保留身份、索引或可重建缓存。读取时回放事件，明确事件缺失、顺序错误时拒绝恢复。迁移已有 SQLite 教学数据时先定义版本与回放策略，避免直接删旧字段导致既有 Run 丢失。

**验收**：人为篡改或移除状态缓存后，读取结果仍由事件重建；事件不完整时明确失败；重启后从同一调用位置恢复，不能重复执行已确认的副作用。

**源码**：`agnes-harness/docs/develop/state-ownership.zh-CN.md`；`packages/core-ledger/src/reduce/tracker.ts`；Demo `app/api/agnes/store.py`。

### A2. 调度 Provider 与 Core 派发分开

**真实机制**：`ToolRuntime` Provider 管 `execute`、`batch`、`cancel`、`dispose` 与 `maxParallel`；Core 提供 `ToolRuntimeExecution.dispatch`，掌握授权、审批、效果和结果持久化。

**Demo 现状**：`tools.py` 中同名类负责白名单、审批、工具执行及结果记录。它可以作为教学入口，但不能被称为真实 AGH 的可替换 `ToolRuntime`。

**最小改法**：把现有类拆成 Core 持有的 `ToolDispatcher` 与可替换的调度器。调度器只能调用 Core 提供的派发端口，不能直接取得审批库或工具 handler。先实现串行调度，接口保留取消与并发上限语义；无需为了示例引入复杂线程池。

**验收**：替换调度器不改变授权结果；未注册工具、未获批准的写工具都无法到达 handler；批量调用遵守上限与取消结果。

**源码**：`agnes-harness/packages/extension-api/src/tool-runtime.ts`；`packages/core-effects/src/effects/tool-runtime.ts`；Demo `app/api/agnes/tools.py`。

### A3. Loop 的能力边界不止工具和状态

**真实机制**：`GenericLoopPorts` 提供会话、请求准备与估算、轮次、模型、工具、输入、事件、Checkpoint、决策等端口。`finish('completed')` 仍要经过 Core 的 stop gate。

**Demo 现状**：`runtime.py` 的 `LoopContext` 只暴露少量方法，固定 Workflow 几乎只体现工具与存状态，README 因而低估 Core 与 Loop 的边界。

**最小改法**：先把 README 术语改准，再按教学用例抽出最小的输入、决策、事件、模型、工具端口。不必复制完整接口，但必须说明哪些端口被省略；Loop 只能请求完成，不能自行判定任务已完成。

**验收**：Loop 不能绕开 Core 发事件或结束轮次；stop gate 要求继续时，Run 不被标成 completed。

**源码**：`agnes-harness/packages/extension-api/src/loop.ts`；Demo `app/api/agnes/runtime.py`。

## Agnes Harness：下一层机制

**P0，副作用三态与人工核对**：区分 `not-sent`、`may-have-sent`、`responded`。进入 `may-have-sent` 后进程中断或响应丢失，恢复时停止自动重放，向人提出「这次操作实际发生了吗？」；确认未发生后才允许新的执行路径。最小测试应覆盖发送前失败、发送后丢响应和正常响应。源码：`packages/extension-api/src/loop.ts`、`packages/core/src/execution/turn/unknown-outcome.ts`。

**P1，Decision 寄存器**：记录不可变决定及 revision、作用范围、到期时间、一次消费状态。`allowed-once`、`allowed-session`、`allowed-permanent`、`rejected` 的范围不同；永久授权绑定 `policyDigest`，不能把批准某个 invocation 等同于永久授权。先实现 once 与 reject，再扩展 session、permanent。源码：`packages/extension-api/src/seams.ts`、`docs/develop/state-ownership.zh-CN.md`。

**P1，必需 Seam 与停止门**：Host 装配缺少必需 Seam 时明确返回 `E_SEAM_MISSING`；完成请求经过 `turn_stopping` 和 verifier，结果可能是继续或等待。审批、持久化、模型不应被硬编码后仍宣称可替换。源码：`packages/extension-api/src/provider-kind.ts`、`packages/extension-api/src/loop.ts`。

**P2，账本完整性与恢复模式**：哈希链 `agnes-ledger-jcs-sha256-v1`、写者租约、`checkpointMode: ledger/driver` 值得单独做进阶示例。教学版若未实现，应明确不具备防篡改和并发写入保障。源码：`packages/extension-api/src/persistence.ts`、`packages/extension-api/src/loop.ts`。

子代理会话、预算、准入、扇出以及 daemon/worker/sdk 代次 pin 可留在后续扩展示例，不应为修正前三处而扩大本轮代码范围。

## DeepSeek Harness：优先补齐顺序

**D1，可逆插件与依赖生命周期**：Demo `context.py` 已有 disposer 和依赖排序雏形，但仍是同步 `apply` 加手写 `while`。补 `inject` 依赖就绪才激活、异步初始化、类型化配置与卸载回收，才接近 Cordis 的运行时语义。源码：`deepseek-harness/docs/cordis-primer.zh.md`、`packages/core/agent-loop/src/index.ts`。

**D2，嵌套 scope 与 agent 隔离**：Demo 只有平铺 `services`。加子 Context、按 agent 创建 `agent.ctx`，工具与监听器注册绑定 scope，释放 agent 时一并撤销。验收两个 agent 的工具准入互不泄漏。源码：`packages/core/scope/src/index.ts`、`packages/core/agent-loop/src/agent.ts`。

**D3，工具结果双通道**：把 schema 校验后的 JSON `value` 与模型可见 `content` 分开；拒绝 schema 不合格结果，不能用 `str(value)` 代替渲染协议。源码可从 `packages/core/tool-executor-native/src/index.ts` 和工具定义接口追踪；Demo `app/api/deepseek_harness/tools.py`。

**D4，按 scope 与 step 准入**：补工具注册作用域、`restrict` 和每步 `when`，把工具可见性与实际执行准入都设在当前 agent／step；仅在 prompt 隐藏工具不足以限制执行。源码：`packages/core/agent-loop/src/agent.ts` 与工具相关包。

**D5，守卫与审批 seam**：保留单调 ToolGuard 对调用的约束，让审批成为可选且可替换的交互 seam。Demo `OneShotApproval` 只展示一个批准凭证，不等同完整审批机制；`effect` 字段是 Demo 自造的工具分类，不是 DSH 规范字段。最小验收是后置插件不能放宽前置守卫的拒绝。

**D6，取消、并发与执行器**：区分派发前取消与已派发取消；只并行声明 `isConcurrencySafe` 的调用，并受 `maxParallelToolCalls` 限制。提取 `ToolExecutor` seam，使 native 与 PTC 共享授权和结果管线。源码：`packages/core/tool-executor-native/src/index.ts`、`packages/core/tool-executor-ptc/src/index.ts`、`packages/core/agent-loop/tests/cancel.spec.ts`。

**D7，事件驱动 Loop**：逐步用 turn/step 状态、inbox、steer/inject 和 pre-step/request/request-error 瀑布替代单纯 `for max_steps`。步骤内重试不得重新装配插件或重复提交已执行工具。源码：`packages/core/agent-loop/src/agent.ts`、`packages/core/agent-loop/src/inbox.ts`。

**D8，AgentFactory 与 Session surface**：Agent Registry 只负责活跃 agent 与工厂委托，不能把 loop 实例放进去当真实模型。Session 保留历史事件，模型上下文是可替换的 surface 投影；压缩时追加 `replace` 关系，不删除旧事件。验收重放后 surface 相同，旧事件仍可审计。源码：`packages/core/agent-loop/src/agent.ts`、`packages/session/session-format/src/types.ts`、`packages/session/session-format/src/context.ts`；Demo `app/api/deepseek_harness/runtime.py`、`session.py`。

**D9，后续扩展**：seam 接口／Provider／Consumer 三元组、sandbox/fs 守卫、持久化的 `delegationDepth` 与 system-prompt 组装 seam，可在主链路正确后补充。不要把它们混入第一轮状态改造。

## 推荐实施顺序与最小验收

第一阶段先修两份 README 的术语与示意图，标出 Demo 自造概念和未实现保障；这是纠正教学内容的最小闭环。

第二阶段改 Agnes 的事件回放状态、Core 派发与可替换调度；加入三态副作用和未知结果人工核对。验收重点是「崩溃后不会自动重发可能已经执行的写操作」。

第三阶段改 DSH 的 scope 生命周期、工具 `value/content` 契约及 Session surface replace。验收重点是「两个 agent 互不越权」和「压缩后能重放出相同模型上下文」。

第四阶段再补授权粒度、stop gate、并发取消及高级扩展。每一步都同时覆盖正常、拒绝、重启或失败路径；不要用只跑通 happy path 来声称具备恢复和恰好一次语义。

## 教学表述必须同步修正

Agnes README 第 1、2、4.3、4.4、5、8 节应统一说明：Ledger 是权威；Checkpoint 是投影；`ToolRuntime` 是调度 Provider，Core 派发掌握授权；现有 Demo 尚未实现未知结果核对、哈希链和 stop gate。

DSH README 第 1、3.2、3.3、3.4、3.6、5 节应统一说明：`effect` 是本 Demo 的分类；`OneShotApproval` 不是审批 seam；Agent Registry 不存真实模型中的 loop 实例；Session messages 是投影，完整模型 surface 还包含 replace 语义。
