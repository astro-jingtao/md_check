"""Shipped-skill discovery tests."""

from __future__ import annotations

import subprocess
import sys

from md_check.skills import SKILL_NAME, skill_dir, skill_root


class TestSkillDiscovery:
    def test_skill_dir_holds_the_named_skill(self):
        skill_md = skill_dir() / "SKILL.md"
        assert skill_md.is_file()
        frontmatter = skill_md.read_text(encoding="utf-8").split("---")[1]
        assert f"name: {SKILL_NAME}" in frontmatter

    def test_meta_yaml_stays_behind(self):
        assert (skill_root() / SKILL_NAME / "meta.yaml").is_file()

    def test_deploy_guide_present(self):
        assert (skill_root() / "SKILL-DEPLOY.md").is_file()

    def test_module_run_prints_paths(self):
        proc = subprocess.run(
            [sys.executable, "-m", "md_check.skills"],
            capture_output=True,
            text=True,
            check=True,
        )
        assert str(skill_root()) in proc.stdout
        assert str(skill_dir()) in proc.stdout
        assert "SKILL-DEPLOY.md" in proc.stdout
