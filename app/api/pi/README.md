# 用 Pi 聊一次 React，试试怎么换个话题

假设你刚问了两个问题。

> 你说：“什么是 React？”
>
> AI 说：“React 是一个用来搭建网页界面的 JavaScript 库。”
>
> 你又问：“那 Hooks 是什么？”
>
> AI 说：“有了 Hooks，函数组件也能记住数据。比如购物车里有几件商品。”

现在你想回到第一句回答，改问“React 和 Vue 有什么区别？”，又舍不得删掉刚才关于 Hooks 的解释。

**这个练习就教你怎么把两段对话都留下来。** 做完以后，你还能看出 AI 下次回答时会读到哪一段。

## 打开练习

服务已经启动的话，直接打开 [Swagger](http://127.0.0.1:6660/docs)，找到 **Pi Harness 学习 Demo**。里面有 4 个接口，按名字前面的数字往下点。

<details>
<summary>打不开 Swagger？点这里看启动方法</summary>

先按[项目说明](../../../README.md)装好依赖。在项目根目录运行下面的命令，保持终端打开。

```bash
uvicorn app.main:app --host 127.0.0.1 --port 6660 --reload --reload-dir app
```

</details>

每次先点 **Try it out**。有请求框时，把框里原来的内容全部换成下面的例子，再点 **Execute**。往下滚到 **Response body** 看结果。

提问和写摘要会调用 DeepSeek，需要配置 `DEEPSEEK_API_KEY`，会产生模型用量。查看记录和切换话题只读写本地文件。

## 1. 提问两次，让 AI 知道你在聊 React

打开 **1. 提问**（`POST /api/v1/pi/run`），先发这个问题。

```json
{
  "query": "什么是 React？请用一句话解释。"
}
```

返回的内容很长。先看 `reply`，这里就是 AI 的回答。然后找到最外面的 `session_id`，复制引号里面的内容。

**这就是聊天编号。** 以后想接着聊，都用这个编号。你可以把它理解成微信里的一个聊天窗口。

留在这个接口，把请求框换成下面的内容。把中文占位文字换成刚复制的编号，保留双引号。

```json
{
  "session_id": "粘贴刚才的聊天编号",
  "query": "那 Hooks 是什么？请用购物车举例。"
}
```

再点一次 **Execute**。第二个问题里没写 React，程序会把第一次问答也交给模型。模型看到前文，就知道你说的是 React Hooks。

如果忘了填 `session_id`，程序会另开一个聊天窗口。下一步就找不到两次提问了。

## 2. 看看程序到底记住了什么

打开 **2. 查看对话**（`GET /api/v1/pi/sessions/{session_id}`）。

在 `session_id` 输入框里粘贴同一个聊天编号。这次不用加引号，也不用写 JSON。点 **Execute**。

在返回结果里找到 `active_branch`。它列出了你现在这条聊天记录。顺着读，应该能找到刚才关于 React 和 Hooks 的两次问答。

**现在做一件事，方便稍后换话题。** 在 `active_branch` 里找到 AI 对“什么是 React？”的第一句完整回答。它看起来大概像这样，下面只展示要看的部分。

```json
{
  "id": "7ef23a10",
  "message": {
    "role": "assistant",
    "content": "React 是一个用来搭建网页界面的 JavaScript 库。"
  }
}
```

复制这条回答的 `id`。上面的 `7ef23a10` 只是示例，你的编号会不同。

现在手里有两个编号。**聊天编号**用来打开整段对话，**回答编号**用来选中其中一句话。第 4 步会同时用到它们。

## 3. 让 AI 少读一点，看看原话还在不在

打开 **3. 把旧对话写成摘要**（`POST /api/v1/pi/sessions/{session_id}/compact`）。只填聊天编号，点 **Execute**。

这一步解决的问题很简单。聊了几十轮以后，每次追问都要重读前面几十轮，很费地方。能不能把前面聊过的事写成一段简短的笔记？

看返回的 `summary`。在这个例子里，程序只拿第一轮关于 React 的问答去写摘要。最近关于 Hooks 的整轮问答保留原话。

| 下次提问时 | 模型会读到什么 |
| --- | --- |
| 压缩前 | React 的原始问答，接着是 Hooks 的原始问答 |
| 压缩后 | React 的摘要，接着是 Hooks 的原始问答 |

**原话还在吗？** 再点第 2 个接口，在 `all_entries` 里搜“什么是 React”。你仍然能找到它，所以第 4 步还能回到那句话。

想确认模型会先读摘要，可以对照两个值。第 3 步返回的 `compaction_entry_id` 是摘要的编号。第 2 步返回的 `next_context_ids` 是下次要读的历史编号清单，排在第一位的应该就是这份摘要。

如果返回 409，先检查两次提问是不是用了同一个聊天编号。只有一轮时，程序需要保留这一轮，没有更早的对话能拿去写摘要。

## 4. 回到第一句回答，换个问题

打开 **4. 选一句旧回答**（`POST /api/v1/pi/sessions/{session_id}/branch`）。

上面的 `session_id` 输入框填**聊天编号**。下面的请求框填第 2 步保存的**回答编号**。

```json
{
  "entry_id": "粘贴 AI 第一次解释 React 那条回答的 id"
}
```

点 **Execute**。现在只是把聊天位置退回到了 AI 刚解释完 React 的时候。你还没提出新问题。

回到 **1. 提问**，继续用原来的聊天编号。

```json
{
  "session_id": "粘贴原来的聊天编号",
  "query": "React 和 Vue 有什么区别？请用一句话说明。"
}
```

这时，同一句回答后面就有了两种聊法。

```text
你问：什么是 React？
AI 答：React 是一个用来搭建网页界面的 JavaScript 库。
    ├── 原来的追问：那 Hooks 是什么？
    └── 现在的追问：React 和 Vue 有什么区别？
```

再用 **2. 查看对话** 查一次。搜下面两个字段，看看有什么不同。

| 字段 | 你应该看到什么 |
| --- | --- |
| `active_branch` | 先问 React，再问 Vue。中间没有问 Hooks 的那句话 |
| `all_entries` | 两个追问都在，关于 Hooks 的回答也没丢 |

这就是 **Pi 的会话树**。每条消息都记着自己接在哪句话后面。程序从你当前聊到的位置往前找，就能挑出这次该读的对话。

想换回去？在 `all_entries` 找到 AI 解释 Hooks 的完整回答，把它的 `id` 交给第 4 个接口，就能从那里继续聊。

---

## 想看懂代码，再做一个小实验

刚才问 React，AI 可能直接就答了。要看清楚**什么时候在问模型，什么时候真的执行工具**，重新打开 **1. 提问**。这次不带聊天编号，单独开一段对话。

```json
{
  "query": "请调用 lookup_architecture 查询 agent-loop 这张知识卡，然后用一句话告诉我卡片讲了什么。"
}
```

在返回结果里搜 `tool_calls`。如果找到 `lookup_architecture`，而且 `is_error` 是 `false`，说明程序确实查了卡片。若最外层的 `tool_calls` 是空列表，这次模型直接回答了，没有执行工具。

假设模型查了一次卡片就答完了，你只发了一次请求，程序却问了模型两次。

| 顺序 | 谁在做什么 | 对应代码 |
| --- | --- | --- |
| ① | 程序第一次问模型。模型说“帮我查这张卡” | [调用模型](runtime.py#L129) |
| ② | 程序把模型的要求记在聊天记录里。此时还没查卡 | [保存模型的回复](runtime.py#L94) |
| ③ | Python 从本地知识卡里查出内容 | [执行工具](runtime.py#L191) |
| ④ | 程序把查到的内容放回聊天记录 | [保存工具结果](runtime.py#L105) |
| ⑤ | 程序带着卡片内容再问一次模型。这次模型给出答案 | [回到循环开头](runtime.py#L78) |

读 [runtime.py](runtime.py#L78) 时，先分清下面两行。

```python
# 问模型。它可能给出答案，也可能请程序帮它查资料。
reply = await self.streamAssistantResponse(messages)

# 把模型刚才说的话记下来。这一行只保存消息。
self.session.appendMessage(reply)
```

**那什么时候停？** 模型把这次回复发完，`streamAssistantResponse` 就返回。程序接着看 `reply.tool_calls`。如果里面有任务，就执行工具，再问模型。如果没有，整次提问就结束了。为了防止一直重复，默认最多问模型 6 轮。

## 想改代码时，再按问题找文件

| 你想弄明白什么 | 从哪里看起 |
| --- | --- |
| Swagger 点了执行，哪个函数先收到请求？ | [demo.py](demo.py) 的 `prompt`、`getSession`、`compact`、`branch` |
| 工具查到的资料怎么交回模型？ | [runtime.py](runtime.py) 的 `Agent.runLoop` |
| 为什么新对话里没带上 Hooks 那个问题？ | [session.py](session.py) 的 `getBranch` 沿着每条消息的 `parentId` 往前找 |
| 哪些话写成摘要，哪些保留原文？ | [session.py](session.py) 的 `prepareCompaction` 和 `buildContextEntries` |
| 知识卡的答案是从哪里来的？ | [tools.py](tools.py) 的 `lookup_architecture`，卡片内容写在本地 |
| 模型怎么知道有哪些技能？ | [resources.py](resources.py) 的 `loadSkills` 先列出目录，需要时才用 `read` 读[技能正文](assets/skills/pi-core/SKILL.md) |
| 谁能在写文件之前叫停？ | [extensions.py](extensions.py) 的 `onToolCall` 会检查写入路径 |

这是 Python 教学版。聊天记录保存在项目的 `.tmp/pi-demo/sessions/`，练习笔记在 `.tmp/pi-demo/workspace/`。切换对话分支只影响聊天记录，不会撤销已写入的文件。摘要要手动触发，最多读取旧对话的前 24000 个字符。

对照 Pi 原版时，可以先看 [Agent 循环](https://github.com/earendil-works/pi/blob/main/packages/agent/src/agent-loop.ts) 和 [会话管理](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/src/core/session-manager.ts)。本地示例沿用了部分函数名，参数和实现有所简化。
