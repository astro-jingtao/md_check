"""Reference provider tests: targets, anchors, slugs, path case, mailto."""

from __future__ import annotations

from md_check.config import Config, effective_reference
from md_check.document.scan import Link
from md_check.providers import reference
from md_check.providers.url_check import _iter_urls
from tests.conftest import make_context, write_doc


def check(tmp_path, text: str, extra_docs: list[str] | None = None) -> list[tuple[str, str]]:
    """Run the reference provider over one document; return (rule, message)."""
    docs = [write_doc(tmp_path, name, content) for name, content in (extra_docs or [])]
    doc = write_doc(tmp_path, "main.md", text)
    all_docs = [*docs, doc]
    findings = reference.check_documents(all_docs, make_context(tmp_path, documents=all_docs))
    return [(f.rule, f.message) for f in findings]


def rules(tmp_path, text: str, extra_docs: list[str] | None = None) -> list[str]:
    """Rule ids only."""
    return [rule for rule, _ in check(tmp_path, text, extra_docs)]


class TestLinkTargets:
    def test_existing_relative_link_passes(self, tmp_path):
        assert rules(tmp_path, "[go](other.md)\n", [("other.md", "# Other\n")]) == []

    def test_missing_link_flagged_as_error(self, tmp_path):
        result = check(tmp_path, "[go](nope.md)\n")
        assert [r for r, _ in result] == ["reference.link-missing"]
        assert "nope.md" in result[0][1]

    def test_image_target_checked(self, tmp_path):
        assert rules(tmp_path, "![alt](missing.png)\n") == ["reference.link-missing"]

    def test_url_and_unknown_scheme_skipped(self, tmp_path):
        assert rules(tmp_path, "[a](https://example.com) [b](ftp://x)\n") == []

    def test_bare_urls_are_skipped_the_same_way(self, tmp_path):
        # The URL reachability provider owns http(s) targets, written or bare.
        assert rules(tmp_path, "www.example.com and https://example.com/x\n") == []

    def test_directory_link_existence_only(self, tmp_path):
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "x.md").write_text("x", encoding="utf-8", newline="\n")
        assert rules(tmp_path, "[docs](docs)\n") == []

    def test_percent_encoded_target_resolves(self, tmp_path):
        # The href travels as written; the reference layer decodes it the
        # way GitHub does (no encode-then-decode round trip).
        (tmp_path / "my file.md").write_text("# F\n", encoding="utf-8", newline="\n")
        assert rules(tmp_path, "[go](my%20file.md)\n") == []

    def test_angle_destination_with_space_resolves(self, tmp_path):
        (tmp_path / "my file.md").write_text("# F\n", encoding="utf-8", newline="\n")
        assert rules(tmp_path, "[go](<my file.md>)\n") == []

    def test_definition_with_destination_on_its_own_line_resolves(self, tmp_path):
        # CommonMark lets the destination (and the title) move to the next
        # line; the reference link still points at the file.
        assert rules(tmp_path, "[x][guide]\n\n[guide]:\nmissing-file.md\n") == [
            "reference.link-missing"
        ]
        (tmp_path / "target.md").write_text("# T\n", encoding="utf-8", newline="\n")
        assert rules(tmp_path, '[x][guide]\n\n[guide]:\n   target.md\n"the title"\n') == []


class TestPathCase:
    def test_case_mismatch_warns_but_resolves(self, tmp_path):
        write_doc(tmp_path, "Facts.md", "# Facts\n")
        result = check(tmp_path, "[f](facts.md)\n")
        assert [r for r, _ in result] == ["reference.path-case-mismatch"]
        assert "Facts.md" in result[0][1]

    def test_exact_case_passes(self, tmp_path):
        write_doc(tmp_path, "Facts.md", "# Facts\n")
        assert rules(tmp_path, "[f](Facts.md)\n") == []


class TestAnchors:
    def test_same_file_anchor_found(self, tmp_path):
        assert rules(tmp_path, "# Install\n\n[back](#install)\n") == []

    def test_same_file_anchor_missing_warns(self, tmp_path):
        assert rules(tmp_path, "# Install\n\n[back](#remove)\n") == ["reference.anchor-missing"]

    def test_cross_file_anchor_found(self, tmp_path):
        assert (
            rules(
                tmp_path,
                "[x](other.md#setup)\n",
                [("other.md", "# Setup\n")],
            )
            == []
        )

    def test_cross_file_anchor_missing_warns(self, tmp_path):
        assert rules(
            tmp_path,
            "[x](other.md#nope)\n",
            [("other.md", "# Setup\n")],
        ) == ["reference.anchor-missing"]

    def test_dedup_anchor_with_suffix_found(self, tmp_path):
        # The collision itself warns (two Install headings), but the
        # suffixed anchor still resolves — no anchor-missing.
        assert rules(tmp_path, "# Install\n## Install\n[l](#install-1)\n") == [
            "reference.slug-collision"
        ]

    def test_a_mixed_case_fragment_matches_as_on_github(self, tmp_path):
        # A GitHub page matches a fragment against the lowercase anchors
        # case-insensitively: #Setup scrolls to the `setup` heading.
        assert rules(tmp_path, "# Setup\n[x](#Setup)\n") == []

    def test_a_mixed_case_cross_file_fragment_matches(self, tmp_path):
        assert rules(tmp_path, "[x](other.md#SETUP)\n", [("other.md", "# Setup\n")]) == []

    def test_a_percent_encoded_fragment_matches(self, tmp_path):
        # A browser's address bar hands back the anchor of a CJK heading
        # percent-encoded; a GitHub page decodes the fragment before matching.
        assert rules(tmp_path, "# 标题\n[x](#%E6%A0%87%E9%A2%98)\n") == []

    def test_a_mixed_case_fragment_still_needs_a_real_anchor(self, tmp_path):
        assert rules(tmp_path, "# Setup\n[x](#Install)\n") == ["reference.anchor-missing"]

    def test_anchor_in_non_markdown_target_skipped(self, tmp_path):
        (tmp_path / "page.html").write_text("<html></html>", encoding="utf-8", newline="\n")
        assert rules(tmp_path, "[x](page.html#frag)\n") == []

    def test_an_unparseable_anchor_target_warns_with_the_one_runtime_prefix(self, tmp_path):
        # A directory named like a document resolves as the link's target but
        # cannot be read as one: the anchor is not verified, and the message
        # carries the one prefix a runtime message has.
        (tmp_path / "legacy.md").mkdir()
        doc = write_doc(tmp_path, "main.md", "[x](legacy.md#setup)\n")
        context = make_context(tmp_path, documents=[doc])
        messages: list[str] = []
        context.notify = messages.append
        assert reference.check_documents([doc], context) == []
        assert messages == [
            f"warning: {doc.path}:1:1: cannot parse {tmp_path / 'legacy.md'} for anchor "
            "verification of '#setup'"
        ]


class TestSlugCollision:
    def test_textually_different_headings_collide(self, tmp_path):
        result = check(tmp_path, "# A-B\n\n# A B\n")
        assert [r for r, _ in result] == ["reference.slug-collision"]
        assert "a-b" in result[0][1]

    def test_identical_headings_collide(self, tmp_path):
        assert rules(tmp_path, "# Install\n\n## Install\n") == ["reference.slug-collision"]

    def test_unique_headings_pass(self, tmp_path):
        assert rules(tmp_path, "# A\n\n## B\n") == []


class TestMailto:
    def test_valid_mailto_passes(self, tmp_path):
        assert rules(tmp_path, "[m](mailto:someone@example.org)\n") == []

    def test_invalid_mailto_warns(self, tmp_path):
        assert rules(tmp_path, "[m](mailto:not-an-address)\n") == ["reference.mailto-invalid"]


class TestBareUrlsReachTheUrlCheck:
    def test_url_check_reads_bare_urls_like_links(self, tmp_path):
        text = "See www.example.com, [x](https://e.org/x), ftp://f.net.\n"
        doc = write_doc(tmp_path, "a.md", text)
        assert list(_iter_urls(doc, True)) == [
            Link("http://www.example.com", 1, text.index("www.") + 1, True),
            Link("https://e.org/x", 1, text.index("[x]") + 1),
        ]

    def test_bare_urls_off_leaves_the_written_syntax(self, tmp_path):
        text = "www.example.com [x](https://e.org/x)\n"
        doc = write_doc(tmp_path, "a.md", text)
        settings = effective_reference(
            Config(reference={"url_unreachable": {"bare_urls": False}}), "a.md"
        )
        assert list(_iter_urls(doc, settings.url_unreachable.bare_urls)) == [
            Link("https://e.org/x", 1, text.index("[x]") + 1)
        ]


class TestFindingColumns:
    def test_every_link_finding_carries_the_column_of_its_opener(self, tmp_path):
        # A link's finding points at the link's own opener — the `[`, `![`,
        # `<`, or a bare URL's first character — not at the line's start.
        text = (
            "see [gone](nope.md) and ![pic](nope.png), "
            "[a](facts.md), [b](other.md#nope), [m](mailto:nope), <mailto:nope>\n"
        )
        write_doc(tmp_path, "Facts.md", "# Facts\n")
        write_doc(tmp_path, "other.md", "# Other\n")
        doc = write_doc(tmp_path, "main.md", text)
        findings = reference.check_documents([doc], make_context(tmp_path, documents=[doc]))
        assert sorted((f.rule, f.col) for f in findings) == sorted(
            [
                ("reference.link-missing", text.index("[gone]") + 1),
                ("reference.link-missing", text.index("![pic]") + 1),
                ("reference.path-case-mismatch", text.index("[a]") + 1),
                ("reference.anchor-missing", text.index("[b]") + 1),
                ("reference.mailto-invalid", text.index("[m]") + 1),
                ("reference.mailto-invalid", text.index("<mailto:nope>") + 1),
            ]
        )
