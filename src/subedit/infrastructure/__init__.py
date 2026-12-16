import pathlib

from ..domain.rules import (
    CommentTooLongRule,
    ContrastFramingRule,
    DiscouragedWordRule,
    FileHeaderCommentRule,
    ForeignLanguageSentenceRule,
    HeadingNotNounPhraseRule,
    HeadingTitleCaseRule,
    HeadingWrappedInBoldRule,
    LineTooLongRule,
    LineTooShortRule,
    ListLabelNotBoldRule,
    ListLabelTitleCaseRule,
    MidClauseBreakRule,
    MidListBreakRule,
    MidSentenceColonRule,
    MissingLeadSentenceRule,
    MissingSectionContentRule,
    MissingSectionRule,
    ParagraphLineBreakRule,
    ParenthesisStyleRule,
    PlainCommentOnPublicRule,
    SectionLevelRule,
    SectionOutOfOrderRule,
    SignatureRestatingTagRule,
    SubjectNotImperativeRule,
    SubjectRunsIntoBodyRule,
    SubjectStyleRule,
    SubjectTooLongRule,
    TableHeaderTitleCaseRule,
    UnbreakableSentenceRule,
    UnexpectedSectionRule,
)
from .baseline_sources import FileBaselineSource, GitRevisionBaselineSource
from .config_sources import CONFIG_NAME, ConfigError, FormatterWidths, TomlConfigSource
from .git import GitHookInstallError, GitHooks, GitRepository
from .linters import AutoCorrectLinter, ValeLinter
from .parsers import (
    COMMITTED_MESSAGE,
    COMMITTED_MESSAGE_NAME,
    JAVASCRIPT,
    JSON,
    MARKDOWN,
    PYTHON,
    TSX,
    TYPESCRIPT,
    YAML,
    CommittedMessageParser,
    CompositeParser,
    EditedMessageParser,
    LanguageProfile,
    MarkdownParser,
    NodeRole,
    TreeSitterParser,
)


LANGUAGES: tuple[LanguageProfile, ...] = (PYTHON, TYPESCRIPT, TSX, JAVASCRIPT, YAML, JSON)
COMMENT_PARSER = TreeSitterParser(LANGUAGES)
DEFAULT_PARSER = CompositeParser((COMMENT_PARSER, MarkdownParser(), EditedMessageParser(), CommittedMessageParser()))

FILE_TYPES = DEFAULT_PARSER.file_types
EXTENSIONS = frozenset(extension for file_type in FILE_TYPES for extension in file_type.extensions)
VENDOR_DIRECTORIES = frozenset(directory for file_type in FILE_TYPES for directory in file_type.vendor_directories)
GENERATED_NAMES = frozenset(name for file_type in FILE_TYPES for name in file_type.generated_names)
PATH_ALIASES = {alias: canonical for file_type in FILE_TYPES for alias, canonical in file_type.aliases.items()}

LAYOUT_RULES = (MidClauseBreakRule(), LineTooLongRule())
REWRITE_RULES = (LineTooShortRule(), UnbreakableSentenceRule(), MidListBreakRule())
STRUCTURAL_RULES = (
    FileHeaderCommentRule(),
    PlainCommentOnPublicRule(LANGUAGES),
    SignatureRestatingTagRule(LANGUAGES),
    CommentTooLongRule(),
)
WORDING_RULES = (
    MidSentenceColonRule(),
    ParenthesisStyleRule(),
    DiscouragedWordRule(),
    ContrastFramingRule(),
    ListLabelTitleCaseRule(),
    ListLabelNotBoldRule(),
)
MARKDOWN_RULES = (
    ParagraphLineBreakRule(),
    HeadingWrappedInBoldRule(),
    HeadingTitleCaseRule(),
    TableHeaderTitleCaseRule(),
    MissingLeadSentenceRule(),
    HeadingNotNounPhraseRule(),
)
TEMPLATE_RULES = (
    MissingSectionRule(),
    UnexpectedSectionRule(),
    SectionOutOfOrderRule(),
    SectionLevelRule(),
    MissingSectionContentRule(),
)
LANGUAGE_RULES = (ForeignLanguageSentenceRule(),)
COMMIT_RULES = (SubjectTooLongRule(), SubjectStyleRule(), SubjectNotImperativeRule(), SubjectRunsIntoBodyRule())
ALL_RULES = (
    LAYOUT_RULES
    + REWRITE_RULES
    + STRUCTURAL_RULES
    + WORDING_RULES
    + LANGUAGE_RULES
    + MARKDOWN_RULES
    + TEMPLATE_RULES
    + COMMIT_RULES
)

DEFAULT_CONFIG_SOURCE = TomlConfigSource(
    tuple(rule.metadata for rule in ALL_RULES),
    FormatterWidths(
        {extension: language.width_settings for language in LANGUAGES for extension in language.extensions}
    ),
    file_types=FILE_TYPES,
    template_file_types=(MARKDOWN,),
)


def language_id_for(path: pathlib.Path) -> str | None:
    """The language id a document is read as, from the file's name or extension."""
    file_type = DEFAULT_PARSER.file_type_for(path)
    return None if file_type is None else file_type.language_id


EXTERNAL_LINTERS = (ValeLinter(aliases=PATH_ALIASES), AutoCorrectLinter())

__all__ = [
    'ALL_RULES',
    'COMMENT_PARSER',
    'COMMITTED_MESSAGE',
    'COMMITTED_MESSAGE_NAME',
    'COMMIT_RULES',
    'CONFIG_NAME',
    'DEFAULT_CONFIG_SOURCE',
    'DEFAULT_PARSER',
    'EXTENSIONS',
    'EXTERNAL_LINTERS',
    'FILE_TYPES',
    'GENERATED_NAMES',
    'JAVASCRIPT',
    'JSON',
    'LANGUAGES',
    'LANGUAGE_RULES',
    'LAYOUT_RULES',
    'MARKDOWN_RULES',
    'PATH_ALIASES',
    'PYTHON',
    'REWRITE_RULES',
    'STRUCTURAL_RULES',
    'TSX',
    'TYPESCRIPT',
    'VENDOR_DIRECTORIES',
    'WORDING_RULES',
    'YAML',
    'AutoCorrectLinter',
    'CompositeParser',
    'ConfigError',
    'FileBaselineSource',
    'GitHookInstallError',
    'GitHooks',
    'GitRepository',
    'GitRevisionBaselineSource',
    'LanguageProfile',
    'MarkdownParser',
    'NodeRole',
    'TomlConfigSource',
    'TreeSitterParser',
    'ValeLinter',
    'language_id_for',
]
