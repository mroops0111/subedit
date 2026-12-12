import abc
import dataclasses
import enum

from .prose import Sentence
from .reflow import BreakPolicy, breaks_at_a_colon, fits, is_legal, keeps_given, strands_stub


class PlacementKind(enum.Enum):
    """How a sentence sits among the lines reflow lays out, a closed set every handler picks from."""

    # A whole sentence that fits waits to share lines with the ones beside it.
    SHARED = 'shared'
    # The sentence takes lines of its own.
    OWN_LINES = 'own-lines'
    # Lines that never end a sentence stay as written, one note a line.
    NOTES = 'notes'
    # No layout the checks accept exists, so the whole text keeps the layout it has.
    ABANDONED = 'abandoned'


@dataclasses.dataclass(frozen=True, slots=True)
class SentencePlacement:
    """Where a sentence goes, with the lines it takes, which a shared or an abandoned sentence leaves empty."""

    kind: PlacementKind
    lines: tuple[str, ...] = ()


@dataclasses.dataclass(frozen=True, slots=True)
class SentenceCase:
    """A sentence with the two layouts reflow weighs for it, the author's and the best one it can find.

    The author's lines are None when the sentence shares a line with another one as written.
    """

    sentence: Sentence
    given_lines: tuple[str, ...] | None
    best_lines: tuple[str, ...]
    budgets: tuple[int, int]
    policy: BreakPolicy
    is_summary: bool


class PlacementHandler(abc.ABC):
    """One handler in the chain that places a sentence, which places it or passes it to the next handler.

    Each handler places only the sentences its own test admits.
    The order settles which one wins when more than one would.
    """

    def __init__(self, next_handler: 'PlacementHandler | None' = None) -> None:
        self._next_handler = next_handler

    @abc.abstractmethod
    def handle(self, case: SentenceCase) -> SentencePlacement:
        """Place the sentence, or pass it to the next handler when this one does not place it."""
        ...

    def _pass_to_next_handler(self, case: SentenceCase) -> SentencePlacement:
        if self._next_handler is None:
            raise ValueError('No handler placed the sentence, so the chain needs a last handler that places every one')
        return self._next_handler.handle(case)


# A whole sentence that fits one line shares lines, unless it needs its author first.
# A summary keeps its line to itself, and a colon ending one of the author's lines waits for its rewrite.
# Text with no ending shares only a line its author already set it on beside another sentence.
class _SharedLineHandler(PlacementHandler):
    def handle(self, case: SentenceCase) -> SentencePlacement:
        if not self._shares(case):
            return self._pass_to_next_handler(case)
        return SentencePlacement(PlacementKind.SHARED)

    def _shares(self, case: SentenceCase) -> bool:
        if case.is_summary or len(case.best_lines) != 1 or not fits(case.best_lines, case.budgets):
            return False
        if case.given_lines is not None and breaks_at_a_colon(case.given_lines):
            return False
        return case.sentence.is_terminated or case.given_lines is None


# Lines that never end a sentence read as terse notes, one a line, and stay as written while they fit.
class _TerseNotesHandler(PlacementHandler):
    def handle(self, case: SentenceCase) -> SentencePlacement:
        given_lines = case.given_lines
        if case.is_summary or case.sentence.is_terminated or given_lines is None or len(given_lines) < 2:
            return self._pass_to_next_handler(case)
        if not fits(given_lines, case.budgets):
            return self._pass_to_next_handler(case)
        return SentencePlacement(PlacementKind.NOTES, given_lines)


# The author's layout stays when it is legal and takes no more lines than the best one.
class _AuthorLayoutHandler(PlacementHandler):
    def handle(self, case: SentenceCase) -> SentencePlacement:
        given_lines = case.given_lines
        if not given_lines or not keeps_given(given_lines, case.best_lines, case.budgets, case.policy.stub_floor):
            return self._pass_to_next_handler(case)
        return SentencePlacement(PlacementKind.OWN_LINES, given_lines)


# The best layout reflow finds goes in when it is legal.
class _BestLayoutHandler(PlacementHandler):
    def handle(self, case: SentenceCase) -> SentencePlacement:
        if not is_legal(case.best_lines, case.budgets, case.policy.stub_floor):
            return self._pass_to_next_handler(case)
        return SentencePlacement(PlacementKind.OWN_LINES, case.best_lines)


# A sentence with no legal layout needs its author, so it keeps the lines its author gave it.
class _AwaitingRewriteHandler(PlacementHandler):
    def handle(self, case: SentenceCase) -> SentencePlacement:
        if not case.given_lines or is_legal(case.best_lines, case.budgets, case.policy.stub_floor):
            return self._pass_to_next_handler(case)
        return SentencePlacement(PlacementKind.OWN_LINES, case.given_lines)


# A sentence with no lines of its own, whose only layout strands a stub, leaves the whole text for its rewrite.
class _StrandedStubHandler(PlacementHandler):
    def handle(self, case: SentenceCase) -> SentencePlacement:
        if case.given_lines or not strands_stub(case.best_lines, case.policy.stub_floor):
            return self._pass_to_next_handler(case)
        if is_legal(case.best_lines, case.budgets, case.policy.stub_floor):
            return self._pass_to_next_handler(case)
        return SentencePlacement(PlacementKind.ABANDONED)


# The last handler places every sentence it gets on the best layout, and a line past the width waits for its rewrite.
class _OverflowHandler(PlacementHandler):
    def handle(self, case: SentenceCase) -> SentencePlacement:
        return SentencePlacement(PlacementKind.OWN_LINES, case.best_lines)


# Shared lines come first, then notes, the author's layout, the best one, and last a layout that waits for its author.
PLACEMENT_CHAIN: PlacementHandler = _SharedLineHandler(
    _TerseNotesHandler(
        _AuthorLayoutHandler(_BestLayoutHandler(_AwaitingRewriteHandler(_StrandedStubHandler(_OverflowHandler()))))
    )
)
