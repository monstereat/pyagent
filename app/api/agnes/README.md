# 从 Swagger 学 Agnes Harness

**先学会分辨三种暂停。** 等你决定能不能写，用 `approve`。执行失败、原因已解决，用 `resume`。写操作可能已发生、结果却没记下来，先核实事实，再用 `reconcile`。这个 Python Demo 用一份销售报告演示可恢复工作流。

## 第一遍只看审批后为什么不用重写草稿

写报告像填一张进度表。每做完一步，就把结果和下一步的编号一起保存。你点同意后，程序翻到第 2 步，直接拿出之前的草稿。

```text
第 0 步  查销售数据，留下证据
第 1 步  请模型根据证据写草稿，保存草稿
第 2 步  没有决定就等，同意才保存文件，拒绝就结束
第 3 步  检查有没有发布记录
```

先看 [AgnesWorkflowLoop.step](runtime.py)，再看同文件的 `_publish`。第一次进入时它记下待审稿，第二次进入时它用原稿继续。数据库怎么存、异常怎么核实，可以第二遍再看。

## 开始前

按[项目 README](../../../README.md) 准备环境，在项目根目录启动服务。

```bash
uvicorn app.main:app --host 127.0.0.1 --port 6660 --reload --reload-dir app
```

打开 [Swagger UI](http://127.0.0.1:6660/docs)，展开「Agnes Harness 学习 Demo」。下文省略统一前缀 `/api/v1/agnes`。点 **Try it out**，把路径参数填在 Parameters 里，JSON 填在 Request body 里，再点 **Execute**。

`/run` 的起草阶段会调用 DeepSeek，需要配置 `DEEPSEEK_API_KEY`。从起草阶段恢复也可能产生模型用量。销售数据是本地样例，`publish_report` 只写本地文件。审批没有身份认证，仅在本机学习。

| 顺序 | 接口 | 使用时机 |
|---|---|---|
| 1 | `POST /run` | 新建任务，生成待审草稿 |
| 2 | `GET /runs/{run_id}` | 随时检查进度与事件 |
| 3 | `POST /runs/{run_id}/approve` | `waiting_approval` 时批准或拒绝 |
| 4 | `POST /runs/{run_id}/resume` | 检查恢复条件，或从可恢复的失败继续 |
| 5 | `POST /runs/{run_id}/reconcile` | 发布结果为 `unknown`，人工查清之后 |

**第一遍跑 1 → 2 → 3 → 2 即可。** 后两个接口属于异常分支。想亲眼看一次保护机制，可以在第 3 步前先试第 4 步，预期返回 409。

## 1. POST /run · 写一份销售报告，哪些步骤由程序决定，哪步交给 AI？

```json
{
  "query": "分析示例店铺本周销售额下降的原因。请把事实、推测和待验证事项分开，生成待审核报告。"
}
```

记下顶层 `run_id` 为 R。后面所有路径参数都填 R。正常情况下 `status` 是 `waiting_approval`，在同一个响应中按顺序找下面三个字段。

| 字段 | 如何判断 |
|---|---|
| `state.data.evidence` | 样例销售额从 100000 降至 82000，降幅 18% |
| `state.data.draft` | 模型写出的草稿，核对有没有把库存和转化率的变化直接当成确定原因 |
| `state.pending_tool_call` | `name` 为 `publish_report`，`args.content` 是准备写入的正文，`invocation_id` 标识这一次发布 |

**跟源码。** 从 [demo.py](demo.py) 的 `get_host` 进入 [runtime.py](runtime.py)。`AgnesHost` 装配工具、工作流和审批服务，`AgnesCore.start` 创建任务，`AgnesWorkflowLoop.step` 根据 `state.index` 选下一步。只有起草阶段用模型，执行顺序由代码决定。

```text
index 0  取证据 → 1  起草 → 2  准备发布，等待审批
                            ├─ 拒绝 → cancelled
                            ├─ 结果未知 → waiting_reconciliation
                            └─ 写入成功 → 3  提请结束 → Core 验收
```

## 2. GET /runs/{run_id} · 服务重新打开后，怎么知道报告写到哪一步了？

填 R，无请求体。`state.index` 为 2 表示下一步是处理发布。此时前两步已经做完，草稿可直接从检查点取回。

**看结果。** 在 `events` 中依次找 `tool_call_prepared`、`tool_approval_required`、`run_parked`。记下发布的 `invocation_id`，后面用它区分读数据和写报告的事件。`integrity_ok` 表示事件哈希链校验结果，无法证明文件现在仍在磁盘。

**跟源码。** [store.py](store.py) 的 `RunStore.get_run` 按顺序读取事件，取最后一条带 `payload.state` 的记录作为当前进度。Checkpoint 就是这份能接着执行的快照，事件日志还保留了到达这里的过程。SQLite 文件位于 `.tmp/agnes-demo/runtime.sqlite3`。

## 3. POST /runs/{run_id}/approve · 点同意后，程序怎么确保写的是刚才那份草稿？

确认草稿内容和发布调用后，填 R，选择一次授权。

```json
{
  "approve": true,
  "grant": "allowed-once"
}
```

**看结果。** 正常返回 `completed`，`state.index` 为 3，`state.pending_tool_call` 已清空。按 `state.data.published.path` 打开 `.tmp/agnes-demo/reports/{run_id}.md`。再 GET，对照发布调用的 `approval_decided → effect_intent → effect_settled`，最后应有 `run_completed`。无需再点 `resume`。

**拒绝实验。** 另起一个 Run 会再次调用模型。使用新的 R 提交下面的请求，预期 `cancelled`，本次没有发布文件。对已结束的 Run 重复审批会返回 409。

```json
{
  "approve": false
}
```

**跟源码。** [tools.py](tools.py) 的 `ToolRuntimeExecution.dispatch` 检查针对该 `invocation_id` 的授权，消耗一次性决定，先记执行意图，再调用写文件函数。已有 `settled` 结果时复用结果。`allowed-session` 和 `allowed-permanent` 也按调用 ID 查询，另校验工具定义摘要，不能当作跨 Run 的通行证。

回到 `AgnesCore.advance`，Loop 返回 `turn-ended` 后，`default_verifier` 还会检查 `data.published` 是否有值，才决定 `completed` 或 `blocked`。这个检查不会重新打开文件。

## 4. POST /runs/{run_id}/resume · 写草稿时出错了，怎么从这一步继续？

填 R，无请求体。先 GET 确认顶层 `status`。不要对仍在执行中的任务并发点恢复。

| 当前情况 | 预期结果 |
|---|---|
| `waiting_approval`，还没有决定 | 409。恢复不会授权写入，回第 3 步 |
| `failed`，`state.index` 为 1 | 查看 `run_failed` 的 `payload.error`，解决起草失败的原因后再恢复。成功会回到待审批，沿用原证据和 R |
| `waiting_reconciliation`，结果仍未知 | 仍然等待人工核对，不会主动重写 |
| `completed`、`cancelled` 或 `blocked` | 409。这些状态不能继续 |

HTTP 200 也可能带 `status: failed`。若启动时就返回 503 且没有 R，先检查服务配置，解决后重新发起任务。路径中的 R 找不到时返回 404。

## 5. POST /runs/{run_id}/reconcile · 文件可能已经写好了，程序报错后还要再写一次吗？

只在 `waiting_reconciliation` 且发布调用出现 `effect_unknown` 时使用。正常成功路径不会经过这里，Swagger 也没有模拟故障的开关。可以在已完成的 Run 上检查 409，无需破坏文件来制造故障。

**为什么要核对？** 文件可能已经写好，记录结果时却出了错。先用 R 找到报告，核对内容和这次调用是否一致。证据不足就保留等待状态。

确认已经写入时提交下面的请求。系统补记结果，`state.data.published.reconciled` 为 `true`，再进入结束检查，不会重新写文件。这条路径可能没有 `published.path`。

```json
{
  "happened": true
}
```

只有确认没有发生才提交下面的请求。当前实现会取消任务，不会重试发布。

```json
{
  "happened": false
}
```

**跟源码。** 对照 `AgnesCore.approve`、`resume` 和 `reconcile`。前者记录决定，第二个读取已有状态继续，第三个记录已核实的结果。三者都围绕同一个 R 工作。

## 学到哪里算掌握

能解释「已经批准、工具已经执行、结果已经记账」为什么可能发生在三个不同时间，就抓住了这个 Demo 的核心。再对照 [DeepSeek Harness](../deepseek_harness/README.md) 拒绝写入后仍能完成对话的例子，想想这两个系统各自在验收什么。

**实现边界。** 当前只有一条固定工作流。代码记录了 codec 并注册 checkpoint 模式，恢复路径没有完整格式迁移和模式切换。账本校验随查询报告结果，没有生产级并发租约、跨系统事务、独立子 Agent 或多客户端调度。不要把本地报告实验当作真实外部操作的防重复保证。

## 延伸阅读 · 上游源码

1. [架构：从请求到可恢复执行](https://github.com/AgnesAI-Labs/agnes-harness/blob/main/docs/develop/architecture.zh-CN.md)：先理解 Client、Daemon、Host、Core 的职责。
2. [Loop 合同](https://github.com/AgnesAI-Labs/agnes-harness/blob/main/packages/extension-api/src/loop.ts)：理解 Loop 如何被 Core 调度。
3. [默认 Loop](https://github.com/AgnesAI-Labs/agnes-harness/blob/main/packages/loop-default/src/index.ts)：看默认循环如何通过 Core 端口推进阶段。
4. [Workflow Loop](https://github.com/AgnesAI-Labs/agnes-harness/blob/main/packages/plugin-runtime/src/workflow/index.ts)：看业务阶段如何被封装成可恢复 Loop。
5. [Workflow Driver](https://github.com/AgnesAI-Labs/agnes-harness/blob/main/packages/plugin-runtime/src/workflow/driver.ts)：看 Checkpoint、审批、恢复如何协作。
6. [Tool Runtime 合同](https://github.com/AgnesAI-Labs/agnes-harness/blob/main/packages/extension-api/src/tool-runtime.ts)：理解 Loop 与工具执行之间的边界。
7. [Core 工具执行](https://github.com/AgnesAI-Labs/agnes-harness/blob/main/packages/core/src/execution/turn/tools.ts)：看授权、审批和工具结果如何由 Core 控制。
8. [持久化账本](https://github.com/AgnesAI-Labs/agnes-harness/blob/main/packages/core-ledger/src/log/session-log.ts)：理解事件记录和持久化事实。
