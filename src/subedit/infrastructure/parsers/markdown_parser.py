import dataclasses
import re

import tree_sitter_markdown
from tree_sitter import Language, Node, Parser

from ...domain.models.document import Document
from ...domain.models.embedded import EmbeddedDocument
from ...domain.models.file_type import FileType
from ...domain.models.markdown import MarkdownBlock, MarkdownBlockKind, MarkdownContent, MarkdownLine, SectionBlock
from ...domain.models.position import SourceRange
from ...domain.models.prose_unit import ProseUnit
from ...domain.ports.source_parser import ParsedDocument, SourceParser


MARKDOWN = FileType('markdown', frozenset({'.md', '.markdown'}), '.md', 'markdown')

_MARKDOWN_LANGUAGE = Language(tree_sitter_markdown.language())
_INLINE_LANGUAGE = Language(tree_sitter_markdown.inline_language())
_HEADINGS = frozenset({'atx_heading', 'setext_heading'})

# A closing run of number signs, which a space sets apart from the heading's text unless the text is the run alone.
_CLOSING_SEQUENCE = re.compile(rb'(?:^|[ \t]+)#+[ \t]*$')

# What is left of a link or an emphasis once the image inside it is taken out, and the HTML around a block's words.
_MARKUP_LEFT_BY_IMAGES = re.compile(rb'\[\s*\](?:\([^)]*\)|\[[^\]]*\])|[*_~\[\]]')
_HTML_COMMENT = re.compile(rb'<!--.*?-->', re.DOTALL)
_HTML_TAG = re.compile(rb'<[^>]*>')
_HTML_IMAGE = re.compile(rb'<img\b', re.IGNORECASE)

# What each block a section holds counts as, where a paragraph counts by its inline content instead.
_CONTENT_BY_NODE = {
    'list': MarkdownContent.LIST,
    'pipe_table': MarkdownContent.TABLE,
    'fenced_code_block': MarkdownContent.CODE,
    'indented_code_block': MarkdownContent.CODE,
    'block_quote': MarkdownContent.QUOTE,
}

# Code, tables, HTML, and front matter hold no prose, so no checker reads them, though a rule reads a table's header.
_LITERAL_BLOCKS = frozenset(
    {
        'fenced_code_block',
        'indented_code_block',
        'html_block',
        'pipe_table',
        'minus_metadata',
        'plus_metadata',
        'link_reference_definition',
    }
)


class MarkdownParser(SourceParser[MarkdownBlock]):
    """Finds the headings, paragraphs, and table headers of a Markdown document, and skips code, HTML, and quotes."""

    @property
    def file_types(self) -> tuple[FileType, ...]:
        return (MARKDOWN,)

    @property
    def unit_types(self) -> tuple[type[ProseUnit], ...]:
        return (MarkdownBlock,)

    def read(self, document: Document) -> ParsedDocument[MarkdownBlock]:
        """Turn a Markdown document into the headings and paragraphs the rules read.

        1. Parse the block structure with tree-sitter, keeping byte offsets as every range in this package does.
        2. Walk the tree, skipping code, tables, HTML, and front matter whole, and record where each lies.
        3. Take each heading and paragraph's inline node, which spans its text and nothing around it.
        4. Split that text into lines, each carrying apart the indent or quote marker a container gives it.
        """
        if not self.supports(document.language_id):
            return ParsedDocument()
        source_bytes = document.text.encode('utf-8')
        tree = Parser(_MARKDOWN_LANGUAGE).parse(source_bytes)
        found = _Found()
        self._collect(tree.root_node, source_bytes, _Context(), found)
        return ParsedDocument(
            units=tuple(found.blocks),
            skipped=tuple(found.literals),
            embedded=tuple(found.embedded),
            directives=tuple(found.directives),
        )

    def _collect(self, node: Node, source_bytes: bytes, context: '_Context', found: '_Found') -> None:
        if node.type == 'html_block' and source_bytes.startswith(b'<!--', node.start_byte):
            found.directives.append(SourceRange(node.start_byte, node.end_byte))
            return
        if node.type in _LITERAL_BLOCKS:
            found.literals.append(SourceRange(node.start_byte, node.end_byte))
            if node.type == 'pipe_table':
                found.blocks.extend(self._header_cells(node, source_bytes, context))
            if node.type == 'fenced_code_block':
                embedded = self._embedded_code(node, source_bytes)
                if embedded is not None:
                    found.embedded.append(embedded)
            return
        if node.type in _HEADINGS or node.type == 'paragraph':
            block = self._build_block(node, source_bytes, context)
            if block is not None:
                found.blocks.append(block)
            return
        if node.type == 'list':
            context = dataclasses.replace(context, list_depth=context.list_depth + 1)
        elif node.type == 'block_quote':
            context = dataclasses.replace(context, quoted=True)
        for child in node.children:
            self._collect(child, source_bytes, context, found)

    def _embedded_code(self, node: Node, source_bytes: bytes) -> EmbeddedDocument | None:
        """The code of a fenced block whose info string names a language, with what sets each line apart in the host.

        Inside a list item or a block quote, each line opens with an indent or a quote marker.
        That prefix is as wide as the column the fence opens at, so the code keeps none of it.
        Only the block's own children are read, since walking the tokens inside its content crashes the binding.
        """
        info = next((child for child in node.children if child.type == 'info_string'), None)
        content = next((child for child in node.children if child.type == 'code_fence_content'), None)
        if info is None or content is None:
            return None
        words = source_bytes[info.start_byte : info.end_byte].decode('utf-8').split()
        if not words:
            return None
        column = _column(source_bytes, node.start_byte)
        lines: list[str] = []
        host_starts: list[int] = []
        prefixes: list[str] = []
        line_start = content.start_byte - _column(source_bytes, content.start_byte)
        while line_start < content.end_byte:
            line_end = source_bytes.find(b'\n', line_start)
            line_end = len(source_bytes) if line_end == -1 else line_end + 1
            text_start = line_start
            while text_start - line_start < column and source_bytes[text_start : text_start + 1] in (b' ', b'\t', b'>'):
                text_start += 1
            # The content ends just past the closing fence's prefix, which opens no line of code.
            if text_start >= content.end_byte:
                break
            lines.append(source_bytes[text_start:line_end].decode('utf-8'))
            host_starts.append(text_start)
            prefixes.append(source_bytes[line_start:text_start].decode('utf-8'))
            line_start = line_end
        return EmbeddedDocument(
            language_name=words[0], text=''.join(lines), host_starts=tuple(host_starts), prefixes=tuple(prefixes)
        )

    def _build_block(self, node: Node, source_bytes: bytes, context: '_Context') -> MarkdownBlock | None:
        inline = self._inline_of(node)
        if inline is None:
            return None
        end = _text_end(node, inline, source_bytes)
        if inline.start_byte == end:
            return None
        if node.type in _HEADINGS:
            kind, level = MarkdownBlockKind.HEADING, self._heading_level(node)
        else:
            kind, level = MarkdownBlockKind.PARAGRAPH, 0
        parent = node.parent
        return MarkdownBlock(
            range=SourceRange(inline.start_byte, end),
            kind=kind,
            lines=self._split_lines(inline, end, source_bytes),
            level=level,
            list_depth=context.list_depth,
            opens_item=parent is not None and parent.type == 'list_item' and self._first_block(parent) == node,
            quoted=context.quoted,
            section_content=self._section_content(node, source_bytes) if kind is MarkdownBlockKind.HEADING else (),
        )

    def _header_cells(self, table: Node, source_bytes: bytes, context: '_Context') -> list[MarkdownBlock]:
        header = next((child for child in table.children if child.type == 'pipe_table_header'), None)
        cells: list[MarkdownBlock] = []
        for cell in header.children if header is not None else ():
            raw = source_bytes[cell.start_byte : cell.end_byte]
            if cell.type != 'pipe_table_cell' or not raw.strip():
                continue
            start = cell.start_byte + len(raw) - len(raw.lstrip())
            end = cell.end_byte - (len(raw) - len(raw.rstrip()))
            cells.append(
                MarkdownBlock(
                    range=SourceRange(start, end),
                    kind=MarkdownBlockKind.TABLE_HEADER,
                    lines=(MarkdownLine(SourceRange(start, end), source_bytes[start:end].decode('utf-8')),),
                    list_depth=context.list_depth,
                    quoted=context.quoted,
                )
            )
        return cells

    # A list item's children begin with its marker, so the first block is the first child that holds text.
    def _first_block(self, item: Node) -> Node | None:
        return next((child for child in item.children if not child.type.startswith('list_marker')), None)

    # A heading's section holds the blocks after it, up to the section of its first subheading.
    def _section_content(self, heading: Node, source_bytes: bytes) -> tuple[SectionBlock, ...]:
        content: list[SectionBlock] = []
        sibling = heading.next_named_sibling
        while sibling is not None and sibling.type != 'section' and sibling.type not in _HEADINGS:
            if sibling.type == 'paragraph':
                kinds = self._paragraph_content(sibling, source_bytes)
            elif sibling.type == 'html_block':
                kinds = _html_content(source_bytes[sibling.start_byte : sibling.end_byte])
            else:
                kinds = (_CONTENT_BY_NODE[sibling.type],) if sibling.type in _CONTENT_BY_NODE else ()
            if kinds:
                content.append(SectionBlock(kinds, _first_line(sibling, source_bytes)))
            sibling = sibling.next_named_sibling
        return tuple(content)

    # A paragraph of images alone shows images, and one with words around them reads as prose that also shows one.
    # An image may sit inside a link or an emphasis, which adds no words of its own.
    def _paragraph_content(self, paragraph: Node, source_bytes: bytes) -> tuple[MarkdownContent, ...]:
        inline = self._inline_of(paragraph)
        if inline is None:
            return ()
        text = source_bytes[inline.start_byte : inline.end_byte]
        images = _images_in(Parser(_INLINE_LANGUAGE).parse(text).root_node, text)
        remainder = bytearray(text)
        for image in images:
            remainder[image.start_byte : image.end_byte] = b' ' * (image.end_byte - image.start_byte)
        words = _MARKUP_LEFT_BY_IMAGES.sub(b'', bytes(remainder)).strip()
        content = (MarkdownContent.PARAGRAPH,) if words else ()
        return content + ((MarkdownContent.IMAGE,) if images else ())

    def _inline_of(self, node: Node) -> Node | None:
        for child in node.children:
            if child.type == 'inline':
                return child
            # A setext heading holds its text in a paragraph above the underline.
            if child.type == 'paragraph':
                return self._inline_of(child)
        return None

    def _heading_level(self, node: Node) -> int:
        for child in node.children:
            marker = child.type
            if marker.startswith('atx_h') and marker.endswith('_marker'):
                return int(marker[len('atx_h')])
            if marker == 'setext_h1_underline':
                return 1
            if marker == 'setext_h2_underline':
                return 2
        return 0

    def _split_lines(self, inline: Node, end: int, source_bytes: bytes) -> tuple[MarkdownLine, ...]:
        # Inside a list item or a block quote,
        # each later line opens with a continuation node holding its indent or marker.
        prefix_ends: dict[int, int] = {}
        for child in inline.children:
            if child.type == 'block_continuation':
                row = _row(source_bytes, child.start_byte)
                prefix_ends[row] = max(prefix_ends.get(row, 0), child.end_byte)
        lines: list[MarkdownLine] = []
        line_start = inline.start_byte
        row = _row(source_bytes, inline.start_byte)
        while line_start <= end:
            newline = source_bytes.find(b'\n', line_start, end)
            line_end = end if newline == -1 else newline
            text_start = line_start
            if lines:
                text_start = prefix_ends.get(row, line_start)
                while text_start < line_end and source_bytes[text_start : text_start + 1] in (b' ', b'\t'):
                    text_start += 1
            lines.append(
                MarkdownLine(
                    range=SourceRange(text_start, line_end),
                    text=source_bytes[text_start:line_end].decode('utf-8'),
                    prefix=source_bytes[line_start:text_start].decode('utf-8'),
                )
            )
            if newline == -1:
                break
            line_start = newline + 1
            row += 1
        return tuple(lines)


@dataclasses.dataclass(frozen=True, slots=True)
class _Context:
    """Where the walk stands, inside how many lists and whether inside a quote."""

    list_depth: int = 0
    quoted: bool = False


@dataclasses.dataclass(slots=True)
class _Found:
    blocks: list[MarkdownBlock] = dataclasses.field(default_factory=list)
    literals: list[SourceRange] = dataclasses.field(default_factory=list)
    embedded: list[EmbeddedDocument] = dataclasses.field(default_factory=list)
    # An HTML comment is where a tool such as AutoCorrect or markdownlint takes its directives.
    directives: list[SourceRange] = dataclasses.field(default_factory=list)


# Rows and columns are counted from the bytes,
# since reading a node's start point from the Markdown grammar corrupts memory in the tree-sitter binding.
def _row(source_bytes: bytes, offset: int) -> int:
    return source_bytes.count(b'\n', 0, offset)


def _column(source_bytes: bytes, offset: int) -> int:
    return offset - (source_bytes.rfind(b'\n', 0, offset) + 1)


def _first_line(node: Node, source_bytes: bytes) -> SourceRange:
    newline = source_bytes.find(b'\n', node.start_byte, node.end_byte)
    end = node.end_byte if newline == -1 else newline
    return SourceRange(node.start_byte, node.start_byte + len(source_bytes[node.start_byte : end].rstrip()))


# An image is Markdown's own, or an img tag written in HTML among the text.
def _images_in(node: Node, text: bytes) -> list[Node]:
    if node.type == 'image' or (node.type == 'html_tag' and _HTML_IMAGE.match(text, node.start_byte)):
        return [node]
    return [image for child in node.children for image in _images_in(child, text)]


# An HTML block reads as a sentence where it holds text, such as a summary,
# and shows an image where it holds an img tag.
def _html_content(html: bytes) -> tuple[MarkdownContent, ...]:
    html = _HTML_COMMENT.sub(b'', html)
    words = _HTML_TAG.sub(b'', html).replace(b'&nbsp;', b' ').strip()
    content = (MarkdownContent.PARAGRAPH,) if words else ()
    return content + ((MarkdownContent.IMAGE,) if _HTML_IMAGE.search(html) else ())


# The grammar leaves an ATX heading's closing run of number signs, as in ## Context ##, inside its text,
# though CommonMark counts it as markup when a space sets it apart.
def _text_end(node: Node, inline: Node, source_bytes: bytes) -> int:
    if node.type != 'atx_heading':
        return inline.end_byte
    closing = _CLOSING_SEQUENCE.search(source_bytes[inline.start_byte : inline.end_byte])
    if closing is None:
        return inline.end_byte
    return inline.start_byte + closing.start()
