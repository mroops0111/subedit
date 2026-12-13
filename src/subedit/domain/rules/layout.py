import typing

from ..models.diagnostic import Diagnostic, Fix, FixKind, RuleMetadata, opening_words
from ..models.laid_out_prose import LaidOutProse
from ..ports.rule import Rule, RuleContext
from .sentence import break_policy


class MidClauseBreakRule(Rule[LaidOutProse]):
    metadata = RuleMetadata(
        rule_id='mid-clause-break',
        summary=(
            'Text takes as few lines as fit, so a sentence that fits sits on one line, '
            'sentences that fit together share one, and a longer sentence breaks at clause commas.'
        ),
        fix_kind=FixKind.REFLOW,
    )
    surface = LaidOutProse

    def check(self, unit: LaidOutProse, context: RuleContext) -> typing.Iterable[Diagnostic]:
        width, policy = context.rule_set.line_width, break_policy(context)
        reflowed = unit.reflow(width, policy)
        if reflowed.render() != unit.render():
            yield Diagnostic(
                rule_id=self.metadata.rule_id,
                range=unit.range,
                message=(
                    'This layout takes more lines than it needs, or breaks a sentence where it need not. '
                    'A sentence that fits takes one line, and sentences that fit together share one. '
                    'A longer sentence breaks only at a comma ending a clause.'
                ),
                fix=Fix.reflow(reflowed.as_edit()),
            )
        if unit.keeps_its_layout(width):
            return
        # Lines with no closing period may be terse notes or one sentence missing its period, which only a reader knows.
        for notes in unit.note_runs(width, policy):
            yield Diagnostic(
                rule_id=self.metadata.rule_id,
                range=unit.range,
                message=(
                    'These lines end no sentence, so reflow leaves them as written, one note a line. '
                    'If they are notes, leave them. '
                    'If they are one sentence wrapped across lines, end it with its period, so it is laid out as one. '
                    f'The first line opens with "{opening_words(notes[0])}".'
                ),
                fix=Fix.rewrite(),
                tentative=True,
            )


class LineTooLongRule(Rule[LaidOutProse]):
    metadata = RuleMetadata(
        rule_id='line-too-long',
        summary='A physical line must fit the configured width, counting its indent and delimiter.',
        fix_kind=FixKind.REFLOW,
    )
    surface = LaidOutProse

    def check(self, unit: LaidOutProse, context: RuleContext) -> typing.Iterable[Diagnostic]:
        width = context.rule_set.line_width
        if unit.longest_line <= width:
            return
        if unit.stays_on_its_line:
            yield Diagnostic(
                rule_id=self.metadata.rule_id,
                range=unit.range,
                message=(
                    f'This text runs its line {unit.longest_line} columns wide against a limit of '
                    f'{width}, and it cannot break without leaving the code behind. '
                    'Shorten it, or move it to its own line above the code.'
                ),
                fix=Fix.rewrite(),
            )
            return
        reflowed = unit.reflow(width, break_policy(context))
        if reflowed.longest_line > width:
            return
        yield Diagnostic(
            rule_id=self.metadata.rule_id,
            range=unit.range,
            message=(
                f'A line runs {unit.longest_line} columns wide against a limit of {width}, '
                'counting its indent and delimiter.'
            ),
            fix=Fix.reflow(reflowed.as_edit()),
        )
