import dataclasses
import typing

import regex


# A script set without spaces between its words, such as Chinese, Japanese, or Thai, by Unicode line break class.
_UNSPACED = r'[\p{Line_Break=ID}\p{Line_Break=CJ}\p{Line_Break=SA}]'
_SPACED_LETTER = rf'[[\p{{L}}\p{{M}}]--{_UNSPACED}]'
# What a word stands apart from, so one written against unspaced text still counts.
_WORD_NEIGHBOR = rf'[[\p{{L}}\p{{M}}\p{{N}}_]--{_UNSPACED}]'


@dataclasses.dataclass(frozen=True, slots=True)
class CountingUnit:
    """What text in a script is counted in, by whether the script sets spaces between its words."""

    # The plural, as an option or a message names it.
    name: str
    # How much one unit weighs against a unit of another kind.
    weight: int
    # What one unit matches, with no group of its own.
    pattern: str
    # What may stand between two units in a row.
    gap: regex.Pattern[str]


# Two letters or more, apart from a digit or underscore and with no inner capital, so SignTaskUsed is no word.
# Words in a row have only spaces and lone letters between them, as a phrase does and a list does not.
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
# A letter of an unspaced script, or a punctuation mark only some scripts use, such as the ideographic comma.
# Characters in a row run on through punctuation, which parts unspaced clauses.
CHARACTER = CountingUnit(
    'characters',
    weight=1,
    pattern=rf'[\p{{L}}&&{_UNSPACED}]|[\p{{P}}--[\p{{Script_Extensions=Zyyy}}\p{{Script_Extensions=Zinh}}]]',
    gap=regex.compile(r'[\s\p{P}]*'),
)
# The unit a match is taken for first comes first.
COUNTING_UNITS = (CHARACTER, WORD)

_CHARACTER_UNIT = regex.compile(CHARACTER.pattern, regex.VERSION1)


def word_count(text: str) -> int:
    """How many words a text runs to, where unspaced characters count as the words they weigh as."""
    return sum(
        max(1, -(-len(_CHARACTER_UNIT.findall(token)) * CHARACTER.weight // WORD.weight)) for token in text.split()
    )


def words_pattern(words: typing.Iterable[str]) -> regex.Pattern[str]:
    """A pattern matching any of the words, the longest first, so a phrase matches whole.

    A word matches whole, so cancel never matches inside cancellation, unless its edge is unspaced.
    """
    return regex.compile('|'.join(map(_word_pattern, sorted(words, key=len, reverse=True))), regex.VERSION1)


def _word_pattern(word: str) -> str:
    pattern = regex.escape(word)
    if regex.match(_WORD_NEIGHBOR, word[:1], regex.VERSION1):
        pattern = rf'(?<!{_WORD_NEIGHBOR}){pattern}'
    if regex.match(_WORD_NEIGHBOR, word[-1:], regex.VERSION1):
        pattern = rf'{pattern}(?!{_WORD_NEIGHBOR})'
    return pattern
