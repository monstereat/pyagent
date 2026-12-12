# 为模型提供受目录约束的读写工具和本地架构知识卡。
"""Small, path-restricted tools used by the Pi architecture demo."""
# 推迟求值类型注解，使注解可引用后面才定义的类型。
from __future__ import annotations

# 从 `pathlib` 导入 `Path`。
from pathlib import Path

# 从 `langchain_core.tools` 导入 `StructuredTool`。
from langchain_core.tools import StructuredTool
# 从 `pydantic` 导入 `BaseModel`、`Field`。
from pydantic import BaseModel, Field

# 从 `.session` 导入 `DATA_ROOT`。
from .session import DATA_ROOT
# 从 `.resources` 导入 `SKILLS_ROOT`。
from .resources import SKILLS_ROOT

# 将`DATA_ROOT / 'workspace'`保存到 `WORKSPACE_ROOT`。
WORKSPACE_ROOT = DATA_ROOT / "workspace"


# 定义函数 `_resolve_under`。
def _resolve_under(root: Path, relative_path: str) -> Path:
    # 将规范化路径，处理相对路径与符号链接保存到 `root`。
    root = root.resolve()
    # 将规范化路径，处理相对路径与符号链接保存到 `candidate`。
    candidate = (root / relative_path).resolve()
    # 只有满足 `candidate != root and root not in candidate.parents` 才进入此分支。
    if candidate != root and root not in candidate.parents:
        # 报告参数、保存的状态或配置不符合预期。
        raise ValueError("路径越界：只能访问 Demo 允许的目录")
    # 向调用方返回`candidate`。
    return candidate


# 定义函数 `read_file`，读取虚拟文件内容。
def read_file(path: str) -> str:
    # 文档字符串，说明当前类或函数的职责。
    """读取已注册的 Skill，或 Demo workspace 中的文件。"""
    # 只有满足 `path.startswith('skills/')` 才进入此分支。
    if path.startswith("skills/"):
        # 将调用 `_resolve_under`保存到 `target`。
        target = _resolve_under(SKILLS_ROOT, path.removeprefix("skills/"))
    # 只有满足 `path.startswith('workspace/')` 才进入此分支。
    elif path.startswith("workspace/"):
        # 将调用 `_resolve_under`保存到 `target`。
        target = _resolve_under(WORKSPACE_ROOT, path.removeprefix("workspace/"))
    # 前面的条件不成立时执行此分支。
    else:
        # 报告参数、保存的状态或配置不符合预期。
        raise ValueError("read 只允许读取 skills/ 或 workspace/ 下的文件")

    # 只有满足 `not target.is_file()` 才进入此分支。
    if not target.is_file():
        # 调用 `FileNotFoundError`。
        raise FileNotFoundError(f"文件不存在: {path}")
    # 向调用方返回从按指定编码读取文件文本取`:8000`。
    return target.read_text(encoding="utf-8")[:8000]


# 定义函数 `write_file`。
def write_file(path: str, content: str) -> str:
    # 文档字符串，说明当前类或函数的职责。
    """只允许写入 Demo workspace，禁止访问项目源代码和密钥文件。"""
    # 只有满足 `not path.startswith('workspace/')` 才进入此分支。
    if not path.startswith("workspace/"):
        # 报告参数、保存的状态或配置不符合预期。
        raise ValueError("write 只允许写入 workspace/ 下的文件")
    # 将调用 `removeprefix`保存到 `relative`。
    relative = path.removeprefix("workspace/")
    # 只有满足 `any((part in {'.env', '.git', 'node_modules'} for part in Path(relative).parts))` 才进入此分支。
    if any(part in {".env", ".git", "node_modules"} for part in Path(relative).parts):
        # 报告参数、保存的状态或配置不符合预期。
        raise ValueError("目标路径被保护")
    # 将调用 `_resolve_under`保存到 `target`。
    target = _resolve_under(WORKSPACE_ROOT, relative)
    # 按需创建目录。
    target.parent.mkdir(parents=True, exist_ok=True)
    # 按指定编码写入文本。
    target.write_text(content, encoding="utf-8")
    # 向调用方返回将变量插入模板生成文本。
    return f"已写入 {path}（{len(content)} 个字符）"


# 定义函数 `lookup_architecture`，读取本地架构知识卡。
def lookup_architecture(topic: str) -> str:
    # 文档字符串，说明当前类或函数的职责。
    """查询本 Demo 内置的 Pi 架构知识卡，不执行联网搜索。"""
    # 将按下列键值组装字典保存到 `cards`。
    cards = {
        # 文本 `agent-loop`。
        "agent-loop": (
            # 在当前字典中设置`agent-loop`：本行定义的文本。
            "Agent Loop：构建请求上下文 -> 调用模型 -> 记录 assistant 消息 -> "
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            "执行工具调用 -> 记录 toolResult -> 有工具结果时继续下一轮；没有工具调用时结束。"
        # 结束当前参数列表或数据容器，回到外层表达式。
        ),
        # 文本 `session-tree`。
        "session-tree": (
            # 在当前字典中设置`session-tree`：本行定义的文本。
            "Session：JSONL append-only 记录消息和状态事件。每条 entry 有 id/parentId；"
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            "active leaf 决定当前分支。回到旧 entry 后继续写，会形成新分支，不删除旧历史。"
        # 结束当前参数列表或数据容器，回到外层表达式。
        ),
        # 文本 `context`。
        "context": (
            # 在当前字典中设置上下文：本行定义的文本。
            "Context：模型只接收 active branch 投影，不是 session 文件里的所有分支。"
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            "系统提示、工具定义、项目上下文和按需加载的 Skill 也会参与请求组装。"
        # 结束当前参数列表或数据容器，回到外层表达式。
        ),
        # 文本 `compaction`。
        "compaction": (
            # 在当前字典中设置`compaction`：本行定义的文本。
            "Compaction：上下文接近窗口上限时生成摘要 entry，并记录 firstKeptEntryId。"
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            "原始历史仍保留在 session tree，后续模型请求使用摘要加保留边界之后的消息。"
        # 结束当前参数列表或数据容器，回到外层表达式。
        ),
        # 文本 `extensions`。
        "extensions": (
            # 在当前字典中设置扩展列表：本行定义的文本。
            "本 Demo 的 Extensions 可注册模型工具、调整每轮模型上下文、"
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            "监听生命周期事件和拦截工具调用。扩展代码拥有宿主进程权限。"
        # 结束当前参数列表或数据容器，回到外层表达式。
        ),
        # 文本 `skills`。
        "skills": (
            # 在当前字典中设置技能：本行定义的文本。
            "Skills：启动时只把 name/description/path 放进 system prompt；"
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            "模型判断相关时再通过 read 工具加载完整 SKILL.md，减少常驻上下文。"
        # 结束当前参数列表或数据容器，回到外层表达式。
        ),
    # 结束当前参数列表或数据容器，回到外层表达式。
    }
    # 将替换内容或替换目标文件保存到 `key`。
    key = topic.strip().lower().replace("_", "-")
    # 向调用方返回按键读取字典值，缺少该键时使用默认值。
    return cards.get(key, "可查询主题：agent-loop、session-tree、context、compaction、extensions、skills。")


# 声明 `ReadArgs`，为 FastAPI 校验数据并生成文档结构。
class ReadArgs(BaseModel):
    # 声明路径的类型，初始值由给请求或响应字段附加默认值、说明或校验给出。
    path: str = Field(description="skills/... 或 workspace/... 路径")


# 声明 `WriteArgs`，为 FastAPI 校验数据并生成文档结构。
class WriteArgs(BaseModel):
    # 声明路径的类型，初始值由给请求或响应字段附加默认值、说明或校验给出。
    path: str = Field(description="必须以 workspace/ 开头")
    # 声明正文的类型，初始值由给请求或响应字段附加默认值、说明或校验给出。
    content: str = Field(description="要写入的文本内容")


# 声明 `LookupArgs`，为 FastAPI 校验数据并生成文档结构。
class LookupArgs(BaseModel):
    # 声明`topic`的类型，初始值由给请求或响应字段附加默认值、说明或校验给出。
    topic: str = Field(description="架构主题，例如 agent-loop 或 session-tree")


# 定义函数 `build_tools`。
def build_tools() -> list[StructuredTool]:
    # 向调用方返回构造列表。
    return [
        # 调用 `from_function`。
        StructuredTool.from_function(
            # 传入`func`：`read_file`。
            func=read_file,
            # 传入名称：文本 `read`。
            name="read",
            # 传入供文档或模型阅读的说明：文本 `读取 Skill 指令文件，或读取 Demo workspace 中的文件。`。
            description="读取 Skill 指令文件，或读取 Demo workspace 中的文件。",
            # 传入工具参数数据结构：`ReadArgs`。
            args_schema=ReadArgs,
        # 结束当前参数列表或数据容器，回到外层表达式。
        ),
        # 调用 `from_function`。
        StructuredTool.from_function(
            # 传入`func`：`write_file`。
            func=write_file,
            # 传入名称：文本 `write`。
            name="write",
            # 传入供文档或模型阅读的说明：文本 `将文本写入 Demo workspace。不能修改项目源代码。`。
            description="将文本写入 Demo workspace。不能修改项目源代码。",
            # 传入工具参数数据结构：`WriteArgs`。
            args_schema=WriteArgs,
        # 结束当前参数列表或数据容器，回到外层表达式。
        ),
        # 调用 `from_function`。
        StructuredTool.from_function(
            # 传入`func`：`lookup_architecture`。
            func=lookup_architecture,
            # 传入名称：文本 `lookup_architecture`。
            name="lookup_architecture",
            # 传入供文档或模型阅读的说明：本行定义的文本。
            description="查询 Pi 核心架构知识卡：agent-loop、session-tree、context、compaction、extensions、skills。",
            # 传入工具参数数据结构：`LookupArgs`。
            args_schema=LookupArgs,
        # 结束当前参数列表或数据容器，回到外层表达式。
        ),
    # 结束当前参数列表或数据容器，回到外层表达式。
    ]
