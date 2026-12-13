# 从底部 build_tools 可以查到模型使用的工具名分别对应哪个 Python 函数。
"""Small, path-restricted tools used by the Pi architecture demo."""
# 把类型标注留到稍后解析，这样可以先引用后面才定义的类。
from __future__ import annotations

# 用路径对象定位本机的项目文件，拼目录时自动处理分隔符。
from pathlib import Path

# 将函数和参数校验规则打包，模型据此知道如何调用工具。
from langchain_core.tools import StructuredTool
# 用字段声明请求格式，让 FastAPI 在进入函数前检查参数。
from pydantic import BaseModel, Field

# 沿用 Pi 的数据目录，把运行文件与源码分开。
from .session import DATA_ROOT
# 从技能目录读取说明书，不允许用写工具修改原教材。
from .resources import SKILLS_ROOT

# 多个会话共用这个工作区，切换分支不会还原磁盘文件。
WORKSPACE_ROOT = DATA_ROOT / "workspace"


# 检查实际访问位置，不能只看路径开头是否写了 workspace。
def _resolve_under(root: Path, relative_path: str) -> Path:
    # 先找出允许访问目录的真实位置。
    root = root.resolve()
    # 展开上级目录和符号链接，得到最终会访问的文件。
    candidate = (root / relative_path).resolve()
    # 目标必须是允许的目录本身或其内部文件。
    if candidate != root and root not in candidate.parents:
        # 发现路径绕到外部时拒绝读写。
        raise ValueError("路径越界：只能访问 Demo 允许的目录")
    # 只有经过范围检查的路径才交给文件操作。
    return candidate


# 按路径开头选择技能说明或本地工作文件。
def read_file(path: str) -> str:
    """读取已注册的 Skill，或 Demo workspace 中的文件。"""
    # 模型请求阅读某个技能的完整步骤。
    if path.startswith("skills/"):
        # 去掉虚拟前缀，在实际技能目录里定位文件。
        target = _resolve_under(SKILLS_ROOT, path.removeprefix("skills/"))
    # 模型也可以读回之前保存的笔记。
    elif path.startswith("workspace/"):
        # 将同样的范围检查用于可写工作区。
        target = _resolve_under(WORKSPACE_ROOT, path.removeprefix("workspace/"))
    # 其他路径没有对应的授权目录。
    else:
        # 告诉模型下次应该使用哪种路径。
        raise ValueError("read 只允许读取 skills/ 或 workspace/ 下的文件")

    # 目录本身和缺失的文件都没有可读取的正文。
    if not target.is_file():
        # 带上原始路径，便于模型改正。
        raise FileNotFoundError(f"文件不存在: {path}")
    # 最多交回前 8000 个字符，避免长文件占满对话。
    return target.read_text(encoding="utf-8")[:8000]


# 把文字保存到 Demo 的独立工作区。
def write_file(path: str, content: str) -> str:
    """只允许写入 Demo workspace，禁止访问项目源代码和密钥文件。"""
    # 写操作只开放一个入口。
    if not path.startswith("workspace/"):
        # 阻止直接改动技能或项目源码。
        raise ValueError("write 只允许写入 workspace/ 下的文件")
    # 实际工作区已经选定，只需要其下的相对位置。
    relative = path.removeprefix("workspace/")
    # 逐层检查，防止在嵌套目录里写入受保护的位置。
    if any(part in {".env", ".git", "node_modules"} for part in Path(relative).parts):
        # 命中任意受保护名称就停止。
        raise ValueError("目标路径被保护")
    # 确认解析后的真实位置仍在工作区内。
    target = _resolve_under(WORKSPACE_ROOT, relative)
    # 允许模型直接写入尚未创建的子目录。
    target.parent.mkdir(parents=True, exist_ok=True)
    # 同名文件会被整份替换，重做实验时请留意文件名。
    target.write_text(content, encoding="utf-8")
    # 把路径和字符数告诉模型，便于随后读回核对。
    return f"已写入 {path}（{len(content)} 个字符）"


# 按主题查本地教学卡片，不需要网络。
def lookup_architecture(topic: str) -> str:
    """查询本 Demo 内置的 Pi 架构知识卡，不执行联网搜索。"""
    # 每个键都是模型可以填入 topic 的主题。
    cards = {
        "agent-loop": (
            "Agent Loop：构建请求上下文 -> 调用模型 -> 记录 assistant 消息 -> "
            "执行工具调用 -> 记录 toolResult -> 有工具结果时继续下一轮；没有工具调用时结束。"
        ),
        "session-tree": (
            "Session：JSONL append-only 记录消息和状态事件。每条 entry 有 id/parentId；"
            "active leaf 决定当前分支。回到旧 entry 后继续写，会形成新分支，不删除旧历史。"
        ),
        "context": (
            "Context：模型只接收 active branch 投影，不是 session 文件里的所有分支。"
            "系统提示、工具定义、项目上下文和按需加载的 Skill 也会参与请求组装。"
        ),
        "compaction": (
            "Compaction：上下文接近窗口上限时生成摘要 entry，并记录 firstKeptEntryId。"
            "原始历史仍保留在 session tree，后续模型请求使用摘要加保留边界之后的消息。"
        ),
        "extensions": (
            "本 Demo 的 Extensions 可注册模型工具、调整每轮模型上下文、"
            "监听生命周期事件和拦截工具调用。扩展代码拥有宿主进程权限。"
        ),
        "skills": (
            "Skills：启动时只把 name/description/path 放进 system prompt；"
            "模型判断相关时再通过 read 工具加载完整 SKILL.md，减少常驻上下文。"
        ),
    }
    # 兼容大小写、首尾空格和下划线写法。
    key = topic.strip().lower().replace("_", "-")
    # 没查到时返回可选主题，方便模型重新选择。
    return cards.get(key, "可查询主题：agent-loop、session-tree、context、compaction、extensions、skills。")


# 声明 read 工具要求模型提供的信息。
class ReadArgs(BaseModel):
    # 路径前缀告诉读取函数去哪个目录查找。
    path: str = Field(description="skills/... 或 workspace/... 路径")


# 写文件既要知道存在哪里，也要知道写什么。
class WriteArgs(BaseModel):
    # 提示模型写操作只接受工作区路径。
    path: str = Field(description="必须以 workspace/ 开头")
    # 这里放要保存的全部正文。
    content: str = Field(description="要写入的文本内容")


# 查卡片时不需要文件名，只需要主题。
class LookupArgs(BaseModel):
    # 给模型几个符合约定的关键词示例。
    topic: str = Field(description="架构主题，例如 agent-loop 或 session-tree")


# 将 Python 函数和输入格式一起交给模型。
def build_tools() -> list[StructuredTool]:
    # 这三项是内置工具，扩展提供的工具稍后再合并。
    return [
        StructuredTool.from_function(
            func=read_file,
            name="read",
            description="读取 Skill 指令文件，或读取 Demo workspace 中的文件。",
            args_schema=ReadArgs,
        ),
        StructuredTool.from_function(
            func=write_file,
            name="write",
            description="将文本写入 Demo workspace。不能修改项目源代码。",
            args_schema=WriteArgs,
        ),
        StructuredTool.from_function(
            func=lookup_architecture,
            name="lookup_architecture",
            description="查询 Pi 核心架构知识卡：agent-loop、session-tree、context、compaction、extensions、skills。",
            args_schema=LookupArgs,
        ),
    ]
