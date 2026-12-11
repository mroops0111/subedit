import pathlib
import subprocess
import typing

from subedit.application import Fixer, Linter, ReportAggregator, RuleEngine
from subedit.domain import (
    CommentGroup,
    Document,
    ExternalLinter,
    ProseMap,
    Report,
    Rule,
    RuleSet,
    RuleSettings,
    SourceRange,
    TextEdit,
    apply_edits,
)
from subedit.domain.models.rule_set import DEFAULT_LINE_WIDTH
from subedit.infrastructure import ALL_RULES, COMMENT_PARSER, DEFAULT_PARSER


REPOSITORY_ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = REPOSITORY_ROOT / 'tests' / 'fixtures'
SUFFIXES = {
    'python': '.py',
    'typescript': '.ts',
    'tsx': '.tsx',
    'javascript': '.js',
    'yaml': '.yml',
    'json': '.json',
    'markdown': '.md',
}


def document(text: str, language_id: str = 'python') -> Document:
    """A document in memory, named for its language so the parser reads it as one."""
    return Document(uri=f'file:///a{SUFFIXES[language_id]}', text=text, language_id=language_id)


def comments(text: str, language_id: str = 'python') -> tuple[CommentGroup, ...]:
    """The comment groups the parser finds in source text of a language."""
    return COMMENT_PARSER.parse(document(text, language_id))


def markdown(text: str) -> Document:
    """A Markdown document in memory."""
    return document(text, 'markdown')


def commit_message(text: str) -> Document:
    """A commit message in memory, named as git names the file it writes for the editor."""
    return Document(uri='file:///repository/.git/COMMIT_EDITMSG', text=text, language_id='git-commit')


def committed_message(text: str) -> Document:
    """A message read back from git's history, after git's cleanup, named as subedit names one."""
    return Document(uri='file:///repository/.git/abc1234/COMMITTED_MSG', text=text, language_id='git-committed')


def text_at(subject: Document, ranges: typing.Iterable[SourceRange]) -> list[str]:
    """The text each range covers, which a range counts in bytes of the encoded document."""
    source = subject.text.encode('utf-8')
    return [source[region.start : region.end].decode('utf-8') for region in ranges]


def prose_map(subject: Document) -> ProseMap:
    """Where the parser finds prose in a document, as the aggregator hands it to an outside checker."""
    return Linter(DEFAULT_PARSER, RuleEngine(())).inspect(subject, RuleSet(enabled_rule_ids=frozenset())).prose_map


def editable_text(subject: Document) -> list[str]:
    """The text the prose map lets an outside checker read and edit, in order."""
    return text_at(subject, prose_map(subject).editable)


def rule_ids(rules: typing.Iterable[Rule[typing.Any]]) -> frozenset[str]:
    """The IDs of the rules given, to enable exactly those."""
    return frozenset(rule.metadata.rule_id for rule in rules)


def rule_set(
    enabled: typing.Iterable[str] = rule_ids(ALL_RULES),
    width: int = DEFAULT_LINE_WIDTH,
    settings: typing.Mapping[str, RuleSettings] | None = None,
) -> RuleSet:
    """A rule set enabling the IDs given, every native rule by default, with each rule's settings by its ID."""
    return RuleSet(enabled_rule_ids=frozenset(enabled), line_width=width, settings=settings or {})


def lint(
    subject: Document,
    rules: RuleSet | None = None,
    engine: tuple[Rule[typing.Any], ...] = ALL_RULES,
    checkers: tuple[ExternalLinter, ...] = (),
) -> Report:
    """What subedit reports on a document and those embedded in it, under every native rule unless told otherwise."""
    return ReportAggregator(Linter(DEFAULT_PARSER, RuleEngine(engine)), checkers).run(subject, rules or rule_set())


def found(report: Report) -> list[str]:
    """The rule ID of each finding, in the order reported."""
    return [diagnostic.rule_id for diagnostic in report.diagnostics]


def fixed(
    subject: Document,
    rules: RuleSet | None = None,
    engine: tuple[Rule[typing.Any], ...] = ALL_RULES,
    checkers: tuple[ExternalLinter, ...] = (),
) -> str:
    """The document's text once the fixer has applied every mechanical fix."""
    fixer = Fixer(Linter(DEFAULT_PARSER, RuleEngine(engine)), checkers)
    return fixer.run(subject, rules or rule_set()).document.text


def first_fix_applied(text: str, report: Report) -> str:
    """The text with only the first mechanical fix applied, to check one rule's edit on its own."""
    edits = tuple(edit for item in report.mechanical if item.fix for edit in item.fix.edits)
    return apply_edits(text, edits[:1]) if edits else text


def edit(start: int = 0, end: int = 1, new_text: str = 'x') -> TextEdit:
    """An edit replacing the bytes from start to end."""
    return TextEdit(SourceRange(start, end), new_text)


class Project:
    """A throwaway repository on disk, so a test writes only the files it is about."""

    def __init__(self, root: pathlib.Path) -> None:
        self.root = root

    def write(self, name: str, body: str) -> pathlib.Path:
        """Write a file under the repository, with any folders it needs, and return its path."""
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding='utf-8')
        return path

    def git(self, *arguments: str) -> str:
        """Run git in the repository, with an author set so a commit needs no global config."""
        identity = ('-c', 'user.name=Subedit Test', '-c', 'user.email=test@example.com')
        completed = subprocess.run(
            ['git', *identity, *arguments], cwd=self.root, check=True, capture_output=True, text=True
        )
        return completed.stdout
