"""Runtime tests with a fake cache and mocked node/npm — no network.

The no-degradation contract is a first-class test object: an external tool
whose packages are missing and cannot be downloaded raises
RuntimeUnavailableError; nothing silently falls back.
"""

from __future__ import annotations

from pathlib import Path
import subprocess

import pytest

from md_check.config import RuntimeConfig
from md_check.runtime import npmpkg
from md_check.runtime.npmpkg import (
    TOOLS,
    RuntimeUnavailableError,
    ToolFailureError,
    ensure,
    is_ready,
    load_metadata,
    package_dir,
    save_metadata,
)


def populate_fake_cache(root: Path, tool_id: str) -> None:
    """Fake an installed tool: node_modules dir plus matching metadata."""
    pkg = package_dir(root, tool_id) / "node_modules"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / ".marker").write_text("x", encoding="utf-8", newline="\n")
    save_metadata(root, {tool_id: {"packages": list(TOOLS[tool_id].packages)}})


class TestIsReady:
    def test_empty_cache_not_ready(self, tmp_path):
        assert not is_ready(tmp_path, "katex")

    def test_fake_cache_ready(self, tmp_path):
        populate_fake_cache(tmp_path, "katex")
        assert is_ready(tmp_path, "katex")

    def test_version_drift_not_ready(self, tmp_path):
        populate_fake_cache(tmp_path, "katex")
        metadata = load_metadata(tmp_path)
        metadata["katex"]["packages"] = ["katex@0.0.1"]
        save_metadata(tmp_path, metadata)
        assert not is_ready(tmp_path, "katex")

    def test_corrupt_metadata_not_ready(self, tmp_path):
        populate_fake_cache(tmp_path, "katex")
        (tmp_path / "metadata.json").write_text("{broken", encoding="utf-8", newline="\n")
        assert not is_ready(tmp_path, "katex")


class TestEnsureNoDegradation:
    def test_missing_and_no_download_raises_with_guidance(self, tmp_path):
        config = RuntimeConfig(auto_download=False)
        with pytest.raises(RuntimeUnavailableError) as excinfo:
            ensure("katex", tmp_path, config, notify=lambda _m: None)
        message = str(excinfo.value)
        assert "katex" in message
        assert "mdc runtime ensure" in message

    def test_ready_cache_returns_dir_without_network(self, tmp_path):
        populate_fake_cache(tmp_path, "katex")
        config = RuntimeConfig(auto_download=False)
        result = ensure("katex", tmp_path, config, notify=lambda _m: None)
        assert result == package_dir(tmp_path, "katex")

    def test_unknown_tool_id_raises(self, tmp_path):
        with pytest.raises(KeyError):
            ensure("pandoc", tmp_path, RuntimeConfig(), notify=lambda _m: None)


class TestEnsureInstall:
    def test_install_success_writes_metadata(self, tmp_path, monkeypatch):
        recorded: dict = {}
        cache_root = tmp_path

        def fake_npm(args, **kwargs):
            recorded["args"] = args
            populate = package_dir(cache_root, "katex") / "node_modules"
            populate.mkdir(parents=True, exist_ok=True)
            return subprocess.CompletedProcess(args, 0, "", "")

        monkeypatch.setattr(npmpkg.nodejs_wheel, "npm", fake_npm)
        messages: list[str] = []
        result = ensure("katex", cache_root, RuntimeConfig(), notify=messages.append)
        assert result == package_dir(cache_root, "katex")
        assert any("katex@" in m for m in messages), "install must be announced"
        assert "--no-audit" in recorded["args"]
        assert load_metadata(cache_root)["katex"]["packages"] == ["katex@0.19.1"]
        assert is_ready(cache_root, "katex")

    def test_registry_mirror_lands_in_npmrc(self, tmp_path, monkeypatch):
        def fake_npm(args, **kwargs):
            populate = package_dir(tmp_path, "katex") / "node_modules"
            populate.mkdir(parents=True, exist_ok=True)
            return subprocess.CompletedProcess(args, 0, "", "")

        monkeypatch.setattr(npmpkg.nodejs_wheel, "npm", fake_npm)
        config = RuntimeConfig(
            npm_registry="https://registry.npmmirror.com",
            proxy="http://127.0.0.1:10800",
        )
        ensure("katex", tmp_path, config, notify=lambda _m: None)
        npmrc = (package_dir(tmp_path, "katex") / ".npmrc").read_text(encoding="utf-8")
        assert "registry=https://registry.npmmirror.com" in npmrc
        assert "proxy=http://127.0.0.1:10800" in npmrc

    def test_install_failure_raises_tool_failure(self, tmp_path, monkeypatch):
        def fake_npm(args, **kwargs):
            return subprocess.CompletedProcess(args, 1, "", "E404 not found\nboom")

        monkeypatch.setattr(npmpkg.nodejs_wheel, "npm", fake_npm)
        with pytest.raises(ToolFailureError, match="npm install for katex failed"):
            ensure("katex", tmp_path, RuntimeConfig(), notify=lambda _m: None)


class TestRunNode:
    def test_success_returns_stdout(self, monkeypatch):
        def fake_node(args, **kwargs):
            return subprocess.CompletedProcess(args, 0, "payload", "")

        monkeypatch.setattr(npmpkg.nodejs_wheel, "node", fake_node)
        assert npmpkg.run_node(["x.js"], 5) == "payload"

    def test_nonzero_exit_raises_with_the_first_stderr_lines(self, monkeypatch):
        def fake_node(args, **kwargs):
            return subprocess.CompletedProcess(args, 3, "", "line1\nline2\nline3")

        monkeypatch.setattr(npmpkg.nodejs_wheel, "node", fake_node)
        with pytest.raises(ToolFailureError, match="line3"):
            npmpkg.run_node(["x.js"], 5)

    def test_an_uncaught_exception_is_reported_by_its_error_line(self, monkeypatch):
        # Node ends an uncaught exception's stderr with a code frame and its
        # version banner; the reason sits in the first lines.
        stderr = (
            "Error [ERR_MODULE_NOT_FOUND]: Cannot find module 'nope.mjs'\n"
            "    at async Promise.all (index 0)\n5 |\n6 |\n7 |\n  }\n\nNode.js v24.19.0\n"
        )

        def fake_node(args, **kwargs):
            return subprocess.CompletedProcess(args, 1, "", stderr)

        monkeypatch.setattr(npmpkg.nodejs_wheel, "node", fake_node)
        with pytest.raises(ToolFailureError, match=r"Cannot find module 'nope\.mjs'") as excinfo:
            npmpkg.run_node(["x.js"], 5)
        assert "Node.js v24" not in str(excinfo.value)

    def test_timeout_raises(self, monkeypatch):
        def fake_node(args, **kwargs):
            raise subprocess.TimeoutExpired(cmd="node", timeout=5)

        monkeypatch.setattr(npmpkg.nodejs_wheel, "node", fake_node)
        with pytest.raises(ToolFailureError, match="timed out"):
            npmpkg.run_node(["x.js"], 5)


class TestMetadata:
    def test_save_load_round_trip(self, tmp_path):
        save_metadata(tmp_path, {"katex": {"packages": ["katex@0.19.1"]}})
        assert load_metadata(tmp_path)["katex"]["packages"] == ["katex@0.19.1"]

    def test_load_missing_returns_empty(self, tmp_path):
        assert load_metadata(tmp_path) == {}


class TestToolsPinned:
    def test_all_tools_have_exact_pins(self):
        for spec in TOOLS.values():
            for package in spec.packages:
                assert package.count("@") >= 1
                major = package.rsplit("@", 1)[1].split(".")[0]
                assert major.isdigit(), f"{package} must be pinned to an exact version"
