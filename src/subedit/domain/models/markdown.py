import dataclasses
import enum
import itertools
import re
import typing

from .characters import line_joiner
from .position import SourceRange
from .prose import Prose
from .prose_unit import ProseLine, ProseUnit
from .text import TextEdit


# Two trailing spaces, a backslash, or a <br> tag ask for a line break, so the author meant it.
_HARD_BREAK = re.compile(r'( {2,}|\\|<br\s*/?>)$', re.IGNORECASE)


class MarkdownBlockKind(enum.Enum):
    HEADING = 'heading'
    PARAGRAPH = 'paragraph'
    TABLE_HEADER = 'table header'


class MarkdownContent(enum.Enum):
    """A kind of block a section holds, as a template asks for one."""

    PARAGRAPH = 'paragraph'
    LIST = 'list'
    TABLE = 'table'
    CODE = 'code'
    QUOTE = 'quote'
    IMAGE = 'image'

    @property
    def described(self) -> str:
        """The kind as a message names one, such as a code block."""
        match self:
            case MarkdownContent.PARAGRAPH:
                return 'a paragraph'
            case MarkdownContent.LIST:
                return 'a list'
            case MarkdownContent.TABLE:
                return 'a table'
            case MarkdownContent.CODE:
                return 'a code block'
            case MarkdownContent.QUOTE:
                return 'a quote'
            case MarkdownContent.IMAGE:
                return 'an image'


@dataclasses.dataclass(frozen=True, slots=True)
class SectionBlock:
    """A block a heading's section holds, by what it counts as and where it opens.

    A paragraph of words around an image counts as both a paragraph and an image.
    """

    kinds: tuple[MarkdownContent, ...]
    # A finding on the block sits here, so an edit further down the block does not answer for how it opens.
    first_line: SourceRange

    @property
    def is_prose(self) -> bool:
        return MarkdownContent.PARAGRAPH in self.kinds


@dataclasses.dataclass(frozen=True, slots=True)
class MarkdownLine:
    """One source line of a block, its text apart from the indent or quote marker that carries it inside a container."""

    range: SourceRange
    text: str
    prefix: str = ''

    @property
    def ends_in_hard_break(self) -> bool:
        return _HARD_BREAK.search(self.text) is not None


@dataclasses.dataclass(frozen=True, slots=True)
class MarkdownBlock(ProseUnit):
    """A heading, paragraph, or table header cell of a Markdown document, ranging over its text from first to last."""

    range: SourceRange
    kind: MarkdownBlockKind
    lines: tuple[MarkdownLine, ...]
    level: int = 0
    list_depth: int = 0
    # The paragraph is the first in its list item, so its first line carries the item's marker.
    opens_item: bool = False
    quoted: bool = False
    # What a heading's section holds before its first subsection, in order.
    section_content: tuple[SectionBlock, ...] = ()

    def __post_init__(self) -> None:
        if not self.lines:
            raise ValueError('A Markdown block needs at least one line')
        if self.lines[0].prefix:
            raise ValueError('A block starts at its text, so its first line carries no prefix')

    @property
    def text(self) -> str:
        return self.lines[0].text + ''.join('\n' + line.prefix + line.text for line in self.lines[1:])

    def prose(self) -> Prose:
        return Prose(self.joined())

    def prose_lines(self) -> tuple[ProseLine, ...]:
        last = len(self.lines) - 1
        return tuple(
            ProseLine(
                range=line.range,
                text=line.text,
                opens_item=self.opens_item and index == 0,
                ends_paragraph=index == last,
                opens_paragraph=index == 0,
            )
            for index, line in enumerate(self.lines)
        )

    def editable_ranges(self) -> tuple[SourceRange, ...]:
        return tuple(line.range for line in self.lines)

    @property
    def renders_markup(self) -> bool:
        return True

    @property
    def is_heading(self) -> bool:
        return self.kind is MarkdownBlockKind.HEADING

    @property
    def is_quoted(self) -> bool:
        return self.quoted

    @property
    def opens_without_lead(self) -> bool:
        """Whether the heading's section opens straight into a block such as a list, with no sentence to frame it."""
        return bool(self.section_content) and not self.section_content[0].is_prose

    @property
    def is_fragment(self) -> bool:
        return self.kind is MarkdownBlockKind.TABLE_HEADER

    def code_ranges(self) -> tuple[SourceRange, ...]:
        return ()

    @property
    def soft_break_count(self) -> int:
        return sum(1 for line in self.lines[:-1] if not line.ends_in_hard_break)

    def joined(self) -> str:
        """The block with every soft line break closed up, so a paragraph reads as the one line it renders as."""
        joined = self.lines[0].text
        for previous, line in itertools.pairwise(self.lines):
            if previous.ends_in_hard_break:
                joined += '\n' + line.prefix + line.text
                continue
            head, tail = joined.rstrip(), line.text.lstrip()
            joined = head + line_joiner(head[-1:], tail[:1]) + tail
        return joined

    def as_edit(self, new_text: str) -> TextEdit:
        return TextEdit(self.range, new_text)


def document_title(units: typing.Iterable[MarkdownBlock]) -> MarkdownBlock | None:
    """The heading that titles a document, its first level 1 heading outside a list or a quote."""
    return next(
        (unit for unit in units if unit.is_heading and unit.level == 1 and not unit.quoted and not unit.list_depth),
        None,
    )
