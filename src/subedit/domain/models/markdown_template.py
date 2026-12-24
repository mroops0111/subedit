import bisect
import dataclasses
import itertools
import re
import typing

from .front_matter import front_matter_title
from .markdown import MarkdownBlock, MarkdownContent, document_title


DEFAULT_TEMPLATE_LEVEL = 2

# A template's sections sit at level 1, or at level 2 under the title of the document.
_TEMPLATE_LEVELS = (1, 2)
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

    At level 2 the sections sit under the document's title, a level 1 heading or the one its front matter sets.
    At level 1 they are the document's top headings, and it needs no title. Each one's subsections sit a level below it.
    A template that lists no sections leaves a document's sections free.
    """

    name: str
    sections: tuple[TemplateSection, ...]
    # Whether the sections it lists are the only ones a document may hold, or others may sit among them.
    strict: bool = True
    level: int = DEFAULT_TEMPLATE_LEVEL

    def __post_init__(self) -> None:
        if self.level not in _TEMPLATE_LEVELS:
            raise ValueError(f'A template sets its sections at level {" or ".join(map(str, _TEMPLATE_LEVELS))}')
        _check_titles_differ(self.sections)

    @property
    def needs_title(self) -> bool:
        return self.level > 1

    def outline(self, units: tuple[MarkdownBlock, ...], text: str) -> 'TemplateOutline':
        """How the headings of a document stand against the template, read in order, with the document's own text."""
        headings = tuple(unit for unit in units if unit.is_heading and not unit.quoted and not unit.list_depth)
        title = self._title_among(headings)
        opening = TemplateOutline(
            anchor=next(iter(headings), None), title=title, front_matter_title=front_matter_title(text)
        )
        if not self.sections:
            return opening
        tree = _section_tree(headings, title)
        _gather_strays(self.sections, self.strict, tree, [])
        return opening.joined(_compare(self.sections, self.strict, tree, None, self.level))

    # A level 1 heading that alone names a section the document must hold is that section at the wrong level.
    def _title_among(self, headings: tuple[MarkdownBlock, ...]) -> MarkdownBlock | None:
        title = document_title(headings) if self.needs_title else None
        if title is None:
            return None
        section = _section_titled(self.sections, title.text)
        if section is None or section.optional:
            return title
        return title if any(section.is_titled(other.text) for other in headings if other is not title) else None


@dataclasses.dataclass(frozen=True, slots=True)
class TemplateOutline:
    """A document's headings matched to the sections of its template."""

    # Where a finding on the document as a whole sits, its first heading if it has one.
    anchor: MarkdownBlock | None = None
    # The heading that titles the document, which a template at level 1 has none of.
    title: MarkdownBlock | None = None
    front_matter_title: str = ''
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

    @property
    def is_titled(self) -> bool:
        return self.title is not None or bool(self.front_matter_title)

    def section_for(self, heading: MarkdownBlock) -> TemplateSection | None:
        return next((section for matched, section in self.matched if matched is heading), None)

    def joined(self, other: 'TemplateOutline') -> 'TemplateOutline':
        """Both outlines in one, as a section's own findings and those of its subsections come together."""
        return TemplateOutline(
            anchor=self.anchor or other.anchor,
            title=self.title or other.title,
            front_matter_title=self.front_matter_title or other.front_matter_title,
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


# A node is told from another by identity, since two headings may read alike.
@dataclasses.dataclass(slots=True, eq=False)
class _HeadingNode:
    heading: MarkdownBlock
    # The list the node sits in, its parent's children or the document's top headings.
    siblings: list['_HeadingNode']
    children: list['_HeadingNode'] = dataclasses.field(default_factory=list)

    def move_to(self, siblings: list['_HeadingNode']) -> None:
        self.siblings.remove(self)
        self.siblings = siblings
        siblings.append(self)
        siblings.sort(key=lambda node: node.heading.range.start)


@dataclasses.dataclass(frozen=True, slots=True)
class _Unlisted:
    """A heading no section stands for where it sits, and whether the template leaves it free to sit there."""

    node: _HeadingNode
    siblings: list[_HeadingNode]
    free: bool

    @property
    def is_still_there(self) -> bool:
        return self.node.siblings is self.siblings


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
        siblings = stack[-1].children if stack else roots
        node = _HeadingNode(heading, siblings)
        siblings.append(node)
        stack.append(node)
    return roots


# A section at the wrong level nests in the wrong place,
# too deep inside the section before it or too shallow beside its parent,
# so each one the template would otherwise miss moves to where its title belongs before the two are compared.
# The headings after the parent, in following, are where a subsection too shallow stands.
def _gather_strays(
    sections: tuple[TemplateSection, ...],
    strict: bool,
    nodes: list[_HeadingNode],
    following: list[_Unlisted],
) -> None:
    # What followed each section that moved, where its own subsections were left behind.
    left_behind: dict[_HeadingNode, list[_Unlisted]] = {}
    for section in sections:
        if any(section.is_titled(node.heading.text) for node in nodes):
            continue
        unlisted = [*_unlisted(sections, strict, nodes), *following]
        for stray in unlisted:
            # An optional section may be left out, so a heading free to sit where it is stays there.
            if (
                stray.is_still_there
                and section.is_titled(stray.node.heading.text)
                and not (section.optional and stray.free)
            ):
                later = _up_to_next_section(sections, stray.node)
                left_behind[stray.node] = [other for other in unlisted if other.node in later]
                stray.node.move_to(nodes)
                break
    unlisted = list(_unlisted(sections, strict, nodes))
    for section in sections:
        node = next((node for node in nodes if section.is_titled(node.heading.text)), None)
        if node is None or not section.sections:
            continue
        later = _up_to_next_section(sections, node)
        beside = [other for other in unlisted if other.node in later]
        is_last = node is nodes[-1] or nodes[-1] in later
        _gather_strays(
            section.sections,
            section.strict,
            node.children,
            [*left_behind.get(node, ()), *beside, *(following if is_last else ())],
        )


def _up_to_next_section(sections: tuple[TemplateSection, ...], node: _HeadingNode) -> list[_HeadingNode]:
    later = node.siblings[node.siblings.index(node) + 1 :]
    return list(itertools.takewhile(lambda other: _section_titled(sections, other.heading.text) is None, later))


# The headings among the nodes and below them that no section stands for, in the order of the document.
def _unlisted(
    sections: tuple[TemplateSection, ...], strict: bool, nodes: list[_HeadingNode]
) -> typing.Iterator[_Unlisted]:
    for node in nodes:
        section = _section_titled(sections, node.heading.text)
        if section is None:
            yield _Unlisted(node, nodes, not strict)
        subsections = section.sections if section is not None else ()
        yield from _unlisted(subsections, section is not None and section.strict and bool(subsections), node.children)


def _section_titled(sections: tuple[TemplateSection, ...], title: str) -> TemplateSection | None:
    return next((section for section in sections if section.is_titled(title)), None)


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
