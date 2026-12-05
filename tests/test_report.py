"""Report rendering tests."""

from __future__ import annotations

import json

from md_check.finding import Finding, Severity
from md_check.report import render_json, render_text


def sample() -> list[Finding]:
    """Two findings to render."""
    return [
        Finding("a.md", 3, Severity.ERROR, "render.fence-unclosed", "never closed"),
        Finding("b.md", 7, Severity.WARN, "reference.anchor-missing", "no anchor", col=12),
    ]


class TestRenderText:
    def test_positions_severity_rule_message(self):
        text = render_text(sample(), color=False)
        lines = text.splitlines()
        assert lines[0] == "a.md:3: error: render.fence-unclosed: never closed"
        assert lines[1] == "b.md:7:12: warn: reference.anchor-missing: no anchor"
        assert lines[-1] == "1 error, 1 warning"

    def test_color_wraps_severity(self):
        text = render_text(sample(), color=True)
        assert "\x1b[31merror\x1b[0m" in text

    def test_info_summary_line(self):
        finding = Finding("a.md", 1, Severity.INFO, "x.y", "m")
        assert "1 info" in render_text([finding], color=False)


class TestRenderJson:
    def test_json_payload_shape(self):
        payload = json.loads(render_json(sample()))
        assert payload["summary"] == {"errors": 1, "warnings": 1, "infos": 0}
        assert payload["warnings"] == []
        first = payload["findings"][0]
        assert first == {
            "file": "a.md",
            "line": 3,
            "col": None,
            "severity": "error",
            "rule": "render.fence-unclosed",
            "message": "never closed",
        }

    def test_runtime_warnings_ride_the_payload_verbatim(self):
        line = (
            "warning: bad.md — its bytes are not clean utf-8 text; findings on it may be unreliable"
        )
        payload = json.loads(render_json(sample(), [line]))
        assert payload["warnings"] == [line]
