import dataclasses
import functools
import typing

import langcodes
import langcodes.data_dicts
import regex

from .words import COUNTING_UNITS, CountingUnit


# The ISO 15924 codes that stand for several scripts.
_SCRIPT_COMPONENTS = {
    'Hans': ('Hani',),
    'Hant': ('Hani',),
    'Hanb': ('Hani', 'Bopo'),
    'Hrkt': ('Hira', 'Kana'),
    'Jpan': ('Hani', 'Hira', 'Kana'),
    'Kore': ('Hang', 'Hani'),
}
# A match's group names the unit it is.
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
    """A language a project writes its prose in, by its BCP 47 tag and ISO 15924 script.

    It tells languages apart by script, so English from Russian, but not English from French.
    It raises ValueError for a script Unicode does not define.
    """

    tag: str
    script: str

    def __post_init__(self) -> None:
        _script_letters(self.script)

    @classmethod
    def from_tag(cls, tag: str) -> typing.Self:
        """The language a BCP 47 tag names, in the script the tag names or the one CLDR finds likely.

        A script Unicode does not define, such as Aran, gives way to the language's own.
        It raises ValueError for a tag it cannot read.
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


def longest_foreign_run(text: str, units: tuple[WrittenUnit, ...], counting_unit: CountingUnit) -> int:
    """The most foreign units of one kind in a row."""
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


# Only a language CLDR knows has a likely script, since langcodes falls back to Latin for any other.
def _likely_script(language: str | None) -> str | None:
    if language not in langcodes.data_dicts.LIKELY_SUBTAGS:
        return None
    return langcodes.Language.get(language).maximize().script
