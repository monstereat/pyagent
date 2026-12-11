"""Small, path-restricted tools used by the Pi architecture demo."""
from __future__ import annotations

from pathlib import Path

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from .session import DATA_ROOT
from .resources import SKILLS_ROOT

WORKSPACE_ROOT = DATA_ROOT / "workspace"


def _resolve_under(root: Path, relative_path: str) -> Path:
    root = root.resolve()
    candidate = (root / relative_path).resolve()
    if candidate != root and root not in candidate.parents:
        raise ValueError("路径越界：只能访问 Demo 允许的目录")
    return candidate


def read_file(path: str) -> str:
    """读取已注册的 Skill，或 Demo workspace 中的文件。"""
    if path.startswith("skills/"):
        target = _resolve_under(SKILLS_ROOT, path.removeprefix("skills/"))
    elif path.startswith("workspace/"):
        target = _resolve_under(WORKSPACE_ROOT, path.removeprefix("workspace/"))
    else:
        raise ValueError("read 只允许读取 skills/ 或 workspace/ 下的文件")

    if not target.is_file():
        raise FileNotFoundError(f"文件不存在: {path}")
    return target.read_text(encoding="utf-8")[:8000]


def write_file(path: str, content: str) -> str:
    """只允许写入 Demo workspace，禁止访问项目源代码和密钥文件。"""
    if not path.startswith("workspace/"):
        raise ValueError("write 只允许写入 workspace/ 下的文件")
    relative = path.removeprefix("workspace/")
    if any(part in {".env", ".git", "node_modules"} for part in Path(relative).parts):
        raise ValueError("目标路径被保护")
    target = _resolve_under(WORKSPACE_ROOT, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"已写入 {path}（{len(content)} 个字符）"


def lookup_architecture(topic: str) -> str:
    """查询本 Demo 内置的 Pi 架构知识卡，不执行联网搜索。"""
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
            "Extensions：在宿主进程内注册工具、命令和生命周期 hooks，可拦截工具调用、"
            "追加上下文或自定义 compaction；扩展代码拥有宿主进程权限。"
        ),
        "skills": (
            "Skills：启动时只把 name/description/path 放进 system prompt；"
            "模型判断相关时再通过 read 工具加载完整 SKILL.md，减少常驻上下文。"
        ),
    }
    key = topic.strip().lower().replace("_", "-")
    return cards.get(key, "可查询主题：agent-loop、session-tree、context、compaction、extensions、skills。")


class ReadArgs(BaseModel):
    path: str = Field(description="skills/... 或 workspace/... 路径")


class WriteArgs(BaseModel):
    path: str = Field(description="必须以 workspace/ 开头")
    content: str = Field(description="要写入的文本内容")


class LookupArgs(BaseModel):
    topic: str = Field(description="架构主题，例如 agent-loop 或 session-tree")


def build_tools() -> list[StructuredTool]:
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
