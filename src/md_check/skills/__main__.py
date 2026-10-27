"""Print the shipped skills directory and the deployment guide pointer."""

from __future__ import annotations

from md_check.skills import SKILL_NAME, skill_dir, skill_root


def main() -> None:
    """Report the skills root, the deployable skill directory, and the guide."""
    print(skill_root())
    print(f"Skill directory ({SKILL_NAME}): {skill_dir()}")
    print(f"Deployment guide: {skill_root() / 'SKILL-DEPLOY.md'}")


if __name__ == "__main__":
    main()
