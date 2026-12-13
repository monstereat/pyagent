# 从 Swagger 学 DeepAgents

**第一遍只跑四组实验**。先用 `/run` 看模型怎样调用工具，再对照两种压缩，接着用审批和 Store 区分执行状态与共享资料，最后用 Rubric 看 Agent 如何自我修订。每跑完一组，再去读对应函数。

这是参考 DeepAgents 0.7.44 做的本地教学实现。模型和工具的循环由 LangChain／LangGraph 驱动，文件工具、委派、压缩和验收等逻辑可以在本目录里直接读到。本目录不依赖官方 `deepagents` 包。

## 打开 Swagger

在项目根目录按[项目 README](../../../README.md) 安装依赖并启动服务。

```bash
uvicorn app.main:app --host 127.0.0.1 --port 6660 --reload --reload-dir app
```

打开 [Swagger UI](http://127.0.0.1:6660/docs)，展开「DeepAgents 学习 Demo」，点 **Try it out → Execute**。下面的短路径均为 `POST /api/v1/deepagents` 下的接口。有请求体的实验直接复制 JSON，标明「无请求体」的接口直接执行。

模型实验需要配置 `DEEPSEEK_API_KEY`，执行会调用模型。想先确认服务可用，可以点 `/local-execute/run`。它没有请求体，不走模型，也不需要 Docker。

## 1. 跑一遍主 Agent 的工作过程

### `/run` · 规划、委派和读写文件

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

### `/summarization/run` · 自动触发

无请求体。接口预置长对话，中间件在模型调用前估算消息长度，达到 300 token 的教学阈值时自动压缩。

**怎么看结果**。检查 `history_files` 是否出现 `/conversation_history/` 下的路径。接口找不到归档会返回 500。再看 `raw_message_count`，它统计完整日志，压缩只改变发送给模型的消息视图。

### `/compact/run` · 模型主动提出压缩

```json
{
  "teaching_threshold": true
}
```

**怎么看结果**。`tool_calls` 出现 `compact_conversation` 表示模型提出了压缩。再看 `history_files` 确认是否产生归档。把 `teaching_threshold` 改成 `false` 再跑一次，内置短历史通常达不到默认门槛，可能出现有工具调用却没有归档的结果。

**跟着源码走**。先看 [quality.py](quality.py) 的 `_run_history` 如何构造两种实验，再看 [compaction.py](compaction.py) 的 `before_model` 与 `compact_conversation` 各从哪里进入共同的 `_compact`。最后看 `wrap_model_call` 如何发出「摘要 + 近期消息」。默认自动阈值按模型输入窗口的 85% 计算，窗口未知时回退到 170,000 token。主动资格约从自动阈值的一半开始。

**自测**。为什么 `raw_message_count` 没减少，也可能真的压缩了模型输入？

## 3. 分清执行断点和共享资料

### `/advanced/start` → `/advanced/resume` · 暂停后从原处继续

先发给 `/advanced/start`。每次想重新对照文件状态时，换一个没用过的文件名。

```json
{
  "query": "用 write_file 把“等待人工确认”写入 /notes/swagger-approval-01.md。批准后给出结构化结论。"
}
```

看到 `status: approval_required` 后，复制响应中的 `thread_id`，再发给 `/advanced/resume`。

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

### `/store/run` · 换一个线程仍能读到同一份文件

在同一个服务进程内依次发送两次请求。重做时可以换一个只有你知道的新标记。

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

## 4. 看 Agent 怎样根据 Rubric 修订

### `/rubric/run` · 在最终返回前验收

```json
{
  "query": "用中文说明 DeepAgents 怎样完成一个需要分工的任务。",
  "rubric": "必须说明主 Agent、子 Agent 和文件工具各自负责什么，并举一个把中间结论写入 /notes/summary.md 的例子。"
}
```

**怎么看结果**。先看 `evaluations` 的每一轮 `result`、`explanation` 和 `criteria`，再看最终 `reply`。第一轮就通过时，通常只有一条 `satisfied`。中间出现 `needs_revision` 才会进入下一版，第三轮仍未达标会返回 `max_iterations_reached`。

**跟着源码走**。[quality.py](quality.py) 的 `RubricReview.after_agent` 在主 Agent 停下时调用独立的评分图。需要修订时，把反馈加到消息里，再用 `jump_to: model` 继续执行。

**自测**。假如最终响应里有内容，但状态是 `max_iterations_reached`，你会怎么判断该不该使用这份结果？

## 基础跑通后，再选这五条

| Swagger 路径 | 怎么执行 | 重点观察 |
| --- | --- | --- |
| `/profile/run` | 无请求体 | `profile.base_system_prompt`、`excluded_tools` 和 `tool_description_overrides` 如何配置当前 Agent。读 [quality.py](quality.py) 的 `run_profile`。 |
| `/state/run` | 无请求体 | 模型调用 `state-researcher` 后，父图返回的 `research_note`。读 [patterns.py](patterns.py) 的 `LearningState` 和研究子图。 |
| `/local-execute/run` | 无请求体 | 固定宿主机命令的 `exit_code`、`output` 和 `warning`。 |
| `/sandbox/run` | 请求体见下文 | Docker 隔离命令的退出码和输出。要求 Docker 可用且本机已有 `postgres:16-alpine` 镜像。 |
| `/async-subagent/run` | 请求体见下文 | `submissions` 里的远端 `thread_id` 和 `run_id` 说明任务已提交。需要已部署的 LangGraph 图。 |

### `/sandbox/run` · 单独验证执行工具

```json
{
  "command": "printf 'sandbox-ok\\n'"
}
```

看 `result` 是否包含 `exit_code=0` 和 `sandbox-ok`。对照 [extra.py](extra.py) 的 `sandbox_execute` 与 `run_local_execute`，看两条命令分别在哪里执行。

### `/async-subagent/run` · 提交远端后台任务

配置好 `DEEPAGENTS_ASYNC_GRAPH_ID` 与 `DEEPAGENTS_ASYNC_URL` 后执行。缺少配置时接口返回 503。

```json
{
  "query": "请用 start_background_task 提交任务：用三句话解释工作流与 Agent 的区别。"
}
```

看 `submissions` 是否有远端会话和执行标识。[extra.py](extra.py) 的 `start_background_task` 等待提交成功便返回，任务完成情况要去远端会话查看。

## 学完以后

合上文档，试着用一张草图串起 `用户消息 → 模型决策 → 工具调用 → 状态更新 → 下一轮模型`。在草图上标出三处容易混淆的位置。子 Agent 在哪里接收委派，摘要在哪里改变模型输入，人工审批在哪里暂停并恢复。

本地教学实现覆盖这些实验所需的主要路径。多媒体文件、fork 委派、完整权限组合和模型提供方报错后的上下文恢复属于上游进阶能力，可以等上面四组跑明白后再读。
