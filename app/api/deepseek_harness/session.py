"""Append-only JSONL session log and model-message projection."""

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4


class Session:
    """Session events are the durable record; messages are a derived view."""

    def __init__(self, session_id: str, path: Path) -> None:
        self.session_id = session_id
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.events: list[dict[str, Any]] = []

        if self.path.exists():
            with self.path.open("r", encoding="utf-8") as stream:
                for line in stream:
                    if line.strip():
                        self.events.append(json.loads(line))

    def append(self, event_type: str, data: dict[str, Any]) -> dict[str, Any]:
        event = {
            "seq": len(self.events) + 1,
            "time": datetime.now(timezone.utc).isoformat(),
            "type": event_type,
            "data": data,
        }
        line = json.dumps(event, ensure_ascii=False)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")
            stream.flush()
        self.events.append(event)
        return event

    def derive_messages(self) -> list[dict[str, Any]]:
        """Project only model-visible events into the current conversation."""
        messages: list[dict[str, Any]] = []
        for event in self.events:
            data = event["data"]
            if event["type"] == "user/message":
                messages.append({"role": "user", "content": data["content"]})
            elif event["type"] == "assistant/message":
                message = {
                    "role": "assistant",
                    "content": data.get("content", ""),
                }
                if data.get("tool_calls"):
                    message["tool_calls"] = data["tool_calls"]
                messages.append(message)
            elif event["type"] == "tool/result":
                messages.append({
                    "role": "tool",
                    "tool_call_id": data["tool_call_id"],
                    "name": data["name"],
                    "content": data.get("content", ""),
                    "is_error": data.get("is_error", False),
                })
        return messages

    def pending_tool_calls(self) -> list[dict[str, Any]]:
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

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "events": self.events,
            "messages": self.derive_messages(),
            "pending_tool_calls": self.pending_tool_calls(),
        }


class SessionStore:
    """Small JSONL persistence provider used by the demo."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)

    def create(self) -> Session:
        session_id = uuid4().hex
        return Session(session_id, self.directory / f"{session_id}.jsonl")

    def open(self, session_id: str) -> Session:
        if not re.fullmatch(r"[0-9a-f]{32}", session_id):
            raise ValueError("session_id 格式不正确")
        path = self.directory / f"{session_id}.jsonl"
        if not path.is_file():
            raise FileNotFoundError(session_id)
        return Session(session_id, path)
