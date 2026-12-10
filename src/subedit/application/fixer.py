import dataclasses
import typing

from ..domain.models.diagnostic import Diagnostic, FixKind, Report
from ..domain.models.document import Document
from ..domain.models.rule_set import RuleSet
from ..domain.models.text import TextEdit, apply_edits
from ..domain.ports.external_linter import ExternalLinter
from .linter import Linter
from .report_aggregator import ReportAggregator


_MAX_ROUNDS = 10


@dataclasses.dataclass(frozen=True, slots=True)
class FixResult:
    """The fixed document, the findings left in it, and how much the fixer changed."""

    document: Document
    report: Report
    round_count: int
    applied_edit_count: int

    @property
    def has_changes(self) -> bool:
        return self.applied_edit_count > 0

    @property
    def unresolved_findings(self) -> tuple[Diagnostic, ...]:
        return self.report.blocking


class Fixer:
    """Applies mechanical fixes in rounds, targeted edits before reflow, until none remain."""

    def __init__(
        self,
        linter: Linter,
        external_linters: tuple[ExternalLinter, ...] = (),
        max_rounds: int = _MAX_ROUNDS,
    ) -> None:
        # External findings join every round, so an edit they carry is applied like a native one.
        self._aggregator = ReportAggregator(linter, external_linters)
        self._max_rounds = max_rounds

    def read_ahead(self, documents: typing.Sequence[Document], rules_for: typing.Callable[[Document], RuleSet]) -> None:
        """Let each checker read the documents a run will fix all at once, which serves each one's first round."""
        self._aggregator.read_ahead(documents, rules_for)

    def run(self, document: Document, rule_set: RuleSet) -> FixResult:
        working_document = document
        applied_edit_count = 0
        round_count = 0
        report = self._aggregator.run(working_document, rule_set)

        while round_count < self._max_rounds:
            edits = self._next_edits(report)
            if not edits:
                break
            working_document = working_document.with_text(apply_edits(working_document.text, edits))
            applied_edit_count += len(edits)
            round_count += 1
            report = self._aggregator.run(working_document, rule_set)

        return FixResult(
            document=working_document, report=report, round_count=round_count, applied_edit_count=applied_edit_count
        )

    def _next_edits(self, report: Report) -> tuple[TextEdit, ...]:
        for mechanical_kind in (FixKind.TARGETED, FixKind.REFLOW):
            edits = self._without_overlaps(report.by_fix_kind(mechanical_kind))
            if edits:
                return edits
        return ()

    def _without_overlaps(self, diagnostics: tuple[Diagnostic, ...]) -> tuple[TextEdit, ...]:
        candidate_edits = [edit for diagnostic in diagnostics if diagnostic.fix for edit in diagnostic.fix.edits]
        candidate_edits.sort(key=lambda edit: (edit.range.start, edit.range.end))
        accepted_edits: list[TextEdit] = []
        for edit in candidate_edits:
            if accepted_edits and accepted_edits[-1].range.overlaps(edit.range):
                continue
            accepted_edits.append(edit)
        return tuple(accepted_edits)
