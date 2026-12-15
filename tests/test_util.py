"""The shared utilities."""

from __future__ import annotations

import tempfile

import pytest

from md_check.util import closest, did_you_mean, edit_distance, scratch_dir


class TestScratchDir:
    def test_the_run_directory_lives_under_mdc_and_is_removed_after(self, tmp_path, monkeypatch):
        # The root is named for the command, not the package: a sweep of the
        # project's own temp directory (`md-check`) cannot reach the hand-off
        # files of a running mdc.
        monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
        with scratch_dir() as scratch:
            path = scratch
            assert path.parent == tmp_path / "mdc"
            assert path.name.startswith("run-")
            (path / "hand-off.json").write_text("{}", encoding="utf-8", newline="\n")
        assert not path.exists()
        assert (tmp_path / "mdc").is_dir()


class TestEditDistance:
    @pytest.mark.parametrize(
        ("a", "b", "distance"),
        [
            ("", "", 0),
            ("abc", "abc", 0),
            ("abc", "ab", 1),
            ("ab", "abc", 1),
            ("abc", "abd", 1),
            ("abc", "acb", 1),
            ("abcd", "badc", 2),
            ("kitten", "sitting", 3),
            ("ignroe", "ignore", 1),
            ("line-lenght", "line-length", 1),
        ],
    )
    def test_insertion_deletion_substitution_and_adjacent_transposition(self, a, b, distance):
        assert edit_distance(a, b) == distance
        assert edit_distance(b, a) == distance


class TestClosest:
    def test_a_case_variant_is_the_nearest_there_is(self):
        assert closest("Select", ["ignore", "select", "severity"]) == ["select"]
        assert closest("WHITESPACE", ["whitespace", "code", "spaces"]) == ["whitespace"]

    def test_the_nearest_within_a_fifth_of_the_length(self):
        assert closest("ignroe", ["select", "ignore"]) == ["ignore"]
        assert closest("line-lenght", ["line-length"]) == ["line-length"]
        assert closest("frontmatter_dialekt", ["frontmatter_dialect", "frontmatter_invalid"]) == [
            "frontmatter_dialect"
        ]
        # Nothing near enough to be meant.
        assert closest("MD999", ["MD009", "MD013", "MD059"]) == []
        assert closest("enabled", ["expected", "timeout_ms"]) == []
        assert closest("lint", ["render", "reference", "markdownlint", "content"]) == []

    def test_every_candidate_at_the_nearest_distance_is_named(self):
        assert closest("MD0144", ["MD013", "MD014", "MD044"]) == ["MD014", "MD044"]

    def test_did_you_mean_runs_numbered_names_together(self):
        ids = [f"MD0{n:02d}" for n in range(61)]
        assert did_you_mean("MD01", ids) == (
            " — did you mean MD001, MD010 to MD019, MD021, MD031, MD041 or MD051?"
        )
        assert did_you_mean("MD999", ids) == ""
