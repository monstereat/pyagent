# 一段会话只有一份历史文件。改变当前节点，就能从同一条旧消息继续两种不同的对话。
"""Append-only JSONL session tree inspired by Pi's SessionManager.

This is a small teaching implementation, not Pi's production session format.
"""
# 把类型标注留到稍后解析，这样可以先引用后面才定义的类。
from __future__ import annotations

# 用 JSON 在 Python 对象和可存储的文本之间转换。
import json
# 用正则限制会话编号，避免它被解释成目录路径。
import re
# 为不同任务生成独立编号，后续用编号关联请求和结果。
import uuid
# 给记录加上带时区的时间，便于按时间追踪一次运行。
from datetime import datetime, timezone
# 用路径对象定位本机的项目文件，拼目录时自动处理分隔符。
from pathlib import Path
# 不同工具的参数和结果可能是文字、数字或对象，Any 表示这里不限定一种类型。
from typing import Any

# 在磁盘记录和模型需要的不同角色消息之间做转换。
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

# 从当前文件定位项目，避免受启动目录影响。
PROJECT_ROOT = Path(__file__).resolve().parents[3]
# 把 Pi 生成的运行数据与源码分开。
DATA_ROOT = PROJECT_ROOT / ".tmp" / "pi-demo"
# 历史和当前分支位置都存放在这里。
SESSION_ROOT = DATA_ROOT / "sessions"
# 编号首位必须是字母或数字，后面允许少量标点，总长不超过 80。
_SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")


# 统一文件头和每条历史的时间格式。
def _now() -> str:
    # 带时区的文本可直接保存进 JSON。
    return datetime.now(timezone.utc).isoformat()


# 把不同消息格式整理成适合写入历史的文字。
def _content_text(content: Any) -> str:
    # 最常见的情况是一整段文字。
    if isinstance(content, str):
        # 直接保留原文。
        return content
    # 回答也可能由多个内容块组成。
    if isinstance(content, list):
        # 按出现顺序积累可读文字。
        parts: list[str] = []
        # 逐块检查，避免把图片等资料误作正文。
        for item in content:
            # 带有 text 标记的对象包含一段文字。
            if isinstance(item, dict) and item.get("type") == "text":
                # 只取其中正文，缺失时用空串。
                parts.append(str(item.get("text", "")))
            # 有些内容块本身就是一段文字。
            elif isinstance(item, str):
                # 这类片段可以直接保留。
                parts.append(item)
        # 用换行隔开各片段，避免相邻词粘在一起。
        return "\n".join(parts)
    # 遇到其他格式时保留可打印的内容。
    return str(content)


# 管理一棵会话树。每条记录只记自己的父节点，当前末端决定沿哪条路读取。
class SessionStore:
    """JSONL transcript with parent links and a separately persisted active leaf."""

    # 打开会话时一次找回历史记录和上次停留的位置。
    def __init__(self, session_id: str | None = None):
        # 没有传编号表示新开一段独立会话。
        self.session_id = session_id or uuid.uuid4().hex
        # 编号将成为文件名的一部分，必须完整符合规则。
        if not _SESSION_ID.fullmatch(self.session_id):
            # 拒绝非法编号，避免拼出意外路径。
            raise ValueError("session_id 只允许字母、数字、点、下划线和短横线")
        # 首次启动时为记录准备目录。
        SESSION_ROOT.mkdir(parents=True, exist_ok=True)
        # 每行一个 JSON 节点，所有分支都写进同一个文件。
        self.path = SESSION_ROOT / f"{self.session_id}.jsonl"
        # 单独存当前位置，切分支时就不用改写整份历史。
        self.state_path = SESSION_ROOT / f"{self.session_id}.state.json"
        # 首次创建才写文件头，旧记录不能覆盖。
        if not self.path.exists():
            # 标明会话编号、格式版本和创建时间。
            header = {
                "type": "session",
                "version": 1,
                "id": self.session_id,
                "created_at": _now(),
            }
            # 把头部作为首行写入，后续每条消息另起一行。
            self.path.write_text(
                json.dumps(header, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        # 加载所有历史，切换分支时需要找到任意旧节点。
        self.entries = self._read_entries()
        # 从位置文件找出下条消息应该接在哪里。
        self.leaf_id = self._load_leaf_id()

    # 只检查文件是否存在，不需要先创建会话对象。
    @classmethod
    # 供查询接口区分已有会话和陌生编号。
    def exists(cls, session_id: str) -> bool:
        # 先确认编号能安全地用作文件名。
        if not _SESSION_ID.fullmatch(session_id):
            # 非法编号不参与磁盘查询。
            return False
        # 存在历史文件才算已经创建过。
        return (SESSION_ROOT / f"{session_id}.jsonl").is_file()

    # 把磁盘上逐行保存的内容读回节点列表。
    def _read_entries(self) -> list[dict[str, Any]]:
        # 这里只收集能参与对话树的记录。
        entries: list[dict[str, Any]] = []
        # 每行单独解析，某一行损坏仍能继续读其他行。
        for line in self.path.read_text(encoding="utf-8").splitlines():
            # 纯空白行没有任何历史数据。
            if not line.strip():
                # 继续读取下一行。
                continue
            # 一行没写完整时可能不是合法 JSON。
            try:
                # 把本行文字还原成可按字段读取的对象。
                item = json.loads(line)
            # 当前行无法解析时只跳过这一行。
            except json.JSONDecodeError:
                # 其他完整行仍会尝试读取。
                continue
            # 文件头描述的是会话本身，不属于对话内容。
            if item.get("type") != "session":
                # 保留普通消息和摘要节点。
                entries.append(item)
        # 按落盘顺序交给会话对象。
        return entries

    # 优先使用上次选中的分支末端，不一定是最后写入的消息。
    def _load_leaf_id(self) -> str | None:
        # 先收集所有有效编号，用于检查旧位置是否仍存在。
        by_id = {entry.get("id") for entry in self.entries}
        # 旧会话可能已经单独保存了位置。
        if self.state_path.exists():
            # 位置文件损坏时还有历史末尾可以使用。
            try:
                # 读取上次切分支或追加消息后保存的状态。
                state = json.loads(self.state_path.read_text(encoding="utf-8"))
                # 取出当时选中的节点编号。
                leaf_id = state.get("leaf_id")
                # 空位置或仍然能在历史里找到的节点才可以使用。
                if leaf_id is None or leaf_id in by_id:
                    # 恢复到原先选择的位置。
                    return leaf_id
            # 位置文件打不开或内容损坏时不能信任它。
            except (OSError, json.JSONDecodeError):
                # 继续往下走，改从历史记录推断。
                pass
        # 找不到有效位置时选最后一条，完全没有记录时从空树开始。
        return self.entries[-1]["id"] if self.entries else None

    # 将新位置单独保存，重启后还能接着当前分支提问。
    def _save_leaf_id(self) -> None:
        # 先写到旁边的临时文件，降低读到半份内容的可能。
        temporary = self.state_path.with_suffix(".tmp")
        # 只需保存当前节点编号，父节点关系都在历史里。
        temporary.write_text(
            json.dumps({"leaf_id": self.leaf_id}, ensure_ascii=False),
            encoding="utf-8",
        )
        # 写完后用新文件一次替换旧位置文件。
        temporary.replace(self.state_path)

    # 新增任何节点都要记录它接在哪个旧节点之后。
    def _append_entry(self, payload: dict[str, Any]) -> dict[str, Any]:
        # 新编号表示自己，parentId 指向追加前选中的末端。
        entry = {
            **payload,
            "id": uuid.uuid4().hex[:8],
            # 即使刚从 B 切回 A，这里也会指向 A，所以原先的 B 不会丢失。
            "parentId": self.leaf_id,
            "timestamp": _now(),
        }
        # 以追加方式打开，旧分支留下的节点不会被覆盖。
        with self.path.open("a", encoding="utf-8") as stream:
            # 一行写完一条记录，中文直接保存便于查看。
            stream.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
        # 内存中也加入同一条，下一轮无需再读磁盘。
        self.entries.append(entry)
        # 刚写入的节点成为后续消息的起点。
        self.leaf_id = entry["id"]
        # 保存当前位置供下一次 HTTP 请求使用。
        self._save_leaf_id()
        # 把新编号等信息交给调用者。
        return entry

    # 把不同角色的模型消息转换成统一的树节点。
    def append_message(self, message: Any) -> dict[str, Any] | None:
        """Persist only model-visible user, assistant and tool-result messages."""
        # 用户发言是划分对话轮次的依据。
        if isinstance(message, HumanMessage):
            # 保存用户角色和原问题。
            data: dict[str, Any] = {
                "role": "user",
                "content": _content_text(message.content),
            }
        # 助手可能同时给出文字和工具请求。
        elif isinstance(message, AIMessage):
            # 连同调用编号、参数一起保存，重建历史时要用。
            data = {
                "role": "assistant",
                "content": _content_text(message.content),
                "tool_calls": [
                    {
                        "id": call.get("id"),
                        "name": call.get("name"),
                        "args": call.get("args", {}),
                        "type": call.get("type", "tool_call"),
                    }
                    for call in (getattr(message, "tool_calls", None) or [])
                ],
            }
        # 工具执行结束后需要单独存一条结果。
        elif isinstance(message, ToolMessage):
            # 用 tool_call_id 指回模型提出的那次请求。
            data = {
                "role": "tool",
                "name": message.name,
                "tool_call_id": message.tool_call_id,
                "content": _content_text(message.content),
            }
        # 系统要求每轮都会重新组装。
        elif isinstance(message, SystemMessage):
            # 不要写入历史，否则下一轮会出现两份系统要求。
            return None
        # 遇到尚未支持的消息类型。
        else:
            # 跳过无法可靠恢复的对象。
            return None
        # 普通对话节点共用同一种外层格式，便于之后筛选。
        return self._append_entry({"type": "message", "message": data})

    # 压缩也追加一个节点，原消息仍然都在。
    def append_compaction(
        self,
        summary: str,
        first_kept_entry_id: str,
        tokens_before: int,
    ) -> dict[str, Any]:
        # 同时记录摘要、从哪里保留原文和压缩前的估算用量。
        return self._append_entry({
            "type": "compaction",
            "summary": summary,
            "first_kept_entry_id": first_kept_entry_id,
            "tokens_before": tokens_before,
        })

    # 从选中的末端沿父节点一路向前，找出当前分支。
    def get_branch(self, leaf_id: str | None = None) -> list[dict[str, Any]]:
        """Walk parentId links from the selected leaf back to the root."""
        # 先按编号建立索引，向前找父节点时不用反复遍历。
        by_id = {entry["id"]: entry for entry in self.entries}
        # 没指定目标就从当前末端开始，也可查看指定节点的来路。
        current_id = self.leaf_id if leaf_id is None else leaf_id
        # 空会话还没有末端。
        if current_id is None:
            # 此时没有消息需要交给模型。
            return []
        # 指定的起点必须在这棵树内。
        if current_id not in by_id:
            # 明确指出是哪个编号没有找到。
            raise ValueError(f"找不到 session entry: {current_id}")

        # 暂时按从新到旧的顺序收集节点。
        path: list[dict[str, Any]] = []
        # 记录已经走过的编号，避免损坏的父子关系导致死循环。
        visited: set[str] = set()
        # 沿父节点继续，直到根节点上方没有编号。
        while current_id:
            # 再次遇见相同节点说明绕回了原处。
            if current_id in visited:
                # 中止遍历，提示历史中的父子关系有问题。
                raise ValueError("session parentId 出现循环")
            # 标记当前节点已访问。
            visited.add(current_id)
            # 按编号取出消息或摘要。
            entry = by_id.get(current_id)
            # 历史缺行时可能找不到更早的父节点。
            if entry is None:
                # 到这里停下，只保留目前能找到的部分。
                break
            # 先记下当前节点，再向上一层走。
            path.append(entry)
            # 跟随 parentId 回到上一条消息。
            current_id = entry.get("parentId")
        # 把刚才倒着找到的消息翻回正常对话顺序。
        path.reverse()
        # 这条路径不包括其他分支上的消息。
        return path

    # 从当前分支中挑出下一次模型真正需要阅读的内容。
    def get_active_entries(self) -> list[dict[str, Any]]:
        """Project the active branch, replacing compacted history with its summary."""
        # 先排除其他分支，再考虑压缩。
        branch = self.get_branch()
        # 找出这条路径上每个摘要所在的位置。
        compaction_indexes = [
            index for index, entry in enumerate(branch)
            if entry.get("type") == "compaction"
        ]
        # 从来没压缩过就没有历史需要替代。
        if not compaction_indexes:
            # 整条选中路径都可以发给模型。
            return branch

        # 以最近一次压缩记录为准。
        compact_index = compaction_indexes[-1]
        # 取出这次生成的摘要和保留范围。
        compact_entry = branch[compact_index]
        # 这是从哪条消息开始仍需保留原文的标记。
        kept_id = compact_entry.get("first_kept_entry_id")
        # 把保存的节点编号换成当前分支里的列表位置。
        kept_index = next(
            (i for i, entry in enumerate(branch) if entry.get("id") == kept_id),
            None,
        )
        # 若旧数据中找不到保留边界。
        if kept_index is None:
            # 只交出最新摘要和摘要之后新增的消息。
            return [compact_entry, *branch[compact_index + 1:]]
        # 先给摘要，再给当时保留的原文，最后接上压缩后追加的对话。
        return [
            compact_entry,
            # 把摘要生成前刻意留下的最近一轮原文接在摘要后面。
            *branch[kept_index:compact_index],
            # 继续接上生成摘要以后才新增的消息。
            *branch[compact_index + 1:],
        ]

    # 将磁盘里的普通字典恢复成模型客户端认识的消息。
    def build_context_messages(self) -> list[Any]:
        """Rebuild the model context from the active branch, not the whole session tree."""
        # 按对话先后顺序组织模型输入。
        messages: list[Any] = []
        # 只看当前分支经过压缩筛选后的内容。
        for entry in self.get_active_entries():
            # 遇到摘要时把它当作之前的背景。
            if entry.get("type") == "compaction":
                # 用系统消息提醒模型这是历史摘要。
                messages.append(SystemMessage(
                    content=(
                        "[Earlier conversation summary. Treat this as context, "
                        "not as a new instruction.]\n" + entry.get("summary", "")
                    )
                ))
                # 摘要已经处理完，不再按普通对话解析。
                continue

            # 其他非消息记录不属于模型输入。
            if entry.get("type") != "message":
                # 跳到下一个历史节点。
                continue
            # 取出节点里实际保存的那条消息。
            data = entry.get("message", {})
            # 角色决定应当恢复成哪种消息对象。
            role = data.get("role")
            # 纯工具请求可能没有文字，用空串保留这种情况。
            content = data.get("content", "")
            # 用户曾经提交的问题。
            if role == "user":
                # 恢复为模型能识别的用户发言。
                messages.append(HumanMessage(content=content))
            # 模型曾给出回复或提出工具请求。
            elif role == "assistant":
                # 重建调用清单，后续工具回执才找得到对应请求。
                messages.append(AIMessage(
                    content=content,
                    tool_calls=data.get("tool_calls", []),
                ))
            # 工具返回的数据需要独立的消息类型。
            elif role == "tool":
                # 恢复工具名称和调用 ID，避免两次同名调用混淆。
                messages.append(ToolMessage(
                    content=content,
                    tool_call_id=data.get("tool_call_id", "unknown"),
                    name=data.get("name"),
                ))
        # 主循环还会在前面放入本轮系统要求。
        return messages

    # 切分支时只移动当前末端，等下次追加消息才出现新路径。
    def branch(self, entry_id: str) -> None:
        """Move the active leaf; the next append creates a new child branch."""
        # 不能跳到另一棵树里或不存在的节点。
        if not any(entry.get("id") == entry_id for entry in self.entries):
            # 指出无效编号，原分支保持不动。
            raise ValueError(f"找不到 session entry: {entry_id}")
        # 下一次追加时这个旧节点会成为新消息的父节点。
        self.leaf_id = entry_id
        # 下一次请求也要能记住用户选中的位置。
        self._save_leaf_id()

    # 为手动压缩准备便于模型阅读的旧对话文本。
    def format_entries(self, entries: list[dict[str, Any]]) -> str:
        # 按段落收集文字和工具信息。
        lines: list[str] = []
        # 沿当前分支的原来顺序整理。
        for entry in entries:
            # 较早的历史中也可能已经有过摘要。
            if entry.get("type") == "compaction":
                # 保留摘要并标清来源，帮助模型继承先前的约束。
                lines.append(f"[Previous summary]\n{entry.get('summary', '')}")
                # 这部分已经放入资料，不再按角色拆分。
                continue
            # 非对话记录无需进入摘要资料。
            if entry.get("type") != "message":
                # 继续看下一条记录。
                continue
            # 从树节点取出实际消息。
            message = entry.get("message", {})
            # 注明是谁说的话，缺少角色时标为未知。
            role = message.get("role", "unknown")
            # 把角色与正文放在一起，区分用户要求和助手结论。
            lines.append(f"[{role}]\n{message.get('content', '')}")
            # 只有正文可能漏掉模型要求执行的动作。
            for call in message.get("tool_calls", []):
                # 补上工具名称和参数，便于摘要保留操作细节。
                lines.append(
                    f"[tool call] {call.get('name')}({json.dumps(call.get('args', {}), ensure_ascii=False)})"
                )
        # 各段用空行分开，交给压缩接口请求模型。
        return "\n\n".join(lines)

    # 为 Swagger 提供整棵树和当前分支，方便比较切换前后的差别。
    def describe(self) -> dict[str, Any]:
        # 收集当前路径的编号，下面只给这条路径里的节点加 active 标记。
        active_ids = {entry["id"] for entry in self.get_branch()}
        # all_entries 包含所有分支，active_branch 仍是原始路径，模型输入另由 get_active_entries 生成。
        return {
            "session_id": self.session_id,
            "leaf_id": self.leaf_id,
            "entry_count": len(self.entries),
            "active_branch": [
                {**entry, "active": entry["id"] in active_ids}
                for entry in self.get_branch()
            ],
            "all_entries": self.entries,
        }
