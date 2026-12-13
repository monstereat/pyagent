# 从 Swagger 学 DeepSeek Harness

**建议从这个 Demo 开始。** 5 个接口都使用本地数据和 `FakeLLM`，无需模型密钥。先观察一次写报告为什么会暂停，再沿着同一个调用 ID 找到批准或拒绝的结果，最后回头看插件如何装配这些能力。

## 开始前

按[项目 README](../../../README.md) 准备环境，在项目根目录启动服务。

```bash
uvicorn app.main:app --host 127.0.0.1 --port 6660 --reload --reload-dir app
```

打开 [Swagger UI](http://127.0.0.1:6660/docs)，展开「DeepSeek Harness 学习 Demo」。下文省略统一前缀 `/api/v1/deepseek-harness`。点 **Try it out**，把路径参数填在 Parameters 里，JSON 填在 Request body 里，再点 **Execute**。

这里的目录名用下划线，HTTP 路径用连字符。审批没有身份认证，只在本机运行。批准会写入本地 Markdown 文件。

| 顺序 | 接口 | 观察重点 |
|---|---|---|
| 1 | `GET /plugins` | 谁提供模型、会话和审批服务？ |
| 2 | `POST /run` | 读数据成功，写报告为什么停了？ |
| 3 | `GET /runs/{session_id}` | 哪些事件进入模型消息？ |
| 4 | `POST /runs/{session_id}/approval` | 批准和拒绝如何结束同一次调用？ |
| 5 | `POST /runs/{session_id}/steer` | 追加的输入什么时候被取出？ |

## 1. GET /plugins · 插件写在前面，为什么反而最后才启动？

无请求体。先在 `plugins` 找 `fake-llm-provider`，再在 `services` 找 `llm`。前者负责安装，后者是其他代码取用模型时使用的名字。同理，`session-jsonl` 提供 `sessions`，`one-shot-approval` 提供 `approval`。

**做个预测。** 打开 [runtime.py](runtime.py) 的 `build_runtime`，列表第一项是 `AgentLoopPlugin`。为什么响应里 `agent-loop-driver` 最后才装好？

在 [context.py](context.py) 的 `PluginManager.mount` 找答案。插件用 `inject` 声明需要哪些服务，依赖齐了才运行 `apply`。`provide` 注册服务，`require` 取得服务。想换模型，先找 `ModelPlugin`，不用从 HTTP 路由改起。

## 2. POST /run · 同一份报告，为什么能直接读数据，写文件却要等？

```json
{
  "query": "分析本周销售额下降的原因，并生成一份报告。"
}
```

保存 `session_id` 为 S，保存 `pending_approval.id` 为 C。后面的路径参数都填 S，C 只用来在响应里追踪工具调用。

**看结果。** `status` 应为 `waiting_approval`，`pending_approval.name` 是 `write_report`，`args.content` 里已有草稿。找到 `events` 中名称为 `read_sales_data` 的 `tool/result`，比较 `data.value.change_percent` 的数值和 `data.content` 的文字。前者便于程序计算，后者由 `render` 生成，交给模型阅读。

```text
user/message → assistant/message → tool/call 读取销售数据
             → tool/result → assistant/message → tool/call 请求写报告
             → approval/requested → step/paused
```

**跟源码。** [demo.py](demo.py) 的 `run_demo` 获取 `agents` 服务。[runtime.py](runtime.py) 的 `AgentRegistry.run` 创建会话并投递输入，`AgentLoop.run` 先处理未完成的工具，再取输入或请求模型。`FakeLLM.complete` 依据已有工具结果固定走「读数据 → 写报告 → 回答」，改提示词也不会变成自由规划。

## 3. GET /runs/{session_id} · 程序记了这么多步骤，哪些会发给 AI？

填 S，无请求体。把下面三处放在一起看。

| 字段 | 审批前应该找到什么 |
|---|---|
| `events` | `approval/requested` 的 `data.tool_call_id` 等于 C，随后暂停 |
| `pending_tool_calls` | 有 ID 为 C 的调用，还没有对应结果 |
| `messages` | 有用户、助手和工具消息，找不到 `step/paused` 这种内部控制事件 |

GET 返回会话详情。判断运行状态用上一步的 `status`，或从这里的事件和未完成调用推断。模型请求还会单独拼上系统提示。

**跟源码。** [session.py](session.py) 的 `pending_tool_calls` 用调用与结果配对，`derive_messages` 筛选模型可见内容。当前实现把工具结果集中追加在消息列表末尾，阅读真实发生顺序以 `events[].seq` 为准。

## 4. POST /runs/{session_id}/approval · 拒绝写文件后，为什么任务还能显示已完成？

先确认待写内容，路径填 S。这里用一次授权。

```json
{
  "approve": true,
  "level": "allowed-once"
}
```

**批准组。** 看 `status` 为 `completed`，`pending_approval` 为 `null`。找 C 对应的 `tool/result`，确认 `data.status` 为 `completed`，按 `data.value.path` 打开报告。再 GET，`pending_tool_calls` 应为空。

**拒绝组。** 重新调用 `POST /run`，使用新的 `session_id` 提交下列请求。同一个已完成的会话重复审批返回 409。

```json
{
  "approve": false
}
```

拒绝时写工具的 `data.status` 是 `rejected`，`data.is_error` 为 `true`。模型拿到拒绝结果后仍能解释原因，整个对话回合因此也能 `completed`。判断文件有没有写成，要查工具结果和文件。

**跟源码。** [tools.py](tools.py) 的 `ToolRuntime.execute` 先查工具和作用域，再经过 `tools/pre-execute` 的审批检查和只能拒绝的 guard，放行后才交给执行器。[events.py](events.py) 的 `waterfall` 允许处理器继续传递或提前返回。授权服务用调用 ID 在内存里查决定，即使用 `allowed-session` 或 `allowed-permanent`，也不能据此推断新调用会自动放行。

## 5. POST /runs/{session_id}/steer · 给旧任务补一句要求，程序什么时候会读到？

建议用已经完成审批的 S，显式填写非空 `content`。

```json
{
  "content": "请只说明哪些结论还需要补充证据。"
}
```

**看结果。** 找到新的 `user/message`，检查 `data.kind` 为 `steer`、`data.content` 是刚填的文本。`FakeLLM` 可能重复旧结论，验证重点是消息确实被取出。若在待审批时调用，循环优先处理未决工具，可能再次停在审批处。队列在进程内，重启会丢失未消费的输入。

**跟源码。** `AgentRegistry.steer → AgentLoop.steer → _pop_input`。这是入队后再次驱动循环，普通输入和 steer 共用先进先出队列，没有演示对正在生成的模型请求实时抢占。

## 学到哪里算掌握

关掉 `reply`，只用 C 证明写入有没有执行。再试着解释为什么新增审批策略可以接在工具执行前，而无需改动 `FakeLLM`。会话和报告分别在 `.tmp/deepseek-harness-demo/sessions/` 与 `reports/` 下。

**实现边界。** 插件依赖、事件、工具策略和会话投影已串起来。`fork`、`replace`、工具限制和取消信号可读源码，Swagger 没有独立入口。沙箱只检查本地报告目录，没有进程隔离。这里也没有真实模型流式调用、完整并发调度、插件热更新或多 Agent 协作。

接着对照 [Agnes](../agnes/README.md) 的拒绝分支，或用 [Pi](../pi/README.md) 看真正的模型如何选择工具。

## 延伸阅读 · 上游源码

1. [总体架构](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/architecture.zh.md)：理解插件树、Profile、Bundle、Agent Loop 和 Session。
2. [Cordis 入门](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/cordis-primer.zh.md)：理解 Plugin、Context、inject、Event 和 effect。
3. [Agent 接口](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/agent/README.zh.md)：理解 Agent Registry 和 Agent Handle。
4. [AgentLoop](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/agent-loop/README.zh.md)：理解模型请求、工具调用和轮次推进。
5. [工具注册表](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/tools/README.zh.md)：理解工具声明、作用域和执行策略。
6. [Session](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/session/README.zh.md)：理解事件日志、模型上下文投影和持久化。
7. [工具执行流水线](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/tool-execution-pipeline.zh.md)：理解前置策略、审批、执行、后置处理和结果记录。
8. [Subagent](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/subagent/README.zh.md)：理解进程内、进程外子 Agent 的可替换 Provider。
