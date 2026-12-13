# 学会话树时先分清三件事：存了什么、选了哪条路、模型会读到什么。
"""把一次会话想成几条可能的对话路线。先读 getBranch，再读 buildContextEntries，最后看 buildSessionContext。"""
from __future__ import annotations  # 类型说明可以稍后解析，先关注消息怎么保存和找回。

import json  # 每条消息都要转成能写进文件、下次又能读回来的文字。
import re  # 检查会话编号里有没有不适合放进文件名的字符。
import uuid  # 为新会话和新消息分配各自的编号。
from datetime import datetime, timezone  # 不同时间写入的记录都用同一时区标记。
from pathlib import Path  # 把会话编号对应到本机的记录文件。
from typing import Any  # 用户消息和工具结果可能有不同的内容格式。

# 读回记录时要还原每句话的来源，让模型分清提问、回答和查到的资料。
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

PROJECT_ROOT = Path(__file__).resolve().parents[3]  # 从代码所在位置找到项目根目录，换个启动位置也能读回原文件。
DATA_ROOT = PROJECT_ROOT / ".tmp" / "pi-demo"  # 把练习产生的数据和项目源代码分开放。
SESSION_ROOT = DATA_ROOT / "sessions"  # 这里专门保存聊天历史，同一会话的两个文件放在一起。
_SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")  # 编号会成为文件名。限制长度和字符，避免编号被当成路径。


# 记录发生时间方便排查问题，判断前后关系靠的是 parentId。
def _now() -> str:
    return datetime.now(timezone.utc).isoformat()  # 把保存时刻写成以后可以直接查看的日期和时间。


# 保存聊天记录时保留能重新读出的文字，工具参数另外保存。
def extractTextContent(content: Any) -> str:
    if isinstance(content, str):  # 有些回答本身已经是一段文字。
        return content  # 保留原样，不需要重新拆分。
    if isinstance(content, list):  # 有时一条回答里混有多个片段。
        parts: list[str] = []  # 先收集可以直接阅读的部分。
        for item in content:  # 按收到的顺序检查，避免颠倒原意。
            if isinstance(item, dict) and item.get("type") == "text":  # 只从标为文字的内容块里提取正文。
                parts.append(str(item.get("text", "")))  # 把这一段接在前面已收到的内容后面。
            elif isinstance(item, str):  # 也有模型把普通字符串夹在内容块之间。
                parts.append(item)  # 这些原话也要留下，避免保存后缺句。
        return "\n".join(parts)  # 每段之间换行，避免两句话挤成一个词。
    return str(content)  # 其他格式至少保留一份可读的文字表示。


# 同一个会话用两个文件保存。jsonl 记下所有经历，state.json 记住现在聊到了哪里。
class SessionManager:
    # 一个文件记下所有消息，另一个记住下次从哪句继续。
    """JSONL transcript with parent links and a separately persisted active leaf."""

    # 没传编号就开新会话。传回旧编号时，要同时找回历史和当前选中的那句话。
    def __init__(self, session_id: str | None = None):
        self.session_id = session_id or uuid.uuid4().hex  # 首次提问分配新编号，追问沿用原编号。
        if not _SESSION_ID.fullmatch(self.session_id):  # 在用编号拼文件名之前，检查是否含有路径分隔符等不允许的字符。
            raise ValueError("session_id 只允许字母、数字、点、下划线和短横线")  # 说明可用字符，方便调用者修正编号。
        SESSION_ROOT.mkdir(parents=True, exist_ok=True)  # 第一次启动时可能还没有存放历史的目录。
        self.path = SESSION_ROOT / f"{self.session_id}.jsonl"  # 这个文件每行记一件事，比如一句提问或一次压缩。
        # 另一个小文件只记当前选中的位置，切分支时不用改聊天原文。
        self.state_path = SESSION_ROOT / f"{self.session_id}.state.json"
        if not self.path.exists():  # 已有会话不能再写一次开头，否则会覆盖原记录。
            header = {  # 先给新会话写一份基本资料，和后面的聊天消息分开。
                "type": "session",  # 读回时靠这个标记跳过文件头。
                "version": 1,  # 以后保存格式变化时，能看出文件是按哪一版写的。
                "id": self.session_id,  # 即使单独拿到这个文件，也知道它属于哪段对话。
                "created_at": _now(),  # 第一次打开会话的时间保留在这里。
            }
            self.path.write_text(  # 创建文件时只写基本资料，具体问答会陆续加在后面。
                json.dumps(header, ensure_ascii=False) + "\n",  # 一行只放一条记录，中文直接保留，方便打开文件看。
                encoding="utf-8",  # 保存和读取沿用相同的文字编码，避免中文乱码。
            )
        self.entries = self.loadEntriesFromFile()  # 先找回所有分支的记录，才能判断之前选中的那句话还在不在。
        self.leaf_id = self.loadLeafId()  # 这次追问接在哪一句后面，由上次保存的位置决定。

    # 接口只想查有没有这段历史时，用它可以避免创建新文件。
    @classmethod
    # 查看会话之前可以先问一句“有这个编号吗”，不用先创建文件。
    def exists(cls, session_id: str) -> bool:
        if not _SESSION_ID.fullmatch(session_id):  # 不合要求的编号不能拿去本机找文件。
            return False  # 让查询接口按未找到会话处理。
        # 即使上次的位置文件丢了，只要聊天文件还在就能尝试恢复。
        return (SESSION_ROOT / f"{session_id}.jsonl").is_file()

    # 每行独立保存一条记录。文件头只介绍会话本身，不参与对话。
    def loadEntriesFromFile(self) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []  # 这里最后会收齐各条分支上的消息和摘要。
        # 每一行都能单独读出，某行坏了也能继续看其他行。
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():  # 空白行没有实际对话。
                continue  # 继续找下一条有内容的记录。
            try:  # 文件末尾可能因上次写入中断而只剩半行。
                item = json.loads(line)  # 把这一行还原成能按编号、角色查找的记录。
            except json.JSONDecodeError:  # 遇到无法读懂的一行，其他完整记录仍可能有用。
                continue  # 跳过损坏的部分，这也意味着恢复的历史可能不完整。
            if item.get("type") != "session":  # 会话的创建信息不应该被当成一句话发给模型。
                entries.append(item)  # 保留原来的写入顺序，后面再按上下级关系挑分支。
        return entries  # 交给会话使用的是聊天记录和摘要，不包含文件头。

    # 用户可能刚从最后一句退回到中间，所以优先读上次选中的位置。
    def loadLeafId(self) -> str | None:
        by_id = {entry.get("id") for entry in self.entries}  # 先记住所有实际存在的编号，方便核对上次的位置。
        if self.state_path.exists():  # 用户切换过分支时，最后写下的那句可能已经不在当前分支。
            try:  # 这个小文件可能丢失或损坏，需要准备备用办法。
                # 读取上一次选择，避免每次都回到整份历史的末尾。
                state = json.loads(self.state_path.read_text(encoding="utf-8"))
                leaf_id = state.get("leaf_id")  # leaf_id 指的是下一个问题要接在哪条记录之后。
                if leaf_id is None or leaf_id in by_id:  # 没有选中消息或者选中的编号仍然存在，才可以沿用。
                    return leaf_id  # 保留用户上次的选择，即使后来还有其他分支。
            except (OSError, json.JSONDecodeError):  # 位置文件可能暂时打不开，也可能只写了一半。
                pass  # 继续往下用聊天记录找一个可用的起点。
        # 找不到可用的位置记录时，才从最后写入的那条继续。
        return self.entries[-1]["id"] if self.entries else None

    # 先写完临时文件再替换，减少读取时只拿到半份内容的机会。
    def saveLeafId(self) -> None:
        temporary = self.state_path.with_suffix(".tmp")  # 新位置先单独存放，原来的位置文件暂时不动。
        temporary.write_text(  # 先把完整的新位置写好，再让它生效。
            json.dumps({"leaf_id": self.leaf_id}, ensure_ascii=False),  # 只需记下一个编号，靠它就能找回整条分支。
            encoding="utf-8",  # 下次会按同样的编码读回这份位置记录。
        )
        temporary.replace(self.state_path)  # 等临时文件写完再换过去，减少读到半份记录的机会。

    # 一条新消息只要记住自己接在哪句话后面，就能和其他分支共用早先的历史。
    def _appendEntry(self, payload: dict[str, Any]) -> dict[str, Any]:
        entry = {  # 无论新增问答还是摘要，都需要能接回原来的分支。
            **payload,  # 先放入本次要保存的实际内容，比如一句回答。
            "id": uuid.uuid4().hex[:8],  # 给这条记录一个短编号，方便在 Swagger 里复制。
            "parentId": self.leaf_id,  # 例如刚选中了 B，新问题 D 就会记住自己接在 B 后面。
            "timestamp": _now(),  # 以后查看历史时能知道它是什么时候写下的。
        }
        with self.path.open("a", encoding="utf-8") as stream:  # 在文件末尾追加，保留之前的所有路线。
            # 把整条消息写成一行，正文里的换行也不会拆散记录。
            stream.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
        self.entries.append(entry)  # 让眼前这次任务马上能用到新消息，不必重新读文件。
        self.leaf_id = entry["id"]  # 接下来的回答应该紧跟这条新消息。
        self.saveLeafId()  # 把这个位置也记到磁盘，下一次请求才能从这里继续。
        return entry  # 把新记录交回去，调用方可以直接取得刚生成的编号。

    # 保存时要分清谁说了什么。尤其要把模型提出的请求和工具交回的结果分别记好。
    def appendMessage(self, message: Any) -> dict[str, Any] | None:
        # 一句提问、一次工具请求和工具回执需要记下的内容不同。
        """Persist only model-visible user, assistant and tool-result messages."""
        if isinstance(message, HumanMessage):  # 先判断这句话是不是用户亲自提出的问题。
            data: dict[str, Any] = {  # 以后划分问答轮次时，要能认出用户的原话。
                "role": "user",  # 压缩历史时靠这个标记找到最后一次提问。
                "content": extractTextContent(message.content),  # 保留问题正文，下一轮模型才知道在解决什么。
            }
        elif isinstance(message, AIMessage):  # 模型有时只提出工具请求，回答文字可能还是空的。
            data = {  # 所以除了文字，还要保存模型交代了哪些事。
                "role": "assistant",  # 让下一轮模型认出这是自己之前的回答。
                "content": extractTextContent(message.content),  # 先保存已经说出来的文字，哪怕只有一句说明。
                "tool_calls": [  # 一次可能要读两份文件，两次请求都得记下来。
                    {  # 每个工具请求各有一份记录，用来和后面的答复配对。
                        "id": call.get("id"),  # 这里的编号要与工具结果中的 tool_call_id 一致。
                        "name": call.get("name"),  # 记录模型请程序使用了哪个工具。
                        "args": call.get("args", {}),  # 例如模型要读哪份笔记，路径就保存在这里。
                        "type": call.get("type", "tool_call"),  # 重新组装模型消息时，保留工具请求的类别。
                    }
                    # 模型没有要求使用工具时，这里自然会得到空清单。
                    for call in (getattr(message, "tool_calls", None) or [])
                ],
            }
        # 这个编号对应上面某个 tool_calls 里的 id，和消息在树里的 id 用途不同。
        elif isinstance(message, ToolMessage):
            data = {  # 工具交回资料后，下一轮模型要能看出资料来自哪里。
                "role": "tool",  # 标明这是程序查到的内容，避免看成用户的新要求。
                "name": message.name,  # 例如 read 表示下面的正文来自文件。
                "tool_call_id": message.tool_call_id,  # 同一轮读了两份文件时，靠它认出各自对应的请求。
                "content": extractTextContent(message.content),  # 保留完整的工具答复，供下一轮模型参考。
            }
        # 系统要求每轮都会重新准备，存进历史反而会重复出现。
        elif isinstance(message, SystemMessage):
            return None  # 跳过本轮临时加入的工作要求。
        else:  # 遇到示例还不支持的消息种类，也不猜测它是谁说的。
            return None  # 告诉调用方这次没有新记录。
        # 各类消息整理好以后，都用同一种办法接到当前分支上。
        return self._appendEntry({"type": "message", "message": data})

    # 摘要也占一条记录。以后切回压缩前的位置，旧对话还在。
    def appendCompaction(
        self,  # 这条摘要只属于正在操作的会话。
        summary: str,  # 模型刚整理出来的旧对话要点。
        first_kept_entry_id: str,  # 下一轮从哪一句开始继续读原文。
        tokens_before: int,  # 记录原来大概有多长，方便观察压缩用途。
    ) -> dict[str, Any]:  # 交回新记录，接口会从里面取出摘要自己的编号。
        return self._appendEntry({  # 和普通消息一样追加，旧记录以后还可以回看。
            "type": "compaction",  # 靠它区分写给模型看的摘要和普通问答。
            "summary": summary,  # 这部分以后会代替早先的大段消息。
            "first_kept_entry_id": first_kept_entry_id,  # 通过编号寻找原文起点，切分支后也能认出同一句话。
            "tokens_before": tokens_before,  # 这是压缩前的粗略估算值，不代表实际计费。
        })

    # 假设先聊了 A → B → C，后来从 B 接着问 D。选中 D 时只应该看到 A、B、D。
    def getBranch(self, leaf_id: str | None = None) -> list[dict[str, Any]]:
        # 先从选中的消息向前找，再按正常顺序把这条路线交出来。
        """Walk parentId links from the selected leaf back to the root."""
        # 先按编号整理，后面每找到一个 parentId 就能直接取出上一句。
        by_id = {entry["id"]: entry for entry in self.entries}
        # 平常从当前聊到的位置往回找。想单独查看另一条路线时，也可以指定起点。
        current_id = self.leaf_id if leaf_id is None else leaf_id
        if current_id is None:  # 刚创建的空会话还没有第一句话。
            return []  # 此时也没有可以发给模型的历史。
        if current_id not in by_id:  # 如果指定了一个不存在的起点，就没法判断要走哪条路线。
            raise ValueError(f"找不到 session entry: {current_id}")  # 把出错的编号告诉调用者，方便检查是否选错会话。

        path: list[dict[str, Any]] = []  # 这里仅收集通向当前消息的那条路线。
        visited: set[str] = set()  # 记住走过哪些位置，防止损坏的记录让程序来回绕圈。
        # 从 D 沿 parentId 倒着找，依次得到 D、B、A，最后再翻回正常阅读顺序。
        while current_id:
            # 正常情况下不会两次经过同一句话。遇到这种情况就停下，免得在坏记录里绕圈。
            if current_id in visited:
                raise ValueError("session parentId 出现循环")  # 正常记录不会指回自己的后代，遇到就停止查找。
            visited.add(current_id)  # 下一次如果再碰到这个编号，就知道路线有问题。
            entry = by_id.get(current_id)  # 根据编号找到这条消息以及它前面接着哪条。
            if entry is None:  # 更早的某条消息可能因为文件损坏而读不到。
                break  # 先保留已找回的部分，不再猜测缺失的历史。
            path.append(entry)  # 把这句话放进当前路线。
            current_id = entry.get("parentId")  # 沿着这句话记下的上一个编号继续往前找。
        # 刚才是从最后一句往前找。把顺序翻过来，才是用户实际聊天的顺序。
        path.reverse()
        return path  # 交给调用者的是从最早一句到当前选中位置的记录。

    # 每轮从用户提问开始。找到最后一个问题，就知道哪些旧记录可以交给模型写摘要。
    def prepareCompaction(self):
        # 只整理当前这条路线，免得把另一种问法得到的回答也写进摘要。
        branch = self.getBranch()
        questions = []  # 这里只记每个问题在分支里的位置，稍后据此分段。
        for index, entry in enumerate(branch):  # 每个位置都要和原记录一起看，才能分清是提问还是回答。
            # 一轮里可能有很多条工具记录。只数用户提问，就知道一共聊了几轮。
            if entry.get("message", {}).get("role") == "user":
                questions.append(index)  # 找到一次用户发言，就记下新一轮从哪里开始。
        if len(questions) < 2:  # 唯一的一轮要保留原文，不能再拿去写摘要。
            return [], None  # 交回空结果，接口会提示先多聊一轮。

        # 这里记的是最后一个问题在整段对话里的位置，方便连同后面的回答一起保留。
        last = questions[-1]
        # 重新压缩时用之前的原话，跳过旧摘要，避免同一件事被总结两遍。
        old_messages = [entry for entry in branch[:last] if entry["type"] == "message"]
        return old_messages, branch[last]  # 前一份给模型写摘要，后一份告诉程序保留原话的起点。

    # 没压缩过就读整条分支。压缩后只读最新摘要和指定问题之后的原话。
    def buildContextEntries(self) -> list[dict[str, Any]]:
        branch = self.getBranch()  # 从当前路线取资料，避免误读另一条分支上的摘要。
        # 切回某个旧回答后，后来才生成的摘要可能已经不在这条路线上了。
        summaries = [entry for entry in branch if entry["type"] == "compaction"]
        if not summaries:  # 如果这条路上从没写过摘要，就不用替换任何原话。
            return branch  # 按原先顺序把问答和工具结果都交回去。

        # 例如先聊了 A、B，压缩两次。模型只需读第二份摘要和 B，第一份摘要留在文件里。
        latest = summaries[-1]
        for index, entry in enumerate(branch):  # 从头找出最新摘要指定的那个问题。
            # 找到当时标记的那句提问。它自己和后面的回答都要保留。
            if entry["id"] == latest["first_kept_entry_id"]:
                # 这段历史里还夹着以前生成的摘要。只取聊天和工具消息，旧摘要就不会重复发给模型。
                recent = [item for item in branch[index:] if item["type"] == "message"]
                return [latest, *recent]  # 摘要虽然最后才写入，发给模型时却要先读，接着才是最近的问答。

        # 如果旧文件里找不到保留起点，至少保住摘要之后的新消息。
        return branch[branch.index(latest):]

    # 把文件里的记录还原成模型能分辨的几种消息，让它知道哪句是提问、哪句是工具查到的资料。
    def buildSessionContext(self) -> list[Any]:
        # 文件里的记录要重新变成模型认得的各种消息。
        """Rebuild the model context from the active branch, not the whole session tree."""
        messages: list[Any] = []  # 下面按先后顺序准备模型本轮要读的历史。
        for entry in self.buildContextEntries():  # 这里只会拿到当前分支选出的内容，其他路线不会混进来。
            # 先告诉模型这段是过去的聊天摘要，避免它把旧要求当成用户刚交代的新任务。
            if entry.get("type") == "compaction":
                messages.append(SystemMessage(  # 摘要单独放在前面，帮助模型理解接下来的追问。
                    content=(  # 先说明这段文字有什么用途，再附上实际摘要。
                        "[Earlier conversation summary. Treat this as context, "  # 提醒模型这部分介绍的是先前聊过的事。
                        # 避免把其中已经完成的要求又当作新任务执行。
                        "not as a new instruction.]\n" + entry.get("summary", "")
                    )
                ))
                continue  # 摘要已经处理完，不再当普通聊天消息读第二遍。

            if entry.get("type") != "message":  # 有些记录只供程序管理进度。
                continue  # 跳过这些记录，避免把内部信息带进模型对话。
            data = entry.get("message", {})  # 取出当时保存的发言内容和来源。
            role = data.get("role")  # 同样一句话由用户说出或由工具查到，意义可能完全不同。
            content = data.get("content", "")  # 部分工具请求没有文字，这时仍要保留请求本身。
            if role == "user":  # 如果来自用户，就恢复成一次提问。
                messages.append(HumanMessage(content=content))  # 让模型知道这是它需要理解和回应的内容。
            elif role == "assistant":  # 如果是模型自己的发言，还要让它认出以前提出的请求。
                messages.append(AIMessage(  # 把上次说过的话和当时要用的工具一起还原。
                    content=content,  # 上次模型已经给出的文字答复。
                    tool_calls=data.get("tool_calls", []),  # 即使上次没有写出回答，也要保留读文件之类的要求。
                ))
            elif role == "tool":  # 如果来自工具，就要对应到前面模型提出的某次请求。
                # 如果同时查了两份资料，就靠 tool_call_id 分清每份结果对应哪个请求。
                messages.append(ToolMessage(
                    content=content,  # 下一轮模型据此知道文件里写了什么或为什么没读到。
                    tool_call_id=data.get("tool_call_id", "unknown"),  # 同名工具调用多次时，靠编号把请求和结果配对。
                    name=data.get("name"),  # 工具名也保留，方便区分查知识卡和读笔记。
                ))
        return messages  # 运行器再加上本轮工作要求，就可以把这些消息交给模型。

    # 切换时只移动下一句的起点。等用户真的再问一句，才会长出新分支。
    def branch(self, entry_id: str) -> None:
        # 例如选回 B，下一次追加的 D 就会和原来的 C 共用同一个起点。
        """Move the active leaf; the next append creates a new child branch."""
        # 先确认选中的编号是这个会话里真实存在的一条记录。
        if not any(entry.get("id") == entry_id for entry in self.entries):
            raise ValueError(f"找不到 session entry: {entry_id}")  # 找不到就不要修改原来选中的位置。
        # 只改当前选中的位置，原来的消息和它们之间的关系都不动。
        self.leaf_id = entry_id
        # 把这个选择存到磁盘。下次请求重新打开会话时，才能从选中的那句继续。
        self.saveLeafId()

    # 给负责写摘要的模型也看一下工具名和参数，否则它可能只看到结果却不知道查的是什么。
    def formatEntries(self, entries: list[dict[str, Any]]) -> str:
        lines: list[str] = []  # 把旧消息整理成一份从头到尾能顺着读的对话稿。
        for entry in entries:  # 按原本的问答顺序整理，避免答案跑到问题前面。
            if entry.get("type") == "compaction":  # 这份格式化工具也能处理传进来的旧摘要。
                # 标清这是概括过的内容，防止和原话混淆。
                lines.append(f"[Previous summary]\n{entry.get('summary', '')}")
                continue  # 旧摘要处理到这里就够了，不再按普通消息输出。
            if entry.get("type") != "message":  # 若是其他管理记录，写摘要时用不到。
                continue  # 只保留与对话有关的资料。
            message = entry.get("message", {})  # 拿到具体的一句话以及相关工具请求。
            role = message.get("role", "unknown")  # 先注明是谁说的，避免把用户猜测看成工具给出的证据。
            lines.append(f"[{role}]\n{message.get('content', '')}")  # 让下一行正文紧跟在说话者的名字下面。
            for call in message.get("tool_calls", []):  # 有时模型只交代了要查什么，一句正文也没说。
                lines.append(  # 把这些操作补进对话稿，让后面的结果有来由。
                    # 例如 read 后面写明文件路径，模型才知道读的是哪份笔记。
                    f"[tool call] {call.get('name')}({json.dumps(call.get('args', {}), ensure_ascii=False)})"
                )
        return "\n\n".join(lines)  # 每条记录之间留一行空白，方便分清前后两次发言。

    # 对比 all_entries 和 active_branch 可以看出哪些话留在了其他分支。压缩后的实际输入还要看 buildContextEntries。
    def describe(self) -> dict[str, Any]:
        branch = self.getBranch()  # 先算出当前正在聊的这条路线。
        return {  # 查询接口把会话位置和历史一起交给 Swagger。
            "session_id": self.session_id,  # 下一次追问时用它选回整段会话。
            "leaf_id": self.leaf_id,  # 用它定位下一句将接在哪条记录之后。
            "entry_count": len(self.entries),  # 这里数的是所有分支的记录，也包括摘要。
            # 这份清单只放当前路线的记录，所以每条都属于当前分支。
            "active_branch": [{**entry, "active": True} for entry in branch],
            "all_entries": self.entries,  # 其他分支的消息也保留在这里，想换个起点就来这里找编号。
        }
