import configparser
import dataclasses
import importlib.util
import pathlib
import shutil
import subprocess
import sys
import typing

import pydantic

from ...domain.models.diagnostic import SEVERITY_BY_NAME, Diagnostic, Fix, Severity
from ...domain.models.document import Document
from ...domain.models.position import Position, SourceRange
from ...domain.models.prose import code_spans
from ...domain.models.prose_map import ProseMap
from ...domain.ports.external_linter import ExternalLinter
from .source_path import as_known_path


_TIMEOUT_SECONDS = 30
# A run over many files reads them in batches short enough for any command line, each given more time.
_BATCH_SIZE = 200
_BATCH_TIMEOUT_SECONDS = 300
# The first run of the vale extra downloads the binary, which a slow link can take minutes over.
_PREPARE_TIMEOUT_SECONDS = 900
_BUNDLED_CONFIG = pathlib.Path(__file__).resolve().parents[2] / 'vale' / 'vale.ini'
# Vale exits with this code when its own search finds no config.
_NO_CONFIG_CODE = 'E100'
# Vale warns with this code when a grammar a config needs is missing, and then finds comments by their delimiters.
_MISSING_GRAMMAR_CODE = 'W101'
# Where `vale sync` puts each grammar, under the config's styles.
_GRAMMARS_FOLDER = pathlib.Path('config') / 'grammars'
# What a run on the bundled config says while its grammars are missing.
_UNFETCHED_GRAMMARS = (
    'vale: the grammars of the bundled config are not fetched yet, so Vale found comments by their delimiters '
    'and may have missed some. Run subedit again with a network connection to fetch them.'
)
# The vale extra's placeholder is smaller than this until the real binary replaces it.
_PLACEHOLDER_BYTES = 1000


class ValeAlert(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(frozen=True, extra='ignore')

    check: str = pydantic.Field(alias='Check')
    message: str = pydantic.Field(alias='Message')
    line: int = pydantic.Field(alias='Line', ge=1)
    span: tuple[int, int] = pydantic.Field(default=(1, 1), alias='Span')
    severity: str = pydantic.Field(default='error', alias='Severity')

    @property
    def resolved_severity(self) -> Severity:
        return SEVERITY_BY_NAME.get(self.severity, Severity.ERROR)


class ValeReport(pydantic.RootModel[dict[str, list[ValeAlert]]]):
    @classmethod
    def parse(cls, payload: str) -> tuple[ValeAlert, ...]:
        return tuple(alert for alerts in cls.by_path(payload).values() for alert in alerts)

    @classmethod
    def by_path(cls, payload: str) -> dict[str, tuple[ValeAlert, ...]]:
        """The alerts Vale found in each file, under the path it was given."""
        try:
            report = cls.model_validate_json(payload or '{}')
        except pydantic.ValidationError:
            return {}
        return {path: tuple(alerts) for path, alerts in report.root.items()}


class ValeLinter(ExternalLinter):
    """Runs Vale with the repository's own config, or with the bundled subedit style when it has none."""

    name = 'vale'

    def __init__(
        self,
        executable: str | None = None,
        fallback_config: pathlib.Path = _BUNDLED_CONFIG,
        aliases: typing.Mapping[str, str] | None = None,
    ) -> None:
        self._executable = executable or _default_executable()
        self._aliases = dict(aliases or {})
        self._fallback_config = fallback_config
        self._needs_fallback = False
        # What a batch found in each file, by its resolved path.
        self._read_ahead: dict[str, _ReadAhead] = {}
        # Each notice once, in the order Vale gave it.
        self._notices: dict[str, None] = {}

    def is_available(self) -> bool:
        return shutil.which(self._executable) is not None and _launcher_is_ready()

    def prepare(self) -> None:
        """Let the vale extra finish its download and fetch the bundled config's grammars.

        Progress goes to stderr, so a waiting command shows why, and stdout stays free for a draft.
        """
        if shutil.which(self._executable) is None:
            return
        if not _launcher_is_ready() and not _wait_for([self._executable, '--version'], subprocess.DEVNULL):
            return
        if not _lacks_grammars(self._fallback_config):
            return
        # Vale draws its progress on stdout.
        _wait_for([self._executable, f'--config={self._fallback_config}', 'sync'], _stderr_or_nothing())

    def notices(self) -> tuple[str, ...]:
        return tuple(self._notices)

    def read_ahead(self, documents: typing.Sequence[Document]) -> None:
        """Lint every document whose file holds its text in one Vale run per batch, rather than one run per file.

        A document whose text runs ahead of its file, such as one a fix changed, is still linted alone.
        """
        if not self.is_available():
            return
        on_disk = [document for document in documents if self._reads_from_disk(document)]
        for start in range(0, len(on_disk), _BATCH_SIZE):
            batch = on_disk[start : start + _BATCH_SIZE]
            paths = [str(document.path.resolve()) for document in batch]
            payload = self._lint(paths, None, _BATCH_TIMEOUT_SECONDS)
            if payload is None:
                continue
            found = ValeReport.by_path(payload)
            for path, document in zip(paths, batch, strict=True):
                self._read_ahead[path] = _ReadAhead(document.text, found.get(path, ()))

    def run(self, document: Document, prose_map: ProseMap) -> tuple[Diagnostic, ...]:
        if not self.is_available():
            return ()
        read = self._read_ahead.pop(str(document.path.resolve()), None)
        if read is not None and read.text == document.text:
            return self._decode(document, read.alerts)
        # The text goes in on stdin, because during a fix it is ahead of what the file on disk holds.
        # The path still selects the config sections, and Vale matches them exactly as for a file.
        source_path = as_known_path(document.path, self._aliases)
        payload = self._lint([f'--path={source_path}'], document.text, _TIMEOUT_SECONDS)
        return () if payload is None else self._decode(document, ValeReport.parse(payload))

    # A repository with no config of its own gets the bundled one, and every later run skips the miss.
    def _lint(self, arguments: list[str], text: str | None, timeout: int) -> str | None:
        if not self._needs_fallback:
            process = self._run_vale(arguments, text, timeout)
            if process is None:
                return None
            if _NO_CONFIG_CODE not in process.stderr:
                self._note_lacks_grammars(process.stderr)
                return process.stdout
            self._needs_fallback = True
            if _lacks_grammars(self._fallback_config):
                self._notices[_UNFETCHED_GRAMMARS] = None
        process = self._run_vale([f'--config={self._fallback_config}', *arguments], text, timeout)
        return None if process is None else process.stdout

    # The repository's own config is the author's to fix, so Vale's own advice passes through.
    def _note_lacks_grammars(self, stderr: str) -> None:
        for line in stderr.splitlines():
            if line.startswith(_MISSING_GRAMMAR_CODE):
                self._notices[f'vale: {line.strip()}'] = None

    def _run_vale(
        self, arguments: list[str], text: str | None, timeout: int
    ) -> subprocess.CompletedProcess[str] | None:
        try:
            return subprocess.run(  # noqa: S603
                [self._executable, '--no-exit', '--output=JSON', *arguments],
                input=text or '',
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None

    # A file Vale reads by its own name must hold the text, and carry an extension Vale knows without an alias.
    def _reads_from_disk(self, document: Document) -> bool:
        if as_known_path(document.path, self._aliases) != str(document.path):
            return False
        try:
            return document.path.is_file() and document.path.read_text(encoding='utf-8') == document.text
        except (OSError, UnicodeDecodeError):
            return False

    def _decode(self, document: Document, alerts: tuple[ValeAlert, ...]) -> tuple[Diagnostic, ...]:
        diagnostics: list[Diagnostic] = []
        for alert in alerts:
            diagnostic = self._to_diagnostic(document, alert)
            if diagnostic is not None:
                diagnostics.append(diagnostic)
        return tuple(diagnostics)

    def _to_diagnostic(self, document: Document, alert: ValeAlert) -> Diagnostic | None:
        start_column, end_column = alert.span
        if _inside_code_span(document, alert.line, start_column):
            return None
        try:
            start_offset = document.positions.to_offset(Position(alert.line - 1, start_column - 1))
            end_offset = document.positions.to_offset(Position(alert.line - 1, end_column))
        except ValueError:
            return None
        return Diagnostic(
            rule_id=alert.check,
            range=SourceRange(start_offset, max(start_offset, end_offset)),
            message=alert.message,
            severity=alert.resolved_severity,
            fix=Fix.rewrite(),
            source=self.name,
        )


# Vale ignores a code span only in markup, so in a source file it reads the code inside one as prose.
def _inside_code_span(document: Document, line: int, column: int) -> bool:
    lines = document.text.split('\n')
    if not 0 < line <= len(lines):
        return False
    return any(start < column <= end for start, end in code_spans(lines[line - 1]))


# The vale extra installs its launcher beside this interpreter, which uvx does not put on PATH.
def _default_executable() -> str:
    return shutil.which('vale', path=str(pathlib.Path(sys.executable).parent)) or 'vale'


# Whether a grammar the config names is missing, as each is until `vale sync` puts it beside the styles.
def _lacks_grammars(config: pathlib.Path) -> bool:
    parser = configparser.ConfigParser(interpolation=None)
    try:
        # Vale's global settings come before any section, which configparser needs a header for.
        parser.read_string('[global]\n' + config.read_text(encoding='utf-8'))
    except (OSError, configparser.Error):
        return False
    settings = parser['global']
    folder = config.parent / settings.get('StylesPath', '') / _GRAMMARS_FOLDER
    names = [name.strip() for name in settings.get('Grammars', '').split(',') if name.strip()]
    return any(not (folder / f'{name}.wasm').is_file() for name in names)


def _wait_for(command: list[str], stdout: int) -> bool:
    try:
        subprocess.run(command, stdout=stdout, check=False, timeout=_PREPARE_TIMEOUT_SECONDS)  # noqa: S603
    except (OSError, subprocess.TimeoutExpired):
        return False
    return True


# A captured stderr, as under a test, has no descriptor for a child process to write to.
def _stderr_or_nothing() -> int:
    try:
        return sys.stderr.fileno()
    except (OSError, ValueError, AttributeError):
        return subprocess.DEVNULL


# The vale extra downloads the real binary on its first run, in place of a small placeholder.
# Until that lands, Vale counts as missing, so an edit never waits on a download.
def _launcher_is_ready() -> bool:
    spec = importlib.util.find_spec('vale')
    if spec is None or spec.origin is None:
        return True
    placeholder = pathlib.Path(spec.origin).parent / 'vale_bin'
    try:
        return placeholder.stat().st_size >= _PLACEHOLDER_BYTES
    except OSError:
        return True


# The text Vale read in a file and what it found there, which serve a run only while the text is unchanged.
@dataclasses.dataclass(frozen=True, slots=True)
class _ReadAhead:
    text: str
    alerts: tuple[ValeAlert, ...]
