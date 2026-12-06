import dataclasses
import typing
import unicodedata

from ..models.diagnostic import Diagnostic, Fix, FixKind, RuleMetadata, Severity
from ..models.measurement import Measurement
from ..models.prose import Prose, enclosed_spans, is_protected, protected_spans
from ..models.prose_language import CountingUnit, ProseLanguage, WrittenUnit, longest_foreign_run
from ..models.prose_unit import ProseUnit
from ..models.rule_option import CountOption, CountRole
from ..ports.rule import MeasuredRule, RuleContext


# How much of another script a sentence must hold in a row to be foreign, once that script outweighs its own.
# A script set without spaces counts in characters, and any other in words.
# A phrase runs on, while a list of terms set apart by commas does not,
# so a sentence carrying a few terms reads as the language it is in.
_MIN_FOREIGN_BY_UNIT = {
    CountingUnit.WORD: CountOption('min-foreign-words', 4, CountRole.THRESHOLD),
    CountingUnit.CHARACTER: CountOption('min-foreign-characters', 4, CountRole.THRESHOLD),
}
# A sentence with none of the language at all is foreign once it holds two units, since one alone, such as API, names.
_WHOLLY_FOREIGN_MINIMUM = 2


class ForeignLanguageSentenceRule(MeasuredRule[ProseUnit]):
    metadata = RuleMetadata(
        rule_id='foreign-language-sentence',
        summary='A sentence is written in the script of the language the project declares for its prose.',
        fix_kind=FixKind.REWRITE,
        # Which language a sentence is in is a count of its words, which a list of names can mislead.
        default_severity=Severity.WARNING,
        options=tuple(_MIN_FOREIGN_BY_UNIT.values()),
    )
    surface = ProseUnit

    def check(self, unit: ProseUnit, context: RuleContext) -> typing.Iterable[Diagnostic]:
        language = context.rule_set.prose_language
        if language is None:
            return
        settings = context.settings(self.metadata.rule_id)
        minimums = {counting_unit: settings.value(option) for counting_unit, option in _MIN_FOREIGN_BY_UNIT.items()}
        for counted in _counted_sentences(unit, language, context):
            if counted.is_foreign(minimums):
                yield Diagnostic(
                    rule_id=self.metadata.rule_id,
                    range=unit.range,
                    message=(
                        f'This sentence is mostly in a script that {language.tag}, '
                        'the language the project writes its prose in, does not use. '
                        f'Write it in {language.tag}, keeping a term from its source in parentheses '
                        f'or in a code span. The sentence opens with "{" ".join(counted.text.split()[:8])}".'
                    ),
                    fix=Fix.rewrite(),
                )

    def measure(self, unit: ProseUnit, context: RuleContext) -> typing.Iterable[Measurement]:
        language = context.rule_set.prose_language
        if language is None:
            return
        # Only a sentence another script outweighs meets the minimum, so only its runs weigh on it.
        for counted in _counted_sentences(unit, language, context):
            if counted.native_weight and counted.outweighs:
                for counting_unit, option in _MIN_FOREIGN_BY_UNIT.items():
                    if run := counted.foreign_runs[counting_unit]:
                        yield Measurement(option, run)


@dataclasses.dataclass(frozen=True, slots=True)
class _CountedSentence:
    """A sentence with how much of it is in the declared language's script and how much in another."""

    text: str
    native_weight: int
    foreign_weight: int
    foreign_units: int
    # The most foreign units of each kind in a row, as a phrase or a clause in another language runs.
    foreign_runs: dict[CountingUnit, int]

    @property
    def outweighs(self) -> bool:
        return self.foreign_weight > self.native_weight

    def is_foreign(self, minimums: dict[CountingUnit, int]) -> bool:
        if not self.native_weight:
            return self.foreign_units >= _WHOLLY_FOREIGN_MINIMUM
        runs_long = any(self.foreign_runs[counting_unit] >= minimum for counting_unit, minimum in minimums.items())
        return runs_long and self.outweighs


def _counted_sentences(
    unit: ProseUnit, language: ProseLanguage, context: RuleContext
) -> typing.Iterator[_CountedSentence]:
    if not unit.is_own_prose:
        return
    prose = unit.prose()
    for segment in prose.segments():
        if segment.is_literal:
            continue
        for sentence in Prose(segment.text, prose.markup).sentences(context.rule_set.abbreviations):
            judged = _judged_text(sentence.text)
            units = language.written_units(judged)
            foreign = [written for written in units if not written.is_native]
            yield _CountedSentence(
                sentence.text,
                native_weight=_weight(written for written in units if written.is_native),
                foreign_weight=_weight(foreign),
                foreign_units=len(foreign),
                foreign_runs={
                    counting_unit: longest_foreign_run(judged, units, counting_unit) for counting_unit in CountingUnit
                },
            )


def _weight(units: typing.Iterable[WrittenUnit]) -> int:
    return sum(written.unit.weight for written in units)


# Code, a URL, a quotation, and a parenthetical may each hold text in its source language, so none is counted.
def _judged_text(sentence: str) -> str:
    spans = protected_spans(sentence) + tuple(
        (start, end) for start, end in enclosed_spans(sentence) if _opens_a_parenthetical(sentence[start])
    )
    return ''.join(' ' if is_protected(offset, spans) else character for offset, character in enumerate(sentence))


# A parenthesis of any width opens one, and a link's square bracket or a corner bracket does not.
def _opens_a_parenthetical(character: str) -> bool:
    return 'PARENTHESIS' in unicodedata.name(character, '')
