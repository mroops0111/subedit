import dataclasses
import typing
import unicodedata

from ..models.diagnostic import Diagnostic, Fix, FixKind, RuleMetadata, Severity, opening_words
from ..models.measurement import Measurement
from ..models.prose import enclosed_spans, is_protected, protected_spans
from ..models.prose_language import ProseLanguage, WrittenUnit, longest_foreign_run
from ..models.prose_unit import ProseUnit
from ..models.rule_option import CountOption, CountRole
from ..models.words import COUNTING_UNITS, CountingUnit
from ..ports.rule import MeasuredRule, RuleContext


# How many foreign units in a row make a sentence foreign once another script outweighs its own.
# A phrase runs that long, while a list of terms set apart by commas does not.
_MIN_FOREIGN_BY_UNIT = {
    unit: CountOption(f'min-foreign-{unit.name}', 4, CountRole.THRESHOLD) for unit in COUNTING_UNITS
}
# How many units make a sentence with none of the language foreign, since one alone, such as API, names.
_MIN_WHOLLY_FOREIGN_UNITS = CountOption('min-wholly-foreign-units', 2, CountRole.THRESHOLD)


class ForeignLanguageSentenceRule(MeasuredRule[ProseUnit]):
    metadata = RuleMetadata(
        rule_id='foreign-language-sentence',
        summary='A sentence is written in the script of the language the project declares for its prose.',
        fix_kind=FixKind.REWRITE,
        # A count, which a list of names can mislead, decides the language.
        default_severity=Severity.WARNING,
        options=(*_MIN_FOREIGN_BY_UNIT.values(), _MIN_WHOLLY_FOREIGN_UNITS),
    )
    surface = ProseUnit

    def check(self, unit: ProseUnit, context: RuleContext) -> typing.Iterable[Diagnostic]:
        language = context.rule_set.prose_language
        if language is None:
            return
        settings = context.settings(self.metadata.rule_id)
        minimums = {counting_unit: settings.value(option) for counting_unit, option in _MIN_FOREIGN_BY_UNIT.items()}
        wholly_foreign_minimum = settings.value(_MIN_WHOLLY_FOREIGN_UNITS)
        for counted in _counted_sentences(unit, language, context):
            if counted.is_foreign(minimums, wholly_foreign_minimum):
                yield Diagnostic(
                    rule_id=self.metadata.rule_id,
                    range=unit.range,
                    message=(
                        f'This sentence is mostly in a script that {language.tag}, '
                        'the language the project writes its prose in, does not use. '
                        f'Write it in {language.tag}, keeping a term from its source in parentheses '
                        f'or in a code span. The sentence opens with "{opening_words(counted.text)}".'
                    ),
                    fix=Fix.rewrite(),
                )

    def measure(self, unit: ProseUnit, context: RuleContext) -> typing.Iterable[Measurement]:
        language = context.rule_set.prose_language
        if language is None:
            return
        for counted in _counted_sentences(unit, language, context):
            # A sentence with none of the language weighs only on the wholly foreign minimum.
            if not counted.native_weight:
                if counted.foreign_units:
                    yield Measurement(_MIN_WHOLLY_FOREIGN_UNITS, counted.foreign_units)
                continue
            # Only a sentence another script outweighs weighs on the run minimum.
            if counted.outweighs:
                for counting_unit, option in _MIN_FOREIGN_BY_UNIT.items():
                    if run := counted.foreign_runs[counting_unit]:
                        yield Measurement(option, run)


@dataclasses.dataclass(frozen=True, slots=True)
class _CountedSentence:
    """A sentence with how much of it is in the declared script and how much in another."""

    text: str
    native_weight: int
    foreign_weight: int
    foreign_units: int
    # The most foreign units of each kind in a row.
    foreign_runs: dict[CountingUnit, int]

    @property
    def outweighs(self) -> bool:
        return self.foreign_weight > self.native_weight

    def is_foreign(self, minimums: dict[CountingUnit, int], wholly_foreign_minimum: int) -> bool:
        if not self.native_weight:
            return self.foreign_units >= wholly_foreign_minimum
        runs_long = any(self.foreign_runs[counting_unit] >= minimum for counting_unit, minimum in minimums.items())
        return runs_long and self.outweighs


# A list item is judged as a paragraph is.
def _counted_sentences(
    unit: ProseUnit, language: ProseLanguage, context: RuleContext
) -> typing.Iterator[_CountedSentence]:
    if not unit.is_own_prose:
        return
    for sentence in unit.prose().segment_sentences(context.rule_set.abbreviations, list_items=True):
        judged = _judged_text(sentence.text)
        units = language.written_units(judged)
        foreign = [written for written in units if not written.is_native]
        yield _CountedSentence(
            sentence.text,
            native_weight=_weight(written for written in units if written.is_native),
            foreign_weight=_weight(foreign),
            foreign_units=len(foreign),
            foreign_runs={
                counting_unit: longest_foreign_run(judged, units, counting_unit) for counting_unit in COUNTING_UNITS
            },
        )


def _weight(units: typing.Iterable[WrittenUnit]) -> int:
    return sum(written.unit.weight for written in units)


# Code, URLs, quotations, and parentheticals may quote another language, so none counts.
def _judged_text(sentence: str) -> str:
    spans = protected_spans(sentence) + tuple(
        (start, end) for start, end in enclosed_spans(sentence) if _opens_a_parenthetical(sentence[start])
    )
    return ''.join(' ' if is_protected(offset, spans) else character for offset, character in enumerate(sentence))


# Only a parenthesis, of any width, opens a parenthetical.
def _opens_a_parenthetical(character: str) -> bool:
    return 'PARENTHESIS' in unicodedata.name(character, '')
