# 从一份销售周报学 DeepSeek Harness

> 老板说：“本周销售额怎么降了？帮我写份报告，保存前先让我看一眼。”

你会先看到一份草稿。点同意，电脑上多出一个 Markdown 文件。点拒绝，报告就不会保存。

这里有个容易看错的地方。**同意和拒绝，最后都可能显示 `completed`。** 那怎么知道报告到底存没存？跑完前三步，你就能自己判断。

## 打开 Swagger

服务已启动的话，直接打开 [Swagger](http://127.0.0.1:6660/docs)，展开 **DeepSeek Harness 学习 Demo**。第一次练习先找 `POST /run`。如果正在对照 DSH 源码，直接看[第 7 节](#dsh-api)。

### 还没启动服务？

先按 [项目说明](../../../README.md) 准备依赖，再到项目根目录执行下面的命令。

```bash
uvicorn app.main:app --host 127.0.0.1 --port 6660 --reload --reload-dir app
```

保持终端打开，进入 [Swagger](http://127.0.0.1:6660/docs) 开始练习。

### 如何操作

这 9 个接口都在本机运行，不用 API Key，不消耗模型额度。代码里的 `FakeLLM` 是一段扮演 AI 的 Python 程序。它按写好的步骤查数据、写报告、解释结果，方便你每次都能看到相同的过程。

每次点 **Try it out**，有请求框就把原来的内容整段换成示例，再点 **Execute**。返回结果在 **Response body**。下面的路径省略了共同的开头 `/api/v1/deepseek-harness`

## 1. 先让它写报告，看看为什么停下来了

打开 **POST `/run`**，提交老板的要求。

```json
{
  "query": "分析本周销售额下降的原因，并生成一份报告。"
}
```

先看这几个字段。下面是节选，草稿只展示开头。

```json
{
  "session_id": "32b486ae44ea48698ba28f7c77d98651",
  "status": "waiting_approval",
  "reply": "",
  "pending_approval": {
    "name": "write_report",
    "args": {
      "content": "# 本周销售分析..."
    }
  }
}
```

**先复制你自己返回的 `session_id`。** 这是这份报告的任务编号。后面看到 Swagger 的 `session_id` 输入框，就把它粘进去，不带引号。现在不用记其他编号。

`reply` 还是空的，因为程序正等你决定。展开 `pending_approval → args → content`，就能读到草稿。里面应该提到本周销售额 9.2 万元，环比下降 18%。

**为什么能查数据，却不能直接保存？** 程序给两个工具定了不同的规矩。

| 模型想做的事 | 程序怎么处理 |
| --- | --- |
| 调用 `read_sales_data` 查销售额 | 直接把示例数据给模型 |
| 调用 `write_report` 存报告 | 先把准备写入的正文给你看，等你同意 |

这一步学的是**谁有权决定工具能不能执行**。模型可以提出写文件的要求，程序在真正写入之前还有机会拦住它。

## 2. 先别点同意，查查程序记住了什么

打开 **GET `/runs/{session_id}`**，填刚才的任务编号。这里不用写 JSON。

在返回结果里搜 `pending_tool_calls`。里面应该只有一件没做完的事，叫 `write_report`。读销售数据的任务已经有结果了，所以这里找不到它。

再搜 `step/paused`。你会在 `events` 里找到它，在 `messages` 里找不到。为什么要留两份不同的记录？

| 你想知道什么 | 去哪里看 |
| --- | --- |
| 程序什么时候查了数据，又为什么停下来？ | `events` 记下整个过程。按 `seq` 从小到大看，就能还原先后顺序 |
| 模型写报告时拿到了哪些资料？ | `messages` 里能看到用户的问题、模型的要求和工具查到的销售数据 |
| 还欠模型哪个结果？ | `pending_tool_calls` 列出已经提出、还没收到答复的操作 |

这一步学的是**程序怎么知道下次从哪里继续**。每次工具请求都有自己的编号，工具交回结果时会带上同一个编号。程序重新打开记录，把已有结果的请求划掉，剩下的就是待办。这个配对过程由程序完成，你只要提供任务编号。

## 3. 分别试一次同意和拒绝

### 先试同意

打开 **POST `/runs/{session_id}/approval`**。上面的输入框填第 1 步的任务编号，下面的请求框只需要填同意保存。

```json
{
  "approve": true
}
```

默认只批准这一次写入。执行后看 `reply`，里面会告诉你报告存在哪儿。你也可以打开项目里的 `.tmp/deepseek-harness-demo/reports/`，找到对应的 `.md` 文件。

想从程序记录里确认，去 `events` 找类型为 `tool/result`、工具名为 `write_report` 的那条记录。注意别看成前面查销售数据的结果。

### 再试拒绝

回到第 1 步，重新执行一次 `POST /run`，拿到**新的任务编号**。把审批接口里的旧编号换掉，再提交：

```json
{
  "approve": false
}
```

对照两次审批的结果。

| 看哪里 | 同意并成功写入 | 拒绝 |
| --- | --- | --- |
| 最外面的 `status` | `completed` | `completed` |
| 写报告那条记录的 `data.status` | `completed` | `rejected` |
| 写报告那条记录的 `data.value.path` | 有新文件的路径 | 没有这个字段 |

**最外面的状态回答“这次对话结束了吗”，工具的状态回答“文件写成了吗”。** 你拒绝以后，程序也会把“用户拒绝写入”告诉模型。模型解释完原因，这次对话就可以结束了。第一次批准保存的文件仍然在，第二次没有新建文件。

再查第 2 步的 GET 接口。两次任务的 `pending_tool_calls` 都应该是空列表。拒绝也是一个明确的答复，不需要模型继续等下去。

## 4. 老板补了一句话，程序什么时候能收到？

打开 **POST `/runs/{session_id}/steer`**，先用一份已经审批完的报告练习。

```json
{
  "content": "先别建议降价，告诉我还缺哪些数据。"
}
```

在 `events` 里搜“先别建议降价”。你应该能找到一条 `user/message`，其中 `data.kind` 是 `steer`。

**为什么最后的回答可能和刚才一样？** 这份 Demo 的模拟模型只检查销售数据和写入结果，不会根据新要求重写分析。这个接口让你观察的是**新消息什么时候进入对话**。

想看排队的效果，可以再开一份新报告，趁它还在等审批就发这句话。先看这句话有没有出现在 `events` 里，再完成审批，重新查记录。程序优先处理还没做完的工具请求，之后才取出新消息。

这个练习请在同一次服务运行期间完成。排队中的消息放在内存里，服务重启就会丢失。`steer` 也不会打断正在生成的模型回答。

## 5. 看看插件，找出是谁拦住了写文件

打开 **GET `/plugins`**，直接点 **Execute**，不用填任务编号。

假设老板明天改了要求：“以后保存周报前，还要检查有没有写明统计日期。”你会改模型，还是在写文件之前加一道检查？

先在返回结果的 `plugins` 和 `services` 里找下面这些名字。插件负责安装功能，其他代码通过服务名使用这些功能。

| 插件 | 提供的服务 | 刚才用在哪里 |
| --- | --- | --- |
| `fake-llm-provider` | `llm` | 根据已有资料，决定先查数据还是申请保存 |
| `session-jsonl` | `sessions` | 按任务编号找回上次的记录 |
| `one-shot-approval` | `approval` | 记住你同意了哪一次写入 |

回到检查日期的例子。可以参考现有审批插件，把日期检查加在工具准备执行时。这样，无论报告是谁写的，只要它通过这个工具保存，程序都有机会检查。**这就是把审批做成插件的用处。** 日期检查只是思考题，当前代码没有这条规则。

还有一个小实验。在 [buildRuntime](runtime.py#L612) 里，`AgentLoopPlugin` 写在列表第一位，为什么返回的 `agent-loop-driver` 却排在最后？因为它依赖模型、工具等服务。[安装插件的代码](context.py#L145) 会先跳过暂时缺东西的插件，等其他插件准备好以后再回来装它。

---

## 6. 老板追问“库存不足，到底还剩几件？”

打开 **POST `/team/run`**。这是独立的小实验，每次都从头开始，不用填之前的任务编号。它只返回简报，不会保存正式报告。

### 先让销售一个人回答

```json
{"profile": "sales", "monitor": false}
```

看 `report`。销售能告诉你本周卖了 9.2 万元，也知道商品 B 库存不足，但没有具体余量。

### 叫库存助手一起来，再试一次越权查询

```json
{"profile": "team", "monitor": false, "try_inventory_as_sales": true}
```

这次报告末尾会多一句“库存明细：商品 B 还剩 3 件。”看看是谁查出来的。

| 返回字段 | 你会发现什么 |
| --- | --- |
| `children` | 两个助手各有一份对话记录。销售只能用 `read_sales_data`，库存只能用 `read_inventory` |
| `permission_check.status` | 销售也试着调用了查库存的工具，得到 `denied`。知道名字也没用，程序在执行前还会查权限 |
| `report` | 主任务把两位助手各自交回的那句话放到一起 |

这就是本例里的**独立作用域**。程序靠每个助手的 `scope` 编号查它能用哪些工具。两位助手共用工具服务，各自跑自己的 `ReactLoopAgent`，主任务用 Python 安排分工。

### 再加一个插件，看看查资料用了多久

```json
{"profile": "team", "monitor": true, "try_inventory_as_sales": true}
```

对比上一次的结果。报告内容没变，`plugins` 里多了 `tool-timer`，`timings` 里有两条耗时，单位是毫秒。销售越权的那一次在执行前就被拒绝了，所以没有第三条。

读 [team.py](team.py) 时，先看 `runTeam`，再看文件末尾的两份清单。

- **Bundle** 把经常一起安装的插件放在一组。比如 `base` 里有工具，也有负责审批和检查写入目录的插件。
- **Profile** 决定这次用哪几组。`sales` 只选基础组，`team` 多选一组库存工具。两种配置都可以单独打开计时。
- **自定义插件** 看 `TimingPlugin` 里的 `await next_(request)`。前面记下开始时间，中间让原来的工具去查，回来后再算耗时。原来的销售查询函数一行都不用改。

想确认两位助手的对话确实分开，可以在 `.tmp/deepseek-harness-demo/team-sessions/` 里按各自的 `scope` 找日志。这里用本地模拟模型和固定分工演示，权限限制针对工具调用，没有隔离操作系统进程。

<a id="dsh-api"></a>

## 7. 对照 DSH 客户端，自己开会话、提问、查记录

前面的 `/run` 一次帮你做完了“开会话”和“发问题”。现在把这两步分开，看看同一份销售报告是怎样一步步出现在聊天记录里的。

DSH 客户端通过 [Session Remote](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/api/session-controller/src/index.ts) 调用方法。本地用同名的 FastAPI 接口来练习，网址仍带 `/api/v1/deepseek-harness` 前缀。下面按[原版参数](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/api/session-controller/src/types.ts)只演示文字消息和普通会话。

### 第一步，POST `/session.create`

请求框填 `{}`。复制返回的 `sessionId`，这是刚开好的空会话。此时模型还没收到任何问题。

### 第二步，POST `/session.prompt`

```json
{
  "sessionId": "粘贴第一步返回的编号",
  "requestId": "report-1",
  "mode": "queue",
  "content": [{"type": "text", "text": "帮我写一份销售周报。"}]
}
```

看到 `{"accepted": true}`，表示程序收到了这句话。它没有告诉你报告是否写成。想再发一句“请补充库存情况”，保留 `sessionId`，把 `requestId` 改成 `report-2`，把 `mode` 改成 `steer`，再改正文。重用旧的请求编号会被当成同一次发送。

### 第三步，POST `/session.page`

```json
{
  "address": {"kind": "session", "sessionId": "粘贴第一步返回的编号"}
}
```

在 `records` 里找 `approval/requested`。看到它就说明写文件还在等你。把同一个编号填到第 3 节的 `/runs/{session_id}/approval` 路径里，提交 `{"approve": true}`。再查一次 `session.page`，看 `write_report` 的 `tool/result`。之前排队的追加要求也会进入记录。

### 对照源码时先搜哪些名字？

| 你想找的步骤 | 本地代码 | DSH 源码 |
| --- | --- | --- |
| 谁负责新建任务 | [AgentRegistry.create](runtime.py) | [AgentRegistry](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/agent/src/index.ts) |
| 谁决定先用工具还是先问模型 | [ReactLoopAgent.turn 和 step](runtime.py) | [ReactLoopAgent](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/agent-loop/src/agent.ts) |
| 怎么从日志里挑出模型能读的消息 | [Session.deriveMessages](session.py) | [Session](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/session/src/session.ts) |

教学版没有接入 DSH 的远程通信协议。这里用模拟模型同步推进到暂停或结束，一次返回全部本地事件。排队中的消息仍在内存里。`/approval`、`/plugins`、`/team/run` 等属于本地练习，不能拿这些网址直接调用官方服务。

## 想读源码，先跟一次写文件的请求

第一遍只追一个问题。**从模型说“帮我保存”到电脑上真的出现文件，中间经过了谁？**

1. [FakeLLM.complete](runtime.py#L38) 把草稿放进 `write_report` 请求，交给程序。此时还没有文件。
2. [ReactLoopAgent.turn](runtime.py#L233) 发现有工具请求没做完，就让 [ToolRuntime.execute](tools.py#L169) 处理。
3. [approvalGate](runtime.py#L519) 检查这次写入有没有得到许可。没拿到，就把草稿和等待原因交回 Swagger。
4. [AgentRegistry.approve](runtime.py#L390) 收到你的选择。同意就记下许可，再让程序处理原请求。拒绝就直接记下拒绝结果。
5. 只有检查通过，才会走到 [writeReport](runtime.py#L502)。这里才真正把文字写进本地文件。

### 为什么工具代码不用知道有哪些审批规则？

工具准备执行时，程序会发出一个名叫 `tools/pre-execute` 的通知。[审批插件](runtime.py#L514) 事先登记过，收到这个通知就来检查。它可以让请求继续，也可以提前返回“需要审批”。这种允许中途叫停的处理方式，在 [events.py](events.py#L105) 里叫 `waterfall`。

和第 2 步对照一下。会话里的 `events` 帮你**事后回看**发生了什么。这里的通知让插件能在事情发生前**参与决定**接下来做什么。

另一个例子是新建任务时的 `agent/created`。插件用 `onSerial` 报名，程序就要用 `await events.serial(...)` 依次通知它们。普通的 `emit` 只通知另一组监听器，即使事件同名也收不到。

## 练习卡住了怎么办？

| 现象 | 先检查这里 |
| --- | --- |
| 查任务返回 404 | 路径里要填 `/run` 返回的 `session_id`，别填工具的 `id` |
| 审批返回 409 | 这次任务可能已经审批过。重新调用 `/run`，用新编号再试 |
| 看到 `completed` 却找不到报告 | 找 `write_report` 的 `tool/result`，看是成功、拒绝还是写入失败 |
| 想看原始记录 | 到项目的 `.tmp/deepseek-harness-demo/sessions/`，按任务编号找 `.jsonl` 文件 |

本机练习没有登录鉴权。批准后会真的写文件，目录检查也没有提供进程隔离。请只在本机使用。

## DeepSeek Harness 官方源码

1. [总体架构](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/architecture.zh.md)：理解插件树、Profile、Bundle、Agent Loop 和 Session。
2. [Cordis 入门](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/cordis-primer.zh.md)：理解 Plugin、Context、inject、Event 和 effect。
3. [Agent 接口](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/agent/README.zh.md)：理解 Agent Registry 和 Agent Handle。
4. [ReactLoopAgent](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/agent-loop/README.zh.md)：理解模型请求、工具调用和轮次推进。
5. [工具注册表](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/tools/README.zh.md)：理解工具声明、作用域和执行策略。
6. [Session](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/session/README.zh.md)：理解事件日志、模型上下文投影和持久化。
7. [工具执行流水线](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/tool-execution-pipeline.zh.md)：理解前置策略、审批、执行、后置处理和结果记录。
8. [Subagent](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/subagent/README.zh.md)：理解进程内、进程外子 Agent 的可替换 Provider。
