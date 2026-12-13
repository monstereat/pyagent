# 从 Swagger 学 Pi Harness

**先学会从一条工具调用追到下一轮模型输入，再学会让同一段历史走向两个结局。** 这个 Python Demo 用 4 个接口演示 Pi 的 Agent Loop、工具与扩展、会话树和手动压缩。第一次只读每个实验后的「看结果」，跑通后再跟源码。

## 开始前

按[项目 README](../../../README.md) 准备环境，在项目根目录启动服务。

```bash
uvicorn app.main:app --host 127.0.0.1 --port 6660 --reload --reload-dir app
```

打开 [Swagger UI](http://127.0.0.1:6660/docs)，展开「Pi Harness 学习 Demo」。下文省略统一前缀 `/api/v1/pi`。点 **Try it out**，把路径参数填在 Parameters 里，JSON 填在 Request body 里，再点 **Execute**。

`/run` 和 `/compact` 会请求 DeepSeek，需要配置 `DEEPSEEK_API_KEY`，会产生模型用量。查看会话和切换分支只操作本地数据。仅在本机学习，扩展代码拥有进程权限。

| 顺序 | 接口 | 要回答的问题 |
|---|---|---|
| 1 | `POST /run` | 谁决定调用工具，结果怎么回到模型？ |
| 2 | `GET /sessions/{session_id}` | 哪些历史属于当前分支？ |
| 3 | `POST /sessions/{session_id}/compact` | 旧记录还在，模型为什么可以少读？ |
| 4 | `POST /sessions/{session_id}/branch` | 回到过去后，什么时候才长出新分支？ |

## 1. POST /run · AI 要查资料时，程序怎样查完再让它回答？

```json
{
  "query": "请先用 read 读取 skills/pi-core/SKILL.md，再用 lookup_architecture 查询 agent-loop。最后用三句话说明一次工具调用如何结束。",
  "max_turns": 6
}
```

**先记下两个值。** 把顶层 `session_id` 记为 S，把 `session.leaf_id` 记为 A。确认 A 对应一条已经给出最终回答、没有待执行工具的 assistant 消息，后面从这里分叉。

**看结果。** 在 `tool_calls` 里找 `read` 的 `args.path` 和 `result_preview`，确认 `is_error` 为 `false`。再拿 `tool_call_id` 去 `session.active_branch` 找同一次调用。通常能看到下面四条记录，一次用户提问可以包含多轮模型调用。

```text
user        提出问题
assistant   提出工具调用，tool_calls 里有 id
tool        用 tool_call_id 关联请求，带回工具结果
assistant   根据结果回答，或提出下一次调用
```

`events` 记录本次运行的时间顺序。对照 `turn_start`、`tool_execution_start`、`tool_execution_end` 和下一次 `turn_start`。同轮多个工具可并发执行，用 ID 配对比看数组位置可靠。模型可能跳过工具，若没看到调用，缩小问题只要求读文件再试。`max_turns` 允许 1 到 12，达到上限也可能返回 200。

**跟源码。** [demo.py](demo.py) 的 `run_demo` 装配资源。[runtime.py](runtime.py) 的 `PiAgentRuntime.run` 每轮重建上下文，执行工具后把 `ToolMessage` 写回 Session，下一轮模型才有结果可读。没有工具调用时结束。

## 2. GET /sessions/{session_id} · 同一段对话有多个版本，下一轮会沿哪条聊？

先再调一次 `POST /run`，让同一段对话里有第二次提问。

把下面的占位文字换成 S。省略 `session_id` 会新开会话，后面就没有两轮可压缩。

```json
{
  "session_id": "替换为第一次返回的 session_id",
  "query": "请调用 inspect_pi_extension，告诉我这个扩展能做什么。"
}
```

**看结果。** 记下第二次的 `session.leaf_id` 为 B。对照 `tool_calls` 和 `extension_audit.tool_calls`，前者有调用参数与结果预览，后者记录名称、错误标记和结果长度。`extension_audit.events_seen` 是扩展收到的事件名。

现在打开 GET 接口，填 S，无请求体。`all_entries` 包含整棵树，`active_branch` 是从根到 `leaf_id` 的路径。找到 A 后面的第二条用户提问，它的 `parentId` 应等于 A。GET 直接返回这些字段，`/run` 则把它们包在 `session` 里。

**跟源码。** [resources.py](resources.py) 的 `discover_skills` 只列出名称、描述和路径，[技能正文](assets/skills/pi-core/SKILL.md) 要靠 [tools.py](tools.py) 的 `read_file` 读取。[extensions.py](extensions.py) 的 `register_tools` 提供新工具，`augment_context` 临时补充系统提示，`before_tool_call` 可以拦截写入。临时提示不会成为会话树里的新消息。

**怎么读 [pi-core 技能文件](assets/skills/pi-core/SKILL.md)**

先看两条 `---` 之间的 `name` 和 `description`，它们回答「这是什么技能、何时使用」。再看正文前三项的分工。模型适配层负责收发消息，Agent Loop 决定何时执行工具，外层应用把会话、文件和技能接起来。

正文里的箭头可以拿来对照 `PiAgentRuntime.run`。例如 `append tool results` 对应 `self.session.append_message(tool_result)`。正是这一步让下一轮模型读到查询结果。末尾的限制说明提醒模型区分这个教学项目和上游能力，提到的排队机制并未全部在本地实现。

## 3. POST /sessions/{session_id}/compact · 怎样把旧对话缩成摘要，又保留最后一轮原话？

填 S，无请求体。当前分支至少要有两条用户消息，只有一条时返回 409。一次提问里连续调用多个工具也只算一条用户消息。

**看结果。** `summary` 是旧历史的摘要，`first_kept_entry_id` 指向第二次提问，`compaction_entry_id` 是新追加的摘要节点。再用 GET 查 S，A 和 B 仍在，`entry_count` 还多了 1。

**跟源码。** 在 [session.py](session.py) 对照 `get_branch → get_active_entries → build_context_messages`。分支展示保留原记录，后续模型请求使用摘要加保留段。Swagger 没有单独返回完整模型输入，想看实际消息可在 [runtime.py](runtime.py) 调用 `_stream_assistant` 前查看 `request_messages`。

## 4. POST /sessions/{session_id}/branch · 回到上一条回答重新问，原来的对话会丢吗？

路径填 S，请求体填第一轮的 A。不要填工具调用 ID，也不要选还在等工具结果的 assistant 消息。

```json
{
  "entry_id": "替换为第一轮的 leaf_id"
}
```

**先观察再追问。** 此时 `leaf_id` 回到 A，`entry_count` 不变，B 只在 `all_entries` 中。再发一次 `POST /run`。

```json
{
  "session_id": "替换为原来的 session_id",
  "query": "换个角度，只讲工具调用失败时如何把错误交回模型。"
}
```

再次 GET，找出两条 `parentId` 都为 A 的用户消息，只有新问题出现在当前分支。想回到另一条路径，可用同一个分支接口传 B，或传前面保存的摘要节点 ID。找不到会话或节点时检查 404 和所用的 ID。

## 学到哪里算掌握

能用 A、B 和摘要节点解释「磁盘保存了什么、当前选中了什么、下一次模型读到什么」，就抓住了这个 Demo 的核心。再做一个文件练习，让模型先 `write` 到一个新的 `workspace/` 文件，再 `read` 读回。文件在 `.tmp/pi-demo/workspace/`，同名写入会覆盖，切换分支不会还原文件。会话在 `.tmp/pi-demo/sessions/`，JSONL 记历史，`.state.json` 记当前叶子。

**实现边界。** 压缩只手动触发，旧文本最多送前 24000 个字符，`tokens_before` 用字符数除以 4 粗估。模型内部按片段读取，但 HTTP 一次返回 JSON，没有 SSE、执行中插话、中止或后续任务队列。也没有完整 CLI、命令扩展、Shell、多模型认证和崩溃恢复。

下一步去看 [DeepSeek Harness](../deepseek_harness/README.md) 怎样用事件日志还原消息，或对照 [DeepAgents](../deepagents/README.md) 的自动压缩。

## 延伸阅读 · 上游源码

建议按这个顺序读上游源码：

1. [How Pi Works](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/how-pi-works.md)：先看全局请求链路。
2. [Agent Loop](https://github.com/earendil-works/pi/blob/main/packages/agent/src/agent-loop.ts)：看模型响应、工具调用和下一轮如何衔接。
3. [Agent](https://github.com/earendil-works/pi/blob/main/packages/agent/src/agent.ts)：看状态、事件订阅、steer/followUp 和生命周期。
4. [Session Manager](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/src/core/session-manager.ts)：看 JSONL、parentId、分支和上下文投影。
5. [Agent Session](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/src/core/agent-session.ts)：看 Agent Core 如何和 Session、资源、工具、Compaction 组合。
6. [Compaction](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/src/core/compaction/compaction.ts)：看上下文压缩。
7. [Extensions](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/extensions.md) 和 [Skills](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/skills.md)：看扩展机制。

如果要继续研究进程崩溃后的持久执行，再单独阅读 [pi-durable](https://github.com/earendil-works/pi/tree/main/packages/durable)；它是另一套更强调原子提交和 Durable Task 的实验性运行时。
