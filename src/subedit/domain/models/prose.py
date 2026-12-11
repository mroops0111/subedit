import dataclasses
import enum
import re
import typing
import unicodedata

import regex

from .abbreviations import ends_no_sentence
from .characters import QUOTATION_MARK, closing_bracket, closing_quotation_mark, is_wide, join_lines


# A numbered, bulleted, or lettered list item's marker, with the space after it.
LIST_MARKER = re.compile(r'(?:[0-9]+[.)]|[-*+]|[a-zA-Z][.)])\s+')

# Any character Unicode marks as ending a sentence, such as a period or a full-width stop.
_SENTENCE_END = regex.compile(r'\p{Sentence_Terminal}')
# How far past a period an abbreviation looks for the word after it, so splitting never copies the rest of the text.
_LOOKAHEAD = 33
# A colon ends a lead-in as a period ends a sentence, so the line after either opens something new.
# It matches a line's compatibility form, where a full-width colon reads as a colon.
_ENDS_A_SENTENCE = regex.compile(r'[\p{Sentence_Terminal}:]["\'\p{Pe}\p{Pf}]*\s*$')
_TRAILING_WORD = re.compile(r'([A-Za-z][A-Za-z.]*)$')
_URL = re.compile(r'\b(?:https?://|www\.)\S+')
# A span opened by two backticks, as reStructuredText writes code, closes on two.
_CODE_RUN = re.compile(r'(`+).+?\1')

# Markup a rule reading prose steps over, such as code, a URL, a link target, or a heading's {#id} block.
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
_PROTECTED_OR_QUOTATION_MARK = regex.compile(f'{_PROTECTED.pattern}|(?P<quotation_mark>{QUOTATION_MARK.pattern})')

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
        inside_code = False
        tag_lines = self.tag_line_indexes()

        def flush(next_kind: SegmentKind) -> None:
            nonlocal current_lines, segment_kind
            if current_lines and next_kind is not segment_kind:
                segments.append(Segment(tuple(current_lines), segment_kind))
                current_lines = []
            segment_kind = next_kind

        lines = self.physical_lines
        for index, (previous_line, line) in enumerate(zip(('', *lines), lines, strict=False)):
            stripped_line = line.strip()
            if index in tag_lines:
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

    def tag_line_indexes(self) -> frozenset[int]:
        """The lines of the tag section, which runs from the first tag to the end of the text."""
        lines = self.physical_lines
        first = next((index for index, line in enumerate(lines) if self.markup.opens_tag_section(line)), len(lines))
        return frozenset(range(first, len(lines)))

    def code_line_indexes(self) -> frozenset[int]:
        """The lines that hold code rather than prose, such as a fenced block with its fences or an @example body.

        A line indented past the margin is code too.
        In a tag section an entry sits indented under its tag, so there a block is code only when it is set apart,
        indented past its entry after a blank line or a line ending in a double colon.
        """
        indexes: set[int] = set()
        tag_lines = self.tag_line_indexes()
        inside_fence = False
        inside_example = False
        inside_block = False
        tag_indent = 0
        entry_indent: int | None = None
        sets_apart = False
        for index, line in enumerate(self.physical_lines):
            if self.markup.opens_tag_section(line):
                inside_example = self.markup.opens_example(line)
                tag_indent, entry_indent, inside_block, sets_apart = _indent(line), None, False, False
                continue
            if _FENCE.match(line):
                inside_fence = not inside_fence
                indexes.add(index)
                continue
            if not line.strip():
                sets_apart = True
                continue
            if index in tag_lines:
                # An entry's first line sets where its text sits, unless a blank line sets it apart from the tag.
                if entry_indent is None and not sets_apart:
                    entry_indent = _indent(line)
                margin = tag_indent if entry_indent is None else entry_indent
                inside_block = _indent(line) > margin and (inside_block or sets_apart)
                laid_out_by_hand = inside_block
            else:
                laid_out_by_hand = self._is_indented(line)
            sets_apart = line.rstrip().endswith('::')
            if inside_example or inside_fence or laid_out_by_hand or self.markup.is_code(line):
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
        """The sentences of each prose segment, and of each list item where list_items is set.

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
            # A full-width terminal inside a quotation ends no sentence around it.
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
        # A terminal before a digit marks a decimal, as in 3.12.
        if offset + 1 < len(text) and text[offset + 1].isdigit():
            return False
        # A full-width terminal needs no space after it, but one standing apart, as a named mark, ends none.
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
        if closing := closing_bracket(character):
            open_brackets.append((closing, offset))
        elif open_brackets and character == open_brackets[-1][0]:
            spans.append((open_brackets.pop()[1], offset + 1))
    return tuple(spans)


def protected_spans(text: str) -> tuple[tuple[int, int], ...]:
    """The offsets of what a rule reading prose steps over, such as code, a URL, a link target, or a quotation."""
    return tuple(span for span, _ in _protected_scan(text))


def quotation_spans(text: str) -> tuple[tuple[int, int], ...]:
    """The offsets each quotation covers, from its opening mark to its closing one.

    A closing mark between two letters is an apostrophe, as one in a word is, so it closes nothing.
    """
    return tuple(span for span, is_quotation in _protected_scan(text) if is_quotation)


def is_protected(offset: int, spans: tuple[tuple[int, int], ...]) -> bool:
    """Whether an offset falls inside any of the spans."""
    return any(start <= offset < end for start, end in spans)


# Markup and quotations share one scan, so whichever starts first holds the text.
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
    closing = closing_quotation_mark(text[opening])
    if not closing:
        return None
    index = text.find(closing, opening + 1)
    while index != -1 and _writes_an_apostrophe(text, index):
        index = text.find(closing, index + 1)
    return None if index == -1 else index


# A narrow closing mark between two letters is an apostrophe, while a full-width one still closes.
def _writes_an_apostrophe(text: str, offset: int) -> bool:
    return (
        not is_wide(text[offset])
        and 0 < offset < len(text) - 1
        and text[offset - 1].isalpha()
        and text[offset + 1].isalpha()
    )


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(' \t'))
