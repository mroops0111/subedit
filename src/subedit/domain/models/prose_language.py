import dataclasses
import enum
import functools

import regex


# A letter of a script set without spaces between its words, such as a Chinese ideograph, a kana, or a Thai letter,
# by its Unicode line break class, counts on its own, since no space marks where its words end.
# So does a punctuation mark only some scripts use, such as the ideographic comma, which marks text as theirs.
_CHARACTER_UNIT = (
    r'[[\p{L}&&[\p{Line_Break=ID}\p{Line_Break=CJ}\p{Line_Break=SA}]]'
    r'[\p{P}--[\p{Script_Extensions=Zyyy}\p{Script_Extensions=Zinh}]]]'
)
_SPACED_LETTER = r'[[\p{L}\p{M}]--[\p{Line_Break=ID}\p{Line_Break=CJ}\p{Line_Break=SA}]]'
# A word of a script set with spaces holds two letters or more, standing apart from any digit or underscore,
# with no capital after a lowercase letter,
# so a lone letter, an identifier such as stage_settings or SignTaskUsed, or a code such as DSCLD2019 is no word.
_WRITTEN_UNIT = regex.compile(
    rf'{_CHARACTER_UNIT}'
    rf'|(?<![\p{{L}}\p{{M}}\p{{N}}_])(?!{_SPACED_LETTER}*\p{{Ll}}\p{{Lu}})'
    rf"{_SPACED_LETTER}(?:{_SPACED_LETTER}|['\u2019-](?={_SPACED_LETTER}))*{_SPACED_LETTER}"
    rf'(?![\p{{L}}\p{{M}}\p{{N}}_])',
    regex.VERSION1,
)
_CHARACTER = regex.compile(_CHARACTER_UNIT, regex.VERSION1)
# A script code that stands for others, as ISO 15924 defines it, written in the scripts it stands for.
_SCRIPT_COMPONENTS = {
    'Hans': ('Hani',),
    'Hant': ('Hani',),
    'Hanb': ('Hani', 'Bopo'),
    'Hrkt': ('Hira', 'Kana'),
    'Jpan': ('Hani', 'Hira', 'Kana'),
    'Kore': ('Hang', 'Hani'),
}


class CountingUnit(enum.Enum):
    """What a stretch of text is counted in, by whether its script sets spaces between words.

    Each weighs what its value says against the other, as a word takes about two characters of an unspaced script.
    """

    WORD = 2
    CHARACTER = 1

    @property
    def weight(self) -> int:
        return self.value


# Words in a row have nothing but spaces between them, and perhaps a lone letter such as a,
# as a phrase does and a list of terms set apart by commas does not.
# Characters of a script set without spaces run on through its punctuation, which parts its clauses with no space.
_GAP_BY_UNIT = {
    CountingUnit.WORD: regex.compile(rf'(?:\s+(?:{_SPACED_LETTER}\s+)*)?', regex.VERSION1),
    CountingUnit.CHARACTER: regex.compile(r'[\s\p{P}]*'),
}


@dataclasses.dataclass(frozen=True, slots=True)
class WrittenUnit:
    """A word, or a character of a script set without spaces, and whether the project's language writes its script."""

    start: int
    end: int
    unit: CountingUnit
    is_native: bool


@dataclasses.dataclass(frozen=True, slots=True)
class ProseLanguage:
    """A language a project writes its prose in, by its BCP 47 tag, with the ISO 15924 script it is written in.

    It knows text by its script alone, so it tells English from Russian, but not English from French.
    """

    tag: str
    script: str

    def written_units(self, text: str) -> tuple[WrittenUnit, ...]:
        """The words and unspaced characters of the text, each marked by whether the language writes its script."""
        native = script_letters(self.script)
        return tuple(
            WrittenUnit(
                match.start(),
                match.end(),
                CountingUnit.CHARACTER if _CHARACTER.fullmatch(match.group()) else CountingUnit.WORD,
                is_native=bool(native.match(match.group())),
            )
            for match in _WRITTEN_UNIT.finditer(text)
        )


def longest_foreign_run(text: str, units: tuple[WrittenUnit, ...], counting_unit: CountingUnit) -> int:
    """The most foreign units of one kind in a row, as a phrase or a clause in another language runs."""
    longest = run = 0
    previous: WrittenUnit | None = None
    for unit in units:
        if unit.is_native or unit.unit is not counting_unit:
            run = 0
            previous = None
            continue
        joined = previous is not None and _GAP_BY_UNIT[counting_unit].fullmatch(text[previous.end : unit.start])
        run = run + 1 if joined else 1
        longest = max(longest, run)
        previous = unit
    return longest


@functools.cache
def script_letters(script: str) -> regex.Pattern[str]:
    """A pattern matching a letter of the ISO 15924 script, or of each script a compound code stands for.

    It raises regex.error where Unicode names no such script.
    """
    scripts = _SCRIPT_COMPONENTS.get(script, (script,))
    return regex.compile('[' + ''.join(rf'\p{{Script_Extensions={code}}}' for code in scripts) + ']')
