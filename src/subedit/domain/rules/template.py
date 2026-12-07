import typing

from ..models.diagnostic import Diagnostic, Fix, FixKind, RuleMetadata
from ..models.markdown import MarkdownBlock
from ..models.markdown_template import TemplateOutline
from ..models.position import SourceRange
from ..ports.rule import DocumentRule, RuleContext


class MissingSectionRule(DocumentRule[MarkdownBlock]):
    metadata = RuleMetadata(
        rule_id='missing-section',
        summary='A Markdown document holds every section its template lists, unless the template marks it optional.',
        fix_kind=FixKind.REWRITE,
    )
    surface = MarkdownBlock

    def check_document(self, units: tuple[MarkdownBlock, ...], context: RuleContext) -> typing.Iterable[Diagnostic]:
        outline = _outline(units, context)
        if outline is None:
            return
        for section, parent in outline.missing:
            where = f'under {parent.text}' if parent is not None else 'in this document'
            hint = f' {section.hint}' if section.hint else ''
            yield Diagnostic(
                rule_id=self.metadata.rule_id,
                range=_range_of(parent or outline.anchor),
                message=f'The {_name(context)} template lists a {section.title} section {where}, which is missing.{hint}',
                fix=Fix.rewrite(),
            )


class UnexpectedSectionRule(DocumentRule[MarkdownBlock]):
    metadata = RuleMetadata(
        rule_id='unexpected-section',
        summary='A Markdown document holds only the sections its template lists, each once.',
        fix_kind=FixKind.REWRITE,
    )
    surface = MarkdownBlock

    def check_document(self, units: tuple[MarkdownBlock, ...], context: RuleContext) -> typing.Iterable[Diagnostic]:
        outline = _outline(units, context)
        if outline is None:
            return
        for heading in outline.unexpected:
            yield Diagnostic(
                rule_id=self.metadata.rule_id,
                range=heading.range,
                message=(
                    f'The {_name(context)} template lists no {heading.text} section here. '
                    'Rename the heading to a section it lists, or move the text into one.'
                ),
                fix=Fix.rewrite(),
            )
        for heading in outline.repeated:
            yield Diagnostic(
                rule_id=self.metadata.rule_id,
                range=heading.range,
                message=f'The document already holds a {heading.text} section, so merge this one into it.',
                fix=Fix.rewrite(),
            )


class SectionOutOfOrderRule(DocumentRule[MarkdownBlock]):
    metadata = RuleMetadata(
        rule_id='section-out-of-order',
        summary='The sections of a Markdown document come in the order its template lists them.',
        fix_kind=FixKind.REWRITE,
    )
    surface = MarkdownBlock

    def check_document(self, units: tuple[MarkdownBlock, ...], context: RuleContext) -> typing.Iterable[Diagnostic]:
        outline = _outline(units, context)
        if outline is None:
            return
        for misplaced in outline.out_of_order:
            place, move = ('after', 'below') if misplaced.after else ('before', 'above')
            yield Diagnostic(
                rule_id=self.metadata.rule_id,
                range=misplaced.heading.range,
                message=(
                    f'The {_name(context)} template lists {misplaced.heading.text} {place} '
                    f'{misplaced.neighbor.title}, so move it {move} that section.'
                ),
                fix=Fix.rewrite(),
            )


class MissingSectionContentRule(DocumentRule[MarkdownBlock]):
    metadata = RuleMetadata(
        rule_id='missing-section-content',
        summary='A section of a Markdown document holds each kind of block its template asks for, such as a table.',
        fix_kind=FixKind.REWRITE,
    )
    surface = MarkdownBlock

    def check_document(self, units: tuple[MarkdownBlock, ...], context: RuleContext) -> typing.Iterable[Diagnostic]:
        outline = _outline(units, context)
        if outline is None:
            return
        for heading, section in outline.matched:
            lacking = sorted(kind.described for kind in section.content - set(heading.section_content))
            if not lacking:
                continue
            yield Diagnostic(
                rule_id=self.metadata.rule_id,
                range=heading.range,
                message=(
                    f'The {_name(context)} template asks the {section.title} section to hold '
                    f'{" and ".join(lacking)} before any subsection, which it lacks.'
                ),
                fix=Fix.rewrite(),
            )


def _outline(units: tuple[MarkdownBlock, ...], context: RuleContext) -> TemplateOutline | None:
    template = context.rule_set.template
    return template.outline(units) if template is not None else None


def _name(context: RuleContext) -> str:
    template = context.rule_set.template
    return template.name if template is not None else ''


def _range_of(heading: MarkdownBlock | None) -> SourceRange:
    return heading.range if heading is not None else SourceRange(0, 0)
