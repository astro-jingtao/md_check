"""Integration tests: real node, real npm packages, golden fixtures.

Gated behind MD_CHECK_ITEST=1 — they need the runtime cache (first run
installs ~60 MB of npm packages). The cache root comes from
MD_CHECK_ITEST_CACHE when set, else a temp directory shared across runs.
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile

import pytest

from md_check.cli import main
from md_check.config import RuntimeConfig
from md_check.runtime import ensure_all, is_ready

pytestmark = pytest.mark.skipif(
    os.environ.get("MD_CHECK_ITEST") != "1",
    reason="set MD_CHECK_ITEST=1 to run integration tests",
)


def cache_root() -> Path:
    """The integration cache root (shared across runs unless overridden)."""
    env = os.environ.get("MD_CHECK_ITEST_CACHE")
    if env:
        return Path(env)
    return Path(tempfile.gettempdir()) / "md-check-itest" / "cache"


@pytest.fixture(scope="session")
def runtime_cache() -> Path:
    """A cache with all tool packages installed."""
    root = cache_root()
    root.mkdir(parents=True, exist_ok=True)
    if not all(is_ready(root, tool) for tool in ("markdownlint", "katex", "mermaid")):
        ensure_all(root, RuntimeConfig(), print)
    return root


@pytest.fixture
def run(monkeypatch, runtime_cache, tmp_path, capsys):
    """Run the CLI with the integration cache over a temp document."""

    def _run(doc_text: str, extra_args: list[str] | None = None) -> tuple[int, str]:
        doc = tmp_path / "doc.md"
        doc.write_text(doc_text, encoding="utf-8")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main([*(extra_args or []), "--no-color", str(doc)])
        return code, capsys.readouterr().out

    return _run


class TestLintEngine:
    def test_markdownlint_finding_mapped(self, run):
        code, out = run("```\nnaked\n```\n")
        assert "lint.MD040" in out
        assert code == 0  # lint findings default to warn

    def test_clean_document_no_lint_findings(self, run):
        _, out = run("# Title\n\ntext\n")
        assert "lint." not in out

    def test_embedded_config_disables_rule(self, monkeypatch, runtime_cache, tmp_path, capsys):
        config = tmp_path / "embedded.toml"
        config.write_text("[global.lint.markdownlint.config]\nMD040 = false\n", encoding="utf-8")
        doc = tmp_path / "doc.md"
        doc.write_text("```\nnaked\n```\n", encoding="utf-8")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["--no-color", "--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 0
        assert "MD040" not in out

    def test_per_file_markdownlint_disables_rule_for_matching_file_only(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        config = tmp_path / "override.toml"
        config.write_text(
            '[per-file."*doc.md".lint.markdownlint]\nMD040 = false\n',
            encoding="utf-8",
        )
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n\n```\nnaked\n```\n", encoding="utf-8")
        other = tmp_path / "other.md"
        other.write_text("# T\n\n```\nnaked\n```\n", encoding="utf-8")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["--no-color", "--config", str(config), str(doc), str(other)])
        out = capsys.readouterr().out
        assert code == 0
        assert str(other) in out  # unmatched file keeps the finding
        assert "MD040" in out
        assert str(doc) not in out  # matching file produced nothing

    def test_per_file_markdownlint_reenables_base_disabled_rule(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        config = tmp_path / "reenable.toml"
        config.write_text(
            "[global.lint.markdownlint.config]\nMD040 = false\n"
            '[per-file."*doc.md".lint.markdownlint]\nMD040 = true\n',
            encoding="utf-8",
        )
        doc = tmp_path / "doc.md"
        doc.write_text("```\nnaked\n```\n", encoding="utf-8")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["--no-color", "--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 0  # lint findings stay warn
        assert "MD040" in out

    def test_per_file_markdownlint_parameter_overrides_base(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # Per-file settings merge onto the base table: the matching file lints
        # at the overridden parameter, the unmatched file at the base value.
        # (The fixture line carries spaces — MD013 exempts unbreakable lines.)
        config = tmp_path / "parameter.toml"
        config.write_text(
            "[global.lint.markdownlint.config]\nMD013 = { line_length = 30 }\n"
            '[per-file."*doc.md".lint.markdownlint]\nMD013 = { line_length = 120 }\n',
            encoding="utf-8",
        )
        long_line = "# T\n\n" + "word " * 12 + "end\n"
        doc = tmp_path / "doc.md"
        doc.write_text(long_line, encoding="utf-8")
        other = tmp_path / "other.md"
        other.write_text(long_line, encoding="utf-8")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["--no-color", "--config", str(config), str(doc), str(other)])
        out = capsys.readouterr().out
        assert code == 0
        assert str(other) in out
        assert "MD013" in out
        assert str(doc) not in out

    def test_md013_exempts_unbreakable_lines(self, monkeypatch, runtime_cache, tmp_path, capsys):
        # Default MD013 exempts what cannot wrap: the last run of
        # non-whitespace may overrun the limit it starts within, so a line
        # with no spaces is never flagged; strict removes the exemption.
        config = tmp_path / "md013.toml"
        config.write_text(
            "[global.lint.markdownlint.config]\nMD013 = { line_length = 30 }\n", encoding="utf-8"
        )
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n\n" + "u" * 60 + "\n", encoding="utf-8")
        other = tmp_path / "other.md"
        other.write_text("# T\n\n" + "word " * 12 + "end\n", encoding="utf-8")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["--no-color", "--config", str(config), str(doc), str(other)])
        out = capsys.readouterr().out
        assert code == 0
        assert str(other) in out  # wrappable long line flagged
        assert "MD013" in out
        assert str(doc) not in out  # spaceless line exempt

        strict = tmp_path / "strict.toml"
        strict.write_text(
            "[global.lint.markdownlint.config]\nMD013 = { line_length = 30, strict = true }\n",
            encoding="utf-8",
        )
        code = main(["--no-color", "--config", str(strict), str(doc)])
        out = capsys.readouterr().out
        assert code == 0
        assert "MD013" in out  # strict removes the exemption

    def test_user_config_passthrough_disables_rule(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        rules = tmp_path / "rules.json"
        rules.write_text('{"MD040": false}\n', encoding="utf-8")
        config = tmp_path / "passthrough.toml"
        config.write_text(
            '[global.lint.markdownlint.config]\nextends = "rules.json"\n', encoding="utf-8"
        )
        doc = tmp_path / "doc.md"
        doc.write_text("```\nnaked\n```\n", encoding="utf-8")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["--no-color", "--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 0
        assert "MD040" not in out


class TestMathEngine:
    def test_broken_formula_reported(self, run):
        code, out = run("bad $\\frac{$ here\n")
        assert "render.math-katex" in out
        assert "KaTeX parse error" in out
        assert code == 1

    def test_good_formula_passes(self, run):
        _, out = run("good $\\frac{1}{2}$ here\n")
        assert "math-katex" not in out

    def test_display_block_and_math_fence_checked(self, run):
        code, out = run("$$\n\\sqrt{\n$$\n\n```math\n\\begin{nope}\n```\n")
        assert out.count("render.math-katex") == 2
        assert code == 1

    def test_latex_delimiter_span_compiles(self, run):
        # \(…\) spans are extracted with their math content and compiled.
        _, out = run("inline \\(\\frac{1}{2}\\) math\n")
        assert "math-katex" not in out

    def test_latex_ignore_mode_skips_latex_spans(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        config = tmp_path / "latex.toml"
        config.write_text('[global.render]\nlatex_delimiters = "ignore"\n', encoding="utf-8")
        doc = tmp_path / "doc.md"
        doc.write_text("broken \\(\\frac{\\) math\n", encoding="utf-8")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["--no-color", "--config", str(config), str(doc)])
        capsys.readouterr()
        assert code == 0  # not compiled, not shape-checked — plain text


class TestMermaidEngine:
    def test_broken_diagram_reported(self, run):
        code, out = run("```mermaid\nflowchart TD\n  A[Hi --> B\n```\n")
        assert "render.mermaid-syntax" in out
        assert "Parse error" in out
        assert code == 1

    def test_good_diagram_passes(self, run):
        _, out = run("```mermaid\nflowchart TD\n  A --> B\n```\n")
        assert "mermaid-syntax" not in out


class TestFullPipeline:
    def test_every_layer_fires_on_kitchen_sink(self, run):
        code, out = run("PESM$Callback 5$\n\n```\nnaked\n```\n\n[dead](gone.md)\n")
        assert "render.math-adjacency" in out
        assert "lint.MD040" in out
        assert "reference.link-missing" in out
        assert code == 1

    def test_engine_off_via_config(self, run, tmp_path, monkeypatch):
        config = tmp_path / "off.toml"
        config.write_text(
            "[global.render]\nmath_engine = false\nmermaid_engine = false\n"
            "[global.lint]\nenabled = false\n[global.reference]\nurl_check = false\n",
            encoding="utf-8",
        )
        doc = tmp_path / "doc.md"
        doc.write_text("bad $\\frac{$\n", encoding="utf-8")
        monkeypatch.setenv("MD_CHECK_CACHE", str(cache_root()))
        code = main(["--no-color", "--config", str(config), str(doc)])
        assert code == 0  # nothing checks math with the engine off
