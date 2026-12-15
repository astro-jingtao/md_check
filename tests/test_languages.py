"""The ``languages`` entries of a ``forbidden_word.ban`` group."""

from __future__ import annotations

from functools import cache
from pathlib import Path
import re

import pytest

from md_check.config import Config, ConfigError, ForbiddenWordGroup, load_config
from md_check.languages import PRESETS, LanguageEntry, parse_entry
from md_check.providers import content
from tests.conftest import make_context, write_doc

# The characters under test, built from code points so the source shows
# exactly what is meant — several of them are invisible or confusable.
ALPHA = chr(0x3B1)  # Greek small letter alpha
BETA = chr(0x3B2)  # Greek small letter beta
ARROW = chr(0x2192)  # rightwards arrow
LE = chr(0x2264)  # less-than or equal to
PM = chr(0xB1)  # plus-minus sign
TIMES = chr(0xD7)  # multiplication sign
CURLY_LEFT = chr(0x201C)  # left double quotation mark
EM_DASH = chr(0x2014)
ELLIPSIS = chr(0x2026)
MIDDLE_DOT = chr(0xB7)  # 间隔号
IDEOGRAPHIC_SPACE = chr(0x3000)
E_ACUTE = chr(0xE9)
E_COMBINING = "e" + chr(0x301)  # the same letter as a base letter and an acute accent
NAIVE = "na" + chr(0xEF) + "ve"
NBSP = chr(0xA0)
NBSP_SHOWN = "<U+00A0>"  # how a finding names the blank character
ZWSP = chr(0x200B)  # zero-width space
ZWSP_SHOWN = "<U+200B>"
TITLE = "标题"
BODY = "正文"
VERTICAL_LEADER = chr(0xFE30)  # presentation form for a vertical two-dot leader
SMALL_COMMA = chr(0xFE50)  # ﹐ small comma
SMALL_FULL_STOP = chr(0xFE52)  # ﹒ small full stop
VERTICAL_LEFT_PAREN = chr(0xFE35)  # ︵
VERTICAL_RIGHT_PAREN = chr(0xFE36)  # ︶
CIRCLED_ONE = chr(0x2460)  # ①
PAREN_IDEOGRAPH_ONE = chr(0x3220)  # ㈠
OUTSIDE = "outside the allowed languages (EN, ZH)"


def only(*presets: str) -> list[ForbiddenWordGroup]:
    """One group admitting only the presets named: the ``!`` entry."""
    return [ForbiddenWordGroup(words=(), languages=(LanguageEntry(tuple(presets), True),))]


def ban(word: str) -> list[ForbiddenWordGroup]:
    """One group banning a word everywhere."""
    return [ForbiddenWordGroup(words=(word,))]


def write_config(tmp_path: Path, group: str) -> Path:
    path = tmp_path / ".md-check.toml"
    path.write_text(
        f"[global.content]\nforbidden_word = {{ ban = [{group}] }}\n",
        encoding="utf-8",
        newline="\n",
    )
    return path


class TestPresets:
    def test_the_presets_are_declared_with_explicit_escapes(self):
        # A preset's source is ASCII: every non-ASCII character is written
        # as an escape, so nothing invisible sits in the source (U+3000 is
        # an ideographic space, U+0300 a combining mark).
        for name, source in PRESETS.items():
            assert source.isascii(), name

    def test_en_is_the_ascii_keyboard_and_nothing_else(self):
        pattern = re.compile(parse_entry("!(EN)").source)
        text = f"plain ASCII {E_ACUTE} {NAIVE} {TIMES}{ARROW}{CURLY_LEFT}"
        assert [match.group(0) for match in pattern.finditer(text)] == [
            E_ACUTE,
            NAIVE[2],
            f"{TIMES}{ARROW}{CURLY_LEFT}",
        ]

    def test_la_is_the_latin_letters_with_their_accents(self):
        # Precomposed (é) and decomposed (e plus a combining acute) alike:
        # a dead key spells an accented letter either way.
        pattern = re.compile(parse_entry("!(EN+LA)").source)
        decomposed = "caf" + E_COMBINING
        text = f"caf{E_ACUTE} {NAIVE} {decomposed} {TITLE} {ARROW}"
        assert [match.group(0) for match in pattern.finditer(text)] == [TITLE, ARROW]

    def test_zh_adds_what_a_chinese_ime_types(self):
        pattern = re.compile(parse_entry("!(ZH)").source)
        text = f"{TITLE}{MIDDLE_DOT}{BODY}{EM_DASH}{ELLIPSIS}{IDEOGRAPHIC_SPACE}结束"
        assert pattern.search(text) is None
        assert [match.group(0) for match in pattern.finditer(f"{TITLE} abc {BODY}")] == ["abc"]

    def test_zh_takes_the_typographic_forms_of_traditional_chinese(self):
        # The vertical two-dot leader, the small comma, and the vertical
        # brackets pass; a circled digit and a
        # parenthesized ideograph do not — a Markdown document writes a
        # list as `1.`.
        pattern = re.compile(parse_entry("!(EN+ZH)").source)
        text = f"{VERTICAL_LEADER}繁體{SMALL_COMMA}{VERTICAL_LEFT_PAREN}文{VERTICAL_RIGHT_PAREN}{SMALL_FULL_STOP}"
        assert pattern.search(text) is None
        assert [
            m.group(0) for m in pattern.finditer(f"{CIRCLED_ONE} one {PAREN_IDEOGRAPH_ONE} two")
        ] == [
            CIRCLED_ONE,
            PAREN_IDEOGRAPH_ONE,
        ]


def encodable(character: str, codec: str) -> bool:
    try:
        character.encode(codec)
    except UnicodeEncodeError:
        return False
    return True


@cache
def zh_code_points() -> set[int]:
    """Every code point the ``ZH`` preset covers below its last Han block."""
    pattern = re.compile(f"[{PRESETS['ZH']}]")
    return {cp for cp in range(0x33000) if pattern.match(chr(cp))}


class TestZhIsChineseOnly:
    """``ZH`` is what Chinese writing uses, and nothing else. The half-width
    kana and Hangul share the full-width block with the full-width forms, and
    the CJK symbols block holds marks of Japanese writing: none of them is
    Chinese. What stays is checked two ways — every character outside Han is
    one a Chinese encoding (GBK, Big5) carries, and every Han block is
    covered end to end."""

    def test_every_character_outside_han_is_carried_by_a_chinese_encoding(self):
        outside_han = [cp for cp in zh_code_points() if cp < 0x3400]
        assert len(outside_han) > 30
        for cp in outside_han:
            character = chr(cp)
            assert encodable(character, "gbk") or encodable(character, "big5"), hex(cp)

    def test_no_kana_bopomofo_or_hangul_is_chinese(self):
        inside = zh_code_points()
        for span in ((0x3041, 0x30FF), (0x3105, 0x312F), (0x31F0, 0x31FF), (0xFF61, 0xFFDF)):
            assert not any(cp in inside for cp in range(span[0], span[1] + 1)), span

    def test_the_marks_of_japanese_writing_stay_out(self):
        # 〄々〆〒, the katakana middle dot, the full-width white brackets,
        # the half-width ideographic comma — and what no keyboard types.
        inside = zh_code_points()
        for cp in (0x3004, 0x3005, 0x3006, 0x3012, 0x30FB, 0xFF5F, 0xFF60, 0xFF64, 0x2013, 0x2016):
            assert cp not in inside, hex(cp)

    def test_every_han_block_is_covered_end_to_end(self):
        inside = zh_code_points()
        for cp in (
            0x3400,
            0x4DBF,
            0x4E00,
            0x9FFF,
            0xF900,
            0xFAFF,
            0x20000,
            0x2A6DF,
            0x2A700,
            0x2EBEF,
            0x2EBF0,
            0x2EE5F,
            0x2F800,
            0x2FA1F,
            0x30000,
            0x3134F,
            0x31350,
            0x323AF,
        ):
            assert cp in inside, hex(cp)
        # What neighbors Han is not Han: squared kana, the Yijing hexagrams,
        # the Yi syllables, the radicals, the strokes.
        for cp in (0x33FF, 0x4DC0, 0x4DFF, 0xA000, 0x2E80, 0x2F00, 0x31C0, 0x323B0):
            assert cp not in inside, hex(cp)

    def test_the_traditional_forms_are_exactly_what_a_chinese_encoding_carries(self):
        # The CJK compatibility forms and the small form variants are in
        # exactly as far as GBK or Big5 carries them: the vertical punctuation
        # and brackets, the annotation lines, the small variants. The vertical
        # forms of U+FE10 to U+FE19 no Chinese encoding carries stay out.
        inside = zh_code_points()
        carried = [
            cp
            for cp in range(0xFE30, 0xFE6C)
            if encodable(chr(cp), "gbk") or encodable(chr(cp), "big5")
        ]
        assert len(carried) == 52
        assert [cp for cp in range(0xFE30, 0xFE6C) if cp in inside] == carried
        assert not any(cp in inside for cp in range(0xFE10, 0xFE1A))

    def test_the_numbering_symbols_stay_out(self):
        # A circled digit, a parenthesized ideograph, a Roman numeral, a
        # squared unit: the Chinese encodings carry them, but a numbered list is
        # Markdown's `1.` and a unit is typed in letters.
        inside = zh_code_points()
        for cp in (0x2460, 0x2474, 0x3220, 0x2160, 0x2170, 0x3393, 0x33A1):
            assert cp not in inside, hex(cp)


class TestEntrySyntax:
    @pytest.mark.parametrize(
        ("value", "entry"),
        [
            ("EN", LanguageEntry(("EN",), False)),
            ("en", LanguageEntry(("EN",), False)),
            ("!EN", LanguageEntry(("EN",), True)),
            ("(EN+ZH)", LanguageEntry(("EN", "ZH"), False)),
            ("!(EN+ZH)", LanguageEntry(("EN", "ZH"), True)),
            ("!(zh + en)", LanguageEntry(("ZH", "EN"), True)),
        ],
    )
    def test_the_entry_grammar(self, value, entry):
        assert parse_entry(value) == entry

    @pytest.mark.parametrize(
        ("value", "fragment"),
        [
            ("!(EN", "one preset is written bare"),
            ("EN)", "one preset is written bare"),
            ("!RU", "unknown language preset RU (presets: EN, LA, ZH)"),
            ("!+ZH", "name at least one language preset"),
            ("", "name at least one language preset"),
        ],
    )
    def test_an_unreadable_entry_names_what_is_wrong(self, value, fragment):
        with pytest.raises(ValueError, match=re.escape(fragment)):
            parse_entry(value)

    def test_the_whitelist_entry_bans_what_is_outside_and_never_whitespace(self):
        entry = parse_entry("!(EN+ZH)")
        assert entry.describe() == OUTSIDE
        pattern = re.compile(entry.source)
        assert [match.group(0) for match in pattern.finditer(f"ok {ALPHA} ok")] == [ALPHA]
        assert pattern.search("two\twords") is None

    def test_the_blacklist_entry_bans_the_preset_itself(self):
        entry = parse_entry("EN")
        assert entry.describe() == "language EN"
        pattern = re.compile(entry.source)
        assert [match.group(0) for match in pattern.finditer(f"{TITLE} abc {TITLE}")] == [" abc "]


class TestConfig:
    def test_a_group_takes_languages_next_to_words_and_re(self, tmp_path):
        config = load_config(
            write_config(tmp_path, '{ languages = ["!(EN+ZH)"], title = "Notes" }')
        )
        (group,) = config.content["forbidden_word"]["ban"]
        assert group == ForbiddenWordGroup(
            words=(), languages=(LanguageEntry(("EN", "ZH"), True),), title="Notes"
        )

    @pytest.mark.parametrize(
        ("entry", "fragment"),
        [
            ('{ languages = ["!EN", "!ZH"] }', "at most one ! entry"),
            ('{ languages = ["!RU"] }', "unknown language preset RU"),
            ('{ languages = ["!(EN"] }', "one preset is written bare"),
            ("{ languages = [] }", "languages must not be empty"),
            ('{ languages = "EN" }', "languages must be a list of strings"),
            ("{ languages = [3] }", "languages must be a list of strings"),
            ('{ language = ["EN"] }', "unknown keys ['language']"),
        ],
    )
    def test_an_invalid_languages_entry_stops_the_run(self, tmp_path, entry, fragment):
        with pytest.raises(ConfigError, match=re.escape(fragment)):
            load_config(write_config(tmp_path, entry))

    def test_two_whitelist_entries_name_the_one_entry_to_write(self, tmp_path):
        with pytest.raises(ConfigError) as excinfo:
            load_config(write_config(tmp_path, '{ languages = ["!EN", "!(ZH+EN)"] }'))
        assert "name the allowed presets in one entry: !(EN+ZH)" in str(excinfo.value)


class TestFindings:
    def findings(self, tmp_path, text: str, groups) -> list[tuple[int, int, str]]:
        doc = write_doc(tmp_path, "a.md", text)
        config = Config()
        config.content = {"forbidden_word": {"ban": groups}}
        return [
            (finding.line, finding.col, finding.message)
            for finding in content.check_documents([doc], make_context(tmp_path, config=config))
        ]

    def test_a_hand_typed_greek_letter_is_flagged_one_finding_per_run(self, tmp_path):
        text = f"the angle {ALPHA} and {BETA}{LE}{PM} end\nplain line\n{ARROW} again\n"
        assert self.findings(tmp_path, text, only("EN", "ZH")) == [
            (1, 11, f"forbidden text '{ALPHA}' — {OUTSIDE}"),
            (1, 17, f"forbidden text '{BETA}{LE}{PM}' — {OUTSIDE}"),
            (3, 1, f"forbidden text '{ARROW}' — {OUTSIDE}"),
        ]

    def test_math_and_code_spans_carry_any_character(self, tmp_path):
        text = f"angle $x = {ALPHA}$ and `{ARROW}` in code, but {ALPHA} outside\n"
        assert self.findings(tmp_path, text, only("EN", "ZH")) == [
            (1, 36, f"forbidden text '{ALPHA}' — {OUTSIDE}")
        ]

    def test_marks_without_a_keyboard_key_are_flagged(self, tmp_path):
        # Under EN alone, curly quotes, the em dash, and the ellipsis have
        # no key; a no-break space and a zero-width space have none under
        # any preset and print as blank, so the finding names their code
        # points.
        text = f"{CURLY_LEFT}quoted{EM_DASH}end{ELLIPSIS} x{NBSP}y z{ZWSP}w\n"
        outside_en = "outside the allowed languages (EN)"
        assert self.findings(tmp_path, text, only("EN")) == [
            (1, 1, f"forbidden text '{CURLY_LEFT}' — {outside_en}"),
            (1, 8, f"forbidden text '{EM_DASH}' — {outside_en}"),
            (1, 12, f"forbidden text '{ELLIPSIS}' — {outside_en}"),
            (1, 15, f"forbidden text '{NBSP_SHOWN}' — {outside_en}"),
            (1, 19, f"forbidden text '{ZWSP_SHOWN}' — {outside_en}"),
        ]

    def test_the_chinese_ime_punctuation_passes_under_zh(self, tmp_path):
        text = f"{CURLY_LEFT}quoted{EM_DASH}end{ELLIPSIS} x{NBSP}y z{ZWSP}w\n"
        assert self.findings(tmp_path, text, only("EN", "ZH")) == [
            (1, 15, f"forbidden text '{NBSP_SHOWN}' — {OUTSIDE}"),
            (1, 19, f"forbidden text '{ZWSP_SHOWN}' — {OUTSIDE}"),
        ]

    def test_english_and_chinese_pass(self, tmp_path):
        text = f"caf{E_ACUTE} {NAIVE} {E_COMBINING} {TITLE}{MIDDLE_DOT}{BODY} {EM_DASH}{EM_DASH}{ELLIPSIS}{ELLIPSIS} 结束\n"
        assert self.findings(tmp_path, text, only("EN", "LA", "ZH")) == []

    def test_half_width_kana_and_the_marks_of_japanese_writing_are_flagged(self, tmp_path):
        # They sit in the blocks Chinese writing draws from — the full-width
        # and the CJK symbols block — but no Chinese input method types them.
        text = "ｱｲｳ ｶﾅ ､ 々〆〒 ﾊﾝｸﾞﾙ\n"
        assert self.findings(tmp_path, text, only("EN", "ZH")) == [
            (1, 1, f"forbidden text 'ｱｲｳ' — {OUTSIDE}"),
            (1, 5, f"forbidden text 'ｶﾅ' — {OUTSIDE}"),
            (1, 8, f"forbidden text '､' — {OUTSIDE}"),
            (1, 10, f"forbidden text '々〆〒' — {OUTSIDE}"),
            (1, 14, f"forbidden text 'ﾊﾝｸﾞﾙ' — {OUTSIDE}"),
        ]

    def test_an_accented_letter_is_flagged_unless_la_is_named(self, tmp_path):
        # EN is the ASCII keyboard alone: an accented letter has no key on it.
        text = f"caf{E_ACUTE} {NAIVE} {E_COMBINING}\n"
        outside = "outside the allowed languages (EN, ZH)"
        assert self.findings(tmp_path, text, only("EN", "ZH")) == [
            (1, 4, f"forbidden text '{E_ACUTE}' — {outside}"),
            (1, 8, f"forbidden text '{NAIVE[2]}' — {outside}"),
            (1, 13, f"forbidden text '{E_COMBINING[1]}' — {outside}"),
        ]

    def test_scopes_code_blocks_and_frontmatter_are_inherited(self, tmp_path):
        text = (
            "---\ntitle: a\n---\n\n"
            f"# Notes\n\nunder notes {ALPHA}\n\n# Other\n\nelsewhere {ALPHA}\n\n"
            f"```text\n{ALPHA} in a fence\n```\n"
        )
        groups = [ForbiddenWordGroup(languages=(LanguageEntry(("EN", "ZH"), True),), title="Notes")]
        assert self.findings(tmp_path, text, groups) == [
            (7, 13, f"forbidden text '{ALPHA}' — {OUTSIDE}")
        ]

    def test_the_groups_message_replaces_the_finding_text(self, tmp_path):
        groups = [
            ForbiddenWordGroup(
                languages=(LanguageEntry(("EN", "ZH"), True),), message="write math as $...$"
            )
        ]
        assert self.findings(tmp_path, f"x {ALPHA}\n", groups) == [(1, 3, "write math as $...$")]

    def test_a_blacklist_entry_names_the_language(self, tmp_path):
        groups = [ForbiddenWordGroup(languages=(LanguageEntry(("EN",), False),))]
        assert self.findings(tmp_path, f"{TITLE} abc {TITLE}\n", groups) == [
            (1, 3, "forbidden text ' abc ' — language EN")
        ]

    def test_words_and_language_entries_report_side_by_side(self, tmp_path):
        groups = [*ban("TODO"), *only("EN", "ZH")]
        assert self.findings(tmp_path, f"TODO {ALPHA}\n", groups) == [
            (1, 1, "forbidden word 'TODO'"),
            (1, 6, f"forbidden text '{ALPHA}' — {OUTSIDE}"),
        ]

    def test_nothing_runs_without_a_language_entry(self, tmp_path):
        assert self.findings(tmp_path, f"x {ALPHA}\n", ban("TODO")) == []
