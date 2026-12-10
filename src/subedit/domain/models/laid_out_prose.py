import abc
import dataclasses
import typing

from .characters import join_lines, text_width
from .line_layout import LineLayout, PrefixedLine
from .position import SourceRange
from .prose import LIST_MARKER, Prose, ProseMarkup, Sentence
from .prose_unit import ProseLine, ProseUnit
from .reflow import (
    BreakPolicy,
    break_cost,
    fits,
    is_legal,
    keeps_given,
    occupied_lines,
    pack_sentences,
    reflow_sentence,
    strands_stub,
)
from .text import TextEdit


class LaidOutProse(ProseUnit, abc.ABC):
    """Prose set on lines of a width, which reflow lays out sentence by sentence.

    A subclass is a frozen dataclass holding these fields, and says when its text must keep the layout it has.
    """

    __slots__ = ()

    range: SourceRange
    lines: tuple[PrefixedLine, ...]
    layout: LineLayout
    markup: ProseMarkup

    @property
    def stays_on_its_line(self) -> bool:
        """Whether the text shares its line with something else, such as code, so it never breaks."""
        return False

    def keeps_its_layout(self, width: int) -> bool:
        """Whether reflow leaves the text as written, which it does for text that stays on its line."""
        return self.stays_on_its_line

    @property
    def statistics_category(self) -> str:
        """The group a corpus measure counts this unit's lines under, so each kind can get a limit of its own."""
        return 'all'

    @property
    def line_count(self) -> int:
        return len(self.lines)

    @property
    def longest_line(self) -> int:
        return max(line.physical_width for line in self.lines)

    @property
    def has_summary_line(self) -> bool:
        """Whether the first sentence is a one-line summary, as the style guide the layout follows asks."""
        return self.layout.summary_convention is not None

    def prose(self) -> Prose:
        filled_lines = [line for line in self.lines if line.text.strip()]
        base = min((len(line.indent) for line in filled_lines), default=0)
        rendered_lines = [
            ' ' * max(0, len(line.indent) - base) + line.text.rstrip() if line.text.strip() else ''
            for line in self.lines
        ]
        return Prose('\n'.join(rendered_lines), self.markup)

    def prose_lines(self) -> tuple[ProseLine, ...]:
        """The lines of prose, without code, a fence, or a tag section, each with its list marker set apart."""
        # A tag section holds entries rather than prose to lay out, though an outside checker still reads them.
        skipped = self._unread_line_indexes() | self.prose().tag_line_indexes()
        prose_lines: list[ProseLine] = []
        for index, line in enumerate(self.lines):
            if index in skipped:
                continue
            marker = LIST_MARKER.match(line.text)
            marker_length = marker.end() if marker else 0
            text = line.text[marker_length:]
            start = _text_range(line).start + len(line.text[:marker_length].encode('utf-8'))
            following = index + 1
            prose_lines.append(
                ProseLine(
                    range=SourceRange(start, start + len(text.encode('utf-8'))),
                    text=text,
                    opens_item=marker is not None,
                    ends_paragraph=following >= len(self.lines)
                    or following in skipped
                    or LIST_MARKER.match(self.lines[following].text) is not None,
                    opens_paragraph=index == 0 or index - 1 in skipped,
                )
            )
        return tuple(prose_lines)

    def editable_ranges(self) -> tuple[SourceRange, ...]:
        """The text of each line that holds no code, without its indent, delimiter, or what closes it.

        Text that shares its line with code, such as a trailing comment, is editable too, since its range ends at it.
        """
        unread = self._unread_line_indexes()
        return tuple(_text_range(line) for index, line in enumerate(self.lines) if index not in unread)

    def code_ranges(self) -> tuple[SourceRange, ...]:
        """Where the lines holding code sit, which a prose checker has no business reading."""
        return tuple(self.lines[index].range for index in sorted(self.prose().code_line_indexes()))

    # The lines no checker reads as prose, code with its fences and blank lines, which the editable text leaves out too.
    def _unread_line_indexes(self) -> frozenset[int]:
        blank = frozenset(index for index, line in enumerate(self.lines) if not line.text.strip())
        return self.prose().code_line_indexes() | blank

    def reflow(self, width: int, policy: BreakPolicy = BreakPolicy()) -> typing.Self:
        if self.keeps_its_layout(width):
            return self
        texts = self._reflow_into_texts(width, policy)
        # Text that ends up on one line closes there too, so the closing quotes need room beside it.
        closing_width = text_width(self.closing())
        if len(texts) == 1 and text_width(texts[0]) > self.text_budget(width, first_line=True) - closing_width:
            texts = self._reflow_into_texts(width, policy, closing_width)
        if not texts:
            return self
        # Every unit is a frozen dataclass, which the type checker cannot see through an abstract base.
        rebuilt: typing.Self = dataclasses.replace(
            typing.cast(typing.Any, self), lines=self.layout.rebuild(self.lines, texts, width)
        )
        # A sentence with no legal break may come out longer than the author wrapped it,
        # and a fix that pushes a line past the width trades one finding for another.
        if rebuilt.longest_line > max(width, self.longest_line):
            return self
        return rebuilt

    def broken_sentences(self, width: int, policy: BreakPolicy) -> tuple[str, ...]:
        """The sentences whose layout, once reflowed, runs over more than one line."""
        return tuple(sentence for sentence, _ in self._broken_layouts(width, policy))

    def sentences_splitting_a_list(self, width: int, policy: BreakPolicy) -> tuple[str, ...]:
        """The sentences whose layout, once reflowed, breaks beside an item of a list."""
        if policy.list_item_words is None:
            return ()
        item_words = policy.list_item_words
        return tuple(
            sentence for sentence, lines in self._broken_layouts(width, policy) if break_cost(lines, item_words)
        )

    def text_budget(self, width: int, *, first_line: bool) -> int:
        """The columns of text a line holds, which on the opening line also cede what opens the text."""
        return self.layout.text_budget(self.lines, width, first_line=first_line)

    def _broken_layouts(self, width: int, policy: BreakPolicy) -> tuple[tuple[str, tuple[str, ...]], ...]:
        broken: list[tuple[str, tuple[str, ...]]] = []
        self._reflow_into_texts(width, policy, broken=broken)
        return tuple(broken)

    # Text takes as few lines as fit, so sentences that each fit a line share lines, and a longer one breaks at commas.
    # The author's layout stays when it is legal and takes no more lines.
    # A sentence whose new layout would strand a stub or still overflow keeps the layout its author gave it.
    # A summary never breaks or shares where the text's style guide keeps it to one line.
    def _reflow_into_texts(
        self,
        width: int,
        policy: BreakPolicy,
        reserve: int = 0,
        broken: list[tuple[str, tuple[str, ...]]] | None = None,
    ) -> tuple[str, ...]:
        body_budget = self.text_budget(width, first_line=False)
        out: list[str] = []

        def opening_budget() -> int:
            return self.text_budget(width, first_line=not out) - (reserve if not out else 0)

        for paragraph_index, (paragraph, is_literal, follows_blank) in enumerate(self._split_into_paragraphs()):
            if out and (follows_blank or self.layout.parts_every_paragraph):
                out.append('')
            if is_literal:
                out.extend(paragraph)
                continue
            lines = tuple(line.strip() for line in paragraph if line.strip())
            sentences = Prose(join_lines(lines)).sentences(policy.abbreviations)
            sharing: list[Sentence] = []
            for sentence_index, sentence in enumerate(sentences):
                # The summary shares no line, so nothing waits to be packed when the line after it is left blank.
                if sentence_index == 1 and paragraph_index == 0 and self.has_summary_line:
                    out.append('')
                is_summary = self.has_summary_line and paragraph_index == 0 and sentence_index == 0
                first_budget = opening_budget() if not sharing else body_budget
                if is_summary:
                    best_lines: tuple[str, ...] = (sentence.text,)
                else:
                    best_lines = reflow_sentence(sentence.text, body_budget, policy, first_width=first_budget)
                given_lines = occupied_lines(lines, sentence)
                if not is_summary and len(best_lines) == 1 and (sentence.is_terminated or not given_lines):
                    sharing.append(sentence)
                    continue
                out.extend(pack_sentences(lines, tuple(sharing), (opening_budget(), body_budget)))
                sharing.clear()
                first_budget = opening_budget()
                budgets = (first_budget, body_budget)
                if given_lines and _reads_as_notes(sentence, given_lines, budgets):
                    out.extend(given_lines)
                    continue
                if given_lines and keeps_given(given_lines, best_lines, budgets, policy.stub_floor):
                    laid_out = given_lines
                elif is_legal(best_lines, budgets, policy.stub_floor):
                    laid_out = best_lines
                elif given_lines:
                    laid_out = given_lines
                elif strands_stub(best_lines, policy.stub_floor):
                    return ()
                else:
                    laid_out = best_lines
                if broken is not None and len(laid_out) > 1:
                    broken.append((sentence.text, laid_out))
                out.extend(laid_out)
            out.extend(pack_sentences(lines, tuple(sharing), (opening_budget(), body_budget)))
        return tuple(out)

    def _split_into_paragraphs(self) -> tuple[tuple[tuple[str, ...], bool, bool], ...]:
        """Each paragraph's lines, whether they are literal, and whether a blank line comes before them."""
        paragraphs: list[tuple[tuple[str, ...], bool, bool]] = []
        follows_blank = False
        for segment in self.prose().segments():
            current_lines: list[str] = []
            for line in segment.lines:
                if line.strip():
                    current_lines.append(line)
                    continue
                if current_lines:
                    paragraphs.append((tuple(current_lines), segment.is_literal, follows_blank))
                    current_lines = []
                follows_blank = True
            if not current_lines:
                continue
            # Hand-laid lines with no blank between them stay one paragraph.
            if paragraphs and segment.is_literal and paragraphs[-1][1] and not follows_blank:
                paragraphs[-1] = (paragraphs[-1][0] + tuple(current_lines), True, paragraphs[-1][2])
            else:
                paragraphs.append((tuple(current_lines), segment.is_literal, follows_blank))
            follows_blank = False
        return tuple(paragraphs)

    def closing(self) -> str:
        """What closes the text on its last line, which that line must leave room for."""
        return self.layout.closing(self.lines)

    def render(self) -> str:
        return '\n'.join(line.render() for line in self.lines)

    def as_edit(self) -> TextEdit:
        return TextEdit(self.range, self.render())


# Where a line's text sits, past its indent and delimiter, up to what closes it.
def _text_range(line: PrefixedLine) -> SourceRange:
    start = line.range.start + len((line.indent + line.delimiter).encode('utf-8'))
    return SourceRange(start, start + len(line.text.encode('utf-8')))


# Lines that never end a sentence read as terse notes, one a line, so they stay as written while they fit.
def _reads_as_notes(sentence: Sentence, given_lines: tuple[str, ...], budgets: tuple[int, int]) -> bool:
    return not sentence.is_terminated and len(given_lines) > 1 and fits(given_lines, budgets)
