import collections
import dataclasses
import typing

from ..domain.models.baseline import Baseline
from ..domain.models.diagnostic import Diagnostic, Report
from ..domain.models.document import Document
from ..domain.models.position import SourceRange
from ..domain.models.prose_map import ProseMap
from ..domain.models.rule_set import RuleSet
from ..domain.ports.external_linter import ExternalLinter
from .linter import Linter


class ReportAggregator:
    """Joins the native report with what each outside checker finds in prose, as the project configures it."""

    def __init__(self, linter: Linter, external_linters: tuple[ExternalLinter, ...] = ()) -> None:
        self._linter = linter
        self._external_linters = external_linters

    def read_ahead(self, documents: typing.Sequence[Document], rules_for: typing.Callable[[Document], RuleSet]) -> None:
        """Let each checker read the documents a run will check all at once, for one that starts slowly."""
        checked = [
            document for document in documents if not rules_for(document).for_language(document.language_id).is_off
        ]
        for external_linter in self._external_linters:
            external_linter.read_ahead(checked)

    def run(self, document: Document, rule_set: RuleSet) -> Report:
        """Check a document with every rule and checker, and each document embedded in it the same way, mapped back."""
        return self._run(document, rule_set, fragment=False)

    # Each document, an embedded one too, is checked under its own surface's rules,
    # so a Python block in Markdown follows what the project sets for comments.
    def _run(self, document: Document, project_rules: RuleSet, *, fragment: bool) -> Report:
        rule_set = project_rules.for_language(document.language_id)
        if rule_set.is_off:
            return Report()
        inspection = self._linter.inspect(document, rule_set, fragment=fragment)
        report = inspection.report.merged_with(self._external_report(document, inspection.prose_map, rule_set))
        for embedding in inspection.embeddings:
            embedded_report = self._run(embedding.document, project_rules, fragment=True)
            mapped = tuple(embedding.embedded.host_diagnostic(item) for item in embedded_report.diagnostics)
            report = report.merged_with(Report(mapped, embedded_report.unavailable_sources))
        if document.baseline is None:
            return report
        changed_lines = document.baseline.changed_ranges(document.text)
        new = self._whole_file_findings_new_since(document, document.baseline, inspection.report, rule_set)
        return _within_change(report, inspection.prose_map, changed_lines, new)

    # A finding on the file as a whole, such as a section the change removed, can sit on a line the change left alone,
    # so the baseline is checked under those rules alone, and each finding it lacks is the change's.
    def _whole_file_findings_new_since(
        self, document: Document, baseline: Baseline, report: Report, rule_set: RuleSet
    ) -> tuple[Diagnostic, ...]:
        whole_file_ids = rule_set.enabled_rule_ids & self._linter.whole_file_rule_ids
        findings = tuple(item for item in report.diagnostics if item.rule_id in whole_file_ids)
        if not findings:
            return ()
        earlier = dataclasses.replace(document, text=baseline.text, baseline=None)
        earlier_rules = dataclasses.replace(rule_set, enabled_rule_ids=whole_file_ids)
        earlier_report = self._linter.inspect(earlier, earlier_rules).report
        return _new_since(findings, document, earlier_report, earlier)

    def _external_report(self, document: Document, prose_map: ProseMap, rule_set: RuleSet) -> Report:
        # A checker keeps only what it finds in prose, so a file with none, such as a lock file, skips them all.
        if not prose_map.prose:
            return Report()
        report = Report()
        missing_sources: list[str] = []
        for external_linter in self._external_linters:
            if not external_linter.is_available():
                missing_sources.append(external_linter.name)
                continue
            found = tuple(item for item in external_linter.run(document, prose_map) if prose_map.admits(item))
            report = report.merged_with(Report(self._configured(found, rule_set)))
        return report.merged_with(Report(unavailable_sources=tuple(missing_sources)))

    # The project's config has the last word on a delegated rule, as it does on a native one.
    def _configured(self, diagnostics: tuple[Diagnostic, ...], rule_set: RuleSet) -> tuple[Diagnostic, ...]:
        configured: list[Diagnostic] = []
        for diagnostic in diagnostics:
            if not rule_set.allows_external(diagnostic.rule_id):
                continue
            severity = rule_set.settings_for(diagnostic.rule_id).severity
            configured.append(dataclasses.replace(diagnostic, severity=severity) if severity else diagnostic)
        return tuple(configured)


# A change to one line of a unit reflows the whole unit, so a unit the change touches is read whole.
# A finding outside every unit, such as in a code block a Markdown file embeds, is kept where its own lines changed.
# A finding on the file as a whole that the baseline lacked is kept wherever it sits.
def _within_change(
    report: Report, prose_map: ProseMap, changed_lines: tuple[SourceRange, ...], new: tuple[Diagnostic, ...]
) -> Report:
    touched = tuple(unit for unit in prose_map.prose if any(unit.overlaps(line) for line in changed_lines))
    regions = touched + changed_lines
    kept = tuple(
        diagnostic
        for diagnostic in report.diagnostics
        if any(_reaches(diagnostic.range, region) for region in regions) or any(diagnostic is item for item in new)
    )
    return dataclasses.replace(report, diagnostics=kept)


# A finding is known by what it says and the text it sits on rather than where, since a change above it moves it.
def _new_since(
    findings: tuple[Diagnostic, ...], document: Document, earlier_report: Report, earlier: Document
) -> tuple[Diagnostic, ...]:
    remaining = collections.Counter(_identity(item, earlier) for item in earlier_report.diagnostics)
    new: list[Diagnostic] = []
    for diagnostic in findings:
        identity = _identity(diagnostic, document)
        if remaining[identity] > 0:
            remaining[identity] -= 1
        else:
            new.append(diagnostic)
    return tuple(new)


def _identity(diagnostic: Diagnostic, document: Document) -> tuple[str, str, bytes]:
    text = document.text.encode('utf-8')[diagnostic.range.start : diagnostic.range.end]
    return diagnostic.rule_id, diagnostic.message, text


def _reaches(found: SourceRange, region: SourceRange) -> bool:
    return found.overlaps(region) or region.start <= found.start < region.end
