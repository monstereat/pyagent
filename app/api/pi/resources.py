"""Project resources: discover skill metadata, load full instructions on demand."""
from __future__ import annotations

import re
from pathlib import Path

SKILLS_ROOT = Path(__file__).parent / "assets" / "skills"
PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _frontmatter(text: str) -> dict[str, str]:
    match = re.match(r"^---\s*\n(.*?)\n---\s*", text, flags=re.DOTALL)
    if not match:
        return {}
    values: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        values[key.strip()] = value.strip().strip("\"'")
    return values


def discover_skills() -> list[dict[str, str]]:
    """Return only skill names/descriptions/paths, not their full instruction bodies."""
    if not SKILLS_ROOT.exists():
        return []
    skills: list[dict[str, str]] = []
    for file_path in sorted(SKILLS_ROOT.rglob("SKILL.md")):
        metadata = _frontmatter(file_path.read_text(encoding="utf-8"))
        if not metadata.get("name") or not metadata.get("description"):
            continue
        relative = file_path.relative_to(SKILLS_ROOT.parent).as_posix()
        skills.append({
            "name": metadata["name"],
            "description": metadata["description"],
            "path": relative,
        })
    return skills


def build_system_prompt() -> str:
    skills = discover_skills()
    skill_index = "\n".join(
        f"- {skill['name']}: {skill['description']} (read {skill['path']} when needed)"
        for skill in skills
    ) or "- No skills discovered."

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
