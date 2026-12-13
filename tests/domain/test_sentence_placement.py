import pytest

from subedit.domain.models.prose import Sentence
from subedit.domain.models.reflow import BreakPolicy
from subedit.domain.models.sentence_placement import (
    PLACEMENT_CHAIN,
    PlacementHandler,
    PlacementKind,
    SentenceCase,
    SentencePlacement,
)


def test_a_whole_sentence_that_fits_waits_to_share_a_line() -> None:
    case = _case('Run the migration first.', ('Run the migration', 'first.'))
    assert PLACEMENT_CHAIN.handle(case).kind is PlacementKind.SHARED


def test_lines_that_end_no_sentence_stay_as_notes() -> None:
    case = _case('stale entries the rest', ('stale entries', 'the rest'))
    assert PLACEMENT_CHAIN.handle(case) == SentencePlacement(PlacementKind.NOTES, ('stale entries', 'the rest'))


def test_a_sentence_with_no_legal_layout_keeps_the_lines_its_author_gave_it() -> None:
    text = 'This sentence has no comma anywhere and runs well past the width.'
    case = _case(text, ('This sentence has no comma anywhere', 'and runs well past the width.'), width=40)
    assert PLACEMENT_CHAIN.handle(case) == SentencePlacement(PlacementKind.OWN_LINES, case.given_lines or ())


def test_a_handler_put_first_places_the_sentence_before_the_rest() -> None:
    case = _case('Run the migration first.', ('Run the migration', 'first.'))
    placement = _KeepAsWritten(PLACEMENT_CHAIN).handle(case)
    assert placement == SentencePlacement(PlacementKind.OWN_LINES, ('Run the migration', 'first.'))


def test_a_handler_that_passes_on_with_no_next_handler_is_refused() -> None:
    with pytest.raises(ValueError, match='No handler placed the sentence'):
        _PassOn().handle(_case('Run it.', None))


class _KeepAsWritten(PlacementHandler):
    def handle(self, case: SentenceCase) -> SentencePlacement:
        return SentencePlacement(PlacementKind.OWN_LINES, case.given_lines or ())


class _PassOn(PlacementHandler):
    def handle(self, case: SentenceCase) -> SentencePlacement:
        return self._pass_to_next_handler(case)


def _case(text: str, given_lines: tuple[str, ...] | None, width: int = 60) -> SentenceCase:
    sentence = Sentence(text, 0, is_terminated=text.endswith('.'))
    return SentenceCase(sentence, given_lines, (text,), (width, width), BreakPolicy(), is_summary=False)
