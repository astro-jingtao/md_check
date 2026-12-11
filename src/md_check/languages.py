"""Language presets for the ``ban`` option of ``forbidden_word``: which characters a language's writing uses.

A ``languages`` entry of a ``forbidden_word.ban`` group names one or more
presets. ``EN`` bans the preset's characters. ``!(EN+ZH)`` bans every
non-whitespace character *outside* the presets named — the way to say
"only these languages" under a key whose meaning is "forbidden" — so a
hand-typed Greek letter is flagged where the same letter inside math
(``$\\alpha$``, masked) or a code span passes. Each entry compiles to one
character class and matches a run of adjacent characters.

A preset covers what a keyboard for that language types. ``EN`` is the
printable ASCII keyboard, and nothing else: an accented letter has no key
on it. ``LA`` is the Latin script's accented letters — ``é`` in ``café``,
with the combining marks that spell one as a base letter plus an accent —
so ``!(EN+LA)`` is English writing that quotes a foreign name. Curly
quotes, long dashes, the ellipsis, and the symbol-palette signs — arrow,
less-or-equal, plus-minus, the multiplication sign — have no key on any of
them and count as marks, produced by a symbol picker or an agent rather
than a keyboard. ``ZH`` is Han, every extension, and the punctuation of
Chinese writing — what a Chinese input method produces: curly quotes, the
em dash, the ellipsis, the full-width forms — so under ``!(EN+ZH)`` they
pass. So do the typographic forms of Traditional Chinese writing, the ones
a Chinese encoding carries: the vertical punctuation and brackets, the
small form variants. The half-width kana and Hangul that share the
full-width block, the marks of Japanese writing inside the CJK symbols
block, and the numbering symbols are not Chinese writing and stay out.
"""

from __future__ import annotations

from dataclasses import dataclass

#: The presets, each the source of a regular-expression character class:
#: the characters the language's writing uses.
PRESETS: dict[str, str] = {
    "EN": r"\t\x20-\x7e",  # the printable ASCII keyboard
    "LA": (
        r"\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u00ff"  # Latin-1 letters (the multiplication and division signs excluded)
        r"\u0100-\u024f\u1e00-\u1eff"  # Latin Extended-A, -B, Additional
        r"\u0300-\u036f"  # the combining marks that accent a base letter
    ),
    "ZH": (
        r"\u00b7\u2014\u2015\u2018\u2019\u201c\u201d\u2026"  # 间隔号, 破折号 (either dash), quotes, 省略号
        r"\u3000-\u3003\u3007-\u3011\u3013-\u3017\u301d\u301e\u3021-\u3029"  # CJK punctuation Chinese writing uses, the ideographic zero, the Suzhou numerals
        r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"  # Han: extension A, unified, compatibility
        r"\uff01-\uff5e\uffe0\uffe1\uffe3\uffe5"  # full-width ASCII forms and signs; the half-width kana and Hangul after them stay out
        r"\ufe30\ufe31\ufe33-\ufe44\ufe49-\ufe4f"  # the CJK compatibility forms a Chinese encoding carries: vertical punctuation, brackets, annotation lines
        r"\ufe50-\ufe52\ufe54-\ufe57\ufe59-\ufe66\ufe68-\ufe6b"  # the small form variants a Chinese encoding carries, Traditional Chinese typography
        r"\U00020000-\U0002a6df\U0002a700-\U0002ebef\U0002ebf0-\U0002ee5f"  # Han extensions B, C to F, I
        r"\U0002f800-\U0002fa1f\U00030000-\U000323af"  # Han compatibility supplement, extensions G, H
    ),
}

#: The whitespace no language entry forbids: the space between words (which
#: md-check's masks are also made of) and the tab. Every other blank-looking
#: character — a no-break space, a zero-width space — has no key on a
#: keyboard and is a mark like any other.
_WHITESPACE = r" \t"


class LanguageSyntaxError(ValueError):
    """A ``languages`` entry md-check cannot read; the message says why."""


@dataclass(frozen=True)
class LanguageEntry:
    """One ``languages`` entry: the presets it names and its direction.

    ``outside`` false bans the presets' characters (``EN``); true bans every
    non-whitespace character outside them (``!(EN+ZH)``).
    """

    presets: tuple[str, ...]
    outside: bool = False

    @property
    def source(self) -> str:
        """The regular-expression source of the runs the entry forbids."""
        union = "".join(PRESETS[preset] for preset in self.presets)
        return rf"[^{_WHITESPACE}{union}]+" if self.outside else rf"[{union}]+"

    def describe(self) -> str:
        """What the entry bans, in words — the finding text's reason."""
        names = ", ".join(self.presets)
        if self.outside:
            return f"outside the allowed languages ({names})"
        return f"language {names}"


def parse_entry(value: str) -> LanguageEntry:
    """Read one ``languages`` entry: ``NAME``, ``!NAME``, ``(A+B)``, or
    ``!(A+B+…)``.

    Preset names are case-insensitive. An unknown name is an error naming
    the presets that exist.
    """
    text = value.strip()
    outside = text.startswith("!")
    body = text[1:].strip() if outside else text
    grouped = body.startswith("(")
    if grouped != body.endswith(")"):
        raise LanguageSyntaxError(
            f"{value!r}: one preset is written bare and several as a parenthesized union — !(EN+ZH)"
        )
    if grouped:
        body = body[1:-1]
    names = tuple(name.strip().upper() for name in body.split("+"))
    if "" in names:
        raise LanguageSyntaxError(f"{value!r}: name at least one language preset")
    unknown = [name for name in names if name not in PRESETS]
    if unknown:
        raise LanguageSyntaxError(
            f"{value!r}: unknown language preset {', '.join(unknown)} "
            f"(presets: {', '.join(sorted(PRESETS))})"
        )
    return LanguageEntry(names, outside)
