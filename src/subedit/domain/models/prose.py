import dataclasses
import enum
import functools
import itertools
import re
import typing
import unicodedata

import regex

from .abbreviations import ends_no_sentence


# A numbered, bulleted, or lettered list item's marker, with the space after it.
LIST_MARKER = re.compile(r'(?:[0-9]+[.)]|[-*+]|[a-zA-Z][.)])\s+')

# Any character Unicode marks as ending a sentence, such as a period, a full-width stop, or a danda.
_SENTENCE_END = regex.compile(r'\p{Sentence_Terminal}')
# How far past a period an abbreviation looks for the word after it, so splitting never copies the rest of the text.
_LOOKAHEAD = 33
# A colon ends a lead-in as a period ends a sentence, so the line after either opens something new.
# It matches a line in its compatibility form, so a full-width colon reads as a colon.
_ENDS_A_SENTENCE = regex.compile(r'[\p{Sentence_Terminal}:]["\'\p{Pe}\p{Pf}]*\s*$')
_TRAILING_WORD = re.compile(r'([A-Za-z][A-Za-z.]*)$')
_URL = re.compile(r'\b(?:https?://|www\.)\S+')
# A span opened by two backticks, as reStructuredText writes code, closes on two.
_CODE_RUN = re.compile(r'(`+).+?\1')
# A character Unicode marks as a quotation mark, such as " or «, or a corner bracket.
_QUOTATION_MARK = regex.compile(r'\p{Quotation_Mark}')

# A rule reading prose steps over code, a URL, an image's alt text, a link target or reference label,
# an autolink, a heading's attribute block such as {#overview}, and quoted words.
# The code run comes first, since its backreference counts on being the first group.
_PROTECTED = re.compile(
    '|'.join(
        (
            _CODE_RUN.pattern,
            _URL.pattern,
            r'!\[[^\]]*\]',
            r'\]\([^)]*\)',
            r'(?<=\])\[[^\]]*\]',
            r'\{#[^}]*\}',
            r'<[^>\s]+>',
        )
    )
)

# A quotation mark found where no markup starts may open a quotation.
_PROTECTED_OR_QUOTATION_MARK = regex.compile(f'{_PROTECTED.pattern}|(?P<quotation_mark>{_QUOTATION_MARK.pattern})')

_FENCE = re.compile(r'^\s*(```|~~~)')
_LITERAL_DELIMITER = '\\b'
_CLOSING_MARKS = '"\')]}'
_OPENING_MARKS = '"\'([{'
_APOSTROPHES = ("'", '\u2019')


@dataclasses.dataclass(frozen=True, slots=True)
class Sentence:
    """A sentence and where it starts in the flattened text of its prose."""

    text: str
    offset: int

    @property
    def end(self) -> int:
        return self.offset + len(self.text)


class SegmentKind(enum.Enum):
    """What a run of lines holds, which tells reflow whether it may lay the lines out again."""

    PROSE = 'prose'
    # A list's items are prose, laid out by hand, so reflow leaves them as written.
    LIST = 'list'
    # Code, a tag section, or lines set apart by hand, such as a tree diagram.
    LITERAL = 'literal'


@dataclasses.dataclass(frozen=True, slots=True)
class Segment:
    """A run of lines of one kind, such as a paragraph, a list, a code block, or a tag section."""

    lines: tuple[str, ...]
    kind: SegmentKind

    @property
    def is_literal(self) -> bool:
        """Whether reflow leaves the lines as written."""
        return self.kind is not SegmentKind.PROSE

    @property
    def text(self) -> str:
        return '\n'.join(self.lines)

    def items(self) -> tuple[str, ...]:
        """The text of each list item, without its marker, its lines joined as they render."""
        items: list[list[str]] = []
        for line in self.lines:
            marker = LIST_MARKER.match(line.lstrip())
            if marker or not items:
                items.append([])
            items[-1].append(line.lstrip()[marker.end() :] if marker else line.strip())
        return tuple(join_lines(item) for item in items)


@dataclasses.dataclass(frozen=True, slots=True)
class ProseMarkup:
    """What a text holds besides prose, which reflow leaves as written.

    A tag section, from its first tag on, runs to the end of the text.
    An example tag's body is code, and so is a line that a language's grammar reads as code.
    """

    tag_section: re.Pattern[str] | None = None
    example_tag: str | None = None
    code_line: typing.Callable[[str], bool] | None = None

    def opens_tag_section(self, line: str) -> bool:
        return self.tag_section is not None and bool(self.tag_section.match(line))

    def opens_example(self, line: str) -> bool:
        return self.example_tag is not None and line.strip().startswith(self.example_tag)

    def is_code(self, line: str) -> bool:
        return self.code_line is not None and self.code_line(line)


PLAIN_MARKUP = ProseMarkup()


@dataclasses.dataclass(frozen=True, slots=True)
class Prose:
    """A unit's text, split into segments and sentences, with what its language writes besides prose set apart."""

    text: str
    markup: ProseMarkup = PLAIN_MARKUP

    @property
    def physical_lines(self) -> tuple[str, ...]:
        return tuple(self.text.split('\n'))

    def segments(self) -> tuple[Segment, ...]:
        segments: list[Segment] = []
        current_lines: list[str] = []
        segment_kind = SegmentKind.PROSE
        inside_fence = False
        inside_literal_marker = False
        inside_list = False
        inside_tags = False
        inside_code = False

        def flush(next_kind: SegmentKind) -> None:
            nonlocal current_lines, segment_kind
            if current_lines and next_kind is not segment_kind:
                segments.append(Segment(tuple(current_lines), segment_kind))
                current_lines = []
            segment_kind = next_kind

        lines = self.physical_lines
        for previous_line, line in zip(('', *lines), lines, strict=False):
            stripped_line = line.strip()
            inside_tags = inside_tags or self.markup.opens_tag_section(line)
            if inside_tags:
                flush(SegmentKind.LITERAL)
                current_lines.append(line)
                continue
            if _FENCE.match(line):
                inside_fence = not inside_fence
                flush(SegmentKind.LITERAL)
                current_lines.append(line)
                continue
            if stripped_line.startswith(_LITERAL_DELIMITER):
                inside_literal_marker = stripped_line == _LITERAL_DELIMITER
                flush(SegmentKind.LITERAL)
                current_lines.append(line)
                continue
            if not stripped_line:
                inside_literal_marker = False
                inside_list = False
                inside_code = False
                flush(SegmentKind.LITERAL if inside_fence else SegmentKind.PROSE)
                current_lines.append(line)
                continue
            if self._is_list_item(line):
                inside_list = True
            elif not self._continues_list_item(line, previous_line, inside_list):
                inside_list = False
            # The indented body under an opening brace read as code is code too.
            inside_code = self.markup.is_code(line) or (inside_code and line[:1].isspace())
            if inside_fence or inside_literal_marker or inside_code:
                flush(SegmentKind.LITERAL)
            elif inside_list:
                flush(SegmentKind.LIST)
            else:
                flush(SegmentKind.LITERAL if self._is_indented(line) else SegmentKind.PROSE)
            current_lines.append(line)

        if current_lines:
            segments.append(Segment(tuple(current_lines), segment_kind))
        return tuple(segments)

    def code_line_indexes(self) -> frozenset[int]:
        """The lines that hold code rather than prose, such as a fenced or indented block or an @example body."""
        indexes: set[int] = set()
        inside_fence = False
        inside_example = False
        for index, line in enumerate(self.physical_lines):
            if self.markup.opens_tag_section(line):
                inside_example = self.markup.opens_example(line)
                continue
            if _FENCE.match(line):
                inside_fence = not inside_fence
                continue
            if line.strip() and (
                inside_example or inside_fence or self._is_indented(line) or self.markup.is_code(line)
            ):
                indexes.add(index)
        return frozenset(indexes)

    # A line set two spaces past the margin, such as a tree diagram or an aligned table, is laid out by hand.
    # Markdown wants four for a code block, but a delimiter already takes the space a writer would count.
    def _is_indented(self, line: str) -> bool:
        return line.startswith(('  ', '\t'))

    # A wrapped list item is indented under its marker, or left at the margin while its sentence runs on,
    # so the continuation belongs to the item instead of opening a paragraph.
    def _continues_list_item(self, line: str, previous_line: str, inside_list: bool) -> bool:
        return inside_list and (
            line[:1].isspace() or not _ENDS_A_SENTENCE.search(unicodedata.normalize('NFKC', previous_line))
        )

    def _is_list_item(self, line: str) -> bool:
        return bool(LIST_MARKER.match(line.lstrip()))

    @property
    def flattened(self) -> str:
        return join_lines(
            line.strip()
            for segment in self.segments()
            if not segment.is_literal
            for line in segment.lines
            if line.strip()
        )

    def segment_sentences(
        self, abbreviations: frozenset[str] = frozenset(), *, list_items: bool = False
    ) -> tuple[Sentence, ...]:
        """The sentences of each prose segment, read apart, and of each list item too where list_items is set.

        Each sentence's offset addresses the segment or item it comes from.
        """
        texts: list[str] = []
        for segment in self.segments():
            if segment.kind is SegmentKind.PROSE:
                texts.append(segment.text)
            elif list_items and segment.kind is SegmentKind.LIST:
                texts.extend(segment.items())
        return tuple(sentence for text in texts for sentence in Prose(text, self.markup).sentences(abbreviations))

    def sentences(self, abbreviations: frozenset[str] = frozenset()) -> tuple[Sentence, ...]:
        """The sentences of the prose, where abbreviations holds the project's own, each written with its period."""
        text = self.flattened
        if not text:
            return ()
        sheltered = self._sheltered_spans(text)
        quoted = quotation_spans(text)
        found_sentences: list[Sentence] = []
        start = 0
        for sentence_end in _SENTENCE_END.finditer(text):
            end = sentence_end.end()
            if end < len(text) and text[end] in _CLOSING_MARKS:
                end += 1
            if is_protected(sentence_end.start(), sheltered):
                continue
            # A quotation keeps a full-width terminal, so one quoted inside a sentence ends no sentence around it.
            if is_wide(sentence_end.group()) and is_protected(sentence_end.start(), quoted):
                continue
            if not self._terminates_a_sentence(text, sentence_end.start(), abbreviations):
                continue
            found_sentences.append(Sentence(text[start:end].strip(), start))
            start = end
            while start < len(text) and text[start] == ' ':
                start += 1
        if start < len(text):
            found_sentences.append(Sentence(text[start:].strip(), start))
        return tuple(sentence for sentence in found_sentences if sentence.text)

    # A period inside brackets, as in an ellipsis closing a list of examples, ends no sentence outside them.
    def _sheltered_spans(self, text: str) -> tuple[tuple[int, int], ...]:
        spans = [(url.start(), url.end()) for url in _URL.finditer(text)]
        spans.extend(enclosed_spans(text))
        return tuple(spans)

    def _terminates_a_sentence(self, text: str, offset: int, abbreviations: frozenset[str]) -> bool:
        # A terminal between digits, as in 3.12 or its full-width form, marks a decimal.
        if offset + 1 < len(text) and text[offset + 1].isdigit():
            return False
        # A full-width terminal takes no space after it, so one closing a word ends a sentence wherever it falls,
        # while one standing apart, as a mark named in a sentence, ends none.
        if is_wide(text[offset]):
            return offset > 0 and not text[offset - 1].isspace()
        if text[offset] != '.':
            return self._followed_by_break(text, offset)
        trailing_word = _TRAILING_WORD.search(text[:offset])
        # The s of a possessive is no initial, so a sentence closing on a word like API's still ends there.
        if trailing_word and text[: trailing_word.start()].endswith(_APOSTROPHES):
            return self._followed_by_break(text, offset)
        if trailing_word and ends_no_sentence(
            trailing_word.group(1) + '.', text[offset + 1 : offset + _LOOKAHEAD], abbreviations
        ):
            return False
        if (
            trailing_word
            and len(trailing_word.group(1).replace('.', '')) == 1
            and self._stands_alone(text, trailing_word)
        ):
            return False
        return self._followed_by_break(text, offset)

    # An initial stands as a word of its own, so a letter closing Ctrl+C or a plural such as `Event`s is none.
    def _stands_alone(self, text: str, trailing_word: re.Match[str]) -> bool:
        before = text[: trailing_word.start()]
        return not before or before[-1].isspace() or before[-1] in _OPENING_MARKS

    def _followed_by_break(self, text: str, offset: int) -> bool:
        rest = text[offset + 1 :]
        if not rest:
            return True
        if rest[0] in _CLOSING_MARKS:
            rest = rest[1:]
        return not rest or rest[0] == ' '


def code_spans(text: str) -> tuple[tuple[int, int], ...]:
    """The offsets each backtick code span covers, which hold code rather than prose."""
    return tuple((code_span.start(), code_span.end()) for code_span in _CODE_RUN.finditer(text))


def enclosed_spans(sentence: str) -> tuple[tuple[int, int], ...]:
    """The offsets each code span or matched pair of brackets covers.

    Only a matched pair encloses anything, so a stray bracket such as the one in "1)" never swallows the sentence.
    """
    spans = list(code_spans(sentence))
    open_brackets: list[tuple[str, int]] = []
    for offset, character in enumerate(sentence):
        if any(start <= offset < end for start, end in spans):
            continue
        if closing := _closing_bracket(character):
            open_brackets.append((closing, offset))
        elif open_brackets and character == open_brackets[-1][0]:
            spans.append((open_brackets.pop()[1], offset + 1))
    return tuple(spans)


def protected_spans(text: str) -> tuple[tuple[int, int], ...]:
    """The offsets of what a rule reading prose steps over, such as code, a URL, a link target, or a quotation."""
    return tuple(span for span, _ in _protected_scan(text))


def quotation_spans(text: str) -> tuple[tuple[int, int], ...]:
    """The offsets each quotation covers, from its opening quotation mark to the closing one of its pair.

    A closing mark between two letters is an apostrophe, as one in a word is, so it closes nothing.
    """
    return tuple(span for span, is_quotation in _protected_scan(text) if is_quotation)


def is_protected(offset: int, spans: tuple[tuple[int, int], ...]) -> bool:
    """Whether an offset falls inside any of the spans."""
    return any(start <= offset < end for start, end in spans)


def is_wide(character: str) -> bool:
    """Whether a character is set full width, as Chinese, Japanese, and Korean text and its punctuation are."""
    return bool(character) and unicodedata.east_asian_width(character) in {'W', 'F'}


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


def opening_words(text: str) -> str:
    """The first eight words of a text, cut to forty-eight columns where a script sets no spaces between words."""
    excerpt = ' '.join(text.split()[:8])
    while text_width(excerpt) > 48:
        excerpt = excerpt[:-1]
    return excerpt


def text_width(text: str) -> int:
    """The columns text fills, where a wide character takes two, as ruff, black, Prettier, and a terminal count it."""
    return sum(2 if is_wide(character) else 1 for character in text)


def words_pattern(words: typing.Iterable[str]) -> re.Pattern[str]:
    """A pattern matching any of the words, the longest first where two overlap, so a phrase matches whole.

    A word of Latin letters matches whole, so cancel never matches inside cancellation.
    CJK text runs with no spaces between its words, so a CJK word matches wherever it stands.
    """
    return re.compile('|'.join(map(_word_pattern, sorted(words, key=len, reverse=True))))


def _word_pattern(word: str) -> str:
    pattern = re.escape(word)
    if word[:1].isascii() and word[:1].isalnum():
        pattern = rf'(?<!\w){pattern}'
    if word[-1:].isascii() and word[-1:].isalnum():
        pattern = rf'{pattern}(?!\w)'
    return pattern


# Unicode names an opening bracket of any script or width as the left or opening one of its pair,
# so the closing one, such as ) for ( or 」 for 「, is the bracket of the same name on the right.
def _closing_bracket(character: str) -> str:
    return _partner(character) if unicodedata.category(character) == 'Ps' else ''


@functools.cache
def _closing_quotation_mark(character: str) -> str:
    if not _QUOTATION_MARK.match(character):
        return ''
    # A mark that opens and closes alike, such as ", pairs with itself, and one that also writes an apostrophe, never.
    if unicodedata.category(character) == 'Po':
        return '' if 'APOSTROPHE' in unicodedata.name(character, '') else character
    return _partner(character) if unicodedata.category(character) in {'Ps', 'Pi'} else ''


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


# Markup and quotations are found as one scan, so whichever starts first holds the text,
# as a code span holding a quotation mark, or a quotation holding a URL, does.
def _protected_scan(text: str) -> tuple[tuple[tuple[int, int], bool], ...]:
    found: list[tuple[tuple[int, int], bool]] = []
    offset = 0
    while match := _PROTECTED_OR_QUOTATION_MARK.search(text, offset):
        if match.lastgroup != 'quotation_mark':
            found.append(((match.start(), match.end()), False))
            offset = match.end()
            continue
        end = _closing_offset(text, match.start())
        if end is None:
            offset = match.start() + 1
            continue
        found.append(((match.start(), end + 1), True))
        offset = end + 1
    return tuple(found)


def _closing_offset(text: str, opening: int) -> int | None:
    closing = _closing_quotation_mark(text[opening])
    if not closing:
        return None
    index = text.find(closing, opening + 1)
    while index != -1 and _writes_an_apostrophe(text, index):
        index = text.find(closing, index + 1)
    return None if index == -1 else index


# A narrow closing mark between two letters writes an apostrophe, as in a contraction,
# while a full-width one, such as a corner bracket, closes its quotation even with letters around it.
def _writes_an_apostrophe(text: str, offset: int) -> bool:
    return (
        not is_wide(text[offset])
        and 0 < offset < len(text) - 1
        and text[offset - 1].isalpha()
        and text[offset + 1].isalpha()
    )


def _is_wide_punctuation(character: str) -> bool:
    return is_wide(character) and unicodedata.category(character).startswith('P')
