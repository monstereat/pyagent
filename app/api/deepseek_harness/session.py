# 把 JSONL 事件还原为模型消息和待执行工具列表。
"""Append-only JSONL session log and model-message projection."""

# 导入 `json`，供本模块调用。
import json
# 导入 `re`，供本模块调用。
import re
# 从 `datetime` 导入 `datetime`、`timezone`。
from datetime import datetime, timezone
# 从 `pathlib` 导入 `Path`。
from pathlib import Path
# 从 `typing` 导入 `Any`。
from typing import Any
# 从 `uuid` 导入 `uuid4`。
from uuid import uuid4


# 声明 `Session`，把相关状态和操作放在一起。
class Session:
    # 文档字符串，说明当前类或函数的职责。
    """Session events are the durable record; messages are a derived view."""

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(self, session_id: str, path: Path) -> None:
        # 将会话标识保存到 `self.session_id`。
        self.session_id = session_id
        # 将路径保存到 `self.path`。
        self.path = path
        # 按需创建目录。
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # 声明`self.events`的类型，初始值由构造列表给出。
        self.events: list[dict[str, Any]] = []

        # 只有满足 `self.path.exists()` 才进入此分支。
        if self.path.exists():
            # 进入资源使用范围：打开文件，由上下文管理器负责关闭。
            with self.path.open("r", encoding="utf-8") as stream:
                # 遍历 `stream`，当前元素赋给 `line`。
                for line in stream:
                    # 只有满足 `line.strip()` 才进入此分支。
                    if line.strip():
                        # 把元素追加到列表或事件日志。
                        self.events.append(json.loads(line))

    # 定义函数 `append`，把元素追加到列表或事件日志。
    def append(self, event_type: str, data: dict[str, Any]) -> dict[str, Any]:
        # 将按下列键值组装字典保存到 `event`。
        event = {
            # 在当前字典中设置`seq`：`len(self.events) + 1`。
            "seq": len(self.events) + 1,
            # 在当前字典中设置`time`：转为 ISO 格式的时间字符串。
            "time": datetime.now(timezone.utc).isoformat(),
            # 在当前字典中设置`type`：`event_type`。
            "type": event_type,
            # 在当前字典中设置数据：数据。
            "data": data,
        # 结束当前参数列表或数据容器，回到外层表达式。
        }
        # 将把 Python 数据编码为 JSON 文本保存到 `line`。
        line = json.dumps(event, ensure_ascii=False)
        # 进入资源使用范围：打开文件，由上下文管理器负责关闭。
        with self.path.open("a", encoding="utf-8") as stream:
            # 调用 `write`。
            stream.write(line + "\n")
            # 调用 `flush`。
            stream.flush()
        # 把元素追加到列表或事件日志。
        self.events.append(event)
        # 向调用方返回事件。
        return event

    # 定义函数 `derive_messages`。
    def derive_messages(self) -> list[dict[str, Any]]:
        # 文档字符串，说明当前类或函数的职责。
        """Project only model-visible events into the current conversation."""
        # 声明消息列表的类型，初始值由构造列表给出。
        messages: list[dict[str, Any]] = []
        # 遍历 `self.events`，当前元素赋给 `event`。
        for event in self.events:
            # 将从事件取数据保存到 `data`。
            data = event["data"]
            # 只有满足 `event['type'] == 'user/message'` 才进入此分支。
            if event["type"] == "user/message":
                # 把元素追加到列表或事件日志。
                messages.append({"role": "user", "content": data["content"]})
            # 只有满足 `event['type'] == 'assistant/message'` 才进入此分支。
            elif event["type"] == "assistant/message":
                # 将按下列键值组装字典保存到 `message`。
                message = {
                    # 在当前字典中设置消息角色：文本 `assistant`。
                    "role": "assistant",
                    # 在当前字典中设置正文：从数据读取正文。
                    "content": data.get("content", ""),
                # 结束当前参数列表或数据容器，回到外层表达式。
                }
                # 只有满足 `data.get('tool_calls')` 才进入此分支。
                if data.get("tool_calls"):
                    # 将从数据取工具工具调用列表保存到 `message['tool_calls']`。
                    message["tool_calls"] = data["tool_calls"]
                # 把元素追加到列表或事件日志。
                messages.append(message)
            # 只有满足 `event['type'] == 'tool/result'` 才进入此分支。
            elif event["type"] == "tool/result":
                # 把元素追加到列表或事件日志。
                messages.append({
                    # 在当前字典中设置消息角色：文本 `tool`。
                    "role": "tool",
                    # 在当前字典中设置工具调用标识：从数据取工具调用标识。
                    "tool_call_id": data["tool_call_id"],
                    # 在当前字典中设置名称：从数据取名称。
                    "name": data["name"],
                    # 在当前字典中设置正文：从数据读取正文。
                    "content": data.get("content", ""),
                    # 在当前字典中设置`is_error`：从数据读取`is_error`。
                    "is_error": data.get("is_error", False),
                # 结束当前参数列表或数据容器，回到外层表达式。
                })
        # 向调用方返回消息列表。
        return messages

    # 定义函数 `pending_tool_calls`，找出已发起但还未写入结果的工具调用。
    def pending_tool_calls(self) -> list[dict[str, Any]]:
        # 将遍历来源并按表达式提取所需数据保存到 `completed_ids`。
        completed_ids = {
            # 从从事件取数据取工具调用标识。
            event["data"]["tool_call_id"]
            # 为前面的推导表达式逐项提供输入。
            for event in self.events
            # 仅保留符合此条件的元素。
            if event["type"] == "tool/result"
        # 结束当前参数列表或数据容器，回到外层表达式。
        }
        # 向调用方返回遍历来源并按表达式提取所需数据。
        return [
            # 从事件取数据。
            event["data"]
            # 为前面的推导表达式逐项提供输入。
            for event in self.events
            # 仅保留符合此条件的元素。
            if event["type"] == "tool/call"
            # `event['data']['id'] not in completed_ids`。
            and event["data"]["id"] not in completed_ids
        # 结束当前参数列表或数据容器，回到外层表达式。
        ]

    # 定义函数 `to_dict`。
    def to_dict(self) -> dict[str, Any]:
        # 向调用方返回按下列键值组装字典。
        return {
            # 在当前字典中设置会话标识：`self`的会话标识。
            "session_id": self.session_id,
            # 在当前字典中设置事件列表：`self`的事件列表。
            "events": self.events,
            # 在当前字典中设置消息列表：调用 `derive_messages`。
            "messages": self.derive_messages(),
            # 在当前字典中设置待处理项工具工具调用列表：调用 `pending_tool_calls`。
            "pending_tool_calls": self.pending_tool_calls(),
        # 结束当前参数列表或数据容器，回到外层表达式。
        }


# 声明 `SessionStore`，把相关状态和操作放在一起。
class SessionStore:
    # 文档字符串，说明当前类或函数的职责。
    """Small JSONL persistence provider used by the demo."""

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(self, directory: Path) -> None:
        # 将`directory`保存到 `self.directory`。
        self.directory = directory
        # 按需创建目录。
        self.directory.mkdir(parents=True, exist_ok=True)

    # 定义函数 `create`。
    def create(self) -> Session:
        # 将生成随机标识的`hex`保存到 `session_id`。
        session_id = uuid4().hex
        # 向调用方返回调用 `Session`。
        return Session(session_id, self.directory / f"{session_id}.jsonl")

    # 定义函数 `open`，打开文件，由上下文管理器负责关闭。
    def open(self, session_id: str) -> Session:
        # 只有满足 `not re.fullmatch('[0-9a-f]{32}', session_id)` 才进入此分支。
        if not re.fullmatch(r"[0-9a-f]{32}", session_id):
            # 报告参数、保存的状态或配置不符合预期。
            raise ValueError("session_id 格式不正确")
        # 将`self.directory / f'{session_id}.jsonl'`保存到 `path`。
        path = self.directory / f"{session_id}.jsonl"
        # 只有满足 `not path.is_file()` 才进入此分支。
        if not path.is_file():
            # 调用 `FileNotFoundError`。
            raise FileNotFoundError(session_id)
        # 向调用方返回调用 `Session`。
        return Session(session_id, path)
