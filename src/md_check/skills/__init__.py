"""Shipped Claude skill discovery.

The md-check package carries a Claude Agent Skill under this directory;
``python -m md_check.skills`` prints where it is, and :func:`skill_dir`
hands the deployable directory to code.
"""

from __future__ import annotations

from pathlib import Path

#: Name of the skill this package ships (its container directory).
SKILL_NAME = "md-check"


def skill_root() -> Path:
    """Absolute path of the shipped skills root (this package's skills/)."""
    return Path(__file__).parent.resolve()


def skill_dir(name: str = SKILL_NAME) -> Path:
    """Absolute path of a shipped skill's deployable ``skill/`` directory.

    The returned directory is what a deployment links into a skills
    directory (``~/.claude/skills/<name>`` or a project's
    ``.claude/skills/<name>``); see ``SKILL-DEPLOY.md`` beside this module.
    """
    return skill_root() / name / "skill"
