import bisect
import dataclasses
import re
import typing

from .markdown import MarkdownBlock, MarkdownContent


# The delimiters of emphasis, strikethrough, and code, an underscore only where it opens or closes a word.
_MARKUP = re.compile(r'[*`~]|(?<!\w)_+|_+(?!\w)')


@dataclasses.dataclass(frozen=True, slots=True)
class TemplateSection:
    """A section a template lists, by its heading's title, with the subsections it lists in order.

    A section that lists no subsections leaves its own free.
    """

    title: str
    optional: bool = False
    # What the author is to write in the section, which a finding on a missing section passes on.
    hint: str = ''
    # The kinds of block the section holds before its first subsection, in any order.
    content: frozenset[MarkdownContent] = frozenset()
    # Whether the section opens with a sentence, as missing-lead-sentence asks, or may open straight into a block.
    lead: bool = True
    sections: tuple['TemplateSection', ...] = ()
    # Whether the subsections it lists are the only ones it may hold, or others may sit among them.
    strict: bool = True

    def __post_init__(self) -> None:
        _check_titles_differ(self.sections)

    def is_titled(self, title: str) -> bool:
        return _title_key(title) == _title_key(self.title)


@dataclasses.dataclass(frozen=True, slots=True)
class MarkdownTemplate:
    """The sections a kind of Markdown document holds, under the level 1 heading that titles it.

    Its sections sit at level 2, and each one's subsections a level below it.
    A template that lists no sections leaves a document's sections free.
    """

    name: str
    sections: tuple[TemplateSection, ...]
    # Whether the sections it lists are the only ones a document may hold, or others may sit among them.
    strict: bool = True

    def __post_init__(self) -> None:
        _check_titles_differ(self.sections)

    def outline(self, units: typing.Iterable[MarkdownBlock]) -> 'TemplateOutline':
        """How the headings of a document stand against the template, read in order."""
        headings = tuple(unit for unit in units if unit.is_heading and not unit.quoted and not unit.list_depth)
        outline = TemplateOutline(anchor=next(iter(headings), None))
        if self.sections:
            _compare(self.sections, self.strict, _section_tree(headings), None, outline)
        return outline


@dataclasses.dataclass(slots=True)
class TemplateOutline:
    """A document's headings matched to the sections of its template."""

    # Where a finding on the document as a whole sits, its first heading if it has one.
    anchor: MarkdownBlock | None
    matched: list[tuple[MarkdownBlock, TemplateSection]] = dataclasses.field(default_factory=list)
    # Each section the document leaves out, with the heading of the section that lists it.
    missing: list[tuple[TemplateSection, MarkdownBlock | None]] = dataclasses.field(default_factory=list)
    # Each heading of a section the template does not list where it stands, where it lists the only ones allowed.
    unexpected: list[MarkdownBlock] = dataclasses.field(default_factory=list)
    # Each heading of a section the document already holds.
    repeated: list[MarkdownBlock] = dataclasses.field(default_factory=list)
    # Each heading out of the template's order, with where it belongs.
    out_of_order: list['MisplacedSection'] = dataclasses.field(default_factory=list)

    def section_for(self, heading: MarkdownBlock) -> TemplateSection | None:
        return next((section for matched, section in self.matched if matched is heading), None)


@dataclasses.dataclass(frozen=True, slots=True)
class MisplacedSection:
    """A heading out of the template's order, which belongs just after or just before the section named."""

    heading: MarkdownBlock
    neighbor: TemplateSection
    after: bool


@dataclasses.dataclass(slots=True)
class _HeadingNode:
    heading: MarkdownBlock
    children: list['_HeadingNode'] = dataclasses.field(default_factory=list)


# A heading nests under the nearest one before it at a lower level, and the first level 1 heading titles the document.
# A later level 1 heading opens a section of its own, which the template has to list.
def _section_tree(headings: tuple[MarkdownBlock, ...]) -> list[_HeadingNode]:
    roots: list[_HeadingNode] = []
    stack: list[_HeadingNode] = []
    title = next((heading for heading in headings if heading.level == 1), None)
    for heading in headings:
        if heading is title:
            continue
        while stack and stack[-1].heading.level >= heading.level:
            stack.pop()
        node = _HeadingNode(heading)
        (stack[-1].children if stack else roots).append(node)
        stack.append(node)
    return roots


def _compare(
    sections: tuple[TemplateSection, ...],
    strict: bool,
    nodes: list[_HeadingNode],
    parent: MarkdownBlock | None,
    outline: TemplateOutline,
) -> None:
    found: set[int] = set()
    placed: list[tuple[MarkdownBlock, int]] = []
    for node in nodes:
        index = next((index for index, section in enumerate(sections) if section.is_titled(node.heading.text)), None)
        if index is None:
            if strict:
                outline.unexpected.append(node.heading)
            continue
        if index in found:
            outline.repeated.append(node.heading)
            continue
        found.add(index)
        section = sections[index]
        outline.matched.append((node.heading, section))
        placed.append((node.heading, index))
        if section.sections:
            _compare(section.sections, section.strict, node.children, node.heading, outline)
    outline.missing.extend(
        (section, parent) for index, section in enumerate(sections) if index not in found and not section.optional
    )
    outline.out_of_order.extend(_misplaced(sections, placed))


# The sections in the longest run that keeps the template's order stay put, so a finding names only those to move.
# Each one to move goes after the nearest section of that run the template lists above it, or else before the first.
def _misplaced(
    sections: tuple[TemplateSection, ...], placed: list[tuple[MarkdownBlock, int]]
) -> list[MisplacedSection]:
    in_order = _longest_increasing([index for _, index in placed])
    misplaced: list[MisplacedSection] = []
    for heading, index in placed:
        if index in in_order:
            continue
        above = [kept for kept in in_order if kept < index]
        if above:
            misplaced.append(MisplacedSection(heading, sections[max(above)], after=True))
        else:
            misplaced.append(MisplacedSection(heading, sections[min(in_order)], after=False))
    return misplaced


def _longest_increasing(values: list[int]) -> set[int]:
    tails: list[int] = []
    previous: list[int | None] = []
    for position, value in enumerate(values):
        slot = bisect.bisect_left([values[tail] for tail in tails], value)
        previous.append(tails[slot - 1] if slot else None)
        if slot == len(tails):
            tails.append(position)
        else:
            tails[slot] = position
    kept: set[int] = set()
    position = tails[-1] if tails else None
    while position is not None:
        kept.add(values[position])
        position = previous[position]
    return kept


def _check_titles_differ(sections: tuple[TemplateSection, ...]) -> None:
    seen: set[str] = set()
    for section in sections:
        if _title_key(section.title) in seen:
            raise ValueError(f'{section.title} is listed twice among the same sections')
        seen.add(_title_key(section.title))


# Titles match whatever their case, spacing, and emphasis or code markup, which heading rules look after.
def _title_key(title: str) -> str:
    plain = _MARKUP.sub('', title)
    return ' '.join(plain.split()).casefold()
