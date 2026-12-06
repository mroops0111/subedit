import dataclasses
import functools
import typing

import langcodes
import langcodes.data_dicts
import regex


# A letter of a script set without spaces between its words, such as a Chinese ideograph, a kana, or a Thai letter,
# takes one of these Unicode line break classes, since nothing but the letters marks where its words end.
_UNSPACED = r'[\p{Line_Break=ID}\p{Line_Break=CJ}\p{Line_Break=SA}]'
_SPACED_LETTER = rf'[[\p{{L}}\p{{M}}]--{_UNSPACED}]'
# What a word of a script set with spaces stands apart from, so one written against unspaced text still counts.
_WORD_NEIGHBOR = rf'[[\p{{L}}\p{{M}}\p{{N}}_]--{_UNSPACED}]'
# A script code that stands for others, as ISO 15924 defines it, written in the scripts it stands for.
_SCRIPT_COMPONENTS = {
    'Hans': ('Hani',),
    'Hant': ('Hani',),
    'Hanb': ('Hani', 'Bopo'),
    'Hrkt': ('Hira', 'Kana'),
    'Jpan': ('Hani', 'Hira', 'Kana'),
    'Kore': ('Hang', 'Hani'),
}


@dataclasses.dataclass(frozen=True, slots=True)
class CountingUnit:
    """What text in a script is counted in, by whether the script sets spaces between its words."""

    # The unit's name in the plural, as an option or a message names it.
    name: str
    # How much one unit weighs against a unit of another kind.
    weight: int
    # The pattern one unit matches, which holds no group of its own.
    pattern: str
    # What may stand between two units in a row, as a phrase runs on.
    gap: regex.Pattern[str]


# A word holds two letters or more, apart from any digit or underscore, with no capital after a lowercase letter,
# so a lone letter, an identifier such as SignTaskUsed, or a code such as DSCLD2019 is no word.
# Words in a row have only spaces between them, and perhaps a lone letter, as a phrase does and a list does not.
WORD = CountingUnit(
    'words',
    weight=2,
    pattern=(
        rf'(?<!{_WORD_NEIGHBOR})(?!{_SPACED_LETTER}*\p{{Ll}}\p{{Lu}})'
        rf"{_SPACED_LETTER}(?:{_SPACED_LETTER}|['\u2019-](?={_SPACED_LETTER}))*{_SPACED_LETTER}"
        rf'(?!{_WORD_NEIGHBOR})'
    ),
    gap=regex.compile(rf'(?:\s+(?:{_SPACED_LETTER}\s+)*)?', regex.VERSION1),
)
# A letter of a script set without spaces counts on its own, and weighs half a word.
# So does a punctuation mark only some scripts use, such as the ideographic comma, which marks text as theirs.
# Its letters run on through its punctuation, which parts its clauses with no space.
CHARACTER = CountingUnit(
    'characters',
    weight=1,
    pattern=rf'[\p{{L}}&&{_UNSPACED}]|[\p{{P}}--[\p{{Script_Extensions=Zyyy}}\p{{Script_Extensions=Zinh}}]]',
    gap=regex.compile(r'[\s\p{P}]*'),
)
# Each unit a text is counted in, the one a match could be taken for first.
COUNTING_UNITS = (CHARACTER, WORD)

_CHARACTER_UNIT = regex.compile(CHARACTER.pattern, regex.VERSION1)
_WRITTEN_UNIT = regex.compile(
    '|'.join(f'(?P<unit{index}>{unit.pattern})' for index, unit in enumerate(COUNTING_UNITS)), regex.VERSION1
)


@dataclasses.dataclass(frozen=True, slots=True)
class WrittenUnit:
    """A unit of text, and whether the project's language writes its script."""

    start: int
    end: int
    unit: CountingUnit
    is_native: bool


@dataclasses.dataclass(frozen=True, slots=True)
class ProseLanguage:
    """A language a project writes its prose in, by its BCP 47 tag, with the ISO 15924 script it is written in.

    It knows text by its script alone, so it tells English from Russian, but not English from French.
    It raises ValueError for a script Unicode does not define.
    """

    tag: str
    script: str

    def __post_init__(self) -> None:
        _script_letters(self.script)

    @classmethod
    def from_tag(cls, tag: str) -> typing.Self:
        """The language a BCP 47 tag names, written in the script the tag names, or in the one CLDR finds likely.

        A script code Unicode does not define, such as the variant Aran, gives way to the language's own script.
        It raises ValueError for a tag that is not BCP 47, that names no language, or whose script is unknown.
        """
        if not langcodes.tag_is_valid(tag):
            raise ValueError(f'{tag!r} is not a BCP 47 language tag, such as en, ja, or pt-BR')
        language = langcodes.Language.get(tag)
        if language.language in {None, 'und'}:
            raise ValueError(f'{tag!r} names no language')
        for script in (language.script, _likely_script(language.language)):
            if script and _is_known(script):
                return cls(tag, script)
        raise ValueError(f'{tag!r} names no script Unicode defines, so name one, as in {language.language}-Latn')

    def written_units(self, text: str) -> tuple[WrittenUnit, ...]:
        """The units of the text, each marked by whether the language writes its script."""
        native = _script_letters(self.script)
        return tuple(
            WrittenUnit(
                match.start(),
                match.end(),
                COUNTING_UNITS[int(match.lastgroup.removeprefix('unit'))],
                is_native=bool(native.match(match.group())),
            )
            for match in _WRITTEN_UNIT.finditer(text)
            if match.lastgroup
        )


def word_count(text: str) -> int:
    """How many words a text runs to, as its spaces part them.

    A stretch of a script set without spaces counts as the words its characters weigh as.
    """
    return sum(
        max(1, -(-len(_CHARACTER_UNIT.findall(token)) * CHARACTER.weight // WORD.weight)) for token in text.split()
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
        joined = previous is not None and counting_unit.gap.fullmatch(text[previous.end : unit.start])
        run = run + 1 if joined else 1
        longest = max(longest, run)
        previous = unit
    return longest


@functools.cache
def _script_letters(script: str) -> regex.Pattern[str]:
    scripts = _SCRIPT_COMPONENTS.get(script, (script,))
    try:
        return regex.compile('[' + ''.join(rf'\p{{Script_Extensions={code}}}' for code in scripts) + ']')
    except regex.error:
        raise ValueError(f'{script!r} is a script Unicode does not define') from None


def _is_known(script: str) -> bool:
    try:
        _script_letters(script)
    except ValueError:
        return False
    return True


# CLDR finds a script likely only for a language it knows, and langcodes falls back to Latin for any other.
def _likely_script(language: str | None) -> str | None:
    if language not in langcodes.data_dicts.LIKELY_SUBTAGS:
        return None
    return langcodes.Language.get(language).maximize().script
