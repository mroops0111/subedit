import typing

from ..models.characters import join_lines, text_width
from ..models.diagnostic import Diagnostic, Fix, FixKind, RuleMetadata, Severity, opening_words
from ..models.laid_out_prose import LaidOutProse
from ..models.measurement import Measurement
from ..models.reflow import BreakPolicy, reflow_sentence, serial_item_words
from ..models.rule_option import CountOption, CountRole
from ..ports.rule import MeasuredRule, Rule, RuleContext


_MIN_LINE_WIDTH = CountOption('min-line-width', 24, CountRole.MINIMUM, former_names=('min-line-characters',))
# A piece this short between two commas may be a list item.
_MAX_ITEM_WORDS = CountOption('max-item-words', 3, CountRole.THRESHOLD)
_BRACKET_NOTE = 'A comma inside brackets or a code span separates items, so it is no place to break. '


def break_policy(context: RuleContext) -> BreakPolicy:
    """What reflow avoids, read from the rules that judge it, so a fix never lays out what they then reject.

    A rule switched off leaves its concern out of the layout too.
    """
    rule_set = context.rule_set
    short = LineTooShortRule.metadata.rule_id
    split = MidListBreakRule.metadata.rule_id
    return BreakPolicy(
        stub_floor=context.settings(short).value(_MIN_LINE_WIDTH) if rule_set.is_enabled(short) else 0,
        list_item_words=context.settings(split).value(_MAX_ITEM_WORDS) if rule_set.is_enabled(split) else None,
        abbreviations=rule_set.abbreviations,
    )


class LineTooShortRule(MeasuredRule[LaidOutProse]):
    metadata = RuleMetadata(
        rule_id='line-too-short',
        summary='A sentence forced to break must not leave a line too short to read as a clause.',
        fix_kind=FixKind.REWRITE,
        default_severity=Severity.WARNING,
        options=(_MIN_LINE_WIDTH,),
    )
    surface = LaidOutProse

    def check(self, unit: LaidOutProse, context: RuleContext) -> typing.Iterable[Diagnostic]:
        minimum_length = break_policy(context).stub_floor
        for shortest_piece in _shortest_lines(unit, context):
            if text_width(shortest_piece) >= minimum_length:
                continue
            yield Diagnostic(
                rule_id=self.metadata.rule_id,
                range=unit.range,
                message=(
                    f'Breaking this sentence leaves a line {text_width(shortest_piece)} columns wide, below the minimum of '
                    f'{minimum_length}, so the short line reads as a leftover rather than a clause. '
                    f'Rewrite it to fit one line, or split it into two complete sentences. '
                    f'The fragment is "{shortest_piece.strip()}".'
                ),
                fix=Fix.rewrite(),
            )

    def measure(self, unit: LaidOutProse, context: RuleContext) -> typing.Iterable[Measurement]:
        for shortest_piece in _shortest_lines(unit, context):
            yield Measurement(_MIN_LINE_WIDTH, text_width(shortest_piece))


class UnbreakableSentenceRule(Rule[LaidOutProse]):
    metadata = RuleMetadata(
        rule_id='unbreakable-sentence',
        summary=(
            'A sentence over the width must carry a clause comma wherever it has to break, '
            'and a summary its style guide keeps to one line must fit it.'
        ),
        fix_kind=FixKind.REWRITE,
    )
    surface = LaidOutProse

    def check(self, unit: LaidOutProse, context: RuleContext) -> typing.Iterable[Diagnostic]:
        # Text that stays on its line never breaks, so its width is line-too-long's to judge.
        if unit.stays_on_its_line:
            return
        width = context.rule_set.line_width
        # Notes stay one a line, and mid-clause-break asks whether they are one sentence, so they break nowhere.
        notes = {join_lines(run) for run in unit.note_runs(width, break_policy(context))}
        sentences = _budgeted_sentences(unit, context)
        for index, (sentence, budget) in enumerate(sentences):
            if sentence in notes:
                continue
            if _is_summary(unit, index):
                # A summary with nothing after it closes on its own line, so the quotes share its budget.
                closing = text_width(unit.closing()) if len(sentences) == 1 else 0
                message = self._summary_message(sentence, budget - closing, unit.layout.summary_convention)
            else:
                message = self._sentence_message(sentence, budget)
            if message is not None:
                yield Diagnostic(rule_id=self.metadata.rule_id, range=unit.range, message=message, fix=Fix.rewrite())

    def _summary_message(self, sentence: str, budget: int, convention: str | None) -> str | None:
        if text_width(sentence) <= budget:
            return None
        return (
            f'This summary runs {text_width(sentence)} columns wide against a budget of {budget} columns, '
            f'and {convention} asks that a summary fit one line, since indexing tools read only that line. '
            'Shorten it to what the object does, and move the detail into the body below it.'
        )

    def _sentence_message(self, sentence: str, budget: int) -> str | None:
        longest_line = max(reflow_sentence(sentence, budget), key=text_width)
        if text_width(longest_line) <= budget:
            return None
        if longest_line == sentence:
            cause = 'contains no comma that ends a clause, so there is no legal place to break it'
        else:
            cause = f'still leaves a line {text_width(longest_line)} columns wide when broken at every clause comma'
        return (
            f'This sentence runs {text_width(sentence)} columns wide against a budget of {budget} columns '
            f'and {cause}. '
            f'{_BRACKET_NOTE if "," in sentence else ""}'
            'Add a comma at a clause boundary, or split it into two sentences. '
            f'The part that does not fit is "{longest_line}".'
        )


class MidListBreakRule(MeasuredRule[LaidOutProse]):
    metadata = RuleMetadata(
        rule_id='mid-list-break',
        summary='A sentence that has to break should not break between the items of a list.',
        fix_kind=FixKind.REWRITE,
        default_severity=Severity.WARNING,
        options=(_MAX_ITEM_WORDS,),
    )
    surface = LaidOutProse

    def check(self, unit: LaidOutProse, context: RuleContext) -> typing.Iterable[Diagnostic]:
        # Whether a comma parts list items or an aside is syntax, which only a reader can settle, so this warns.
        if unit.stays_on_its_line:
            return
        for sentence in unit.sentences_splitting_a_list(context.rule_set.line_width, break_policy(context)):
            yield Diagnostic(
                rule_id=self.metadata.rule_id,
                range=unit.range,
                message=(
                    'This sentence seems to break between the items of a list, leaving them on two lines. '
                    'If the comma does part list items, move the list to the end of the sentence, '
                    'or split it into two sentences. If it parts an aside or a clause, leave it. '
                    f'The sentence opens with "{opening_words(sentence)}".'
                ),
                fix=Fix.rewrite(),
            )

    def measure(self, unit: LaidOutProse, context: RuleContext) -> typing.Iterable[Measurement]:
        if unit.stays_on_its_line:
            return
        # Only a sentence reflow breaks can break between items, so only its items weigh on the limit.
        for sentence in unit.broken_sentences(context.rule_set.line_width, break_policy(context)):
            for words in serial_item_words(sentence):
                yield Measurement(_MAX_ITEM_WORDS, words)


def _shortest_lines(unit: LaidOutProse, context: RuleContext) -> typing.Iterator[str]:
    """The shortest line of each sentence reflow breaks, laid out as the project's rules lay it out.

    Text that stays on its line never breaks, so its width is line-too-long's to judge.
    """
    if unit.stays_on_its_line:
        return
    policy = break_policy(context)
    for index, (sentence, budget) in enumerate(_budgeted_sentences(unit, context)):
        if _is_summary(unit, index):
            continue
        split_pieces = reflow_sentence(sentence, budget, policy)
        if len(split_pieces) >= 2:
            yield min(split_pieces, key=text_width)


def _prose_sentences(unit: LaidOutProse, context: RuleContext) -> tuple[str, ...]:
    return tuple(sentence.text for sentence in unit.prose().segment_sentences(context.rule_set.abbreviations))


def _budgeted_sentences(unit: LaidOutProse, context: RuleContext) -> tuple[tuple[str, int], ...]:
    """Pair each sentence with the budget reflow lays it out in, so no rule judges a layout reflow would not make."""
    return tuple(
        (sentence, unit.text_budget(context.rule_set.line_width, first_line=index == 0))
        for index, sentence in enumerate(_prose_sentences(unit, context))
    )


# The text's one-line summary is a sentence reflow never breaks.
def _is_summary(unit: LaidOutProse, index: int) -> bool:
    return index == 0 and unit.has_summary_line
