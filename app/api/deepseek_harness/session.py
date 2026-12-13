"""每段会话一个日志文件。想知道报告为什么卡住，先读 pendingToolCalls。"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

SESSION_FORMAT_VERSION = 1


# 同一份日志可以回答两个问题：模型已经知道什么，还有哪些事没做完？
class Session:
    """Session events are the durable record; messages are a derived view."""

    def __init__(
        self,
        session_id: str,
        path: Path,
        version: int = SESSION_FORMAT_VERSION,
        parent: str | None = None,
        inherited_event_count: int = 0,
    ) -> None:
        self.session_id = session_id
        self.path = path
        self.version = version
        self.parent_session = parent
        self.inherited_event_count = inherited_event_count
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.events: list[dict[str, Any]] = []
        if self.path.exists():
            self._load()
        else:
            self.writeHeader()

    # 文件头标明格式版本，便于下次打开时判断能不能读。
    def headerLine(self) -> dict[str, Any]:
        return {
            "type": "session/header",
            "version": self.version,
            "parent_session": self.parent_session,
            "inherited_event_count": self.inherited_event_count,
        }

    def writeHeader(self) -> None:
        with self.path.open("w", encoding="utf-8") as stream:
            stream.write(json.dumps(self.headerLine(), ensure_ascii=False) + "\n")

    # 按原顺序读回事件。遇到比当前程序还新的格式，先停止，避免读错。
    def _load(self) -> None:
        with self.path.open("r", encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                obj = json.loads(line)
                if obj.get("type") == "session/header":
                    if obj.get("version", 0) > SESSION_FORMAT_VERSION:
                        raise ValueError(
                            f"Session 格式版本过新：{obj.get('version')} > {SESSION_FORMAT_VERSION}"
                        )
                    self.version = obj.get("version", SESSION_FORMAT_VERSION)
                    self.parent_session = obj.get("parent_session")
                    self.inherited_event_count = obj.get("inherited_event_count", 0)
                else:
                    self.events.append(obj)

    # 每发生一件事就另起一行记录，前面的记录原样保留。
    def append(
        self,
        event_type: str,
        data: dict[str, Any],
        surface_op: str = "append",
        source_seqs: list[int] | None = None,
    ) -> dict[str, Any]:
        event = {
            "seq": len(self.events) + 1,
            "time": datetime.now(timezone.utc).isoformat(),
            "type": event_type,
            "data": data,
            "surface_op": surface_op,
            "source_seqs": source_seqs or [],
        }
        line = json.dumps(event, ensure_ascii=False)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")
            stream.flush()
        self.events.append(event)
        return event

    # 改口时追加一条说明，指出旧的哪几条不再展示。
    def replace(
        self,
        source_seqs: list[int],
        event_type: str,
        data: dict[str, Any],
    ) -> dict[str, Any]:
        """Fold a range of message nodes into one node (compaction)."""
        return self.append(event_type, data, surface_op="replace", source_seqs=source_seqs)

    # 从日志里挑出模型需要的对话。暂停、计步这些运行细节只留给程序看。
    def deriveMessages(self) -> list[dict[str, Any]]:
        """Project surface nodes into the current conversation, honoring
        compaction's replace semantics (shadowed nodes are removed)."""
        shadowed: set[int] = set()
        nodes: list[dict[str, Any]] = []
        for event in self.events:
            if event["type"] in {"user/message", "assistant/message"}:
                if event.get("surface_op") == "replace":
                    shadowed.update(event.get("source_seqs", []))
                nodes.append(event)

        messages: list[dict[str, Any]] = []
        for event in nodes:
            if event["seq"] in shadowed:
                continue
            data = event["data"]
            if event["type"] == "user/message":
                messages.append({"role": "user", "content": data["content"]})
            else:
                message: dict[str, Any] = {
                    "role": "assistant",
                    "content": data.get("content", ""),
                }
                if data.get("tool_calls"):
                    message["tool_calls"] = data["tool_calls"]
                messages.append(message)

        # 工具结果要带上请求编号，否则模型不知道这份结果回答的是哪个问题。
        for event in self.events:
            if event["type"] == "tool/result":
                data = event["data"]
                messages.append({
                    "role": "tool",
                    "tool_call_id": data["tool_call_id"],
                    "name": data["name"],
                    "content": data.get("content", ""),
                    "is_error": data.get("is_error", False),
                })
        return messages

    # 想替换一条对话时，用这里的序号定位原记录。
    def messageEventSeqs(self) -> list[int]:
        """Seqs of message-bearing nodes, for compaction source selection."""
        return [
            event["seq"] for event in self.events
            if event["type"] in {"user/message", "assistant/message"}
        ]

    # 一条 tool/call 还找不到同编号的 tool/result，就说明这件事还没交卷。拒绝也算交卷。
    def pendingToolCalls(self) -> list[dict[str, Any]]:
        completed_ids = {
            event["data"]["tool_call_id"]
            for event in self.events
            if event["type"] == "tool/result"
        }
        return [
            event["data"]
            for event in self.events
            if event["type"] == "tool/call"
            and event["data"]["id"] not in completed_ids
        ]

    # 查询接口同时给出原始过程和整理后的对话，方便对照。
    def toDict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "version": self.version,
            "parent_session": self.parent_session,
            "inherited_event_count": self.inherited_event_count,
            "events": self.events,
            "messages": self.deriveMessages(),
            "pending_tool_calls": self.pendingToolCalls(),
        }


# 用 session_id 把不同用户提问产生的日志分开。
class SessionStore:
    """Small JSONL persistence provider used by the demo."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)

    # 从零开始记录一份新任务。
    def create(self, session_id: str | None = None) -> Session:
        session_id = session_id or uuid4().hex
        return Session(session_id, self.directory / f"{session_id}.jsonl")

    # 审批时只能打开已有会话，不能拿错编号另建一份。
    def open(self, session_id: str) -> Session:
        if not re.fullmatch(r"[0-9a-f]{32}", session_id):
            raise ValueError("session_id 格式不正确")
        path = self.directory / f"{session_id}.jsonl"
        if not path.is_file():
            raise FileNotFoundError(session_id)
        return Session(session_id, path)

    # 想从同一段历史试两种后续做法，可以复制出独立会话。
    def fork(self, parent: Session, session_id: str | None = None) -> Session:
        """Create a child session that records its lineage and copies events."""
        child_id = session_id or uuid4().hex
        child = Session(
            child_id,
            self.directory / f"{child_id}.jsonl",
            version=parent.version,
            parent=parent.session_id,
            inherited_event_count=len(parent.events),
        )
        for event in parent.events:
            child.append(
                event["type"],
                event["data"],
                surface_op=event.get("surface_op", "append"),
                source_seqs=event.get("source_seqs", []),
            )
        return child
