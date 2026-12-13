# 从 Swagger 学 DeepAgents

**已经学完基础接口？** 先试[权限实验](#5-谁能改周报)，再跑[综合周报](#6-从销售数字到一份批准保存的周报)。想看后台任务和缓存，接着看第 7、8 节。这四组新实验用默认参数就能在本地跑，不需要 API Key。

**第一遍只跑四组实验**。先用 `/run` 看模型怎样调用工具，再对照两种压缩，接着用审批和 Store 区分执行状态与共享资料，最后用 Rubric 看 Agent 如何自我修订。每跑完一组，再去读对应函数。

这是参考 DeepAgents 0.7.44 做的本地教学实现。模型和工具的循环由 LangChain／LangGraph 驱动，文件工具、委派、压缩和验收等逻辑可以在本目录里直接读到。本目录不依赖官方 `deepagents` 包。

## 打开 Swagger

在项目根目录按[项目 README](../../../README.md) 安装依赖并启动服务。

```bash
uvicorn app.main:app --host 127.0.0.1 --port 6660 --reload --reload-dir app
```

打开 [Swagger UI](http://127.0.0.1:6660/docs)，展开「DeepAgents 学习 Demo」，点 **Try it out → Execute**。所有短路径都加上前缀 `/api/v1/deepagents`。除标明 GET 外均为 POST。有请求体的实验直接复制 JSON，标明「无请求体」的接口直接执行。

模型实验需要配置 `DEEPSEEK_API_KEY`，执行会调用模型。想先确认服务可用，可以点 `/local-execute/run`。它没有请求体，不走模型，也不需要 Docker。

## 1. 跑一遍主 Agent 的工作过程

### `/run` · AI 怎么把一个大问题拆成几件小事？

模型负责决定下一步做什么，程序负责执行工具，再把结果交还给模型。下面用一份笔记追踪这个过程。

```json
{
  "query": "先调用 write_todos 列出步骤。用 task 委派 concept-researcher 解释规划的作用。用 write_file 将子 Agent 结论写入 /notes/summary.md，再用 read_file 读回。更新待办，最后简短总结。"
}
```

**怎么看结果**。先看 `tool_calls` 有没有 `write_todos → task → write_file → read_file`。展开每项的 `args` 和 `result`，确认选了哪个子 Agent、写了哪个路径、是否读回了内容。再看 `todos` 有无更新，以及 `files` 是否列出 `/notes/summary.md`。

返回 200 之后仍要检查字段。工具由模型选择，回复里声称「已保存」不能证明文件真的生成了。

**跟着源码走**。从 [demo.py](demo.py) 的 `run_demo → build_agent` 开始，找到 `TodoListMiddleware` 和子 Agent 配置。再看 [harness.py](harness.py) 的 `_task_tool` 如何把委派描述交给子图，以及 [backends.py](backends.py) 的 `write_file → save` 如何用 `Command(update=...)` 同时交回文件变化和工具结果。父子图共享文件和声明的业务字段，各自的对话历史分开。

**自测**。关掉响应里的 `reply`，只看轨迹，能不能说清哪一步由主 Agent 决定、哪一步由子 Agent 完成，以及文件写到了哪里？

## 2. 对照自动摘要与主动压缩

### `/summarization/run` · 聊天太长时，程序怎么自动给模型腾出空间？

无请求体。先想想，如果把旧记录直接删掉，之后要核对原话怎么办？接口预置长对话，中间件在模型调用前估算消息长度，达到 300 token 的教学阈值时自动压缩。

**怎么看结果**。检查 `history_files` 是否出现 `/conversation_history/` 下的路径。接口找不到归档会返回 500。再看 `raw_message_count`，它统计完整日志，压缩只改变发送给模型的消息视图。

### `/compact/run` · AI 能不能自己提出整理聊天记录？

这次请模型主动调用工具。假设自动压缩要等到 300 个 token，模型在 150 个 token 时就能提出有效请求，但程序仍会检查有没有可安全移走的旧消息。

```json
{
  "teaching_threshold": true
}
```

**怎么看结果**。`tool_calls` 出现 `compact_conversation` 表示模型提出了压缩。再看 `history_files` 确认是否产生归档。把 `teaching_threshold` 改成 `false` 再跑一次，内置短历史通常达不到默认门槛，可能出现有工具调用却没有归档的结果。

**跟着源码走**。先看 [quality.py](quality.py) 的 `_run_history` 如何构造两种实验，再看 [compaction.py](compaction.py) 的 `before_model` 与 `compact_conversation` 各从哪里进入共同的 `_compact`。最后看 `wrap_model_call` 如何发出「摘要 + 近期消息」。默认自动阈值按模型输入窗口的 85% 计算，窗口未知时回退到 170,000 token。主动资格约从自动阈值的一半开始。

**自测**。为什么 `raw_message_count` 没减少，也可能真的压缩了模型输入？

## 3. 分清执行断点和共享资料

### `/advanced/start` · AI 写笔记前，程序怎么停下来等你同意？

这里要看的是写文件之前的那一刻。模型已经选好路径和正文，程序要先保存进度并等待你的决定。每次想重新对照文件状态时，换一个没用过的文件名。

```json
{
  "query": "用 write_file 把“等待人工确认”写入 /notes/swagger-approval-01.md。批准后给出结构化结论。"
}
```

### `/advanced/resume` · 点了同意或拒绝后，AI 怎么接着刚才的任务做？

第二次请求不需要重发正文。`thread_id` 能找到上次暂停时保存的工具参数。看到 `status: approval_required` 后，复制响应中的 `thread_id`，再发给 `/advanced/resume`。

```json
{
  "thread_id": "替换成上一步返回的 thread_id",
  "approve": true
}
```

**怎么看结果**。暂停时看 `interrupt` 里是否记录了待执行操作。恢复后看 `status` 和 `output.summary`、`output.concepts`，再到 `.tmp/deepagents-demo/files/notes/` 看文件是否存在。可换文件名发起第二次审批，改传 `approve: false`，核对拒绝后没有写文件。没有待审批操作的线程调用恢复接口会返回 409。

**跟着源码走**。[advanced.py](advanced.py) 的 `_note_write` 决定哪些笔记写入要暂停，`resume` 用原线程提交决定，图从 SQLite 检查点继续。`LearningContext` 在每次模型调用前加入技能索引和当前记忆。笔记与记忆在 `files/`，断点在 `.tmp/deepagents-demo/learning-checkpoints.sqlite`。

**怎么读 [explain-design 技能文件](assets/skills/explain-design/SKILL.md)**

两条 `---` 之间是技能索引的来源。`name` 给技能取名，`description` 告诉模型什么时候值得读它。下面的正文才是具体做法。比如解释审批时，先说谁决定暂停，再追踪 `thread_id` 怎样找回待办，最后说出保存进度需要额外存储这个代价。

注意 `allowed-tools` 下列出的 `read_file` 和 `grep`。当前 `LearningContext` 只筛选以指定字段名开头的行，没有解析下面缩进的列表，也没有据此限制工具权限。要看写入怎么被拦住，沿 `_note_write` 和 `HumanInTheLoopMiddleware` 读。

### `/store/run` · 换一段新对话，AI 怎么读到之前的笔记？

两个会话互相看不到对方的聊天记录，但它们能按相同路径查同一份资料。在同一个服务进程内依次发送两次请求。重做时可以换一个只有你知道的新标记。

```json
{
  "thread_id": "swagger-writer",
  "query": "调用 write_file，把标记 SWAGGER-7F3A 写入 /memory/notes.md。"
}
```

```json
{
  "thread_id": "swagger-reader",
  "query": "调用 read_file 读取 /memory/notes.md，只返回文件里保存的标记。"
}
```

**怎么看结果**。第二条请求没有提供标记。它的 `reply` 如果准确给出第一个请求保存的标记，就观察到了跨线程资料共享。这里返回 `thread_id` 和 `reply`，可以用标记对照读写结果。

**跟着源码走**。[patterns.py](patterns.py) 的 `_store_backend` 固定使用同一个命名空间，[backends.py](backends.py) 的 `StoreBackend` 通过 `runtime.store` 读写。这个示例的 Store 在内存里，重启后会清空。

**自测**。为什么审批必须传回原来的线程 ID，Store 实验反而要换一个 ID？

## 4. 让 AI 按清单检查自己的答案

### `/rubric/run` · AI 漏答了一项，谁来发现并让它重写？

比如第一版讲了分工，却忘了举写文件的例子。程序会用同一个模型另开一次检查，把漏掉的要求告诉原来的回答者，让它补写。最多检查 3 次。

```json
{
  "query": "用中文说明 DeepAgents 怎样完成一个需要分工的任务。",
  "rubric": "必须说明主 Agent、子 Agent 和文件工具各自负责什么，并举一个把中间结论写入 /notes/summary.md 的例子。"
}
```

**怎么看结果**。先看 `evaluations` 的每一轮 `result`、`explanation` 和 `criteria`，再看最终 `reply`。第一轮就通过时，通常只有一条 `satisfied`。中间出现 `needs_revision` 才会进入下一版，第三轮仍未达标会返回 `max_iterations_reached`。

**跟着源码走**。[quality.py](quality.py) 的 `RubricReview.after_agent` 在主 Agent 停下时调用另一个专门检查答案的 Agent。需要修订时，把反馈加到消息里，再用 `jump_to: model` 继续执行。

**自测**。假如最终响应里有内容，但状态是 `max_iterations_reached`，你会怎么判断该不该使用这份结果？

## 基础跑通后，再选这五条

| Swagger 路径            | 怎么执行   | 重点观察                                                                                                                                  |
| --------------------- | ------ | ------------------------------------------------------------------------------------------------------------------------------------- |
| `/profile/run`        | 无请求体   | `profile.base_system_prompt`、`excluded_tools` 和 `tool_description_overrides` 如何配置当前 Agent。读 [quality.py](quality.py) 的 `run_profile`。 |
| `/state/run`          | 无请求体   | 模型调用 `state-researcher` 后，父图返回的 `research_note`。读 [patterns.py](patterns.py) 的 `LearningState` 和研究子图。                                 |
| `/local-execute/run`  | 无请求体   | 固定宿主机命令的 `exit_code`、`output` 和 `warning`。                                                                                            |
| `/sandbox/run`        | 请求体见下文 | Docker 隔离命令的退出码和输出。要求 Docker 可用且本机已有 `postgres:16-alpine` 镜像。                                                                         |
| `/async-subagent/run` | 请求体见下文 | `submissions` 里的远端 `thread_id` 和 `run_id` 说明任务已提交。需要已部署的 LangGraph 图。                                                                 |

### `/profile/run` · 同一个模型，怎么让它只看到指定的工具？

无请求体。对比 `profile.base_system_prompt` 和 `tool_description_overrides`。前者要求模型用简洁中文回答，后者告诉模型知识卡能查什么。再看 [harness.py](harness.py) 的 `visible`，这里才真正把 `glob` 从工具列表里去掉。

### `/state/run` · 子任务做完后，主程序怎么直接拿到研究结果？

无请求体。假设页面要把研究结论单独放进一个文本框。看 [patterns.py](patterns.py) 的 `_research`，它把同一句固定示例写进两处。

| 写到哪里 | 后面谁来读 |
|---|---|
| `messages` | 主模型读完后可以换自己的话总结，最后成为 `reply` |
| `research_note` | [harness.py](harness.py) 的 `project` 把变化带回主任务，接口直接取这个字段给页面 |

检查 `research_note` 有没有值。主模型没调用研究助手时，这里可能是 `null`。子任务返回固定文字，演示的是传数据的过程。

### `/local-execute/run` · 程序直接在你的电脑上运行命令，会发生什么？

无请求体。[extra.py](extra.py) 的 `run_local_execute` 只在运行服务的电脑上执行固定的 `printf`。看到 `output` 里的 `local-execute-ok` 后，再看下面的容器实验，比较两处 `subprocess.run` 的第一个参数。

### `/sandbox/run` · 怎样让命令只在临时 Docker 容器里运行？

下面把命令交给 Docker。容器没有挂载项目目录，运行结束就移除。即使两次都打印成功，命令能访问的文件范围也不同。

```json
{
  "command": "printf 'sandbox-ok\\n'"
}
```

看 `result` 是否包含 `exit_code=0` 和 `sandbox-ok`。对照 [extra.py](extra.py) 的 `sandbox_execute` 与 `run_local_execute`，看两条命令分别在哪里执行。

### `/async-subagent/run` · 任务交给远端后，主 AI 为什么不用等它做完？

前面的 `task` 要等子任务交回结论，这里只等远程服务确认收到任务。配置好 `DEEPAGENTS_ASYNC_GRAPH_ID` 与 `DEEPAGENTS_ASYNC_URL` 后执行。缺少配置时接口返回 503。

```json
{
  "query": "请用 start_async_task 提交任务：用三句话解释工作流与 Agent 的区别。"
}
```

看 `submissions`。复制其中的 `task_id`，用第 7 节的 GET 接口查进度。[extra.py](extra.py) 把 [background.py](background.py) 的五个管理工具交给主模型，模型只能管理这次对话里提交的任务。

## 5. 谁能改周报？

假设产品里只有一个「保存」按钮。编辑草稿应该立刻成功，发正式稿要负责人同意，私人资料连申请入口都不该有。程序在哪里分清这三种情况？

打开 **GET `/permissions/rules`** 看规则顺序。然后在 **POST `/permissions/run`** 里把整个请求体换成下面任意一行。每次都会重新准备同一组虚拟文件，不会改项目文件。

| 请求体 | 应该看到什么 |
| --- | --- |
| `{"path":"/reports/drafts/week.md"}` | `completed`，第 2 条允许写草稿，`saved` 是实际写入的内容 |
| `{"path":"/reports/week.md"}` | `approval_required`，第 3 条让程序停下来，此时没有 `saved` |
| `{"path":"/reports/private/week.md"}` | `denied`，第 1 条直接禁止，不能申请特批 |
| `{"role":"researcher","path":"/reports/drafts/week.md"}` | 研究助手沿用主任务的规则，可以保存 |
| `{"role":"reviewer","path":"/reports/drafts/week.md"}` | 审查员换了一整套规则，连草稿也只能读 |
| `{"role":"reviewer","tool":"grep","path":"/","pattern":"销售"}` | 能搜到周报，但私密资料和记忆连文件名都不会出现 |
| `{"tool":"edit_file","path":"/reports/week.md","old_string":"初稿","content":"终稿"}` | 只改两个字也要审批，因为最终会写文件 |

**重点看 `match`**。以草稿为例，它同时符合 `/reports/drafts/**`、`/reports/**` 和 `/**`。程序从上往下找到第一条就停。所以把禁止私人资料的规则排在正式稿审批之前，才能避免私人文件也出现「同意」按钮。未命中时默认允许，最后一条写入规则专门挡住其他路径。

选最后一行，复制返回的 `thread_id` 到 **POST `/permissions/resume`**。把下面的占位文字替换掉。

```json
{"thread_id":"上一步返回的编号","approve":true}
```

看到 `saved: 销售终稿` 才算改成功。重新开始同一实验，改成 `false` 会得到 `rejected`。再次使用已处理的编号、拿被禁止的编号申请审批，都会返回 409。恢复时额外提交新路径或正文会返回 422。

读 [permissions.py](permissions.py) 时跟着这一次编辑走。

1. `_authorize` 先把工具分为读和写，再由 `decide` 对照身份和路径。路径中的 `..` 会被拒绝。
2. 需要人决定时，`interrupt` 暂停执行。SQLite 保存原始参数，浏览器只交回编号和选择。
3. 只有允许执行时才会进入 `ToolNode`。[backends.py](backends.py) 的 `edit_file` 查找旧文字并替换。如果旧文字不存在，权限通过也会得到 `failed`。
4. 搜索有一个容易漏掉的地方。允许查根目录，不代表可以看所有子文件。`VisibleFiles.paths` 在 `ls`、`glob`、`grep` 开始前就移除不可读的路径。

这里的身份由你选择，方便比较。同一套规则只用于本节和下一节的指定操作。它没有给整个项目加登录鉴权，也不会自动约束其他路由。

## 6. 从销售数字到一份批准保存的周报

**POST `/complete/run`** 直接传 `{}`。也可以改数字试试。

```json
{"previous":100000,"current":82000,"out_of_stock":2,"mode":"local","destination":"reports"}
```

打开 [complete.py](complete.py) 的 `_graph`，按响应里的字段倒着找代码。

| 看哪个字段 | 谁做了什么 |
| --- | --- |
| `todos`、`memory_used` | `_plan` 读上次批准的记录，列出这次周报要做的事，发出三个 `task` 请求 |
| `findings` | 销售助手算出下降 18%，库存助手发现 2 款缺货，风险助手提醒不能断定两者有因果关系。各写一份虚拟工作记录 |
| `summary`、`archive` | 写作前先把旧消息缩短，原文留在图里的虚拟路径。为了方便观察，本例把触发门槛调低了 |
| `drafts`、`evaluations` | 第一稿漏写风险。检查程序指出缺项，作者收到反馈后补上，第二次才通过 |
| `actions` | 逐项列出拟写入的路径、内容和命中规则。检查通过只说明报告写好了，还没获准保存 |

**助手怎么把结论交给作者？** [harness.py](harness.py) 的 `project` 取出助手的最后一句回答，包装成 `ToolMessage` 交回主任务。`_write` 把三条消息拼到写作要求里，再交给作者。你可以对照 `findings` 和第二稿看数字有没有丢。

**POST `/complete/resume`** 用周报自己的编号提交 `{"thread_id":"周报编号","approve":true}`。返回 `published` 说明文件已保存到本地，没有对外发布。再调一次 `/complete/run`，看新编号下的 `memory_used` 能否读到上次的 82000 元。

再试两个分支。选择 `false` 会拒绝本次交付，旧记忆保持不变。开始时传 `{"destination":"reports/private"}` 则直接禁止整组写入，连记忆也不会更新。

本地模式固定分工，用 Python 算数字，用 `PracticeWriter` 模拟写作和打分。委派、消息回传、摘要、[检查与重写](quality.py)、暂停和恢复都实际运行。改成 `"mode":"deepseek"` 才会付费调用模型写作、摘要和检查，助手仍用 Python 计算。检查没通过不会进入审批。

[周报写作要求](assets/sales/SKILL.md) 由程序直接读取。报告和记忆分别在 `.tmp/deepagents-demo/complete/reports/` 和 `complete/memory/`。同一台服务上的学习者共享最后批准的记忆。两组实验的进度分别在 `complete.sqlite` 和 `permissions.sqlite`。要重置时先停服务，按需备份并清理这些实验产物，清理后旧编号无法恢复。

## 7. 后台任务怎样查、改和停？

本地助手只查四张知识卡，关键词是 `planning`、`filesystem`、`subagents`、`context`。用 [background.py](background.py) 做两次实验，第一次等完成，第二次取消。

| Swagger 接口 | 怎么试 |
| --- | --- |
| POST `/async-subagent/tasks` | 传 `{"description":"planning","delay_seconds":1}`，复制 `task_id` |
| GET `/async-subagent/tasks/{task_id}` | 把编号填到路径参数。等到 `success`，从 `result` 读结果 |
| POST `/async-subagent/tasks/{task_id}/update` | 传 `{"description":"filesystem"}`，再查一次，两张卡都应出现 |
| GET `/async-subagent/tasks` | 观察当前服务进程登记的任务和最新进度 |
| POST `/async-subagent/tasks/{task_id}/cancel` | 重新创建一个 `delay_seconds` 为 60 的任务，趁它在运行时取消。无需请求体。已结束再取消返回 409 |

追加要求前后对照三个编号。`task_id` 找到你派出去的工作，`thread_id` 找到这一段对话，`run_id` 标记这一次执行。前两个不变，最后一个会换。旧任务还在跑时，更新会中断旧版本并开始新版本。

启动时传 `"mode":"remote"` 可直接提交给已配置的远端图，可能产生费用。远程取消后看服务端实际状态，例如 `interrupted`。要让主模型自己决定怎么派活，用前面的 `/async-subagent/run`。本例按单用户、单进程设计，重启会丢失本地登记表，远端任务可能仍在执行。

## 8. 同样的问题问三遍，为什么只生成两次？

**POST `/cache/run`** 传 `{}`。看 `attempts` 的 `cache_hit`，依次为 `false → true → false`。第二次完全相同，直接取旧回答。第三次用户没改问题，系统却要求举例，所以要重新生成。`generations` 应为 2。

[cache.py](cache.py) 的 `TraceCache.lookup` 记录实际查找结果。每次 HTTP 请求都新建一份本地缓存，三次比较发生在同一请求里。它不会缓存审批决定或跳过写文件。

想单独观察服务商复用输入，可传 `{"check_deepseek_prefix":true}`。这会额外请求 DeepSeek **两次**，可能产生费用。看 `prefix_usage` 的 `cache_read`，它表示复用的输入 token 数。0 表示没有命中，`null` 表示没有拿到这个统计值。即使复用了输入，模型仍要生成新回答。

## 最后一课：从接到任务到交付笔记

假设你只提了一个要求。

> 给新同事写一份短笔记，解释子 Agent 做完研究后，主 AI 怎么知道结果。请找人检查有没有漏讲，经过我同意再保存。下次开新对话，我还要能找到它。

**先抓住主线。每次模型只决定下一步做什么。程序把这一步做完，把结果放回聊天记录，再问模型下一步。** 读文件、找助手和改稿都能接在这个循环里。

下面是把 12 个实验放进同一个任务后的设计图。这里练习手动传递笔记。想看程序自动把多步工作连起来，运行第 6 节的销售周报。下文会标出哪些数据需要你在 Swagger 里手动传递。

```text
① 准备本轮输入（用户问题、历史消息、可用工具）
   ↓
② 主模型决定下一步
   ├─ 还缺资料 → 调用工具或找助手 → 结果放回对话 → 回到①
   └─ 已写好草稿
          ↓
③ 按清单检查草稿
   ├─ 需要修改且还有次数 → 把修改意见放回对话 → 回到①
   ├─ 未通过或检查出错 → 停下来查看原因
   └─ 通过
          ↓
④ 给你看待保存的正文
   ├─ 拒绝 → 跳过这次写入
   └─ 同意 → 保存笔记 → 返回结论和概念清单
                            ↓
⑤ 新会话按路径读回笔记
```

### 先看最关键的一轮：研究结论怎么到了主模型手里？

假设研究助手得出的结论是「主模型下一轮会读到工具返回的消息」。在 [harness.py](harness.py) 里，沿着 `task → project` 看这句话去了哪里。

| 发生了什么 | 此时谁知道结论 |
|---|---|
| 主模型发出 `task` 请求，假设这次编号是 `T1` | 主模型只知道自己问了什么 |
| `children[subagent_type].invoke(inputs)` 运行子任务，交回包含回答的任务记录 | Python 程序已经拿到结论，主模型还没读到 |
| `project` 提取回答文字，包装成 `ToolMessage`，用 `tool_call_id=T1` 标明它回答了哪次请求 | `Command(update=...)` 把这条消息加进主任务的聊天记录 |
| 框架再次调用主模型，把更新后的消息发过去 | 主模型这时才读到结论，可以据此写笔记 |

这里再接上 `/state/run` 就好懂了。如果页面还要单独显示研究结论，子任务可以同时填一个 `research_note` 字段。程序直接读这个字段，主模型则读上面的工具消息。**只写字段，主模型不会自动看到它。** [patterns.py](patterns.py) 的 `_research` 用固定文字演示这两条路径。

### 在 Swagger 里把同一份笔记从头做到尾

下面四步始终传递同一份正文。复制到 JSON 字符串时，换行写成 `\n`，英文双引号写成 `\"`。笔记文件名请换成自己没用过的名字。

**第一步，用 `/run` 写草稿。** 看 `tool_calls` 里有没有 `task`，再看它的 `result` 里哪句话被主模型写进了 `reply`。

```json
{
  "query": "用 write_todos 列计划。用 task 请 concept-researcher 解释子任务的结论怎样交给主模型。把结论写进 /notes/draft.md，读回核对，更新待办。最后只返回一段不超过 150 字的笔记正文。"
}
```

**第二步，用 `/rubric/run` 检查草稿。** 把上一步的 `reply` 复制到下面的 `query`。上一步的虚拟文件只存在于那次运行里，填同一个路径也读不到草稿。

```json
{
  "query": "请改好下面这份给新同事的笔记，只返回修改后的正文。原稿为【粘贴第一步的 reply】",
  "rubric": "必须说明谁执行子任务、ToolMessage 怎样带回结论、主模型在哪一轮读到它，并用一句话解释 research_note 给谁用。"
}
```

检查者如果发现漏讲了 `ToolMessage`，就把缺项当作新消息交回去，让模型再写一版。看 `evaluations` 可以知道改了几次。只有 `status` 为 `satisfied` 才表示通过，其他状态先看原因。

**第三步，用 `/advanced/start` 提交定稿，再用 `/advanced/resume` 决定是否写入。** 把第二步的 `reply` 放进下面的请求。

```json
{
  "query": "请用 write_file 将以下定稿原样保存到 /notes/agent-handoff-01.md，不要改写。定稿为【粘贴第二步的 reply】。保存后列出结论和涉及的概念。"
}
```

看到 `approval_required` 后，核对 `interrupt` 里的路径和正文。这次**只传回编号和决定**，SQLite 已经保存了待执行的操作。

```json
{
  "thread_id": "替换成 advanced/start 返回的 thread_id",
  "approve": true
}
```

完成后看 `output.summary` 和 `output.concepts`。要核对全文，打开 `.tmp/deepagents-demo/files/notes/agent-handoff-01.md`。检查者负责判断写得好不好，你负责决定是否允许写文件。

**第四步，换个会话读回定稿。** 先再调一次 `/advanced/start`，这次省略 `thread_id`。新会话和刚才的会话都能访问同一个本地目录。

```json
{
  "query": "请用 read_file 读取 /notes/agent-handoff-01.md。根据文件回答，主模型什么时候才读到子任务的结论？如果文件不存在就明确告诉我。"
}
```

再用 `/store/run` 做对照。按第 3 节的写入和读取示例，把暗号换成定稿中的一句话。它使用另一份进程内存，不能直接读取刚才的磁盘文件。两种方式都能跨会话读取，服务重启后，只有磁盘上的笔记还在。

### 剩下的能力，分别在哪一步用？

| 写笔记时遇到的问题 | 对应实验和实现 |
|---|---|
| 开始前，怎么让 AI 知道能用哪些工具、我喜欢怎样的讲解？ | `/profile/run` 在创建 Agent 时筛选工具、修改说明。`/advanced/start` 在每次提问前加上学习偏好和技能目录，模型需要时再读技能正文。 |
| 助手反复查资料，聊天记录越来越长怎么办？ | `/summarization/run` 在问模型前自动检查长度。`/compact/run` 还允许模型提前请求整理。两者都用 [compaction.py](compaction.py) 的 `_compact` 归档旧消息，下一轮发摘要和近期原话。 |
| 想验证笔记里的命令，在哪里执行？ | `/local-execute/run` 在服务所在电脑上运行固定命令。`/sandbox/run` 把传入的命令放进临时 Docker 容器，返回退出码和输出。容器看不到前面保存的笔记。 |
| 研究要很久，主任务能先回来吗？ | `/async-subagent/run` 提交给远端后先返回 `thread_id` 和 `run_id`。这两个编号不能当研究结论用，用 `task_id` 调第 7 节的查询接口取结果。上面第一步用的本地 `task` 会直接等到助手回答。 |

### 学完以后

合上文档，试着用一张草图串起 `用户消息 → 模型决策 → 工具调用 → 状态更新 → 下一轮模型`。在草图上标出三处容易混淆的位置。子 Agent 在哪里接收委派，摘要在哪里改变模型输入，人工审批在哪里暂停并恢复。

本地教学实现覆盖这些实验所需的主要路径。多媒体文件、fork 委派、任意工具参数的权限匹配和模型提供方报错后的上下文恢复属于上游进阶能力，可以等上面四组跑明白后再读。
