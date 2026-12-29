from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_skill(name: str) -> dict[str, str]:
    path = ROOT / "skills" / name / "SKILL.md"
    text = path.read_text(encoding="utf-8")
    description = ""
    for line in text.splitlines():
        if line.startswith("description:"):
            description = line.split(":", 1)[1].strip()
            break
    return {"name": name, "description": description, "instructions": text, "path": str(path.relative_to(ROOT))}


def load_rules(version: str) -> str:
    return (ROOT / "rules" / f"{version}.md").read_text(encoding="utf-8")
