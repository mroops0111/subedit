import abc
import typing

from ..models.diagnostic import Diagnostic, Fix, FixKind, RuleMetadata
from ..models.markdown import MarkdownBlock
from ..models.markdown_template import MarkdownTemplate, TemplateOutline
from ..models.position import SourceRange
from ..ports.rule import DocumentRule, RuleContext


class TemplateRule(DocumentRule[MarkdownBlock]):
    """A check on how a Markdown document stands against its template, which leaves a document bound to none alone."""

    surface = MarkdownBlock

    def check_document(self, units: tuple[MarkdownBlock, ...], context: RuleContext) -> typing.Iterable[Diagnostic]:
        template = context.rule_set.template
        if template is None:
            return ()
        return self.check_outline(template, template.outline(units, context.document.text))

    @abc.abstractmethod
    def check_outline(self, template: MarkdownTemplate, outline: TemplateOutline) -> typing.Iterable[Diagnostic]: ...


class MissingSectionRule(TemplateRule):
    metadata = RuleMetadata(
        rule_id='missing-section',
        summary='A Markdown document holds every section its template lists, unless the template marks it optional.',
        fix_kind=FixKind.REWRITE,
    )

    def check_outline(self, template: MarkdownTemplate, outline: TemplateOutline) -> typing.Iterable[Diagnostic]:
        for section, parent in outline.missing:
            where = f'under {parent.text}' if parent is not None else 'in this document'
            hint = f' {section.hint}' if section.hint else ''
            yield Diagnostic(
                rule_id=self.metadata.rule_id,
                range=_range_of(parent or outline.anchor),
                message=f'The {template.name} template lists the {section.title} section {where}, which is missing.{hint}',
                fix=Fix.rewrite(),
            )


class UnexpectedSectionRule(TemplateRule):
    metadata = RuleMetadata(
        rule_id='unexpected-section',
        summary='A Markdown document holds only the sections its template lists, each once.',
        fix_kind=FixKind.REWRITE,
    )

    def check_outline(self, template: MarkdownTemplate, outline: TemplateOutline) -> typing.Iterable[Diagnostic]:
        for heading in outline.unexpected:
            yield Diagnostic(
                rule_id=self.metadata.rule_id,
                range=heading.range,
                message=(
                    f'The {template.name} template lists no {heading.text} section here. '
                    'Rename the heading to a section it lists, or move the text into one.'
                ),
                fix=Fix.rewrite(),
            )
        for heading in outline.repeated:
            yield Diagnostic(
                rule_id=self.metadata.rule_id,
                range=heading.range,
                message=f'The document already holds the {heading.text} section, so merge this one into it.',
                fix=Fix.rewrite(),
            )


class SectionOutOfOrderRule(TemplateRule):
    metadata = RuleMetadata(
        rule_id='section-out-of-order',
        summary='The sections of a Markdown document come in the order its template lists them.',
        fix_kind=FixKind.REWRITE,
    )

    def check_outline(self, template: MarkdownTemplate, outline: TemplateOutline) -> typing.Iterable[Diagnostic]:
        for misplaced in outline.out_of_order:
            place, move = ('after', 'below') if misplaced.after else ('before', 'above')
            yield Diagnostic(
                rule_id=self.metadata.rule_id,
                range=misplaced.heading.range,
                message=(
                    f'The {template.name} template lists {misplaced.heading.text} {place} '
                    f'{misplaced.neighbor.title}, so move it {move} that section.'
                ),
                fix=Fix.rewrite(),
            )


class SectionLevelRule(TemplateRule):
    metadata = RuleMetadata(
        rule_id='section-level',
        summary=(
            'The sections of a Markdown document sit at the heading levels its template sets, '
            'under a title where its sections sit at level 2.'
        ),
        fix_kind=FixKind.REWRITE,
    )

    def check_outline(self, template: MarkdownTemplate, outline: TemplateOutline) -> typing.Iterable[Diagnostic]:
        if template.needs_title and not outline.is_titled:
            yield Diagnostic(
                rule_id=self.metadata.rule_id,
                range=_range_of(outline.anchor),
                message=(
                    f'The {template.name} template needs a title over its sections, which this document lacks. '
                    'Add a level 1 heading at the top, or a title in its front matter.'
                ),
                fix=Fix.rewrite(),
            )
        for misleveled in outline.misleveled:
            yield Diagnostic(
                rule_id=self.metadata.rule_id,
                range=misleveled.heading.range,
                message=(
                    f'The {template.name} template sets the {misleveled.heading.text} section at level '
                    f'{misleveled.level}, so make it a level {misleveled.level} heading, '
                    'with its subsections a level below it.'
                ),
                fix=Fix.rewrite(),
            )


class MissingSectionContentRule(TemplateRule):
    metadata = RuleMetadata(
        rule_id='missing-section-content',
        summary='A section of a Markdown document holds each kind of block its template asks for, such as a table.',
        fix_kind=FixKind.REWRITE,
    )

    def check_outline(self, template: MarkdownTemplate, outline: TemplateOutline) -> typing.Iterable[Diagnostic]:
        for heading, section in outline.matched:
            lacking = sorted(
                kind.described
                for kind in section.content - {kind for block in heading.section_content for kind in block.kinds}
            )
            if not lacking:
                continue
            yield Diagnostic(
                rule_id=self.metadata.rule_id,
                range=heading.range,
                message=(
                    f'The {template.name} template asks the {section.title} section to hold '
                    f'{" and ".join(lacking)} before any subsection, which it lacks.'
                ),
                fix=Fix.rewrite(),
            )


def _range_of(heading: MarkdownBlock | None) -> SourceRange:
    return heading.range if heading is not None else SourceRange(0, 0)
