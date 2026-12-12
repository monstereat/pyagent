# 扫描技能文件并把元数据放进系统提示词，供模型按需加载。
"""Project resources: discover skill metadata, load full instructions on demand."""
# 推迟求值类型注解，使注解可引用后面才定义的类型。
from __future__ import annotations

# 导入 `re`，供本模块调用。
import re
# 从 `pathlib` 导入 `Path`。
from pathlib import Path

# 将`Path(__file__).parent / 'assets' / 'skills'`保存到 `SKILLS_ROOT`。
SKILLS_ROOT = Path(__file__).parent / "assets" / "skills"
# 将`Path(__file__).resolve().parents[3]`保存到 `PROJECT_ROOT`。
PROJECT_ROOT = Path(__file__).resolve().parents[3]


# 定义函数 `_frontmatter`。
def _frontmatter(text: str) -> dict[str, str]:
    # 将调用 `match`保存到 `match`。
    match = re.match(r"^---\s*\n(.*?)\n---\s*", text, flags=re.DOTALL)
    # 只有满足 `not match` 才进入此分支。
    if not match:
        # 向调用方返回按下列键值组装字典。
        return {}
    # 声明`values`的类型，初始值由按下列键值组装字典给出。
    values: dict[str, str] = {}
    # 遍历 `match.group(1).splitlines()`，当前元素赋给 `line`。
    for line in match.group(1).splitlines():
        # 只有满足 `':' not in line` 才进入此分支。
        if ":" not in line:
            # 跳过循环余下的处理，继续下一项。
            continue
        # 将调用 `split`保存到 `(key, value)`。
        key, value = line.split(":", 1)
        # 将移除文本首尾空白保存到 `values[key.strip()]`。
        values[key.strip()] = value.strip().strip("\"'")
    # 向调用方返回`values`。
    return values


# 定义函数 `discover_skills`。
def discover_skills() -> list[dict[str, str]]:
    # 文档字符串，说明当前类或函数的职责。
    """Return only skill names/descriptions/paths, not their full instruction bodies."""
    # 只有满足 `not SKILLS_ROOT.exists()` 才进入此分支。
    if not SKILLS_ROOT.exists():
        # 向调用方返回构造列表。
        return []
    # 声明技能的类型，初始值由构造列表给出。
    skills: list[dict[str, str]] = []
    # 遍历 `sorted(SKILLS_ROOT.rglob('SKILL.md'))`，当前元素赋给 `file_path`。
    for file_path in sorted(SKILLS_ROOT.rglob("SKILL.md")):
        # 将调用 `_frontmatter`保存到 `metadata`。
        metadata = _frontmatter(file_path.read_text(encoding="utf-8"))
        # 只有满足 `not metadata.get('name') or not metadata.get('description')` 才进入此分支。
        if not metadata.get("name") or not metadata.get("description"):
            # 跳过循环余下的处理，继续下一项。
            continue
        # 将调用 `as_posix`保存到 `relative`。
        relative = file_path.relative_to(SKILLS_ROOT.parent).as_posix()
        # 把元素追加到列表或事件日志。
        skills.append({
            # 在当前字典中设置名称：从元数据取名称。
            "name": metadata["name"],
            # 在当前字典中设置供文档或模型阅读的说明：从元数据取供文档或模型阅读的说明。
            "description": metadata["description"],
            # 在当前字典中设置路径：`relative`。
            "path": relative,
        # 结束当前参数列表或数据容器，回到外层表达式。
        })
    # 向调用方返回技能。
    return skills


# 把规则和轻量技能索引组装为系统提示词，完整技能由模型在需要时读取。
def build_system_prompt() -> str:
    # 将调用 `discover_skills`保存到 `skills`。
    skills = discover_skills()
    # 将本行所列的表达式保存到 `skill_index`。
    skill_index = "\n".join(
        # 将变量插入模板生成文本。
        f"- {skill['name']}: {skill['description']} (read {skill['path']} when needed)"
        # 为前面的推导表达式逐项提供输入。
        for skill in skills
    # 文本 `- No skills discovered.`。
    ) or "- No skills discovered."

    # 生成系统提示词，包含操作规则、已发现技能的索引和工作目录。
    return f"""You are a concise coding and architecture assistant running in a Pi-inspired harness.
Work with the user request; do not invent repository facts.

Core rules:
- Use tools when they provide evidence or perform a requested file operation.
- The read tool can read bundled skills and files under the demo workspace.
- The write tool can only write inside workspace/; never claim other paths were changed.
- lookup_architecture returns local teaching notes, not live repository search.
- Skills are lazy-loaded: use read to load a skill's full SKILL.md only when relevant.
- Keep answers concise and explain which tools were actually used.

Available skills:
{skill_index}

Working directory: {PROJECT_ROOT}
"""
