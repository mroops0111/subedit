import dataclasses
import typing

from .markdown import MarkdownBlock, MarkdownContent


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
    # Each heading that comes after a section the template lists below it, with that section.
    out_of_order: list[tuple[MarkdownBlock, TemplateSection]] = dataclasses.field(default_factory=list)

    def section_for(self, heading: MarkdownBlock) -> TemplateSection | None:
        return next((section for matched, section in self.matched if matched is heading), None)


@dataclasses.dataclass(slots=True)
class _HeadingNode:
    heading: MarkdownBlock
    children: list['_HeadingNode'] = dataclasses.field(default_factory=list)


# A heading nests under the nearest one before it at a lower level, and a level 1 heading titles the document.
def _section_tree(headings: tuple[MarkdownBlock, ...]) -> list[_HeadingNode]:
    roots: list[_HeadingNode] = []
    stack: list[_HeadingNode] = []
    for heading in headings:
        if heading.level <= 1:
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
    latest = -1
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
        if index < latest:
            outline.out_of_order.append((node.heading, sections[latest]))
        latest = max(latest, index)
        if section.sections:
            _compare(section.sections, section.strict, node.children, node.heading, outline)
    outline.missing.extend(
        (section, parent) for index, section in enumerate(sections) if index not in found and not section.optional
    )


def _check_titles_differ(sections: tuple[TemplateSection, ...]) -> None:
    seen: set[str] = set()
    for section in sections:
        if _title_key(section.title) in seen:
            raise ValueError(f'{section.title} is listed twice among the same sections')
        seen.add(_title_key(section.title))


# Titles match whatever their case and spacing, which heading rules look after.
def _title_key(title: str) -> str:
    return ' '.join(title.split()).casefold()
