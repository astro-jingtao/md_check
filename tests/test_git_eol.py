"""``line_ending_mismatch = { expected = "git" }``: the convention read from the repository's git."""

from __future__ import annotations

import contextlib
from io import StringIO
import os
from pathlib import Path
import re
import subprocess

import pytest

from md_check.cli import main
from md_check.document import git_eol
from md_check.document.git_eol import GitLineEnding, working_tree_line_endings
from md_check.runtime.npmpkg import RuntimeUnavailableError

TOOLS_OFF = """
[global.render]
math_invalid = false
mermaid_invalid = false

[global.lint]
ignore = ["markdownlint"]

[global.reference]
url_unreachable = false

[global.content]
line_ending_mismatch = { expected = "git" }
"""

NATIVE = "crlf" if os.linesep == "\r\n" else "lf"


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch):
    """git reads no configuration of the machine running the tests: every
    setting below comes from the repository under test."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("GIT_DIR", raising=False)
    monkeypatch.delenv("GIT_WORK_TREE", raising=False)
    monkeypatch.delenv("GIT_ATTR_GLOBAL", raising=False)


def make_repo(
    tmp_path: Path, config: dict[str, str] | None = None, attributes: str = "", files=()
) -> Path:
    """A repository under tmp_path with the given config and attributes."""
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, capture_output=True, check=True)
    for key, value in (config or {}).items():
        subprocess.run(["git", "config", key, value], cwd=root, capture_output=True, check=True)
    if attributes:
        (root / ".gitattributes").write_text(attributes, encoding="utf-8", newline="\n")
    for relative in files:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"# T\n")
    return root


class TestWorkingTreeLineEndings:
    def test_no_configuration_converts_nothing(self, tmp_path):
        root = make_repo(tmp_path, files=["a.md"])
        assert working_tree_line_endings([root / "a.md"]) == {}

    def test_autocrlf_true_gives_crlf(self, tmp_path):
        root = make_repo(tmp_path, {"core.autocrlf": "true"}, files=["a.md"])
        assert working_tree_line_endings([root / "a.md"]) == {
            root / "a.md": GitLineEnding("crlf", "core.autocrlf=true")
        }

    @pytest.mark.parametrize("autocrlf", ["false", "input"])
    def test_autocrlf_off_or_input_converts_nothing(self, tmp_path, autocrlf):
        root = make_repo(tmp_path, {"core.autocrlf": autocrlf}, files=["a.md"])
        assert working_tree_line_endings([root / "a.md"]) == {}

    @pytest.mark.parametrize(("eol", "style"), [("lf", "lf"), ("crlf", "crlf")])
    def test_the_eol_attribute_decides_first(self, tmp_path, eol, style):
        root = make_repo(
            tmp_path,
            {"core.autocrlf": "true", "core.eol": "crlf" if eol == "lf" else "lf"},
            attributes=f"*.md text eol={eol}\n",
            files=["a.md"],
        )
        assert working_tree_line_endings([root / "a.md"]) == {
            root / "a.md": GitLineEnding(style, "eol attribute")
        }

    @pytest.mark.parametrize("text", ["text", "text=auto"])
    @pytest.mark.parametrize(("core_eol", "style"), [("lf", "lf"), ("crlf", "crlf")])
    def test_a_text_file_takes_core_eol(self, tmp_path, text, core_eol, style):
        root = make_repo(
            tmp_path, {"core.eol": core_eol}, attributes=f"*.md {text}\n", files=["a.md"]
        )
        assert working_tree_line_endings([root / "a.md"]) == {
            root / "a.md": GitLineEnding(style, f"text attribute, core.eol={core_eol}")
        }

    def test_a_text_file_without_core_eol_takes_the_platform_style(self, tmp_path):
        root = make_repo(tmp_path, attributes="*.md text\n", files=["a.md"])
        assert working_tree_line_endings([root / "a.md"]) == {
            root / "a.md": GitLineEnding(NATIVE, "text attribute, core.eol=native")
        }

    def test_core_eol_native_is_the_platform_style(self, tmp_path):
        root = make_repo(
            tmp_path, {"core.eol": "native"}, attributes="*.md text=auto\n", files=["a.md"]
        )
        assert working_tree_line_endings([root / "a.md"])[root / "a.md"].style == NATIVE

    def test_an_untext_file_converts_nothing(self, tmp_path):
        # -text marks a file binary for line-ending purposes: eol and
        # core.eol are not consulted.
        root = make_repo(
            tmp_path,
            {"core.autocrlf": "true", "core.eol": "crlf"},
            attributes="*.md -text eol=lf\n",
            files=["a.md"],
        )
        assert working_tree_line_endings([root / "a.md"]) == {}

    def test_a_file_outside_any_repository_converts_nothing(self, tmp_path):
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "a.md").write_bytes(b"a\n")
        make_repo(tmp_path)  # a sibling repository does not reach it
        assert working_tree_line_endings([outside / "a.md"]) == {}

    def test_attributes_are_read_per_path(self, tmp_path):
        root = make_repo(
            tmp_path,
            {"core.autocrlf": "true"},
            attributes="a/*.md eol=lf\nb/*.md -text\n",
            files=["a/x.md", "b/y.md", "c/z.md"],
        )
        endings = working_tree_line_endings([root / "a/x.md", root / "b/y.md", root / "c/z.md"])
        assert endings == {
            root / "a/x.md": GitLineEnding("lf", "eol attribute"),
            root / "c/z.md": GitLineEnding("crlf", "core.autocrlf=true"),
        }

    def test_one_git_round_per_repository(self, tmp_path, monkeypatch):
        root = make_repo(tmp_path, {"core.autocrlf": "true"}, files=["a.md", "deep/b.md"])
        calls: list[tuple[str, ...]] = []
        real = git_eol._git

        def counting(directory, *args, stdin=None):
            calls.append(args)
            return real(directory, *args, stdin=stdin)

        monkeypatch.setattr(git_eol, "_git", counting)
        working_tree_line_endings([root / "a.md", root / "deep/b.md", root / "a.md"])
        # a rev-parse per distinct directory, then per repository one
        # lookup for each setting and one attributes batch
        assert [call[0] for call in calls].count("rev-parse") == 2
        assert [call for call in calls if call[0] == "config"] == [
            ("config", "--get", "core.autocrlf"),
            ("config", "--get", "core.eol"),
        ]
        assert [call[:2] for call in calls if call[0] == "check-attr"] == [
            ("check-attr", "--stdin")
        ]

    def test_a_missing_git_is_an_environment_error(self, tmp_path, monkeypatch):
        def missing(*args, **kwargs):
            raise FileNotFoundError("git")

        monkeypatch.setattr(git_eol.subprocess, "run", missing)
        with pytest.raises(
            RuntimeUnavailableError,
            match=re.escape('line_ending_mismatch.expected = "git" reads'),
        ):
            working_tree_line_endings([tmp_path / "a.md"])


class TestConventionFromGit:
    """The check and format flows under ``line_ending_mismatch.expected = "git"``."""

    def run(self, config: Path, *args: str) -> tuple[int, str, str]:
        out, err = StringIO(), StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([*args, "--config", str(config)])
        return code, out.getvalue(), err.getvalue()

    def test_check_and_format_follow_autocrlf_true(self, tmp_path):
        root = make_repo(tmp_path, {"core.autocrlf": "true"}, files=["lf.md", "crlf.md"])
        (root / "lf.md").write_bytes(b"# T\n")
        (root / "crlf.md").write_bytes(b"# T\r\n")
        (root / "mixed.md").write_bytes(b"# T\nbody\r\n")
        config = root / ".md-check.toml"
        config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
        code, out, _ = self.run(config, "check", "--no-color", str(root))
        assert code == 0
        assert (
            "lf.md:1: warn: content.line-ending-mismatch: file ends its lines with lf; "
            "the project line ending is crlf (git: core.autocrlf=true)" in out
        )
        assert (
            "mixed.md:1: warn: content.line-ending-mismatch: file holds mixed line endings " in out
        )
        assert "crlf.md" not in out
        code, out, _ = self.run(config, "format", "--check", str(root))
        assert code == 1
        assert {line.split(": ")[1] for line in out.splitlines()} == {
            str(root / "lf.md"),
            str(root / "mixed.md"),
        }
        assert self.run(config, "format", str(root))[0] == 0
        assert (root / "lf.md").read_bytes() == b"# T\r\n"
        assert (root / "mixed.md").read_bytes() == b"# T\r\nbody\r\n"
        assert self.run(config, "check", "--no-color", str(root))[0] == 0

    def test_where_git_converts_nothing_nothing_is_flagged_or_written(self, tmp_path):
        root = make_repo(tmp_path, {"core.autocrlf": "input"}, files=["lf.md"])
        (root / "lf.md").write_bytes(b"# T\r\n")
        config = root / ".md-check.toml"
        config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
        assert self.run(config, "check", "--no-color", str(root)) == (0, "\n0 errors\n", "")
        assert self.run(config, "format", "--check", str(root))[0] == 0
        assert (root / "lf.md").read_bytes() == b"# T\r\n"

    def test_the_diff_applies_to_what_format_writes(self, tmp_path, monkeypatch):
        # Under line_ending_mismatch = { expected = "git" } the patch and the write-back agree in a
        # repository with core.autocrlf = true: both give the file CRLF,
        # because the convention itself came from git.
        root = make_repo(tmp_path, {"core.autocrlf": "true"}, files=["lf.md"])
        (root / "lf.md").write_bytes(b"# T\n")
        config = root / ".md-check.toml"
        config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
        monkeypatch.chdir(root)  # the patch names the document relative to cwd
        _code, diff, _ = self.run(config, "format", "--diff", "lf.md")
        assert "lf.md: utf-8, lf line endings -> utf-8, crlf line endings" in diff
        subprocess.run(
            ["git", "apply", "-"], input=diff.encode("utf-8"), capture_output=True, check=True
        )
        applied = (root / "lf.md").read_bytes()
        (root / "lf.md").write_bytes(b"# T\n")
        self.run(config, "format", "lf.md")
        assert applied == (root / "lf.md").read_bytes() == b"# T\r\n"

    def test_a_missing_git_stops_the_run_with_exit_2(self, tmp_path, monkeypatch):
        root = make_repo(tmp_path, {"core.autocrlf": "true"}, files=["lf.md"])
        config = root / ".md-check.toml"
        config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")

        def missing(*args, **kwargs):
            raise FileNotFoundError("git")

        monkeypatch.setattr(git_eol.subprocess, "run", missing)
        code, _out, err = self.run(config, "check", str(root))
        assert code == 2
        assert (
            'mdc: environment error: line_ending_mismatch.expected = "git" reads the repository'
            in err
        )
        code, _out, err = self.run(config, "format", str(root))
        assert code == 2
