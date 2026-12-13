# 这里演示按需加载技能。先看目录，选中以后才读正文。
"""技能说明可能很长。先让模型看目录，等它选中了某一项，再通过 read 读取全文。"""
from __future__ import annotations  # 读技能目录时可以先忽略类型说明的解析时机。

import re  # 用开头的两行分隔符找出技能简介。
from pathlib import Path  # 从当前代码文件的位置找到配套教材。

SKILLS_ROOT = Path(__file__).parent / "assets" / "skills"  # 每个技能都放在这个目录下的独立文件夹里。
PROJECT_ROOT = Path(__file__).resolve().parents[3]  # 让模型知道项目位置，即使从别的目录启动也能找到同一个项目。


# 这里只认文件开头简单的“字段名和值”，足够取出技能名和用途。
def _frontmatter(text: str) -> dict[str, str]:
    # 只看文件开头两条 --- 之间的内容，正文留到使用技能时再看。
    match = re.match(r"^---\s*\n(.*?)\n---\s*", text, flags=re.DOTALL)
    if not match:  # 有的文件直接从正文开始，没有简介。
        return {}  # 缺少简介就交回空结果，后面会跳过这个文件。
    values: dict[str, str] = {}  # 这里先收集名称、用途等简短信息。
    for line in match.group(1).splitlines():  # 每行通常只介绍一项，例如 name 或 description。
        if ":" not in line:  # 空行和普通文字没有字段名。
            continue  # 这些行不参与生成技能目录。
        key, value = line.split(":", 1)  # 只在第一个冒号处分开，保留说明文字里的其他冒号。
        values[key.strip()] = value.strip().strip("\"'")  # 去掉两边多余的空格和引号，避免模型看到奇怪的名称。
    return values  # 目录生成器从这里取出名称和用途。


# 扫描时程序会读文件，但放进目录的只有名称、用途和路径。
def loadSkills() -> list[dict[str, str]]:
    # 例如一本教材有十页，这里只需要书名、简介和存放位置。
    """Return only skill names/descriptions/paths, not their full instruction bodies."""
    if not SKILLS_ROOT.exists():  # 有些练习环境还没放入技能文件。
        return []  # 没有技能时，助手仍然可以使用其他工具。
    skills: list[dict[str, str]] = []  # 发现一个符合要求的技能就往这里加一项。
    for file_path in sorted(SKILLS_ROOT.rglob("SKILL.md")):  # 按固定顺序查找，避免同一批技能每次展示顺序都不同。
        metadata = _frontmatter(file_path.read_text(encoding="utf-8"))  # 程序在本地读文件，模型此时还没看到正文。
        if not metadata.get("name") or not metadata.get("description"):  # 缺少名字或用途，模型就很难判断什么时候该用。
            continue  # 跳过这份资料，继续找其他可用的技能。
        # 把本机完整路径换成 read 工具能识别的 skills/ 开头的路径。
        relative = file_path.relative_to(SKILLS_ROOT.parent).as_posix()
        skills.append({  # 一份技能在目录中只占一项。
            "name": metadata["name"],  # 让模型知道这个技能叫什么。
            "description": metadata["description"],  # 让模型判断当前问题是否用得上它。
            "path": relative,  # 确定要用时，模型会拿这个路径请求 read。
        })
    return skills  # 把整理好的目录交给下面的系统提示。


# 模型根据用途判断需不需要这个技能，选中后按目录中的路径去读。
def buildSystemPrompt() -> str:
    skills = loadSkills()  # 每次准备新任务时，看看本地有哪些技能。
    skill_index = "\n".join(  # 把每个技能写成一行，方便模型挑选。
        # 同一行里告诉模型能做什么、要去哪里读详细做法。
        f"- {skill['name']}: {skill['description']} (read {skill['path']} when needed)"
        for skill in skills  # 每个可用技能都能得到一次展示机会。
    ) or "- No skills discovered."  # 没有技能时也明确告诉模型，免得它凭空猜路径。

    # 下面整段话会原样交给模型。先说明工具能做什么，再列出技能目录和工作位置。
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
