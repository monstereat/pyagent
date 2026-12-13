# 模型先看到技能名称和用途，确定相关时再通过 read 读取具体步骤。
"""Project resources: discover skill metadata, load full instructions on demand."""
# 把类型标注留到稍后解析，这样可以先引用后面才定义的类。
from __future__ import annotations

# 用正则找出 Markdown 开头由分隔线包住的说明区。
import re
# 用路径对象定位本机的项目文件，拼目录时自动处理分隔符。
from pathlib import Path

# 以源码位置为起点找到随 Demo 提供的所有技能。
SKILLS_ROOT = Path(__file__).parent / "assets" / "skills"
# 把项目根目录提供给系统提示作为工作位置。
PROJECT_ROOT = Path(__file__).resolve().parents[3]


# 只读取简单的单行键值对，复杂 YAML 需要另行解析。
def _frontmatter(text: str) -> dict[str, str]:
    # 从文件第一行开始匹配，允许两条分隔线之间跨多行。
    match = re.match(r"^---\s*\n(.*?)\n---\s*", text, flags=re.DOTALL)
    # 缺少完整的头部时无法生成目录介绍。
    if not match:
        # 返回空资料，让后面的扫描步骤跳过这份文件。
        return {}
    # 按字段名收集技能信息。
    values: dict[str, str] = {}
    # 只逐行处理分隔线以内的内容。
    for line in match.group(1).splitlines():
        # 空行和没有键值关系的文字不属于这里的字段。
        if ":" not in line:
            # 继续找下一项说明。
            continue
        # 只在第一个冒号处分开，描述里的冒号保留。
        key, value = line.split(":", 1)
        # 去掉字段两端的空白和包住文字的引号。
        values[key.strip()] = value.strip().strip("\"'")
    # 交给扫描步骤提取名称和用途。
    return values


# 建立供模型选择的技能目录，暂时不把正文发给模型。
def discover_skills() -> list[dict[str, str]]:
    """Return only skill names/descriptions/paths, not their full instruction bodies."""
    # 有些环境可能没有安装示例技能。
    if not SKILLS_ROOT.exists():
        # 没有技能也允许继续普通问答。
        return []
    # 每个有效技能在目录里占一项。
    skills: list[dict[str, str]] = []
    # 递归找说明书，排序让每次展示顺序一致。
    for file_path in sorted(SKILLS_ROOT.rglob("SKILL.md")):
        # 本地读取文件，只有头部信息进入索引。
        metadata = _frontmatter(file_path.read_text(encoding="utf-8"))
        # 没有名字或用途时模型无法判断何时选择它。
        if not metadata.get("name") or not metadata.get("description"):
            # 跳过不完整的说明书，继续检查其他技能。
            continue
        # 转成 read 工具能识别的 skills/ 路径。
        relative = file_path.relative_to(SKILLS_ROOT.parent).as_posix()
        # 保存名称、用途和正文位置，足够模型决定是否进一步阅读。
        skills.append({
            "name": metadata["name"],
            "description": metadata["description"],
            "path": relative,
        })
    # 给系统提示提供当前可用的清单。
    return skills


# 构造模型每轮看到的角色要求和使用工具的说明。
def build_system_prompt() -> str:
    # 重新扫描当前目录，加入新技能后下次运行就能看到。
    skills = discover_skills()
    # 每行列出一个技能和路径，减少常驻输入。
    skill_index = "\n".join(
        f"- {skill['name']}: {skill['description']} (read {skill['path']} when needed)"
        for skill in skills
    ) or "- No skills discovered."

    # 将目录和工作位置插入提示词，具体能力仍受工具函数限制。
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
