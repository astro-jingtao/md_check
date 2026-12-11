"""The shared utilities."""

from __future__ import annotations

import tempfile

from md_check.util import scratch_dir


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
            (path / "hand-off.json").write_text("{}", encoding="utf-8")
        assert not path.exists()
        assert (tmp_path / "mdc").is_dir()
