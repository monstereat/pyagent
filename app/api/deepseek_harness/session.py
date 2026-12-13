# 同一份日志可以回答三个问题：发生过什么、模型能看到什么、还有哪个请求没完成。
"""Append-only JSONL session log, surface projection, versioning and fork.

Cordis/DSH teaching points:

- The JSONL log is the durable record; model messages are a *derived* view.
- Message events carry a ``surface_op`` (append/replace) so compaction can
  fold old history into a summary node while the log stays replayable.
- The header line pins a format ``version`` (reject future versions on open)
  and records fork lineage (``parent_session`` + ``inherited_event_count``).
"""
# 把类型标注留到稍后解析，这样可以先引用后面才定义的类。
from __future__ import annotations

# 用 JSON 在 Python 对象和可存储的文本之间转换。
import json
# 检查会话编号是否符合文件命名约定。
import re
# 给记录加上带时区的时间，便于按时间追踪一次运行。
from datetime import datetime, timezone
# 用路径对象定位本机的项目文件，拼目录时自动处理分隔符。
from pathlib import Path
# 不同工具的参数和结果可能是文字、数字或对象，Any 表示这里不限定一种类型。
from typing import Any
# 为每次新建的记录分配独立编号，方便后面按编号找回。
from uuid import uuid4

# 用版本号区分磁盘上的不同记录格式。
SESSION_FORMAT_VERSION = 1


# 同一份事件历史既能还原聊天，也能查出哪个工具还没交回结果。
class Session:
    """Session events are the durable record; messages are a derived view."""

    # 创建或打开会话时，同时记录它是否从旧会话分出。
    def __init__(
        self,
        session_id: str,
        path: Path,
        version: int = SESSION_FORMAT_VERSION,
        parent: str | None = None,
        inherited_event_count: int = 0,
    ) -> None:
        # 后续审批和追问都用这个编号定位。
        self.session_id = session_id
        # 每段会话对应独立的本地日志文件。
        self.path = path
        # 记录这份文件采用的格式版本。
        self.version = version
        # 从别处分出的会话记下来源，普通会话可以为空。
        self.parent_session = parent
        # 区分复制来的历史和后来新增的事件。
        self.inherited_event_count = inherited_event_count
        # 首次运行时先准备保存目录。
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # 内存中按发生顺序存放事件，方便直接查询。
        self.events: list[dict[str, Any]] = []
        # 有旧记录就需要找回之前进度。
        if self.path.exists():
            # 从文件头和后续各行恢复会话。
            self._load()
        # 新会话还没有历史。
        else:
            # 先写版本和来源信息，之后才开始记事件。
            self._write_header()

    # 准备只写在第一行的会话说明。
    def _header_line(self) -> dict[str, Any]:
        # 保存版本、来源和继承数量，读取时可判断文件是否兼容。
        return {
            "type": "session/header",
            "version": self.version,
            "parent_session": self.parent_session,
            "inherited_event_count": self.inherited_event_count,
        }

    # 新建文件时先写下会话的基本信息。
    def _write_header(self) -> None:
        # 以写入方式创建这份日志。
        with self.path.open("w", encoding="utf-8") as stream:
            # 文件头单独占一行，与后面的事件区分开。
            stream.write(json.dumps(self._header_line(), ensure_ascii=False) + "\n")

    # 重开会话时逐行还原，不重新执行历史工具。
    def _load(self) -> None:
        # 只读方式打开，检查记录时不改动原文件。
        with self.path.open("r", encoding="utf-8") as stream:
            # 文件头和每个事件各占一行。
            for line in stream:
                # 空行不包含需要还原的信息。
                if not line.strip():
                    # 继续读取下一行。
                    continue
                # 将这一行 JSON 还原成可按字段读取的记录。
                obj = json.loads(line)
                # 文件头描述来源和版本，不是聊天内容。
                if obj.get("type") == "session/header":
                    # 未来版本可能使用当前代码不认识的格式。
                    if obj.get("version", 0) > SESSION_FORMAT_VERSION:
                        # 提前终止，避免按旧格式误读新记录。
                        raise ValueError(
                            f"Session 格式版本过新：{obj.get('version')} > {SESSION_FORMAT_VERSION}"
                        )
                    # 恢复原文件版本，缺失时沿用当前约定。
                    self.version = obj.get("version", SESSION_FORMAT_VERSION)
                    # 还原从哪段会话分出。
                    self.parent_session = obj.get("parent_session")
                    # 老记录没有标明继承数量时按零处理。
                    self.inherited_event_count = obj.get("inherited_event_count", 0)
                # 剩余行按事件处理。
                else:
                    # 按文件顺序载入，后续按顺序查找调用和回执。
                    self.events.append(obj)

    # 每次追加都同时更新本地日志与当前内存。
    def append(
        self,
        event_type: str,
        data: dict[str, Any],
        surface_op: str = "append",
        source_seqs: list[int] | None = None,
    ) -> dict[str, Any]:
        # 记下顺序号、时间、内容，以及是否替代过某些旧消息。
        event = {
            "seq": len(self.events) + 1,
            "time": datetime.now(timezone.utc).isoformat(),
            "type": event_type,
            "data": data,
            "surface_op": surface_op,
            "source_seqs": source_seqs or [],
        }
        # 转成单行文本，中文保留原样便于查看。
        line = json.dumps(event, ensure_ascii=False)
        # 从文件末尾接着写，保留以前的历史。
        with self.path.open("a", encoding="utf-8") as stream:
            # 换行让下一条事件可以独立读取。
            stream.write(line + "\n")
            # 把 Python 缓冲区内容交给系统，便于随后打开文件时读到。
            stream.flush()
        # 磁盘写入后再更新当前会话的事件清单。
        self.events.append(event)
        # 交回带有序号的记录，其他步骤可按序号引用。
        return event

    # 用一条新消息代替模型需要阅读的若干旧消息。
    def replace(
        self,
        source_seqs: list[int],
        event_type: str,
        data: dict[str, Any],
    ) -> dict[str, Any]:
        """Fold a range of message nodes into one node (compaction)."""
        # 只追加替换关系，原始事件仍保留在文件里。
        return self.append(event_type, data, surface_op="replace", source_seqs=source_seqs)

    # 从完整运行日志挑出给模型看的对话。
    def derive_messages(self) -> list[dict[str, Any]]:
        """Project surface nodes into the current conversation, honoring
        compaction's replace semantics (shadowed nodes are removed)."""
        # 收集已经被新消息替代的旧序号。
        shadowed: set[int] = set()
        # 先保留用户和助手发言，工具结果稍后单独处理。
        nodes: list[dict[str, Any]] = []
        # 第一遍扫描，后来的替换事件也可能影响前面的内容。
        for event in self.events:
            # 步骤开始和审批等内部记录不直接发给模型。
            if event["type"] in {"user/message", "assistant/message"}:
                # 查看这条新消息是否替代了旧内容。
                if event.get("surface_op") == "replace":
                    # 记下以后不用再展示的原始序号。
                    shadowed.update(event.get("source_seqs", []))
                # 先保存候选消息，等替换范围全部确定再筛选。
                nodes.append(event)

        # 接下来把筛选结果转成模型接受的格式。
        messages: list[dict[str, Any]] = []
        # 按原发言顺序处理候选项。
        for event in nodes:
            # 当前发言已由更新的内容概括。
            if event["seq"] in shadowed:
                # 避免新旧内容重复进入上下文。
                continue
            # 取事件里真正的发言内容。
            data = event["data"]
            # 模型需要知道哪一句来自用户。
            if event["type"] == "user/message":
                # 保留问题正文，删去内部运行信息。
                messages.append({"role": "user", "content": data["content"]})
            # 另一类候选发言来自模型。
            else:
                # 即使只有工具请求也保留助手身份。
                message: dict[str, Any] = {
                    "role": "assistant",
                    "content": data.get("content", ""),
                }
                # 有工具调用时还需要带上对应参数。
                if data.get("tool_calls"):
                    # 保留编号，方便模型把工具结果与请求配对。
                    message["tool_calls"] = data["tool_calls"]
                # 将完整助手消息加入输入。
                messages.append(message)

        # 第二遍单独找工具回执，因此它们集中在消息列表末尾。
        for event in self.events:
            # 只选择有结果的记录，忽略等待审批事件。
            if event["type"] == "tool/result":
                # 读取工具名、结果和错误标志。
                data = event["data"]
                # 用原调用编号说明这个结果属于哪次请求。
                messages.append({
                    "role": "tool",
                    "tool_call_id": data["tool_call_id"],
                    "name": data["name"],
                    "content": data.get("content", ""),
                    "is_error": data.get("is_error", False),
                })
        # 这里不含完整审计过程，查真实先后顺序仍看 events。
        return messages

    # 为替换旧消息提供可引用的原始事件编号。
    def message_event_seqs(self) -> list[int]:
        """Seqs of message-bearing nodes, for compaction source selection."""
        # 只选出用户和助手消息的序号，跳过内部通知。
        return [
            event["seq"] for event in self.events
            if event["type"] in {"user/message", "assistant/message"}
        ]

    # 通过有请求但没有回执来判断还要处理哪些工具。
    def pending_tool_calls(self) -> list[dict[str, Any]]:
        # 先收集已经有结果的调用编号，拒绝也算已有结果。
        completed_ids = {
            event["data"]["tool_call_id"]
            for event in self.events
            if event["type"] == "tool/result"
        }
        # 按发起顺序留下尚无对应结果的工具调用。
        return [
            event["data"]
            for event in self.events
            if event["type"] == "tool/call"
            and event["data"]["id"] not in completed_ids
        ]

    # 给查询接口一次返回会话的几种视图。
    def to_dict(self) -> dict[str, Any]:
        # 同一份日志可同时解释历史、模型输入和未决事项。
        return {
            "session_id": self.session_id,
            "version": self.version,
            "parent_session": self.parent_session,
            "inherited_event_count": self.inherited_event_count,
            "events": self.events,
            "messages": self.derive_messages(),
            "pending_tool_calls": self.pending_tool_calls(),
        }


# 集中管理每个会话对应的文件，提供新建、重开和分支操作。
class SessionStore:
    """Small JSONL persistence provider used by the demo."""

    # 指定这个服务统一保存记录的位置。
    def __init__(self, directory: Path) -> None:
        # 后面按会话编号在此处拼出文件名。
        self.directory = directory
        # 允许在全新的项目目录里首次启动。
        self.directory.mkdir(parents=True, exist_ok=True)

    # 为一次新提问分配独立日志。
    def create(self, session_id: str | None = None) -> Session:
        # 测试可传指定编号，通常自动生成随机编号。
        session_id = session_id or uuid4().hex
        # 让会话对象负责写文件头和后续事件。
        return Session(session_id, self.directory / f"{session_id}.jsonl")

    # 按 Swagger 返回的编号重新打开旧记录。
    def open(self, session_id: str) -> Session:
        # 只接受自动生成的 32 位小写十六进制编号。
        if not re.fullmatch(r"[0-9a-f]{32}", session_id):
            # 拒绝含有路径分隔符等非法字符的输入。
            raise ValueError("session_id 格式不正确")
        # 只有通过格式检查才拼成文件路径。
        path = self.directory / f"{session_id}.jsonl"
        # 没有对应文件就不能继续这次审批或追问。
        if not path.is_file():
            # 让接口层将缺失记录转换为 404。
            raise FileNotFoundError(session_id)
        # 由 Session 从磁盘重新载入原事件。
        return Session(session_id, path)

    # 从某一时刻的完整历史复制一份独立会话。
    def fork(self, parent: Session, session_id: str | None = None) -> Session:
        """Create a child session that records its lineage and copies events."""
        # 分支通常用新编号，后续追加互不影响。
        child_id = session_id or uuid4().hex
        # 把来源会话和复制时的事件总数写进新文件头。
        child = Session(
            child_id,
            self.directory / f"{child_id}.jsonl",
            version=parent.version,
            parent=parent.session_id,
            inherited_event_count=len(parent.events),
        )
        # 按原顺序复制已有事件。
        for event in parent.events:
            # 保留事件内容及其替换关系，让新会话也能还原同样的消息。
            child.append(
                event["type"],
                event["data"],
                surface_op=event.get("surface_op", "append"),
                source_seqs=event.get("source_seqs", []),
            )
        # 后续操作使用分支自己的文件。
        return child
