# 这里可以看到模型说的工具名最后对应哪个 Python 函数。
"""假如模型说“读一下笔记”，真正打开文件的是这里的 read。"""
from __future__ import annotations  # 让类型说明不影响工具函数的加载顺序。

from pathlib import Path  # 用同一种方式找到笔记和技能文件的真实位置。

from langchain_core.tools import StructuredTool  # 把普通函数连同使用说明一起交给模型。
from pydantic import BaseModel, Field  # 模型交来的参数先按这里的要求检查。

from .session import DATA_ROOT  # 笔记和会话都放在练习数据目录下。
from .resources import SKILLS_ROOT  # 技能教材单独存放，不能当成可编辑的笔记。

WORKSPACE_ROOT = DATA_ROOT / "workspace"  # 写笔记时用这个目录，方便和项目源码分开。


# 先算出文件最终落在哪里，避免路径看起来以 workspace 开头，实际却绕到目录外。
def resolveUnder(root: Path, relative_path: str) -> Path:
    root = root.resolve()  # 先确定允许访问的目录实际在哪里。
    candidate = (root / relative_path).resolve()  # 再查看目标最终指向哪里，包括路径里的上级目录和链接。
    if candidate != root and root not in candidate.parents:  # 最终位置必须是指定目录本身或它下面的内容。
        raise ValueError("路径越界：只能访问 Demo 允许的目录")  # 越过范围时到此为止，不去打开文件。
    return candidate  # 后面的读写操作使用检查过的真实位置。


# skills 放教学材料，workspace 放自己的笔记。一次最多交给模型 8000 个字符。
def read(path: str) -> str:
    """读取已注册的 Skill，或 Demo workspace 中的文件。"""  # 模型用同一个 read 工具就能查教材和自己的笔记。
    if path.startswith("skills/"):  # 路径以 skills/ 开头时，去找配套教材。
        # 去掉已经代表教材目录的前缀，避免重复拼出两个 skills。
        target = resolveUnder(SKILLS_ROOT, path.removeprefix("skills/"))
    elif path.startswith("workspace/"):  # 如果模型要看刚写的笔记，就改去工作目录找。
        target = resolveUnder(WORKSPACE_ROOT, path.removeprefix("workspace/"))  # 即使开头正确，也要核对最终位置。
    else:  # 遇到其他路径，不猜测模型想去哪个目录。
        raise ValueError("read 只允许读取 skills/ 或 workspace/ 下的文件")  # 把允许的两种写法告诉模型，方便纠正下一次请求。

    if not target.is_file():  # 目标也可能是目录，不能当作一篇笔记读取。
        raise FileNotFoundError(f"文件不存在: {path}")  # 让模型知道没找到哪份资料，避免它猜测文件内容。
    return target.read_text(encoding="utf-8")[:8000]  # 只把前 8000 个字符带进对话，长文件的末尾可能看不到。


# 就算扩展已经检查过，真正落盘前还要再查一次。技能文件只能读，不能在这里改。
def write(path: str, content: str) -> str:
    """只允许写入 Demo workspace，禁止访问项目源代码和密钥文件。"""  # 写入的范围比读取更小，技能教材不允许改。
    if not path.startswith("workspace/"):  # 先判断模型是否明确指定了练习目录。
        raise ValueError("write 只允许写入 workspace/ 下的文件")  # 没指定就停下，让模型换一个保存位置。
    relative = path.removeprefix("workspace/")  # 接下来只需要检查工作目录里面那段路径。
    # 逐层看目录名，避免笔记被写进配置或依赖目录。
    if any(part in {".env", ".git", "node_modules"} for part in Path(relative).parts):
        raise ValueError("目标路径被保护")  # 触及保护范围时，后面的文件操作都不会运行。
    target = resolveUnder(WORKSPACE_ROOT, relative)  # 最后再检查有没有通过上级目录绕到工作区外。
    target.parent.mkdir(parents=True, exist_ok=True)  # 比如第一次保存到 notes/ 时，先为笔记准备好这个目录。
    target.write_text(content, encoding="utf-8")  # 这一步真正修改磁盘上的文件，同名文件会被新正文覆盖。
    return f"已写入 {path}（{len(content)} 个字符）"  # 模型拿到保存位置和字数后，可以再请求 read 核对内容。


# 这里查的是随 Demo 写好的知识卡，适合看工具调用过程，查不到项目最新改动。
def lookup_architecture(topic: str) -> str:
    """查询本 Demo 内置的 Pi 架构知识卡，不执行联网搜索。"""  # 适合演示查资料的过程，不能用它判断上游最近改了什么。
    cards = {  # 按主题存好答案，模型只需要给出对应的英文主题名。
        "agent-loop": (  # 例子一，为什么一次用户提问会让模型工作好几轮？
            "Agent Loop：构建请求上下文 -> 调用模型 -> 记录 assistant 消息 -> "  # 模型先根据对话决定还需要什么资料。
            "执行工具调用 -> 记录 toolResult -> 有工具结果时继续下一轮；没有工具调用时结束。"  # 程序查到资料交回去，模型才有条件继续回答。
        ),
        "session-tree": (  # 例子二，为什么回到旧回答重新提问时，原来的问法还在？
            "Session：JSONL append-only 记录消息和状态事件。每条 entry 有 id/parentId；"  # 每条记录都记得自己接在哪一句后面。
            "active leaf 决定当前分支。回到旧 entry 后继续写，会形成新分支，不删除旧历史。"  # 选择另一个起点，就能沿着不同的路线继续聊。
        ),
        "context": (  # 例子三，模型下次会看到哪些资料？
            "Context：模型只接收 active branch 投影，不是 session 文件里的所有分支。"  # 只沿着用户选中的那条路线取历史。
            "系统提示、工具定义、项目上下文和按需加载的 Skill 也会参与请求组装。"  # 还要加上本轮工作要求和可以使用的工具。
        ),
        "compaction": (  # 例子四，对话太长时，哪部分可以省下来？
            # 这里介绍压缩的用途。本练习需要自己调用 compact 触发。
            "Compaction：上下文接近窗口上限时生成摘要 entry，并记录 firstKeptEntryId。"
            "原始历史仍保留在 session tree，后续模型请求使用摘要加保留边界之后的消息。"  # 原话留在本地，发给模型的是摘要和近期对话。
        ),
        "extensions": (  # 例子五，如何给助手增加能力？
            "本 Demo 的 Extensions 可注册模型工具、调整每轮模型上下文、"  # 可以增加工具，也可以补充临时提示。
            "监听生命周期事件和拦截工具调用。扩展代码拥有宿主进程权限。"  # 扩展能在写文件之前介入，因此只应该装可信的扩展。
        ),
        "skills": (  # 例子六，为什么开始时不把所有教材都交给模型？
            "Skills：启动时只把 name/description/path 放进 system prompt；"  # 先列出教材的名字和用途，供模型选择。
            "模型判断相关时再通过 read 工具加载完整 SKILL.md，减少常驻上下文。"  # 需要某一份时才花费输入空间去读正文。
        ),
    }
    key = topic.strip().lower().replace("_", "-")  # agent_loop 和 agent-loop 都能查到同一张卡。
    # 查不到时给出可选主题，模型就知道下一轮如何重试。
    return cards.get(key, "可查询主题：agent-loop、session-tree、context、compaction、extensions、skills。")


# 读文件只需告诉程序去哪找。
class ReadArgs(BaseModel):
    # 比如 skills/pi-core/SKILL.md，前缀决定从哪里开始找。
    path: str = Field(description="skills/... 或 workspace/... 路径")


# 写文件还得带上完整正文，原有内容会被替换。
class WriteArgs(BaseModel):
    # 比如 workspace/notes.md，写完可以用同一路径读回。
    path: str = Field(description="必须以 workspace/ 开头")
    content: str = Field(description="要写入的文本内容")  # 要提供保存后的完整内容，只传新增段落会丢掉旧文字。


# 查知识卡时要给主题名，例如 session-tree。
class LookupArgs(BaseModel):
    # 第一次可以试 agent-loop，看看工具如何解释问答循环。
    topic: str = Field(description="架构主题，例如 agent-loop 或 session-tree")


# 模型看到的是名称、说明和参数要求。以 read 为例，最后实际运行的是 read。
def createCodingTools() -> list[StructuredTool]:
    return [  # 下面是模型开局就能选的三个工具，扩展还可以再加。
        StructuredTool.from_function(  # 把读文件的实际做法和使用说明放在一起。
            func=read,  # 收到请求时由这个函数检查位置并打开文件。
            name="read",  # 模型只要说 read，运行器就能找到上面的函数。
            description="读取 Skill 指令文件，或读取 Demo workspace 中的文件。",  # 说明能读哪两类文件，帮助模型选对工具。
            args_schema=ReadArgs,  # 读文件只要求提供路径。
        ),
        StructuredTool.from_function(  # 写笔记要比读笔记多交一份正文。
            func=write,  # 这里的函数负责检查路径并保存正文。
            name="write",  # 模型用 write 表达保存意图。
            description="将文本写入 Demo workspace。不能修改项目源代码。",  # 提前告诉模型写入范围，真正写入时还会再检查。
            args_schema=WriteArgs,  # 路径和正文都要提供，缺一项就不能按要求调用。
        ),
        StructuredTool.from_function(  # 只问概念时，可以直接查内置知识卡。
            func=lookup_architecture,  # 实际从上面的主题清单里找答案。
            name="lookup_architecture",  # 这个名称也会出现在 Swagger 的工具记录里。
            # 列出可选主题，模型不必猜知识卡的名字。
            description="查询 Pi 核心架构知识卡：agent-loop、session-tree、context、compaction、extensions、skills。",
            args_schema=LookupArgs,  # 查询时传主题即可，不需要文件位置。
        ),
    ]
