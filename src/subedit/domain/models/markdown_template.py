import bisect
import dataclasses
import re

from .markdown import MarkdownBlock, MarkdownContent, document_title


# A template's sections sit at level 1, or at level 2 under the level 1 heading that titles the document.
TEMPLATE_LEVELS = (1, 2)
DEFAULT_TEMPLATE_LEVEL = 2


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
    """The sections a kind of Markdown document holds, at the heading level it sets.

    At level 2 the sections sit under the level 1 heading that titles the document, which it must hold.
    At level 1 they are the document's top headings, and it needs no title. Each one's subsections sit a level below it.
    A template that lists no sections leaves a document's sections free.
    """

    name: str
    sections: tuple[TemplateSection, ...]
    # Whether the sections it lists are the only ones a document may hold, or others may sit among them.
    strict: bool = True
    level: int = DEFAULT_TEMPLATE_LEVEL

    def __post_init__(self) -> None:
        if self.level not in TEMPLATE_LEVELS:
            raise ValueError(f'A template sets its sections at level {" or ".join(map(str, TEMPLATE_LEVELS))}')
        _check_titles_differ(self.sections)

    def outline(self, units: tuple[MarkdownBlock, ...]) -> 'TemplateOutline':
        """How the headings of a document stand against the template, read in order."""
        headings = tuple(unit for unit in units if unit.is_heading and not unit.quoted and not unit.list_depth)
        title = document_title(headings) if self.level > 1 else None
        opening = TemplateOutline(
            anchor=next(iter(headings), None), title=title, untitled=self.level > 1 and title is None
        )
        if not self.sections:
            return opening
        tree = _section_tree(headings, title)
        return opening.joined(_compare(self.sections, self.strict, tree, None, self.level))


@dataclasses.dataclass(frozen=True, slots=True)
class TemplateOutline:
    """A document's headings matched to the sections of its template."""

    # Where a finding on the document as a whole sits, its first heading if it has one.
    anchor: MarkdownBlock | None = None
    # The heading that titles the document, which a template at level 1 has none of.
    title: MarkdownBlock | None = None
    # Whether the document lacks the title its template's level asks for.
    untitled: bool = False
    matched: tuple[tuple[MarkdownBlock, TemplateSection], ...] = ()
    # Each section the document leaves out, with the heading of the section that lists it.
    missing: tuple[tuple[TemplateSection, MarkdownBlock | None], ...] = ()
    # Each heading of a section the template does not list where it stands, where it lists the only ones allowed.
    unexpected: tuple[MarkdownBlock, ...] = ()
    # Each heading of a section the document already holds.
    repeated: tuple[MarkdownBlock, ...] = ()
    # Each heading out of the template's order, with where it belongs.
    out_of_order: tuple['MisplacedSection', ...] = ()
    # Each heading of a section at another level than the template sets for it.
    misleveled: tuple['MisleveledSection', ...] = ()

    def section_for(self, heading: MarkdownBlock) -> TemplateSection | None:
        return next((section for matched, section in self.matched if matched is heading), None)

    def joined(self, other: 'TemplateOutline') -> 'TemplateOutline':
        """Both outlines in one, as a section's own findings and those of its subsections come together."""
        return TemplateOutline(
            anchor=self.anchor or other.anchor,
            title=self.title or other.title,
            untitled=self.untitled or other.untitled,
            matched=self.matched + other.matched,
            missing=self.missing + other.missing,
            unexpected=self.unexpected + other.unexpected,
            repeated=self.repeated + other.repeated,
            out_of_order=self.out_of_order + other.out_of_order,
            misleveled=self.misleveled + other.misleveled,
        )


@dataclasses.dataclass(frozen=True, slots=True)
class MisplacedSection:
    """A heading out of the template's order, which belongs just after or just before the section named."""

    heading: MarkdownBlock
    neighbor: TemplateSection
    after: bool


@dataclasses.dataclass(frozen=True, slots=True)
class MisleveledSection:
    """A heading that matches a section's title at another level than the template sets for that section."""

    heading: MarkdownBlock
    level: int


@dataclasses.dataclass(slots=True)
class _HeadingNode:
    heading: MarkdownBlock
    children: list['_HeadingNode'] = dataclasses.field(default_factory=list)


# A heading nests under the nearest one before it at a lower level, and the title sits apart from them all.
# A heading before or beside the title opens a section of its own, which the template has to list.
def _section_tree(headings: tuple[MarkdownBlock, ...], title: MarkdownBlock | None) -> list[_HeadingNode]:
    roots: list[_HeadingNode] = []
    stack: list[_HeadingNode] = []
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
    level: int,
) -> TemplateOutline:
    found: set[int] = set()
    placed: list[tuple[MarkdownBlock, int]] = []
    matched: list[tuple[MarkdownBlock, TemplateSection]] = []
    unexpected: list[MarkdownBlock] = []
    repeated: list[MarkdownBlock] = []
    misleveled: list[MisleveledSection] = []
    subsections = TemplateOutline()
    for node in nodes:
        index = next((index for index, section in enumerate(sections) if section.is_titled(node.heading.text)), None)
        if index is None:
            if strict:
                unexpected.append(node.heading)
            continue
        if index in found:
            repeated.append(node.heading)
            continue
        found.add(index)
        section = sections[index]
        placed.append((node.heading, index))
        matched.append((node.heading, section))
        if node.heading.level != level:
            misleveled.append(MisleveledSection(node.heading, level))
        if section.sections:
            subsections = subsections.joined(
                _compare(section.sections, section.strict, node.children, node.heading, level + 1)
            )
    missing = tuple(
        (section, parent) for index, section in enumerate(sections) if index not in found and not section.optional
    )
    own = TemplateOutline(
        matched=tuple(matched),
        missing=missing,
        unexpected=tuple(unexpected),
        repeated=tuple(repeated),
        out_of_order=tuple(_misplaced(sections, placed)),
        misleveled=tuple(misleveled),
    )
    return own.joined(subsections)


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
