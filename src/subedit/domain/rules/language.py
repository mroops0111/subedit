import dataclasses
import re
import typing

from ..models.diagnostic import Diagnostic, Fix, FixKind, RuleMetadata, Severity
from ..models.measurement import Measurement
from ..models.prose import Prose, is_protected, protected_spans
from ..models.prose_language import HAN, LATIN, ProseLanguage, Script
from ..models.prose_unit import ProseUnit
from ..models.rule_option import CountOption, CountRole
from ..ports.rule import MeasuredRule, Rule, RuleContext


# How much of another language a sentence that outweighs its own with it must hold in a row to be foreign,
# counted in the unit its script is counted in.
# A phrase runs on, while a list of terms set apart by commas does not,
# so a sentence carrying a few terms reads as the language it is in.
_MIN_FOREIGN_WORDS = CountOption('min-foreign-words', 4, CountRole.THRESHOLD)
_MIN_FOREIGN_CHARACTERS = CountOption('min-foreign-characters', 4, CountRole.THRESHOLD)
_MIN_FOREIGN_BY_SCRIPT: dict[Script, CountOption] = {LATIN: _MIN_FOREIGN_WORDS, HAN: _MIN_FOREIGN_CHARACTERS}
# A sentence with none of the language at all is foreign once it holds two units, since one alone, such as API, names.
_WHOLLY_FOREIGN_MINIMUM = 2
# A parenthetical may carry a term in its source language, as in 建立訂單 (CreateOrder).
_PARENTHETICAL = re.compile(r'\([^()]*\)|（[^（）]*）')


class ForeignLanguageSentenceRule(MeasuredRule[ProseUnit]):
    metadata = RuleMetadata(
        rule_id='foreign-language-sentence',
        summary='A sentence is written in the language the project declares for its prose.',
        fix_kind=FixKind.REWRITE,
        # Which language a sentence is in is a count of its words, which a list of names can mislead.
        default_severity=Severity.WARNING,
        options=(_MIN_FOREIGN_WORDS, _MIN_FOREIGN_CHARACTERS),
    )
    surface = ProseUnit

    def check(self, unit: ProseUnit, context: RuleContext) -> typing.Iterable[Diagnostic]:
        language = context.rule_set.prose_language
        if language is None:
            return
        minimum = context.settings(self.metadata.rule_id).value(_MIN_FOREIGN_BY_SCRIPT[language.foreign_script])
        for counted in _counted_sentences(unit, language, context):
            if counted.is_foreign(language, minimum):
                yield Diagnostic(
                    rule_id=self.metadata.rule_id,
                    range=unit.range,
                    message=(
                        f'This sentence is not in {language.name}, the language the project writes its prose in. '
                        f'Write it in {language.name}, keeping a term from its source in parentheses '
                        f'or in a code span. The sentence opens with "{" ".join(counted.text.split()[:8])}".'
                    ),
                    fix=Fix.rewrite(),
                )

    def measure(self, unit: ProseUnit, context: RuleContext) -> typing.Iterable[Measurement]:
        language = context.rule_set.prose_language
        if language is None:
            return
        # Only a sentence the other language outweighs meets the minimum, so only its count weighs on it.
        for counted in _counted_sentences(unit, language, context):
            if counted.native and counted.outweighs(language):
                yield Measurement(_MIN_FOREIGN_BY_SCRIPT[language.foreign_script], counted.foreign_run)


class ForeignScriptCharacterRule(Rule[ProseUnit]):
    metadata = RuleMetadata(
        rule_id='foreign-script-character',
        summary='Chinese prose keeps to the written form the project declares, Traditional or Simplified.',
        fix_kind=FixKind.REWRITE,
    )
    surface = ProseUnit

    def check(self, unit: ProseUnit, context: RuleContext) -> typing.Iterable[Diagnostic]:
        language = context.rule_set.prose_language
        if language is None or not language.foreign_characters or not unit.is_own_prose:
            return
        for line in unit.prose_lines():
            spans = protected_spans(line.text)
            found = [
                offset
                for offset, character in enumerate(line.text)
                if character in language.foreign_characters and not is_protected(offset, spans)
            ]
            if not found:
                continue
            characters = ' '.join(dict.fromkeys(line.text[offset] for offset in found))
            yield Diagnostic(
                rule_id=self.metadata.rule_id,
                range=line.span(found[0], found[-1] + 1),
                message=(
                    f'The characters {characters} belong to another written form of Chinese, '
                    f'and the project writes {language.name}. Write each in {language.name}, '
                    'choosing by meaning where one character stands for more than one.'
                ),
                fix=Fix.rewrite(),
            )


@dataclasses.dataclass(frozen=True, slots=True)
class _CountedSentence:
    """A sentence with how much of it is in the declared language and how much in the other one."""

    text: str
    native: int
    foreign: int
    # The most foreign units in a row, as a phrase or a clause in the other language runs.
    foreign_run: int

    def outweighs(self, language: ProseLanguage) -> bool:
        return self.foreign > self.native * language.foreign_weight

    def is_foreign(self, language: ProseLanguage, minimum: int) -> bool:
        if not self.native:
            return self.foreign >= _WHOLLY_FOREIGN_MINIMUM
        return self.foreign_run >= minimum and self.outweighs(language)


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
            yield _CountedSentence(
                sentence.text,
                native=language.script.count(judged),
                foreign=language.foreign_script.count(judged),
                foreign_run=language.foreign_script.longest_run(judged),
            )


# Code, a URL, a quotation, and a parenthetical may each hold text in its source language, so none is counted.
def _judged_text(sentence: str) -> str:
    spans = protected_spans(sentence)
    unprotected = ''.join(' ' if is_protected(offset, spans) else text for offset, text in enumerate(sentence))
    # Each pass takes out the innermost parentheticals, so one holding another, as (UTF-8) does, goes whole.
    while (stripped := _PARENTHETICAL.sub(' ', unprotected)) != unprotected:
        unprotected = stripped
    return unprotected
