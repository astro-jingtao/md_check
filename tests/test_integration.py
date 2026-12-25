"""Integration tests: real node, real npm packages, golden fixtures.

These run with the rest of the suite — the external tools (KaTeX, Mermaid,
markdownlint) are covered on every `pytest`, not behind a switch. The npm
packages live in a runtime cache: `MD_CHECK_ITEST_CACHE` names its root
when set, else a git-ignored directory inside the repository. A first run
installs the ~60 MB of packages there (network); a missing cache with no
network fails the run loudly rather than skipping — a silently skipped
tool test is the coverage hole this layout exists to prevent. The
node-free fast loop is `pytest --ignore=tests/test_integration.py`.

That project-local default is deliberate: the runtime's ``is_ready``
checks that the pinned packages are *present*, not that they are
*intact*, so a cache parked in the system temp directory survives only
until a cleanup tool prunes files inside it — a half-pruned cache still
reads as ready and then fails at tool-run time. A cache that is missing
entirely regenerates on the next run (``ensure_all``), so a suspect cache
is fixed by deleting the directory, never by reinstalling over it.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess

import pytest

from md_check.cli import main
from md_check.config import Config, RuntimeConfig
from md_check.document.model import Document
from md_check.providers.base import CheckContext
from md_check.providers.external import markdownlint
from md_check.runtime.npmpkg import ensure_all, is_ready, package_dir, run_node
from md_check.schema import MARKDOWNLINT_RULES, MARKDOWNLINT_TAGS
from md_check.schema.__main__ import (
    DEFAULTS_FILE,
    MARKDOWNLINT_TABLE,
    SCHEMA_IN_PACKAGE,
    markdownlint_table_text,
)


def cache_root() -> Path:
    """The integration cache root (shared across runs unless overridden)."""
    env = os.environ.get("MD_CHECK_ITEST_CACHE")
    if env:
        return Path(env)
    return Path(__file__).resolve().parent.parent / ".md-check-itest-cache"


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
        doc.write_text(doc_text, encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main([*(extra_args or []), "--no-color", str(doc)])
        return code, capsys.readouterr().out

    return _run


class TestMarkdownlintRule:
    def test_markdownlint_finding_mapped(self, run):
        code, out = run("```\nnaked\n```\n")
        assert "markdownlint.MD040" in out
        assert code == 0  # markdownlint findings default to warn

    def test_clean_document_no_markdownlint_findings(self, run):
        _, out = run("# Title\n\ntext\n")
        assert "markdownlint." not in out

    def test_embedded_config_disables_rule(self, monkeypatch, runtime_cache, tmp_path, capsys):
        config = tmp_path / "embedded.toml"
        config.write_text("[global.markdownlint]\nMD040 = false\n", encoding="utf-8", newline="\n")
        doc = tmp_path / "doc.md"
        doc.write_text("```\nnaked\n```\n", encoding="utf-8", newline="\n")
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
            '[per-file."*doc.md".markdownlint]\nMD040 = false\n', encoding="utf-8", newline="\n"
        )
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n\n```\nnaked\n```\n", encoding="utf-8", newline="\n")
        other = tmp_path / "other.md"
        other.write_text("# T\n\n```\nnaked\n```\n", encoding="utf-8", newline="\n")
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
            "[global.markdownlint]\nMD040 = false\n"
            '[per-file."*doc.md".markdownlint]\nMD040 = true\n',
            encoding="utf-8",
            newline="\n",
        )
        doc = tmp_path / "doc.md"
        doc.write_text("```\nnaked\n```\n", encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["--no-color", "--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 0  # markdownlint findings stay warn
        assert "MD040" in out

    def test_per_file_markdownlint_parameter_overrides_base(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # Per-file settings merge onto the base table: the matching file lints
        # at the overridden parameter, the unmatched file at the base value.
        # (The fixture line carries spaces — MD013 exempts unbreakable lines.)
        config = tmp_path / "parameter.toml"
        config.write_text(
            "[global.markdownlint]\nMD013 = { line_length = 30 }\n"
            '[per-file."*doc.md".markdownlint]\nMD013 = { line_length = 120 }\n',
            encoding="utf-8",
            newline="\n",
        )
        long_line = "# T\n\n" + "word " * 12 + "end\n"
        doc = tmp_path / "doc.md"
        doc.write_text(long_line, encoding="utf-8", newline="\n")
        other = tmp_path / "other.md"
        other.write_text(long_line, encoding="utf-8", newline="\n")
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
            "[global.markdownlint]\nMD013 = { line_length = 30 }\n", encoding="utf-8", newline="\n"
        )
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n\n" + "u" * 60 + "\n", encoding="utf-8", newline="\n")
        other = tmp_path / "other.md"
        other.write_text("# T\n\n" + "word " * 12 + "end\n", encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["--no-color", "--config", str(config), str(doc), str(other)])
        out = capsys.readouterr().out
        assert code == 0
        assert str(other) in out  # wrappable long line flagged
        assert "MD013" in out
        assert str(doc) not in out  # spaceless line exempt

        strict = tmp_path / "strict.toml"
        strict.write_text(
            "[global.markdownlint]\nMD013 = { line_length = 30, strict = true }\n",
            encoding="utf-8",
            newline="\n",
        )
        code = main(["--no-color", "--config", str(strict), str(doc)])
        out = capsys.readouterr().out
        assert code == 0
        assert "MD013" in out  # strict removes the exemption

    def test_user_config_passthrough_disables_rule(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        rules = tmp_path / "rules.json"
        rules.write_text('{"MD040": false}\n', encoding="utf-8", newline="\n")
        config = tmp_path / "passthrough.toml"
        config.write_text(
            '[global.markdownlint]\nextends = "rules.json"\n', encoding="utf-8", newline="\n"
        )
        doc = tmp_path / "doc.md"
        doc.write_text("```\nnaked\n```\n", encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["--no-color", "--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 0
        assert "MD040" not in out

    def test_toml_frontmatter_not_linted_as_markdown(self, run):
        # No frontMatter setting exists; markdownlint's built-in default
        # strips the +++ block md-check detects, so its long TOML lines
        # are never linted (MD013 would fire at line length 80) and MD041
        # accepts the front-matter title key.
        text = '+++\ntitle = "A very long front matter title value that far exceeds eighty columns"\n+++\n'
        _, out = run(text)
        assert "MD013" not in out
        assert "MD041" not in out


CUSTOM_RULE = """export default {
  names: ["no-banana", "banana"],
  description: "Bananas are not prose",
  tags: ["fruit"],
  parser: "none",
  function: (params, onError) => {
    for (const [index, line] of params.lines.entries()) {
      if (line.includes("banana")) {
        onError({ lineNumber: index + 1 });
      }
    }
  },
};
"""


class TestExportedMarkdownlintTable:
    """The table's exported part is the pinned library's own rule set: current
    against the installed package, and equal to what the library's rule
    objects declare."""

    RULES_SCRIPT = """\
import { pathToFileURL } from "node:url";
import path from "node:path";
const rules = (await import(pathToFileURL(path.join(process.argv[2], "node_modules", "markdownlint", "lib", "rules.mjs")))).default;
const tags = {};
const out = rules.map((rule) => {
  for (const tag of rule.tags) {
    (tags[tag] ??= []).push(rule.names[0]);
  }
  return [rule.names, rule.tags, rule.description];
});
console.log(JSON.stringify({ rules: out, tags }));
"""

    def test_the_table_is_current_for_the_pinned_package(self, runtime_cache):
        # Regenerating from the installed library's schema must reproduce the
        # file byte for byte: a bumped pin without a re-export fails here.
        schema_path = package_dir(runtime_cache, "markdownlint") / SCHEMA_IN_PACKAGE
        assert markdownlint_table_text(schema_path) == MARKDOWNLINT_TABLE.read_text(
            encoding="utf-8"
        ), "run python -m md_check.schema --export-markdownlint"

    def test_the_table_matches_the_librarys_rule_objects(self, runtime_cache, tmp_path):
        # The export reads the library's JSON schema; the names, aliases,
        # tags, and descriptions it carries are checked against the rule
        # objects the library itself loads.
        script = tmp_path / "rules.mjs"
        script.write_text(self.RULES_SCRIPT, encoding="utf-8", newline="\n")
        out = json.loads(
            run_node([str(script), str(package_dir(runtime_cache, "markdownlint"))], 60)
        )
        library = {
            names[0]: (tuple(names[1:]), frozenset(tags), description)
            for names, tags, description in out["rules"]
        }
        table = {
            rule.id: (rule.aliases, frozenset(rule.tags), rule.description)
            for rule in MARKDOWNLINT_RULES.values()
        }
        assert library == table
        assert {tag: sorted(ids) for tag, ids in out["tags"].items()} == {
            tag.lower(): sorted(ids) for tag, ids in MARKDOWNLINT_TAGS.items()
        }


class TestUnknownMarkdownlintKeys:
    """A markdownlint key naming no rule, alias, or tag stops the run."""

    def run(self, config_text, monkeypatch, runtime_cache, tmp_path, capsys):
        config = tmp_path / "config.toml"
        config.write_text(config_text, encoding="utf-8", newline="\n")
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n\ntext\n", encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["--no-color", "--config", str(config), str(doc)])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    def test_a_misspelled_id_stops_the_run_naming_the_near_rules(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # markdownlint would ignore the key: MD01 disables nothing. The rule
        # set is in the configuration table, so the run stops when the file
        # is read, before markdownlint starts.
        code, _, err = self.run(
            "[global.markdownlint]\nMD01 = true\n", monkeypatch, runtime_cache, tmp_path, capsys
        )
        assert code == 2
        # Every rule one insertion, deletion, or substitution away: MD001
        # (a zero short) and each MD0n1, MD01n rule (a digit short).
        assert err.endswith(
            ": [global.markdownlint].MD01: 'MD01' names no markdownlint rule, alias, or tag"
            " — did you mean MD001, MD010 to MD014, MD018 to MD019, MD021, MD031, MD041 "
            "or MD051?\n"
        )

    def test_one_near_rule_is_named_alone(self, monkeypatch, runtime_cache, tmp_path, capsys):
        _, _, err = self.run(
            "[global.markdownlint]\nMD13 = true\n", monkeypatch, runtime_cache, tmp_path, capsys
        )
        assert "did you mean MD013?" in err

    def test_a_custom_rules_path_naming_no_file_stops_the_run(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        code, _, err = self.run(
            '[global.markdownlint]\ncustomRules = ["./nope.mjs"]\n',
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 2
        nope = (tmp_path / "nope.mjs").resolve().as_posix()
        assert err.endswith(f": [global.markdownlint].customRules[0]: no module at {nope}\n")

    def test_a_custom_rules_package_nothing_installed_stops_the_run(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        code, _, err = self.run(
            '[global.markdownlint]\ncustomRules = ["markdownlint-rule-nothing"]\n',
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 2
        assert err.endswith(
            ": [global.markdownlint].customRules[0]: no module at markdownlint-rule-nothing\n"
        )

    def test_every_missing_reference_is_named(self, monkeypatch, runtime_cache, tmp_path, capsys):
        code, _, err = self.run(
            '[global.markdownlint]\ncustomRules = ["./nope.mjs", "markdownlint-rule-nothing"]\n',
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 2
        nope = (tmp_path / "nope.mjs").resolve().as_posix()
        assert err.endswith(
            ": [global.markdownlint].customRules[0]: no module at "
            f"{nope}; [global.markdownlint].customRules[1]: no module at "
            "markdownlint-rule-nothing\n"
        )

    def test_the_modules_load_whatever_the_layers_and_on_the_format_flow(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        config = tmp_path / "config.toml"
        config.write_text(
            '[global.markdownlint]\ncustomRules = ["./nope.mjs"]\n', encoding="utf-8", newline="\n"
        )
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n\ntext\n", encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        for argv in (
            ["--no-color", "--no-markdownlint", "--config", str(config), str(doc)],
            ["format", "--check", "--config", str(config), str(doc)],
        ):
            code = main(argv)
            err = capsys.readouterr().err
            assert code == 2, argv
            assert "[global.markdownlint].customRules[0]: no module at" in err, argv

    def test_the_check_runs_even_when_markdownlint_does_not(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # A misspelled key used to be judged only when markdownlint ran; a
        # run with the layer off, or with no document to lint, never saw it.
        code, _, err = self.run(
            "[global.markdownlint]\nMD13 = true\n",
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 2
        assert "did you mean MD013?" in err
        assert main(["--no-markdownlint", "--config", str(tmp_path / "config.toml")]) == 2
        capsys.readouterr()

    def test_an_option_a_rule_does_not_take_stops_the_run(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # The library reads a misspelled option as absent and lints on under
        # the default; md-check stops before linting.
        code, out, err = self.run(
            "[global.markdownlint]\nMD013 = { line_lenght = 100 }\n",
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 2
        assert out == ""
        assert "[global.markdownlint].MD013: unknown option 'line_lenght' (the rule takes:" in err

    def test_a_retired_wrapper_key_names_no_rule(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        for key in ("noBanner", "outputFormatters", "markdownItPlugins"):
            code, _, err = self.run(
                f"[global.markdownlint]\n{key} = true\n",
                monkeypatch,
                runtime_cache,
                tmp_path,
                capsys,
            )
            assert code == 2
            assert f"'{key}' names no markdownlint rule, alias, or tag" in err
            assert "did you mean" not in err
            assert "a custom rule's settings need customRules" in err

    def test_a_per_file_table_and_an_extends_file_are_covered(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        code, _, err = self.run(
            '[per-file."*doc.md".markdownlint]\nMD01 = true\n',
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 2
        assert "[per-file.\"*doc.md\".markdownlint].MD01: 'MD01' names no markdownlint rule" in err
        # An extends file is read by md-check before anything is linted: its
        # entries are judged there, under the file's own name.
        (tmp_path / "rules.json").write_text('{"MD01": true}\n', encoding="utf-8", newline="\n")
        code, _, err = self.run(
            '[global.markdownlint]\nextends = "rules.json"\n',
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 2
        assert "rules.json: MD01: 'MD01' names no markdownlint rule, alias, or tag" in err

    def test_rule_names_aliases_and_tags_are_known_keys(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        code, _, err = self.run(
            "[global.markdownlint]\nMD040 = false\nsingle-title = false\nwhitespace = false\n",
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 0
        assert "names no rule" not in err

    def test_a_custom_rules_names_and_tags_are_known_keys(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        (tmp_path / "no-banana.mjs").write_text(CUSTOM_RULE, encoding="utf-8", newline="\n")
        for key in ("no-banana", "banana", "fruit"):
            code, _, err = self.run(
                f'[global.markdownlint]\ncustomRules = ["./no-banana.mjs"]\n{key} = true\n',
                monkeypatch,
                runtime_cache,
                tmp_path,
                capsys,
            )
            assert code == 0, key
            assert "names no rule" not in err

    def test_a_custom_rule_reports_under_its_name(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        (tmp_path / "no-banana.mjs").write_text(CUSTOM_RULE, encoding="utf-8", newline="\n")
        (tmp_path / "doc.md").write_text("# T\n\na banana\n", encoding="utf-8", newline="\n")
        config = tmp_path / "config.toml"
        config.write_text(
            '[global.markdownlint]\ncustomRules = ["./no-banana.mjs"]\nno-banana = true\n',
            encoding="utf-8",
            newline="\n",
        )
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["--no-color", "--config", str(config), str(tmp_path / "doc.md")])
        assert code == 0
        assert "markdownlint.no-banana" in capsys.readouterr().out

    def test_a_misspelled_custom_rule_name_stops_the_run(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        (tmp_path / "no-banana.mjs").write_text(CUSTOM_RULE, encoding="utf-8", newline="\n")
        code, _, err = self.run(
            '[global.markdownlint]\ncustomRules = ["./no-banana.mjs"]\nno-bananas = true\n',
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 2
        assert "'no-bananas' names no rule, alias, or tag — did you mean no-banana?" in err

    def test_a_custom_rule_tag_works_in_severity_ignore_and_directives(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        (tmp_path / "no-banana.mjs").write_text(CUSTOM_RULE, encoding="utf-8", newline="\n")
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n\na banana\n", encoding="utf-8", newline="\n")
        config = tmp_path / "config.toml"
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        # Severity elevation via custom tag makes the run exit 1.
        config.write_text(
            '[global.markdownlint]\ncustomRules = ["./no-banana.mjs"]\nno-banana = true\n'
            '[global.lint.severity]\nfruit = "error"\n',
            encoding="utf-8",
            newline="\n",
        )
        assert main(["--no-color", "--config", str(config), str(doc)]) == 1
        assert "error: markdownlint.no-banana" in capsys.readouterr().out
        # Ignore via custom tag hides the finding.
        config.write_text(
            '[global.markdownlint]\ncustomRules = ["./no-banana.mjs"]\nno-banana = true\n'
            '[global.lint]\nignore = ["markdownlint.fruit"]\n',
            encoding="utf-8",
            newline="\n",
        )
        assert main(["--no-color", "--config", str(config), str(doc)]) == 0
        assert "markdownlint.no-banana" not in capsys.readouterr().out
        # Inline directive via custom tag suppresses the finding.
        config.write_text(
            '[global.markdownlint]\ncustomRules = ["./no-banana.mjs"]\nno-banana = true\n',
            encoding="utf-8",
            newline="\n",
        )
        doc.write_text(
            "# T\n\n<!-- md-check-disable-next-line fruit -->\na banana\n",
            encoding="utf-8",
            newline="\n",
        )
        assert main(["--no-color", "--config", str(config), str(doc)]) == 0
        assert "markdownlint.no-banana" not in capsys.readouterr().out

    def test_a_custom_rule_alias_works_in_severity_ignore_and_directives(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # `banana` is the custom rule's second name — an alias of no-banana.
        (tmp_path / "no-banana.mjs").write_text(CUSTOM_RULE, encoding="utf-8", newline="\n")
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n\na banana\n", encoding="utf-8", newline="\n")
        config = tmp_path / "config.toml"
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        config.write_text(
            '[global.markdownlint]\ncustomRules = ["./no-banana.mjs"]\nno-banana = true\n'
            '[global.lint.severity]\n"markdownlint.banana" = "error"\n',
            encoding="utf-8",
            newline="\n",
        )
        assert main(["--no-color", "--config", str(config), str(doc)]) == 1
        assert "error: markdownlint.no-banana" in capsys.readouterr().out
        config.write_text(
            '[global.markdownlint]\ncustomRules = ["./no-banana.mjs"]\nno-banana = true\n'
            '[global.lint]\nignore = ["banana"]\n',
            encoding="utf-8",
            newline="\n",
        )
        assert main(["--no-color", "--config", str(config), str(doc)]) == 0
        assert "markdownlint.no-banana" not in capsys.readouterr().out
        config.write_text(
            '[global.markdownlint]\ncustomRules = ["./no-banana.mjs"]\nno-banana = true\n',
            encoding="utf-8",
            newline="\n",
        )
        doc.write_text(
            "# T\n\n<!-- md-check-disable-next-line banana -->\na banana\n",
            encoding="utf-8",
            newline="\n",
        )
        assert main(["--no-color", "--config", str(config), str(doc)]) == 0
        assert "markdownlint.no-banana" not in capsys.readouterr().out


class TestRulePatternsWithCustomRules:
    """A rule pattern the file left standing for the custom rules is judged
    again once they are loaded: one that still names nothing stops the run,
    on both flows and whatever the layers."""

    BASE = '[global.markdownlint]\ncustomRules = ["./no-banana.mjs"]\n'

    @pytest.fixture(autouse=True)
    def custom_rule_files(self, tmp_path):
        (tmp_path / "no-banana.mjs").write_text(CUSTOM_RULE, encoding="utf-8", newline="\n")
        (tmp_path / "doc.md").write_text("# T\n\ntext\n", encoding="utf-8", newline="\n")

    def run(self, config_text, monkeypatch, runtime_cache, tmp_path, capsys, *argv):
        return self.run_command(
            ["--no-color", "--config", str(tmp_path / "config.toml"), *argv],
            config_text,
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )

    def run_format_check(self, config_text, monkeypatch, runtime_cache, tmp_path, capsys):
        return self.run_command(
            ["format", "--check", "--config", str(tmp_path / "config.toml")],
            config_text,
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )

    def run_command(self, prefix, config_text, monkeypatch, runtime_cache, tmp_path, capsys):
        config = tmp_path / "config.toml"
        config.write_text(config_text, encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main([*prefix, str(tmp_path / "doc.md")])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    def test_a_misspelled_pattern_stops_the_run_naming_its_place(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        code, out, err = self.run(
            self.BASE + '[global.lint]\nignore = ["banan"]\n',
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 2
        assert out == ""
        assert "[global.lint].ignore: 'banan' is not a rule pattern" in err
        assert "— did you mean banana?" in err

    def test_the_custom_rules_own_names_are_rule_patterns(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        for pattern in ("no-banana", "banana", "fruit", "markdownlint.fruit"):
            code, _, err = self.run(
                self.BASE + f'[global.lint]\nignore = ["{pattern}"]\n',
                monkeypatch,
                runtime_cache,
                tmp_path,
                capsys,
            )
            assert code == 0, pattern
            assert "names no" not in err

    def test_a_per_file_table_and_the_format_lists_are_judged_too(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        code, _, err = self.run(
            self.BASE + '[per-file."*doc.md".lint]\nignore = { add = ["banan"] }\n',
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 2
        assert "[per-file.\"*doc.md\".lint].ignore: 'banan' is not a rule pattern" in err
        code, _, err = self.run_format_check(
            self.BASE + '[format]\nnot_format = ["markdownlint.banan"]\n',
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 2
        assert (
            "[format].not_format: 'markdownlint.banan' names no markdownlint rule, alias, "
            "or tag — did you mean banana?" in err
        )

    def test_the_patterns_are_judged_even_when_markdownlint_does_not_run(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # The modules are loaded for the judgement alone: the markdownlint
        # package is at hand for them whatever the layers.
        code, _, err = self.run(
            self.BASE + '[global.lint]\nignore = ["banan"]\n',
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
            "--no-markdownlint",
        )
        assert code == 2
        assert "[global.lint].ignore: 'banan' is not a rule pattern" in err


class TestRuleState:
    """A settings table carries options and never turns a rule on. The
    library reads it as an enabled rule whatever ``default`` says; md-check
    keeps the rule off until something enables it explicitly, and reports
    options given to a rule that is off. The tables are read as layers, in
    order — the files a table extends, the table, then each ``[per-file]``
    table that selects the file — and each rule's state is what the last
    entry naming it says."""

    LONG = "# T\n\n" + "word " * 12 + "end\n"  # over MD013's limit at line_length = 30

    def check(self, config_text, doc_text, monkeypatch, runtime_cache, tmp_path, capsys, *extra):
        config = tmp_path / "config.toml"
        config.write_text(config_text, encoding="utf-8", newline="\n")
        doc = tmp_path / "doc.md"
        doc.write_text(doc_text, encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["--no-color", "--config", str(config), *extra, str(doc)])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    def test_a_rule_default_turns_off_stays_off_when_given_options(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        code, out, err = self.check(
            "[global.markdownlint]\ndefault = false\nMD013 = { line_length = 30 }\n",
            self.LONG,
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 0
        assert "MD013" not in out  # the library alone would have flagged the line
        assert (
            "warning: [global.markdownlint]: MD013 is given options but stays off — "
            "[global.markdownlint] turns it off (default = false); add enabled = true to its "
            "table, or drop the options\n"
        ) in err

    def test_enabled_next_to_the_options_runs_the_rule_with_them(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        code, out, err = self.check(
            "[global.markdownlint]\ndefault = false\nMD013 = { enabled = true, line_length = 30 }\n",
            self.LONG,
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert "markdownlint.MD013" in out
        assert "is given options" not in err
        # Control: the same document under the library's own limit is clean,
        # so the finding above ran under the option, not despite it.
        code, out, _ = self.check(
            "[global.markdownlint]\ndefault = false\nMD013 = { enabled = true }\n",
            self.LONG,
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert "MD013" not in out
        assert code == 0

    def test_a_tag_turning_rules_off_is_not_undone_by_a_settings_object(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        code, out, err = self.check(
            "[global.markdownlint]\nwhitespace = false\nMD009 = { br_spaces = 2 }\n",
            "# T\n\nkept   \n",
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 0
        assert "MD009" not in out
        assert "[global.markdownlint] turns it off (whitespace = false)" in err

    def test_a_per_file_table_gives_options_to_a_rule_the_global_table_turns_off(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        config = (
            "[global.markdownlint]\nMD013 = false\n"
            '[per-file."*doc.md".markdownlint]\nMD013 = { line_length = 30 }\n'
        )
        code, out, err = self.check(config, self.LONG, monkeypatch, runtime_cache, tmp_path, capsys)
        assert "MD013" not in out
        assert 'warning: [per-file."*doc.md".markdownlint]: MD013 is given options' in err
        config = config.replace(
            "MD013 = { line_length = 30 }", "MD013 = { enabled = true, line_length = 30 }"
        )
        code, out, err = self.check(config, self.LONG, monkeypatch, runtime_cache, tmp_path, capsys)
        assert code == 0
        assert "markdownlint.MD013" in out
        assert "is given options" not in err

    def test_options_the_global_table_gives_a_per_file_table_turns_off_are_no_ones_mistake(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # The per-file table turns the rule off for its files; options given
        # where the rule was on are simply not used there.
        for config, doc in (
            (
                "[global.markdownlint]\nMD013 = { line_length = 30 }\n"
                '[per-file."*doc.md".markdownlint]\nMD013 = false\n',
                self.LONG,
            ),
            (
                "[global.markdownlint]\nMD009 = { br_spaces = 2 }\n"
                '[per-file."*doc.md".markdownlint]\nwhitespace = false\n',
                "kept   \n",
            ),
        ):
            code, out, err = self.check(config, doc, monkeypatch, runtime_cache, tmp_path, capsys)
            assert code == 0
            assert "markdownlint.MD013" not in out
            assert "markdownlint.MD009" not in out
            assert "is given options" not in err

    def test_a_later_entry_naming_the_rule_replaces_the_option_it_writes(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # The per-file table gives the rule its options for its files, as a
        # later entry does for the library; a file it does not select keeps
        # the global ones.
        config = (
            "[global.markdownlint]\nMD013 = { line_length = 30 }\n"
            '[per-file."*doc.md".markdownlint]\nMD013 = { line_length = 120 }\n'
        )
        config_file = tmp_path / "config.toml"
        config_file.write_text(config, encoding="utf-8", newline="\n")
        (tmp_path / "doc.md").write_text(self.LONG, encoding="utf-8", newline="\n")
        (tmp_path / "other.md").write_text(self.LONG, encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(
            [
                "--no-color",
                "--config",
                str(config_file),
                str(tmp_path / "doc.md"),
                str(tmp_path / "other.md"),
            ]
        )
        out = capsys.readouterr().out
        assert code == 0
        assert "doc.md" not in out
        assert "other.md" in out
        assert "markdownlint.MD013" in out

    def test_a_later_table_writes_its_options_option_by_option(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # The per-file table changes the line length alone: the heading
        # length the global table set stays — were a later entry to replace
        # the options wholesale, the heading would fall back to the library's
        # 80 and be flagged. A boolean writes the state alone: the options
        # the earlier tables wrote stay.
        text = "# " + "word " * 18 + "end\n\n" + "word " * 12 + "end\n"  # 95 and 63 characters
        base = "[global.markdownlint]\nMD013 = { line_length = 30, heading_line_length = 200 }\n"
        where = '[per-file."*doc.md".markdownlint]'
        config_file = tmp_path / "config.toml"
        (tmp_path / "doc.md").write_text(text, encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        config_file.write_text(
            f"{base}{where}\nMD013 = {{ line_length = 120 }}\n", encoding="utf-8", newline="\n"
        )
        code = main(["--no-color", "--config", str(config_file), str(tmp_path / "doc.md")])
        out = capsys.readouterr().out
        assert (code, "markdownlint.MD013" in out) == (0, False)  # 63 < 120, the heading < 200
        config_file.write_text(f"{base}{where}\nMD013 = true\n", encoding="utf-8", newline="\n")
        code = main(["--no-color", "--config", str(config_file), str(tmp_path / "doc.md")])
        out = capsys.readouterr().out
        assert "markdownlint.MD013: Line length (Expected: 30; Actual: 63)" in out

    def test_an_array_option_takes_the_extend_form(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # MD044 flags the lower-cased spellings of the names it is given; the
        # per-file extend form adds a name to the global list, a plain list
        # replaces it.
        text = "# T\n\nkubernetes nodejs\n"
        base = '[global.markdownlint]\nMD044 = { names = ["Kubernetes"] }\n'
        where = '[per-file."*doc.md".markdownlint]'
        config_file = tmp_path / "config.toml"
        (tmp_path / "doc.md").write_text(text, encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        for written, expected in (
            ('MD044 = { names = { add = ["NodeJS"] } }', ["Kubernetes", "NodeJS"]),
            ('MD044 = { names = ["NodeJS"] }', ["NodeJS"]),
        ):
            config_file.write_text(f"{base}{where}\n{written}\n", encoding="utf-8", newline="\n")
            code = main(["--no-color", "--config", str(config_file), str(tmp_path / "doc.md")])
            out = capsys.readouterr().out
            assert code == 0
            assert [name for name in ("Kubernetes", "NodeJS") if f"Expected: {name}" in out] == (
                expected
            )

    def test_the_extend_form_extends_the_library_default_too(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # MD052's ignored labels default to ["x"]: the extend form adds to the
        # rule's own default when no table wrote the option, so both labels
        # are ignored; a plain list replaces the default, and x is flagged.
        text = "# T\n\n[a][x] and [b][y]\n"
        (tmp_path / "doc.md").write_text(text, encoding="utf-8", newline="\n")
        config_file = tmp_path / "config.toml"
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        for written, flagged in (
            ('MD052 = { ignored_labels = { add = ["y"] } }', False),
            ('MD052 = { ignored_labels = ["y"] }', True),
        ):
            config_file.write_text(
                f"[global.markdownlint]\n{written}\n", encoding="utf-8", newline="\n"
            )
            code = main(["--no-color", "--config", str(config_file), str(tmp_path / "doc.md")])
            out = capsys.readouterr().out
            assert code == 0
            assert ("markdownlint.MD052" in out) is flagged

    def test_a_per_file_table_default_is_the_state_its_rules_start_from(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # A per-file `default` replaces the global one for the file's rules —
        # and is that table turning a rule off, which reports nothing.
        doc = self.LONG + "\n* a\n- b\n"  # an inconsistent list: MD004 fires when it is on
        where = '[per-file."*doc.md".markdownlint]'
        code, out, err = self.check(
            "[global.markdownlint]\nMD013 = { line_length = 30 }\n"
            '[per-file."*doc.md".markdownlint]\ndefault = false\nMD004 = { style = "dash" }\n',
            doc,
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 0
        assert "MD013" not in out
        assert "MD004" not in out
        assert (
            f"warning: {where}: MD004 is given options but stays off — {where} turns it off "
            "(default = false); add enabled = true to its table, or drop the options\n"
        ) in err
        assert "MD013 is given options" not in err
        # An explicit entry beats a default wherever each stands.
        for config in (
            "[global.markdownlint]\nMD004 = true\n"
            '[per-file."*doc.md".markdownlint]\ndefault = false\n',
            "[global.markdownlint]\ndefault = false\n"
            '[per-file."*doc.md".markdownlint]\ndefault = true\n',
        ):
            code, out, err = self.check(config, doc, monkeypatch, runtime_cache, tmp_path, capsys)
            assert code == 0
            assert "markdownlint.MD004" in out

    def test_a_later_default_moves_the_cause_or_turns_the_rule_on(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        base = "[global.markdownlint]\ndefault = false\nMD013 = { line_length = 30 }\n"
        where = '[per-file."*doc.md".markdownlint]'
        args = (monkeypatch, runtime_cache, tmp_path, capsys)
        # Still off under the per-file table's own default: the options stay
        # unused and are still reported, the later default now the cause.
        code, out, err = self.check(
            base + '[per-file."*doc.md".markdownlint]\ndefault = false\n', self.LONG, *args
        )
        assert code == 0
        assert "MD013" not in out
        assert (
            f"warning: [global.markdownlint]: MD013 is given options but stays off — {where} turns "
            "it off (default = false); add enabled = true to its table, or drop the options\n"
        ) in err
        # Turned on by it: the options apply and nothing is reported.
        code, out, err = self.check(
            base + '[per-file."*doc.md".markdownlint]\ndefault = true\n', self.LONG, *args
        )
        assert code == 0
        assert "markdownlint.MD013: Line length (Expected: 30; Actual: 63)" in out
        assert "is given options" not in err

    def test_the_warning_rides_the_json_report_and_is_reported_once(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        config = "[global.markdownlint]\ndefault = false\nMD013 = { line_length = 30 }\n"
        config_file = tmp_path / "config.toml"
        config_file.write_text(config, encoding="utf-8", newline="\n")
        (tmp_path / "a.md").write_text(self.LONG, encoding="utf-8", newline="\n")
        (tmp_path / "b.md").write_text(self.LONG, encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(
            [
                "--no-color",
                "--config",
                str(config_file),
                str(tmp_path / "a.md"),
                str(tmp_path / "b.md"),
                "--json",
            ]
        )
        captured = capsys.readouterr()
        assert code == 0
        expected = (
            "warning: [global.markdownlint]: MD013 is given options but stays off — "
            "[global.markdownlint] turns it off (default = false); add enabled = true to its "
            "table, or drop the options"
        )
        assert [
            w for w in json.loads(captured.out)["messages"] if "MD013 is given options" in w
        ] == [expected]
        assert captured.err.count(expected) == 1
        # The rule set's tables are read when the rule set runs.
        code, _, err = self.check(
            config, self.LONG, monkeypatch, runtime_cache, tmp_path, capsys, "--no-markdownlint"
        )
        assert code == 0
        assert "is given options" not in err

    def test_the_fixer_follows_the_same_state(self, monkeypatch, runtime_cache, tmp_path, capsys):
        for setting, kept in (
            ("MD009 = { br_spaces = 2 }", "some text   \n"),
            ("MD009 = { enabled = true, br_spaces = 2 }", "some text\n"),
        ):
            (tmp_path / "config.toml").write_text(
                f"[global.markdownlint]\ndefault = false\n{setting}\n",
                encoding="utf-8",
                newline="\n",
            )
            doc = tmp_path / "doc.md"
            doc.write_text("# Title\n\nsome text   \n", encoding="utf-8", newline="\n")
            monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
            assert main(["format", "--config", str(tmp_path / "config.toml"), str(doc)]) == 0
            err = capsys.readouterr().err
            assert doc.read_text(encoding="utf-8") == f"# Title\n\n{kept}"
            assert ("MD009 is given options but stays off" in err) == (kept.endswith("   \n"))


class TestExtendsFiles:
    """The files a markdownlint table extends are md-check's to read — a
    file or a list of files, each extending files of its own — and their
    entries are judged one by one, like the configuration file's own
    tables. The library never sees them: it lints under what md-check
    resolved."""

    LONG = TestRuleState.LONG  # over MD013's limit at line_length = 30
    NAKED_FENCE = "\n```\nnaked\n```\n"

    def run(self, config_text, doc_text, monkeypatch, runtime_cache, tmp_path, capsys):
        config = tmp_path / "config.toml"
        config.write_text(config_text, encoding="utf-8", newline="\n")
        doc = tmp_path / "doc.md"
        doc.write_text(doc_text, encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["--no-color", "--config", str(config), str(doc)])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    def write(self, tmp_path, name: str, text: str) -> Path:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def test_a_list_of_files_is_read_in_the_order_written(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        self.write(tmp_path, "base.json", '{"MD040": false, "MD013": {"line_length": 30}}\n')
        self.write(tmp_path, "more.json", '{"MD013": {"line_length": 120}}\n')
        doc = self.LONG + self.NAKED_FENCE
        args = (monkeypatch, runtime_cache, tmp_path, capsys)
        # The later file's entry replaces the earlier one's options.
        code, out, _ = self.run(
            '[global.markdownlint]\nextends = ["base.json", "more.json"]\n', doc, *args
        )
        assert code == 0
        assert "MD040" not in out
        assert "MD013" not in out
        # Reversed, the narrower limit is the one in force.
        _, out, _ = self.run(
            '[global.markdownlint]\nextends = ["more.json", "base.json"]\n', doc, *args
        )
        assert "markdownlint.MD013: Line length (Expected: 30; Actual: 63)" in out
        assert "MD040" not in out

    def test_a_file_extends_files_of_its_own(self, monkeypatch, runtime_cache, tmp_path, capsys):
        self.write(tmp_path, "sub/leaf.json", '{"MD040": false, "MD013": {"line_length": 30}}\n')
        self.write(tmp_path, "top.json", '{"extends": "./sub/leaf.json", "MD013": false}\n')
        code, out, err = self.run(
            '[global.markdownlint]\nextends = "top.json"\n',
            self.LONG + self.NAKED_FENCE,
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 0
        assert "MD013" not in out  # the extending file's false wins over the options
        assert "MD040" not in out
        assert "is given options" not in err

    def test_a_per_file_extends_replaces_or_extends_the_global_one(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # `extends` is a list key: a per-file table's plain list replaces the
        # files the global table extended — the matching file does not read
        # them, while a file the section does not select does — and the
        # extend form keeps them. The table's own files are read before its
        # own entries either way.
        self.write(tmp_path, "base.json", '{"MD040": false, "MD013": {"line_length": 30}}\n')
        self.write(tmp_path, "own.json", '{"MD013": {"line_length": 120}}\n')
        config_file = tmp_path / "config.toml"
        (tmp_path / "doc.md").write_text(
            self.LONG + self.NAKED_FENCE, encoding="utf-8", newline="\n"
        )
        (tmp_path / "other.md").write_text(
            self.LONG + self.NAKED_FENCE, encoding="utf-8", newline="\n"
        )
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        for written, md040_on in (
            ('extends = "own.json"', True),
            ('extends = { add = ["own.json"] }', False),
        ):
            config_file.write_text(
                '[global.markdownlint]\nextends = "base.json"\n'
                f'[per-file."*doc.md".markdownlint]\n{written}\n',
                encoding="utf-8",
                newline="\n",
            )
            code = main(
                [
                    "--no-color",
                    "--config",
                    str(config_file),
                    str(tmp_path / "doc.md"),
                    str(tmp_path / "other.md"),
                ]
            )
            out = capsys.readouterr().out
            assert code == 0
            md013 = [line for line in out.splitlines() if "MD013" in line]
            md040 = [line for line in out.splitlines() if "MD040" in line]
            # other.md always reads base.json: its 30 flags the long line and
            # its false keeps MD040 off. doc.md lints at own.json's 120; MD040
            # is on there only when base.json is not read.
            assert len(md013) == 1
            assert "other.md" in md013[0]
            assert len(md040) == (1 if md040_on else 0)

    def test_comments_and_trailing_commas_are_accepted(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        self.write(
            tmp_path, "rules.json", '{\n  // fenced code needs a language\n  "MD040": false,\n}\n'
        )
        code, out, _ = self.run(
            '[global.markdownlint]\nextends = "rules.json"\n',
            self.NAKED_FENCE,
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 0
        assert "MD040" not in out

    def test_the_extends_files_are_read_once_in_a_format_run(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # A format run groups its documents once per round; the extends
        # files are read once for the whole run. The document takes two
        # rounds: MD009 strips the excess trailing spaces of a hard break,
        # then paragraph-multiline joins the two lines.
        self.write(tmp_path, "base.json", '{"MD040": false}\n')
        self.write(
            tmp_path,
            "config.toml",
            '[global.markdownlint]\nextends = "base.json"\n'
            "[global.content]\nparagraph_multiline = true\n",
        )
        doc = tmp_path / "doc.md"
        doc.write_text("line one   \nline two\n", encoding="utf-8", newline="\n")
        shims: list[str] = []

        def counting(args, timeout):
            shims.append(Path(args[0]).name)
            return run_node(args, timeout)

        monkeypatch.setattr(markdownlint, "run_node", counting)
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["format", "--config", str(tmp_path / "config.toml"), str(doc)])
        assert code == 0
        assert doc.read_text(encoding="utf-8") == "line one line two\n"
        assert shims.count("markdownlint_lint.mjs") == 2
        assert shims.count("jsonc_parse.mjs") == 1

    @pytest.mark.parametrize(
        ("text", "fragment"),
        [
            (
                '{"MD01": true}\n',
                "rules.json: MD01: 'MD01' names no markdownlint rule, alias, or tag",
            ),
            (
                '{"MD013": {"line_lenght": 30}}\n',
                "rules.json: MD013: unknown option 'line_lenght' (the rule takes:",
            ),
            ('{"MD013": {"line_length": "30"}}\n', "rules.json: MD013.line_length must be an"),
            (
                '{"MD013": "error"}\n',
                "rules.json: MD013: 'error' is markdownlint's severity spelling",
            ),
            (
                '{"MD013": {"severity": "warning"}}\n',
                "rules.json: MD013.severity is markdownlint's severity key",
            ),
            ('{"default": "warning"}\n', "rules.json: default: 'warning' is markdownlint's"),
            (
                '{"whitespace": {"br_spaces": 2}}\n',
                "rules.json: whitespace: must be true or false: a tag turns its rules on or off",
            ),
            ('{"overrides": []}\n', "rules.json: overrides is reserved by md-check"),
        ],
    )
    def test_an_entry_the_rule_set_does_not_take_stops_the_run(
        self, monkeypatch, runtime_cache, tmp_path, capsys, text, fragment
    ):
        # The library would ignore the entry — an unknown option reads as
        # absent, and the rule lints on under its default — or act on the
        # severity spelling md-check reserves for [global.lint.severity].
        self.write(tmp_path, "rules.json", text)
        code, out, err = self.run(
            '[global.markdownlint]\nextends = "rules.json"\n',
            self.NAKED_FENCE,
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 2
        assert out == ""
        assert fragment in err

    @pytest.mark.parametrize(
        ("name", "text", "fragment"),
        [
            ("nope.json", None, "nope.json: cannot be read (ENOENT)"),
            ("broken.json", '{ "MD040": false \n', "broken.json: is not valid JSONC:"),
            ("list.json", "[1, 2]\n", "list.json: does not hold a JSON object"),
            ("empty.json", "", "empty.json: is not valid JSONC: ValueExpected"),
            ("ref.json", '{"extends": 3}\n', "ref.json: extends 3: not a file"),
            ("blank.json", '{"extends": " "}\n', 'blank.json: extends " ": not a file'),
        ],
    )
    def test_a_file_that_cannot_be_read_stops_the_run_naming_it(
        self, monkeypatch, runtime_cache, tmp_path, capsys, name, text, fragment
    ):
        if text is not None:
            self.write(tmp_path, name, text)
        code, out, err = self.run(
            f'[global.markdownlint]\nextends = "{name}"\n',
            self.NAKED_FENCE,
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 2
        assert out == ""
        assert "mdc: config error: markdownlint extends file: " in err
        assert fragment in err

    def test_an_extends_chain_that_loops_back_stops_the_run(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        self.write(tmp_path, "a.json", '{"extends": "b.json", "MD040": false}\n')
        self.write(tmp_path, "b.json", '{"extends": "a.json"}\n')
        code, out, err = self.run(
            '[global.markdownlint]\nextends = "a.json"\n',
            self.NAKED_FENCE,
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 2
        assert out == ""
        assert "a.json: is reached again along its own extends chain (" in err
        assert err.endswith("b.json extends it)\n")

    def test_a_per_file_table_extends_a_file_for_its_files(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        self.write(tmp_path, "wide.json", '{"MD013": {"line_length": 120}}\n')
        config = tmp_path / "config.toml"
        config.write_text(
            "[global.markdownlint]\nMD013 = { line_length = 30 }\n"
            '[per-file."*doc.md".markdownlint]\nextends = "wide.json"\n',
            encoding="utf-8",
            newline="\n",
        )
        (tmp_path / "doc.md").write_text(self.LONG, encoding="utf-8", newline="\n")
        (tmp_path / "other.md").write_text(self.LONG, encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(
            [
                "--no-color",
                "--config",
                str(config),
                str(tmp_path / "doc.md"),
                str(tmp_path / "other.md"),
            ]
        )
        out = capsys.readouterr().out
        assert code == 0
        assert "doc.md" not in out
        assert "other.md" in out

    def test_the_extending_table_is_read_after_the_files_it_extends(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        self.write(tmp_path, "off.json", '{"MD013": false}\n')
        args = (monkeypatch, runtime_cache, tmp_path, capsys)
        # An entry that finds its rule off stays unused, whoever turned the
        # rule off — an extends file is a layer like the others.
        code, out, err = self.run(
            '[global.markdownlint]\nextends = "off.json"\nMD013 = { line_length = 30 }\n',
            self.LONG,
            *args,
        )
        assert code == 0
        assert "MD013" not in out
        assert "warning: [global.markdownlint]: MD013 is given options but stays off" in err
        assert "turns it off (MD013 = false)" in err
        # In the other order the table turns off a rule that was given its
        # options while it was on: nothing to report.
        self.write(tmp_path, "on.json", '{"MD013": {"line_length": 30}}\n')
        code, out, err = self.run(
            '[global.markdownlint]\nextends = "on.json"\nMD013 = false\n', self.LONG, *args
        )
        assert "MD013" not in out
        assert "is given options" not in err

    def test_options_given_inside_an_extends_file_to_a_rule_that_is_off(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        rules = self.write(
            tmp_path, "rules.json", '{"default": false, "MD013": {"line_length": 30}}\n'
        )
        code, out, err = self.run(
            '[global.markdownlint]\nextends = "rules.json"\n',
            self.LONG,
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 0
        assert "MD013" not in out
        name = str(rules.resolve())
        assert (
            f"warning: {name}: MD013 is given options but stays off — {name} turns it off "
            "(default = false); add enabled = true to its table, or drop the options\n"
        ) in err

    def test_a_custom_rules_setting_is_judged_when_the_rules_load(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        self.write(tmp_path, "no-banana.mjs", CUSTOM_RULE)
        config = (
            '[global.markdownlint]\ncustomRules = ["./no-banana.mjs"]\nextends = "rules.json"\n'
        )
        args = (monkeypatch, runtime_cache, tmp_path, capsys)
        self.write(tmp_path, "rules.json", '{"no-bananas": true}\n')
        code, out, err = self.run(config, "# T\n\na banana\n", *args)
        assert code == 2
        assert "markdownlint rule configuration: " in err
        assert (
            "rules.json: 'no-bananas' names no rule, alias, or tag — did you mean no-banana?" in err
        )
        self.write(tmp_path, "rules.json", '{"no-banana": true}\n')
        code, out, err = self.run(config, "# T\n\na banana\n", *args)
        assert code == 0
        assert "markdownlint.no-banana" in out

    def test_duplicate_keys_in_extends_and_custom_rule_aliases_warn(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        self.write(tmp_path, "no-banana.mjs", CUSTOM_RULE)
        self.write(
            tmp_path,
            "rules.json",
            '{"MD040": false, "MD040": true, "MD013": false, "line-length": true}\n',
        )
        code, _, err = self.run(
            '[global.markdownlint]\ncustomRules = ["./no-banana.mjs"]\n'
            'extends = "rules.json"\nno-banana = true\nbanana = false\n',
            "# T\n\na banana\n",
            monkeypatch,
            runtime_cache,
            tmp_path,
            capsys,
        )
        assert code == 0
        assert "duplicate key 'MD040' — the later entry wins" in err
        assert "'line-length' configures MD013 again (already configured by 'MD013')" in err
        assert "'banana' configures no-banana again (already configured by 'no-banana')" in err


class TestMathInvalid:
    def test_broken_formula_reported(self, run):
        code, out = run("bad $\\frac{$ here\n")
        assert "render.math-invalid" in out
        assert "KaTeX parse error" in out
        assert code == 1

    def test_good_formula_passes(self, run):
        _, out = run("good $\\frac{1}{2}$ here\n")
        assert "math-invalid" not in out

    def test_inline_double_dollar_compiles_whole_by_default(self, run):
        # Default dollar_math.inline_double_dollar = "display": the whole
        # $$…$$ span is one formula handed to KaTeX. Under the legacy single
        # decode the dollars paired singly and no broken span reached
        # the tool.
        code, out = run("broken $$\\frac{$$ here\n")
        assert "render.math-invalid" in out
        assert code == 1
        _, out = run("good $$\\frac{1}{2}$$ here\n")
        assert "math-invalid" not in out

    def test_display_block_and_math_fence_checked(self, run):
        code, out = run("$$\n\\sqrt{\n$$\n\n```math\n\\begin{nope}\n```\n")
        assert out.count("render.math-invalid") == 2
        assert code == 1

    def test_a_fence_info_string_matches_exactly(self, run):
        # GitHub decides a math block by the info string's first word, byte
        # for byte: ```Math is a plain code block, compiled by nothing.
        code, out = run("```Math\n\\begin{nope}\n```\n")
        assert (code, "render.math-invalid" in out) == (0, False)

    def test_latex_delimiter_span_compiles(self, monkeypatch, runtime_cache, tmp_path, capsys):
        config = tmp_path / "latex.toml"
        config.write_text(
            '[global.render]\nlatex_delimiters_syntax = "math"\n', encoding="utf-8", newline="\n"
        )
        doc = tmp_path / "doc.md"
        doc.write_text("inline \\(\\frac{1}{2}\\) math\n", encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        assert main(["--no-color", "--config", str(config), str(doc)]) == 0
        assert "math-invalid" not in capsys.readouterr().out
        doc.write_text("broken \\(\\frac{\\) math\n", encoding="utf-8", newline="\n")
        assert main(["--no-color", "--config", str(config), str(doc)]) == 1
        assert "render.math-invalid" in capsys.readouterr().out

    def test_an_off_latex_rule_leaves_the_delimiters_plain_text(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        config = tmp_path / "latex.toml"
        config.write_text(
            "[global.render]\nlatex_delimiters = false\n", encoding="utf-8", newline="\n"
        )
        doc = tmp_path / "doc.md"
        doc.write_text("broken \\(\\frac{\\) math\n", encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["--no-color", "--config", str(config), str(doc)])
        capsys.readouterr()
        assert code == 0
        config.write_text(
            '[global.render]\nlatex_delimiters = false\nlatex_delimiters_syntax = "math"\n',
            encoding="utf-8",
            newline="\n",
        )
        code = main(["--no-color", "--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 1
        assert "render.math-invalid" in out
        assert "render.latex-delimiters" not in out


class TestMermaidInvalid:
    def test_broken_diagram_reported(self, run):
        code, out = run("```mermaid\nflowchart TD\n  A[Hi --> B\n```\n")
        assert "render.mermaid-invalid" in out
        assert "Parse error" in out
        assert code == 1

    def test_good_diagram_passes(self, run):
        _, out = run("```mermaid\nflowchart TD\n  A --> B\n```\n")
        assert "mermaid-invalid" not in out

    def test_a_fence_info_string_matches_exactly(self, run):
        # ```Mermaid is a plain code block on GitHub, parsed by nothing.
        _, out = run("```Mermaid\nflowchart TD\n  A[Hi --> B\n```\n")
        assert "mermaid-invalid" not in out


class TestBareUrlReachability:
    """A bare URL in prose is fetched like a written link."""

    def test_bare_urls_are_fetched_with_their_github_hrefs(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        text = "Gone: https://example.invalid/a and www.example.invalid/b.\n"
        doc = tmp_path / "doc.md"
        doc.write_text(text, encoding="utf-8", newline="\n")
        config = tmp_path / "config.toml"
        config.write_text(
            "[global.markdownlint]\nMD034 = false\n"
            "[global.reference]\nurl_unreachable = { timeout_ms = 1000 }\n",
            encoding="utf-8",
            newline="\n",
        )
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["--no-color", "--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 0
        verdicts = [line for line in out.splitlines() if "reference.url-unreachable" in line]
        assert [verdict.rsplit(": ", 1)[1] for verdict in verdicts] == [
            "https://example.invalid/a",
            "http://www.example.invalid/b",
        ]
        # Each finding points at its own URL's first character, column included.
        assert [verdict.split(": warn: ")[0].rsplit(":", 1)[1] for verdict in verdicts] == [
            str(text.index("https://") + 1),
            str(text.index("www.") + 1),
        ]


class TestFullPipeline:
    def test_every_layer_fires_on_kitchen_sink(self, run):
        code, out = run("PESM$Callback 5$\n\n```\nnaked\n```\n\n[dead](gone.md)\n")
        assert "render.math-adjacency" in out
        assert "markdownlint.MD040" in out
        assert "reference.link-missing" in out
        assert code == 1

    def test_rule_off_via_config(self, run, tmp_path, monkeypatch):
        config = tmp_path / "off.toml"
        config.write_text(
            "[global.render]\nmath_invalid = false\nmermaid_invalid = false\n"
            '[global.lint]\nignore = ["markdownlint"]\n[global.reference]\nurl_unreachable = false\n',
            encoding="utf-8",
            newline="\n",
        )
        doc = tmp_path / "doc.md"
        doc.write_text("bad $\\frac{$\n", encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(cache_root()))
        code = main(["--no-color", "--config", str(config), str(doc)])
        assert code == 0  # nothing checks math with the rule off


@pytest.fixture
def run_format(monkeypatch, runtime_cache, tmp_path, capsys):
    """Run `mdc format` with the integration cache over a temp document."""

    def _run(doc_text: str, extra_args: list[str] | None = None) -> tuple[int, str, str]:
        doc = tmp_path / "doc.md"
        doc.write_text(doc_text, encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["format", *(extra_args or []), str(doc)])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return _run


def no_convention(tmp_path: Path) -> Path:
    """A configuration file switching the storage rules off: format then
    writes a file back the way it was read, whatever its mark, codec, or
    line endings."""
    config = tmp_path / "no-convention.toml"
    config.write_text(
        "[global.content]\nencoding_mismatch = false\nline_ending_mismatch = false\n",
        encoding="utf-8",
        newline="\n",
    )
    return config


class TestMarkdownlintFixer:
    def test_fixes_trailing_spaces_in_place(self, run_format, tmp_path):
        code, _, err = run_format("# Title\n\nsome text   \n")
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "# Title\n\nsome text\n"
        assert "reformatted 1 file" in err

    def test_check_previews_without_writing(self, run_format, tmp_path):
        original = "# Title\n\nsome text   \n"
        code, out, _ = run_format(original, extra_args=["--check"])
        assert code == 1
        assert f"would reformat: {tmp_path / 'doc.md'}" in out
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == original

    def test_preview_leaves_no_sibling_copies(self, run_format, tmp_path):
        code, _, _ = run_format("# Title\n\nsome text   \n", extra_args=["--check"])
        assert code == 1
        assert [path.name for path in sorted(tmp_path.iterdir())] == ["doc.md"]

    def test_fixes_preserve_crlf_line_endings(self, monkeypatch, runtime_cache, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_bytes(b"# Title\r\n\r\nsome text   \r\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["format", "--config", str(no_convention(tmp_path)), str(doc)])
        capsys.readouterr()
        assert code == 0
        assert doc.read_bytes() == b"# Title\r\n\r\nsome text\r\n"

    def test_fixes_preserve_utf8_bom(self, monkeypatch, runtime_cache, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_bytes(b"\xef\xbb\xbf# Title\n\nsome text   \n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["format", "--config", str(no_convention(tmp_path)), str(doc)])
        capsys.readouterr()
        assert code == 0
        assert doc.read_bytes() == b"\xef\xbb\xbf# Title\n\nsome text\n"

    @pytest.mark.parametrize(
        ("codec", "bom", "newline"),
        [
            ("utf-16-le", b"\xff\xfe", "\r\n"),
            ("utf-16-be", b"\xfe\xff", "\n"),
            ("utf-32-le", b"\xff\xfe\x00\x00", "\r"),
            ("utf-32-be", b"\x00\x00\xfe\xff", "\r\n"),
        ],
    )
    def test_fixes_keep_mark_codec_and_line_endings(
        self, monkeypatch, runtime_cache, tmp_path, capsys, codec, bom, newline
    ):
        # markdownlint's fixer works on the decoded text; with no storage
        # convention the write-back spells the file the way it was read, in
        # every encoding md-check recognizes and with each line-ending style.
        doc = tmp_path / "doc.md"
        doc.write_bytes(bom + "# Title\n\nsome text   \n".replace("\n", newline).encode(codec))
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        code = main(["format", "--config", str(no_convention(tmp_path)), str(doc)])
        capsys.readouterr()
        assert code == 0
        assert doc.read_bytes() == bom + "# Title\n\nsome text\n".replace("\n", newline).encode(
            codec
        )

    def test_check_clean_file_exits_zero(self, run_format):
        code, out, _ = run_format("# Title\n\ntext\n", extra_args=["--check"])
        assert code == 0
        assert out == ""

    def test_diff_shows_the_change(self, run_format):
        code, out, _ = run_format("# Title\n\nsome text   \n", extra_args=["--diff"])
        assert code == 1
        assert "-some text   " in out
        assert "+some text" in out

    def test_ignored_rule_is_not_fixed(self, run_format, tmp_path):
        config = tmp_path / "ignore.toml"
        config.write_text('[global.lint]\nignore = ["MD009"]\n', encoding="utf-8", newline="\n")
        code, _, _ = run_format(
            "# Title\n\nsome text   \n", extra_args=["--check", "--config", str(config)]
        )
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8").endswith("   \n")

    def test_a_rule_the_table_disables_is_not_fixed(self, run_format, tmp_path):
        config = tmp_path / "rule-off.toml"
        config.write_text("[global.markdownlint]\nMD009 = false\n", encoding="utf-8", newline="\n")
        code, _, _ = run_format(
            "# Title\n\nsome text   \n", extra_args=["--check", "--config", str(config)]
        )
        assert code == 0

    def test_per_file_ignored_rule_is_not_fixed(self, run_format, tmp_path):
        config = tmp_path / "per-file.toml"
        config.write_text(
            '[per-file."*doc.md".lint]\nignore = ["MD009"]\n', encoding="utf-8", newline="\n"
        )
        code, _, _ = run_format(
            "# Title\n\nsome text   \n", extra_args=["--check", "--config", str(config)]
        )
        assert code == 0

    def test_fix_pass_reports_the_rules_whose_fixes_it_applied(
        self, monkeypatch, runtime_cache, tmp_path
    ):
        # The did-not-settle warning names rules by these ids: MD009 strips
        # the trailing spaces and MD047 adds the final newline, and the pass
        # reports exactly those two for the document it fixed.
        doc = tmp_path / "doc.md"
        doc.write_bytes(b"# Title\n\nsome text   ")
        document = Document(doc)
        context = CheckContext(
            config=Config(),
            documents=[document],
            notify=lambda message: None,
            cache_root=runtime_cache,
            runtimes={"markdownlint": package_dir(runtime_cache, "markdownlint")},
        )
        fixed = markdownlint.fix_documents([document], context)
        key = document.absolute_path
        assert fixed.texts == {key: "# Title\n\nsome text\n"}
        assert fixed.rules == {key: ("markdownlint.MD009", "markdownlint.MD047")}

    def test_json_report_carries_the_did_not_settle_warning(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # The cap stops the alternation after one round with the document
        # still changed: the file is written, and the warning naming it
        # rides the JSON report next to the change.
        config = tmp_path / "cap.toml"
        config.write_text(
            "[format]\nmax_rounds = 1\n[global.content]\nparagraph_multiline = true\n",
            encoding="utf-8",
            newline="\n",
        )
        doc = tmp_path / "doc.md"
        doc.write_bytes(b"# T\n\na   \nb\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        assert main(["format", "--json", "--config", str(config), str(doc)]) == 0
        captured = capsys.readouterr()
        assert json.loads(captured.out) == {
            "changed": [{"file": str(doc)}],
            "messages": [
                f"warning: {doc} — formatting did not settle within 1 round: "
                "content.paragraph-multiline and markdownlint.MD009 kept changing it — run format again "
                "to continue, or veto one of them with not_format if two fixers keep undoing "
                "each other"
            ],
        }
        assert captured.err == json.loads(captured.out)["messages"][0] + "\n"
        assert doc.read_bytes() == b"# T\n\na b\n"


class TestDiffAppliesWithGit:
    """`mdc format --diff` is a patch git accepts whatever line-ending
    conversion its user configured (`core.autocrlf`), and its hunks spell
    the bytes the write-back would write: applied with that conversion off,
    the preview yields what `mdc format` yields — for a CRLF file, for a
    last line without a newline, and for a pure line-ending conversion."""

    AUTOCRLF = ("false", "true", "input")

    def git_apply(
        self, cwd: Path, patch: str, autocrlf: str, *options: str
    ) -> subprocess.CompletedProcess:
        """`git apply` under a pinned `core.autocrlf` — the user's own git
        configuration (a system-wide `true` on a Windows CI runner) must not
        decide what this test sees."""
        try:
            return subprocess.run(
                ["git", "-c", f"core.autocrlf={autocrlf}", "apply", *options, "-"],
                cwd=cwd,
                input=patch.encode("utf-8"),
                capture_output=True,
                check=False,
            )
        except FileNotFoundError as err:
            raise AssertionError("git is not on PATH; this test applies the patch with it") from err

    @pytest.mark.parametrize(
        ("data", "config"),
        [
            ("中文a\r\n", ""),
            ("# Title\n\nsome text   ", ""),
            ("# Title\r\n\r\nsome text   ", ""),
            (
                "# Title\r\n\r\nbody\r\n",
                '[global.content]\nline_ending_mismatch = { expected = "lf" }\n',
            ),
        ],
    )
    def test_patch_applies_and_matches_the_write(
        self, monkeypatch, runtime_cache, tmp_path, capsys, data, config
    ):
        doc = tmp_path / "doc.md"
        doc.write_bytes(data.encode("utf-8"))
        (tmp_path / "mdc.toml").write_text(
            "[global.reference]\nurl_unreachable = false\n" + config, encoding="utf-8", newline="\n"
        )
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        monkeypatch.chdir(tmp_path)
        assert main(["format", "--diff", "--config", "mdc.toml", "doc.md"]) == 1
        patch = capsys.readouterr().out
        for autocrlf in self.AUTOCRLF:
            checked = self.git_apply(tmp_path, patch, autocrlf, "--check")
            assert checked.returncode == 0, (autocrlf, checked.stderr.decode("utf-8", "replace"))
        assert doc.read_bytes() == data.encode("utf-8")  # the preview wrote nothing
        self.git_apply(tmp_path, patch, "false")
        applied = doc.read_bytes()
        doc.write_bytes(data.encode("utf-8"))
        assert main(["format", "--config", "mdc.toml", "doc.md"]) == 0
        capsys.readouterr()
        assert doc.read_bytes() == applied


class TestDiscoveredConfigPolicy:
    """A leftover .markdownlint* is warned about, never read: the embedded
    settings govern every document in both flows."""

    @pytest.fixture
    def project(self, monkeypatch, runtime_cache, tmp_path, capsys):
        def _run(
            config_text: str,
            discovered: dict[str, str],
            docs: dict[str, str],
            args: list[str],
        ) -> tuple[int, str, str]:
            (tmp_path / ".md-check.toml").write_text(config_text, encoding="utf-8", newline="\n")
            for rel, text in {**discovered, **docs}.items():
                path = tmp_path / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8", newline="\n")
            monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
            monkeypatch.chdir(tmp_path)
            code = main(args)
            captured = capsys.readouterr()
            return code, captured.out, captured.err

        return _run

    DISCOVERED = {"sub/.markdownlint.json": '{"MD009": false}'}
    DOCS = {"sub/doc.md": "# Sub\n\ntrailing   \n", "root.md": "# Root\n\ntrailing   \n"}
    # Findings show a discovered path with the platform's own separator.
    SUB_DOC = os.path.join("sub", "doc.md")

    def test_check_ignores_discovered_config_and_warns(self, project):
        code, out, err = project("", self.DISCOVERED, self.DOCS, ["check", "."])
        assert code == 0
        md009_lines = [line for line in out.splitlines() if "MD009" in line]
        assert len(md009_lines) == 2  # the embedded settings govern both files
        assert {"root.md", self.SUB_DOC} == {line.split(":")[0] for line in md009_lines}
        warnings = [line for line in err.splitlines() if "warning: discovered" in line]
        assert len(warnings) == 1
        assert ".markdownlint.json" in err
        # the warning points at the migration path
        assert "[global.markdownlint]" in warnings[0]
        assert '[per-file."<glob>".markdownlint]' in warnings[0]

    def test_check_json_carries_the_discovered_warning(self, project):
        code, out, err = project("", self.DISCOVERED, self.DOCS, ["check", "--json", "."])
        payload = json.loads(out)
        assert code == 0
        discovered = [w for w in payload["messages"] if "warning: discovered" in w]
        assert len(discovered) == 1
        assert ".markdownlint.json" in discovered[0]
        assert "warning: discovered" in err  # stderr keeps the line too

    def test_format_fixes_the_discovered_subtree(self, project, tmp_path):
        code, out, err = project("", self.DISCOVERED, self.DOCS, ["format", "--check", "."])
        assert code == 1
        would = [line for line in out.splitlines() if "would reformat" in line]
        assert would == ["would reformat: root.md", f"would reformat: {self.SUB_DOC}"]
        assert "warning: discovered" in err

    def test_format_without_markdownlint_still_formats_discovered_files(self, project, tmp_path):
        code, _, err = project(
            '[format]\nnot_format = ["markdownlint"]\n',
            {"sub/.markdownlint.json": "{}"},
            {"sub/cjk.md": "中文a\n"},
            ["format", "."],
        )
        assert code == 0
        # the markdownlint fix phase is off, so the discovered file is inert: the own
        # formatter still runs and no warning is due
        assert (tmp_path / "sub" / "cjk.md").read_text(encoding="utf-8") == "中文 a\n"
        assert "warning: discovered" not in err

    def test_check_with_markdownlint_off_does_not_warn(self, project):
        code, out, err = project(
            '[global.lint]\nignore = ["markdownlint"]\n',
            self.DISCOVERED,
            self.DOCS,
            ["check", "."],
        )
        assert code == 0
        assert "MD009" not in out
        assert "warning: discovered" not in err

    def test_narrow_select_fixes_only_the_selected_rule(self, run_format, tmp_path):
        config = tmp_path / "narrow.toml"
        config.write_text('[global.lint]\nselect = ["MD047"]\n', encoding="utf-8", newline="\n")
        code, _, _ = run_format("# Title\n\nsome text   ", extra_args=["--config", str(config)])
        assert code == 0
        # MD047 (selected) fixed: final newline added; MD009 (not selected)
        # untouched: the trailing spaces stay.
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "# Title\n\nsome text   \n"

    def test_narrow_select_carries_rule_settings(self, run_format, tmp_path):
        config = tmp_path / "params.toml"
        config.write_text(
            '[global.lint]\nselect = ["MD009"]\n[global.markdownlint]\nMD009 = { br_spaces = 3 }\n',
            encoding="utf-8",
            newline="\n",
        )
        code, _, _ = run_format("keep   \n", extra_args=["--config", str(config)])
        assert code == 0
        # The enable keeps the user's settings: three trailing spaces are
        # allowed under br_spaces = 3, so nothing is fixed.
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "keep   \n"
        # Control: selected without settings, MD009's default br_spaces = 2
        # flags three trailing spaces and the fixer trims them.
        code, _, _ = run_format("keep   \n")
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "keep\n"

    def test_narrow_select_is_not_undone_by_a_rule_settings_object(self, run_format, tmp_path):
        # A rule's options used to read as an enable — the library takes a
        # settings object as an enabled rule whatever "default" says — so a
        # select of MD047 alone still trimmed trailing spaces under
        # br_spaces = 2. Now every rule outside the selection is off.
        config = tmp_path / "settings.toml"
        config.write_text(
            '[global.lint]\nselect = ["MD047"]\n[global.markdownlint]\nMD009 = { br_spaces = 2 }\n',
            encoding="utf-8",
            newline="\n",
        )
        code, _, _ = run_format("# Title\n\nsome text   ", extra_args=["--config", str(config)])
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "# Title\n\nsome text   \n"

    def test_narrow_select_leaves_a_rule_the_user_disabled_alone(self, run_format, tmp_path):
        config = tmp_path / "off.toml"
        config.write_text(
            '[global.lint]\nselect = ["MD047"]\n[global.markdownlint]\ndefault = false\n',
            encoding="utf-8",
            newline="\n",
        )
        code, _, _ = run_format("# Title\n\nsome text", extra_args=["--config", str(config)])
        assert code == 0
        # The check flow reports nothing from MD047 — the user's table turns
        # the rule off — so the fixer leaves the missing final newline alone.
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "# Title\n\nsome text"

    def test_content_rewriting_rule_not_fixed_by_default(self, run_format, tmp_path):
        code, _, _ = run_format("# Title\n\nsome text   \n\n```\n\ttabbed code\n```\n")
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == (
            "# Title\n\nsome text\n\n```\n\ttabbed code\n```\n"
        )

    def test_paragraph_join_then_markdownlint_fix_compose(self, run_format, tmp_path):
        # The own formatter joins the wrapped paragraph first; markdownlint's
        # MD009 then trims the trailing spaces the joined line carries.
        config = tmp_path / "paragraphs.toml"
        config.write_text(
            "[global.content]\nparagraph_multiline = true\n", encoding="utf-8", newline="\n"
        )
        code, _, _ = run_format("# Title\n\none\ntwo   \n", extra_args=["--config", str(config)])
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "# Title\n\none two\n"

    def test_paragraph_format_keeps_katex_percent_comment_valid(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # Joining across a LaTeX % comment inside inline math would comment out
        # the rest of the formula; format must leave that break so KaTeX passes.
        config = tmp_path / "paragraphs.toml"
        config.write_text(
            "[global.content]\nparagraph_multiline = true\n[global.markdownlint]\nMD013 = false\n",
            encoding="utf-8",
            newline="\n",
        )
        doc = tmp_path / "doc.md"
        original = "# Title\n\nsee $\\left( a % note\nb \\right)$ here\n"
        doc.write_text(original, encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        assert main(["format", "--config", str(config), str(doc)]) == 0
        capsys.readouterr()
        assert doc.read_text(encoding="utf-8") == original
        assert main(["check", "--no-color", "--config", str(config), str(doc)]) == 0
        assert "render.math-invalid" not in capsys.readouterr().out

    def test_paragraph_format_with_markdownlint_preserves_hard_breaks(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        config = tmp_path / "paragraphs.toml"
        config.write_text(
            "[global.content]\nparagraph_multiline = true\n[global.markdownlint]\nMD013 = false\n",
            encoding="utf-8",
            newline="\n",
        )
        doc = tmp_path / "doc.md"
        doc.write_text("# Title\n\na\nb  \nc\nd\\\ne\nf\n", encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        assert main(["format", "--config", str(config), str(doc)]) == 0
        capsys.readouterr()
        expected = "# Title\n\na b  \nc d\\\ne f\n"
        assert doc.read_text(encoding="utf-8") == expected
        assert main(["format", "--check", "--config", str(config), str(doc)]) == 0
        capsys.readouterr()
        assert main(["check", "--no-color", "--config", str(config), str(doc)]) == 0
        out = capsys.readouterr().out
        assert "content.paragraph-multiline" not in out
        assert "MD009" not in out

    def test_three_trailing_spaces_join_in_the_run_md009_strips_them(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # Three trailing spaces are a hard break for the paragraph joiner but
        # a defect for MD009 at its default (br_spaces = 2). markdownlint's
        # fixer strips them first; the own formatters then run once more over
        # the document it changed, so one format run joins the lines too.
        config = tmp_path / "paragraphs.toml"
        config.write_text(
            "[global.content]\nparagraph_multiline = true\n", encoding="utf-8", newline="\n"
        )
        doc = tmp_path / "doc.md"
        original = "# Title\n\na   \nb\n"
        doc.write_bytes(original.encode("utf-8"))
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        assert main(["format", "--diff", "--config", str(config), str(doc)]) == 1
        out = capsys.readouterr().out
        assert "@@ -1,4 +1,3 @@" in out
        assert "-a   \n-b\n+a b" in out
        assert doc.read_text(encoding="utf-8") == original
        assert main(["format", "--config", str(config), str(doc)]) == 0
        assert "reformatted 1 file" in capsys.readouterr().err
        assert doc.read_text(encoding="utf-8") == "# Title\n\na b\n"
        assert main(["format", "--check", "--config", str(config), str(doc)]) == 0
        assert main(["check", "--no-color", "--config", str(config), str(doc)]) == 0
        out = capsys.readouterr().out
        assert "content.paragraph-multiline" not in out
        assert "MD009" not in out

    def test_the_fixer_passes_once_over_clean_work_and_twice_where_it_converges(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        # A document markdownlint leaves alone costs one fixer pass; one
        # whose fix uncovers own-formatter work gets a second pass, over
        # that document alone, which then adds nothing.
        config = tmp_path / "paragraphs.toml"
        config.write_text(
            "[global.content]\nparagraph_multiline = true\n", encoding="utf-8", newline="\n"
        )
        converging = tmp_path / "converging.md"
        converging.write_text("# T\n\na   \nb\n", encoding="utf-8", newline="\n")
        clean = tmp_path / "clean.md"
        clean.write_text("# T\n\ntext\n", encoding="utf-8", newline="\n")
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        passes: list[list[str]] = []
        real = markdownlint.fix_documents

        def counting(docs, context):
            passes.append(sorted(doc.path.name for doc in docs))
            return real(docs, context)

        monkeypatch.setattr(markdownlint, "fix_documents", counting)
        assert main(["format", "--config", str(config), str(converging), str(clean)]) == 0
        capsys.readouterr()
        assert passes == [["clean.md", "converging.md"], ["converging.md"]]
        assert converging.read_text(encoding="utf-8") == "# T\n\na b\n"

    def test_paragraph_format_joins_multiline_math_still_valid_in_katex(
        self, monkeypatch, runtime_cache, tmp_path, capsys
    ):
        config = tmp_path / "paragraphs.toml"
        config.write_text(
            "[global.content]\nparagraph_multiline = true\n[global.markdownlint]\nMD013 = false\n",
            encoding="utf-8",
            newline="\n",
        )
        doc = tmp_path / "doc.md"
        doc.write_text(
            "# Title\n\ninline $\\frac{1}{2} +\nx$ and display $$a^2 +\nb^2$$ end\n",
            encoding="utf-8",
            newline="\n",
        )
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        assert main(["format", "--config", str(config), str(doc)]) == 0
        capsys.readouterr()
        assert (
            doc.read_text(encoding="utf-8")
            == "# Title\n\ninline $\\frac{1}{2} + x$ and display $$a^2 + b^2$$ end\n"
        )
        assert main(["check", "--no-color", "--config", str(config), str(doc)]) == 0
        out = capsys.readouterr().out
        assert "render.math-invalid" not in out
        assert "content.paragraph-multiline" not in out

    def test_would_format_enables_content_rewriting_rule(self, run_format, tmp_path):
        config = tmp_path / "would.toml"
        config.write_text('[format]\nwould_format = ["MD010"]\n', encoding="utf-8", newline="\n")
        code, _, _ = run_format("```\n\ttabbed code\n```\n", extra_args=["--config", str(config)])
        assert code == 0
        assert "\t" not in (tmp_path / "doc.md").read_text(encoding="utf-8")

    def test_would_format_cannot_revive_an_ignored_markdownlint_rule(self, run_format, tmp_path):
        config = tmp_path / "would-ignored.toml"
        config.write_text(
            '[global.lint]\nignore = ["MD009"]\n[format]\nwould_format = ["MD009"]\n',
            encoding="utf-8",
            newline="\n",
        )
        code, _, _ = run_format("# Title\n\nsome text   \n", extra_args=["--config", str(config)])
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "# Title\n\nsome text   \n"

    def test_not_format_vetoes_a_markdownlint_rule(self, run_format, tmp_path):
        config = tmp_path / "notfmt.toml"
        config.write_text('[format]\nnot_format = ["MD009"]\n', encoding="utf-8", newline="\n")
        code, _, _ = run_format("# Title\n\nsome text   \n", extra_args=["--config", str(config)])
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "# Title\n\nsome text   \n"

    def test_not_format_layer_skips_markdownlint_fixing(self, run_format, tmp_path):
        config = tmp_path / "layer.toml"
        config.write_text(
            '[format]\nnot_format = ["markdownlint"]\n', encoding="utf-8", newline="\n"
        )
        code, _, _ = run_format("# Title\n\nsome text   \n", extra_args=["--config", str(config)])
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "# Title\n\nsome text   \n"

    def test_tags_shape_select_not_format_and_would_format(self, run_format, tmp_path):
        # not_format = ["whitespace"] vetoes MD009 while MD047 still fixes.
        config = tmp_path / "tag-notfmt.toml"
        config.write_text('[format]\nnot_format = ["whitespace"]\n', encoding="utf-8", newline="\n")
        code, _, _ = run_format("# Title\n\nsome text   ", extra_args=["--config", str(config)])
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "# Title\n\nsome text   \n"
        # select = ["whitespace"] fixes MD009 while MD047 (blank_lines) is
        # not selected, so the missing final newline stays.
        config.write_text(
            '[global.lint]\nselect = ["whitespace"]\n', encoding="utf-8", newline="\n"
        )
        code, _, _ = run_format("# Title\n\nsome text   ", extra_args=["--config", str(config)])
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "# Title\n\nsome text"
        # would_format = ["hard_tab"] enables MD010.
        config.write_text('[format]\nwould_format = ["hard_tab"]\n', encoding="utf-8", newline="\n")
        code, _, _ = run_format("```\n\ttabbed code\n```\n", extra_args=["--config", str(config)])
        assert code == 0
        assert "\t" not in (tmp_path / "doc.md").read_text(encoding="utf-8")

    def test_aliases_shape_select_not_format_and_would_format(self, run_format, tmp_path):
        # An alias names its one rule exactly as a tag names its rules.
        config = tmp_path / "alias-notfmt.toml"
        config.write_text(
            '[format]\nnot_format = ["no-trailing-spaces"]\n', encoding="utf-8", newline="\n"
        )
        code, _, _ = run_format("# Title\n\nsome text   ", extra_args=["--config", str(config)])
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "# Title\n\nsome text   \n"
        config.write_text(
            '[global.lint]\nselect = ["markdownlint.no-trailing-spaces"]\n',
            encoding="utf-8",
            newline="\n",
        )
        code, _, _ = run_format("# Title\n\nsome text   ", extra_args=["--config", str(config)])
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "# Title\n\nsome text"
        config.write_text(
            '[format]\nwould_format = ["markdownlint.no-hard-tabs"]\n',
            encoding="utf-8",
            newline="\n",
        )
        code, _, _ = run_format("```\n\ttabbed code\n```\n", extra_args=["--config", str(config)])
        assert code == 0
        assert "\t" not in (tmp_path / "doc.md").read_text(encoding="utf-8")


class TestDirectiveUnification:
    """md-check- comments govern the markdownlint layer; markdownlint- comments are inert."""

    def test_md_check_directive_suppresses_a_markdownlint_finding(self, run):
        code, out = run("# T\n\nkept   \n<!-- md-check-disable-next-line MD009 -->\ngone   \n")
        assert code == 0
        md009 = [line for line in out.splitlines() if "MD009" in line]
        assert len(md009) == 1  # only the uncovered line
        assert ":3:" in md009[0]

    def test_markdownlint_comment_no_longer_suppresses(self, run):
        _, out = run("# T\n\n<!-- markdownlint-disable MD009 -->\ngone   \n")
        assert "MD009" in out  # inert content since noInlineConfig

    def test_markdownlint_comment_in_code_no_longer_suppresses(self, run):
        # markdownlint's own scan would honor these from inside a fence
        # and a code span; under md-check they are plain content.
        text = "```\n<!-- markdownlint-disable MD047 -->\n```\nno final newline"
        _, out = run(text)
        assert "MD047" in out

    def test_md_check_directive_gates_the_markdownlint_fixer(self, run_format, tmp_path):
        code, _, _ = run_format(
            "# T\n\n<!-- md-check-disable-next-line MD009 -->\nkept   \ngone   \n"
        )
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == (
            "# T\n\n<!-- md-check-disable-next-line MD009 -->\nkept   \ngone\n"
        )

    def test_md_check_directive_with_tag_gates_check_and_fixer(self, run, run_format, tmp_path):
        text = "# T\n\n<!-- md-check-disable-next-line whitespace -->\nkept   \ngone   \n"
        code, out = run(text)
        assert code == 0
        md009 = [line for line in out.splitlines() if "MD009" in line]
        assert len(md009) == 1
        assert ":5:" in md009[0]
        code, _, _ = run_format(text)
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == (
            "# T\n\n<!-- md-check-disable-next-line whitespace -->\nkept   \ngone\n"
        )

    def test_md_check_directive_with_alias_gates_check_and_fixer(self, run, run_format, tmp_path):
        text = "# T\n\n<!-- md-check-disable-next-line no-trailing-spaces -->\nkept   \ngone   \n"
        code, out = run(text)
        assert code == 0
        md009 = [line for line in out.splitlines() if "MD009" in line]
        assert len(md009) == 1
        assert ":5:" in md009[0]
        code, _, _ = run_format(text)
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == (
            "# T\n\n<!-- md-check-disable-next-line no-trailing-spaces -->\nkept   \ngone\n"
        )

    def test_markdownlint_comment_no_longer_protects_from_fixing(self, run_format, tmp_path):
        code, _, _ = run_format("# T\n\n<!-- markdownlint-disable MD009 -->\ngone   \n")
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == (
            "# T\n\n<!-- markdownlint-disable MD009 -->\ngone\n"
        )

    def test_format_leaves_no_translation_residue(self, run_format, tmp_path):
        # A document carrying both comment families: literals sit in prose,
        # a code span, and a fence; the md-check directive gates one line.
        text = (
            "# T\n\n"
            "<!-- markdownlint-disable MD047 -->\n"
            "see `<!-- markdownlint-disable MD013 -->` inline\n\n"
            "```\n<!-- markdownlint-disable MD009 -->\n```\n\n"
            "<!-- md-check-disable-next-line MD009 -->\nkept   \ngone   \n"
        )
        code, _, _ = run_format(text)
        assert code == 0
        result = (tmp_path / "doc.md").read_text(encoding="utf-8")
        assert "\uf700" not in result  # no neutralized literal leaked
        assert "markdownlint-disable" in result  # literals byte-intact
        assert "<!-- md-check-disable-next-line MD009 -->\nkept   \ngone\n" in result

    def test_nested_restore_through_format(self, run_format, tmp_path):
        # A restore nested inside another disable must pop the stack, not a
        # single capture slot: after the restore, MD009 stays off (it was
        # off before the inner disable-all) while MD047 is active again \u2014
        # so the fixer trims the first line, leaves both mid-document
        # trailing-space lines alone, and adds the missing final newline.
        text = (
            "a   \n"
            "<!-- md-check-disable MD009 -->\n"
            "b   \n"
            "<!-- md-check-disable -->\n"
            "c   \n"
            "<!-- md-check-restore -->\n"
            "d   "
        )
        code, _, _ = run_format(text)
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == (
            "a\n"
            "<!-- md-check-disable MD009 -->\n"
            "b   \n"
            "<!-- md-check-disable -->\n"
            "c   \n"
            "<!-- md-check-restore -->\n"
            "d   \n"
        )


KITCHEN_SINK = """# Title

## Section A

### Sub

## Section A

* item one
- item two

Hard\ttab here
Trailing spaces
[bad link](missing-target.md)
![short](x.png)

```
naked fence
```

> quote
after the quote without a blank line

Text with中文 mixed in and a TODO marker.

$inline math \\frac{1}{$

$$
\\alpha +
$$
"""

#: The corpus every default is proven over: the repository's own documents
#: — varied Markdown that exercises every layer — under a directory per
#: source, with their http(s) links pointed at a missing file, so no run
#: reaches the network.
CORPUS_SOURCES = (
    ("readme", "README.md"),
    ("changelog", "CHANGELOG.md"),
    ("docs", "docs"),
    ("skill", "src/md_check/skills/md-check/skill"),
)


def corpus(root: Path) -> Path:
    """A copy of the corpus under ``root``, one directory per source."""
    repo = Path(__file__).resolve().parents[1]
    for name, source in CORPUS_SOURCES:
        target = root / name
        target.mkdir(parents=True)
        if (repo / source).is_file():
            sources = [repo / source]
        else:
            sources = sorted(path for path in (repo / source).glob("*.md"))
        for path in sources:
            text = re.sub(r"https?://[^\s)>\]]+", "link-target", path.read_text(encoding="utf-8"))
            (target / path.name).write_text(text, encoding="utf-8", newline="\n")
    (root / "kitchen.md").write_text(KITCHEN_SINK, encoding="utf-8", newline="\n")
    return root


def rooted_out(report: object, root: Path) -> object:
    """A JSON report with its root directory spelled the same in every run."""
    if isinstance(report, dict):
        return {key: rooted_out(value, root) for key, value in report.items()}
    if isinstance(report, list):
        return [rooted_out(item, root) for item in report]
    if isinstance(report, str):
        return report.replace(str(root), "<root>")
    return report


def snapshot(root: Path) -> dict[str, bytes]:
    """Every Markdown file under ``root``, by its path relative to it."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob("*.md"))
    }


class TestDefaultsAreNoConfiguration:
    """``docs/md-check.defaults.toml`` writes every default out; loading it is
    loading no configuration at all. Over one corpus — the repository's own
    documents, every layer exercised — ``mdc check`` reports the same
    findings and ``mdc format`` writes the same files without a configuration
    file, with that one, and with it minus a key whose default is a list."""

    RUNS = ("none", "defaults", "no-extends-line")

    def prepare(self, name: str, tmp_path: Path, monkeypatch, runtime_cache) -> tuple[Path, list]:
        """A fresh copy of the corpus for run ``name`` and the config arguments
        that name stands for; the working directory is the corpus's own, so
        the run without a configuration file finds none."""
        root = corpus(tmp_path / name)
        monkeypatch.chdir(root)
        monkeypatch.setenv("MD_CHECK_CACHE", str(runtime_cache))
        args: list[str] = []
        if name == "defaults":
            args += ["--config", str(DEFAULTS_FILE)]
        elif name == "no-extends-line":
            config = tmp_path / "no-extends-line.toml"
            config.write_text(
                DEFAULTS_FILE.read_text(encoding="utf-8").replace("extends = []\n", ""),
                encoding="utf-8",
                newline="\n",
            )
            args += ["--config", str(config)]
        return root, args

    def test_check_reports_the_same_findings(self, monkeypatch, runtime_cache, tmp_path, capsys):
        reports = {}
        for name in self.RUNS:
            root, args = self.prepare(name, tmp_path, monkeypatch, runtime_cache)
            code = main(["--no-color", "--json", *args, str(root)])
            reports[name] = (code, rooted_out(json.loads(capsys.readouterr().out), root))
        assert reports["defaults"] == reports["none"]
        assert reports["no-extends-line"] == reports["none"]
        # The corpus is not silent: the comparison above is over real output.
        layers = {finding["rule"].split(".")[0] for finding in reports["none"][1]["findings"]}
        assert {"markdownlint", "reference"} <= layers

    def test_format_writes_the_same_files(self, monkeypatch, runtime_cache, tmp_path, capsys):
        written = {}
        before = {}
        for name in self.RUNS:
            root, args = self.prepare(name, tmp_path, monkeypatch, runtime_cache)
            before[name] = snapshot(root)
            code = main(["format", "--json", *args, str(root)])
            capsys.readouterr()
            written[name] = (code, snapshot(root))
        assert written["defaults"] == written["none"]
        assert written["no-extends-line"] == written["none"]
        # The fixers ran: something the corpus came with was rewritten.
        assert written["none"][1] != before["none"]
