import functools
import itertools
import typing
import unicodedata

import regex


# A character Unicode marks as a quotation mark, such as " or «, or a corner bracket.
QUOTATION_MARK = regex.compile(r'\p{Quotation_Mark}')


def is_wide(character: str) -> bool:
    """Whether a character is set full width, as Chinese, Japanese, and Korean text and its punctuation are."""
    return bool(character) and unicodedata.east_asian_width(character) in {'W', 'F'}


def text_width(text: str) -> int:
    """The columns text fills, where a wide character takes two, as ruff, black, Prettier, and a terminal count it."""
    return sum(2 if is_wide(character) else 1 for character in text)


@functools.cache
def is_comma(character: str) -> bool:
    """Whether Unicode names a character a comma, in any script or width."""
    return unicodedata.category(character) == 'Po' and unicodedata.name(character, '').endswith('COMMA')


def closing_bracket(character: str) -> str:
    """The bracket that closes the one a character opens, such as ) for ( or ] for [, or none."""
    return _partner(character) if unicodedata.category(character) == 'Ps' else ''


@functools.cache
def closing_quotation_mark(character: str) -> str:
    """The quotation mark that closes the one a character opens, or none.

    A symmetrical mark such as " pairs with itself, and an apostrophe with none.
    """
    if not QUOTATION_MARK.match(character):
        return ''
    if unicodedata.category(character) == 'Po':
        return '' if 'APOSTROPHE' in unicodedata.name(character, '') else character
    return _partner(character) if unicodedata.category(character) in {'Ps', 'Pi'} else ''


def line_joiner(before: str, after: str) -> str:
    """What a line break between two characters renders as.

    It renders as nothing inside text set without spaces, such as Chinese or Japanese,
    and beside full-width punctuation, and as a space anywhere else.
    """
    if is_wide(before) and is_wide(after):
        return ''
    if _is_wide_punctuation(before) or _is_wide_punctuation(after):
        return ''
    return ' '


def join_lines(lines: typing.Iterable[str]) -> str:
    """Stripped lines joined into the one line they render as."""
    joined = ''
    for line in lines:
        joined += line_joiner(joined[-1:], line[:1]) + line if joined else line
    return joined


def line_starts(lines: typing.Sequence[str]) -> tuple[int, ...]:
    """Where each line starts in the text join_lines makes of them."""
    starts = [0]
    for previous, line in itertools.pairwise(lines):
        starts.append(starts[-1] + len(previous) + len(line_joiner(previous[-1:], line[:1])))
    return tuple(starts[: len(lines)])


# A mark of a pair is named for its side, so its partner is the mark of the same name on the other side.
# A mark whose name holds no side, such as the low quotation mark „, names no partner, so it pairs with none.
@functools.cache
def _partner(character: str) -> str:
    name = unicodedata.name(character, '')
    partner_name = name.replace('LEFT', 'RIGHT').replace('OPENING', 'CLOSING')
    if partner_name == name:
        return ''
    try:
        return unicodedata.lookup(partner_name)
    except KeyError:
        return ''


def _is_wide_punctuation(character: str) -> bool:
    return is_wide(character) and unicodedata.category(character).startswith('P')
