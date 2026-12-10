import pathlib

import autocorrect_py

from ...domain.models.diagnostic import Diagnostic, Fix, Severity
from ...domain.models.document import Document
from ...domain.models.position import SourceRange
from ...domain.models.prose_map import ProseMap
from ...domain.models.text import TextEdit
from ...domain.ports.external_linter import ExternalLinter


_RULE_ID = 'autocorrect.Spacing'
_CONFIG_PATH = pathlib.Path('.autocorrectrc')
# Each stretch of prose is read as Markdown, whose grammar leaves a code span or a link target inside it alone.
_PROSE_PATH = 'prose.md'


class AutoCorrectLinter(ExternalLinter):
    """Runs AutoCorrect on each stretch of prose alone and offers its spacing fixes as edits to that stretch.

    It never sees the code around the prose, so it cannot change a string literal, and each input stays small.
    """

    name = 'autocorrect'

    def __init__(self, config_path: pathlib.Path = _CONFIG_PATH) -> None:
        self._config_path = config_path
        self._config_loaded = False

    def is_available(self) -> bool:
        """Always true, since AutoCorrect arrives as a Python dependency rather than a separate install."""
        return True

    def run(self, document: Document, prose_map: ProseMap) -> tuple[Diagnostic, ...]:
        self._load_config()
        source = document.text.encode('utf-8')
        diagnostics: list[Diagnostic] = []
        for region in prose_map.editable:
            original = source[region.start : region.end].decode('utf-8')
            # Its grammar can give up on a stretch it cannot read, which must not stop the run.
            try:
                corrected = autocorrect_py.format_for(original, _PROSE_PATH)
            except ValueError:
                continue
            if corrected != original:
                diagnostics.append(self._diagnostic(region, corrected))
        return tuple(diagnostics)

    # The command line tool reads .autocorrectrc from the working directory, so the library does the same.
    # The config is global to the library, so it loads once.
    def _load_config(self) -> None:
        if self._config_loaded:
            return
        self._config_loaded = True
        try:
            config_text = self._config_path.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            return
        autocorrect_py.load_config(config_text)  # pyright: ignore[reportAttributeAccessIssue]

    def _diagnostic(self, region: SourceRange, corrected: str) -> Diagnostic:
        return Diagnostic(
            rule_id=_RULE_ID,
            range=region,
            message='Spacing or punctuation between CJK and Latin text needs correcting.',
            severity=Severity.ERROR,
            fix=Fix.targeted(TextEdit(region, corrected)),
            source=self.name,
        )
