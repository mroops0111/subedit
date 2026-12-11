import bisect
import pathlib
import re

import autocorrect_py

from ...domain.models.diagnostic import Diagnostic, Fix, Severity
from ...domain.models.document import Document
from ...domain.models.position import SourceRange
from ...domain.models.prose_map import ProseMap
from ...domain.models.text import TextEdit
from ...domain.ports.external_linter import ExternalLinter


_RULE_ID = 'autocorrect.Spacing'
_CONFIG_PATH = pathlib.Path('.autocorrectrc')
# Each line of prose is read as Markdown, whose grammar leaves a code span or a link target inside it alone.
_PROSE_PATH = 'prose.md'

# AutoCorrect's own directive turns it off, for the rules it names or for all, until one turns it on.
# Each line is read alone, so the directive in force goes ahead of it, and AutoCorrect applies it as it would.
_DIRECTIVE = re.compile(
    rb'autocorrect-(?:(?P<disable>disable)|enable)(?:[ \t]+[a-z][\w-]*(?:[ \t]*,[ \t]*[a-z][\w-]*)*)?'
    rb'|autocorrect:[ \t]*(?:(?P<false>false)|true)'
)


class AutoCorrectLinter(ExternalLinter):
    """Runs AutoCorrect on each line of prose alone and offers its spacing fixes as edits to that line.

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
        # A directive counts only in a comment the parser found one in, never in prose or a string that names it.
        directives = [
            (region.start, _as_markdown_comment(match))
            for region in prose_map.directives
            for match in _DIRECTIVE.finditer(source, region.start, region.end)
        ]
        diagnostics: list[Diagnostic] = []
        for region in prose_map.editable:
            original = source[region.start : region.end].decode('utf-8')
            preamble = _directive_in_force(directives, region)
            # Its grammar can give up on a line it cannot read, which must not stop the run.
            try:
                formatted = autocorrect_py.format_for(preamble + original, _PROSE_PATH)
            except ValueError:
                continue
            corrected = formatted.removeprefix(preamble)
            if formatted.startswith(preamble) and corrected != original:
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


# What goes ahead of a line under the directive, itself as a Markdown comment, or nothing for one that turns it on.
def _as_markdown_comment(directive: re.Match[bytes]) -> str:
    if directive['disable'] is None and directive['false'] is None:
        return ''
    return f'<!-- {directive[0].decode("ascii")} -->\n'


# What goes ahead of a line for the last directive before it, which is the one in force there.
def _directive_in_force(directives: list[tuple[int, str]], region: SourceRange) -> str:
    position = bisect.bisect_left(directives, region.start, key=lambda directive: directive[0])
    return directives[position - 1][1] if position else ''
