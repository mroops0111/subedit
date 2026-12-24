import pathlib
import re

import pytest
from factories import Project

from subedit.domain import ProseLanguage, Severity
from subedit.domain.models.markdown import MarkdownContent
from subedit.infrastructure import (
    ALL_RULES,
    CONFIG_NAME,
    DEFAULT_CONFIG_SOURCE,
    ConfigError,
    TomlConfigSource,
    language_id_for,
)


AVAILABLE = ('mid-clause-break', 'line-too-long', 'line-too-short', 'heading-title-case', 'discouraged-word')

PYPROJECT = 'pyproject.toml'

DECISION_TEMPLATE = (
    '[templates.adr]\n'
    'paths = ["docs/adr/*.md"]\n'
    'strict = false\n'
    'sections = [\n'
    '  { title = "Context", hint = "Say what forces the decision." },\n'
    '  { title = "Decision", strict = false, sections = [{ title = "Options", optional = true, content = ["table"] }] },\n'
    '  { title = "Links", optional = true, lead = false },\n'
    ']\n'
)


GLOB_CASES = [
    pytest.param('docs/*.md', 'docs/guide.md', True, id='one folder'),
    pytest.param('docs/*.md', 'docs/adr/0001.md', False, id='a star stays in its folder'),
    pytest.param('docs/**/*.md', 'docs/adr/0001.md', True, id='two stars span folders'),
    pytest.param('docs/**/*.md', 'docs/guide.md', True, id='two stars span no folder'),
    pytest.param('*.md', 'docs/adr/0001.md', True, id='no slash names a file at any depth'),
    pytest.param('/README.md', 'docs/README.md', False, id='a leading slash anchors at the root'),
    pytest.param('docs/adr/', 'docs/adr/0001.md', True, id='a folder takes in what it holds'),
    pytest.param('vendor', 'vendor/lib/notes.md', True, id='a bare name takes in a folder at any depth'),
    pytest.param('notes.md/', 'notes.md', False, id='a trailing slash names a folder only'),
    pytest.param('[!a]*.md', 'docs/b.md', True, id='a negated class'),
    pytest.param('docs[x/]y.md', 'docs/y.md', False, id='a class never matches a slash'),
    pytest.param('docs[^x]y.md', 'docs/y.md', False, id='a class negated with a caret never matches a slash'),
    pytest.param('docs[+-0]y.md', 'docs/y.md', False, id='a range never matches a slash'),
    pytest.param('[!]a]*.md', 'b.md', True, id='a bracket first in a class is a member'),
    pytest.param('[[:digit:]]*.md', '1-notes.md', True, id='a named class'),
    pytest.param('a\\*b.md', 'axb.md', False, id='a backslash makes a star literal'),
]


def source() -> TomlConfigSource:
    return TomlConfigSource(tuple(rule.metadata for rule in ALL_RULES if rule.metadata.rule_id in AVAILABLE))


def configured(project: Project, body: str, config: str = CONFIG_NAME) -> pathlib.Path:
    """A module in a repository whose config holds the body, which is the path a source resolves its rules for."""
    project.write(config, body)
    return project.write('module.py', '# note\n')


def test_defaults_enable_every_available_rule(tmp_path: pathlib.Path) -> None:
    rules = source().resolve(str(tmp_path))
    assert rules.enabled_rule_ids == frozenset(AVAILABLE)
    assert rules.line_width == 120


def test_configuration_is_found_by_walking_upward(project: Project) -> None:
    nested = project.root / 'a' / 'b'
    nested.mkdir(parents=True)
    configured(project, '[subedit]\nline-width = 88\n')
    assert source().resolve(str(nested / 'module.py')).line_width == 88


def test_a_rule_can_be_switched_off(project: Project) -> None:
    target = configured(project, '[rules]\nmid-clause-break = "off"\n')
    rules = source().resolve(str(target))
    assert not rules.is_enabled('mid-clause-break')
    assert rules.is_enabled('line-too-long')


def test_a_severity_string_is_honoured(project: Project) -> None:
    target = configured(project, '[rules]\nmid-clause-break = "warning"\n')
    rules = source().resolve(str(target))
    assert rules.settings_for('mid-clause-break').severity is Severity.WARNING


def test_a_table_carries_severity_and_options(project: Project) -> None:
    target = configured(project, '[rules]\nline-too-short = { severity = "warning", min-line-width = 30 }\n')
    settings = source().resolve(str(target)).settings_for('line-too-short')
    assert settings.severity is Severity.WARNING
    assert settings.options == {'min-line-width': 30}


def test_a_delegated_rule_can_be_tuned_or_switched_off(project: Project) -> None:
    target = configured(project, '[rules]\n"subedit.EmDash" = "warning"\n"subedit.DateRef" = "off"\n')
    rules = source().resolve(str(target))
    assert rules.settings_for('subedit.EmDash').severity is Severity.WARNING
    assert not rules.allows_external('subedit.DateRef')
    assert rules.allows_external('subedit.Semicolon')


@pytest.mark.parametrize(
    ('body', 'complaint'),
    [
        pytest.param('[subedit]\nline-width = "wide"\n', 'subedit.line-width', id='width'),
        pytest.param(
            '[subedit]\nlinewidth = 88\n', 'subedit.linewidth: is not a setting subedit knows', id='misspelled key'
        ),
        pytest.param('[subedt]\n', 'subedt: is not a setting subedit knows', id='misspelled section'),
        pytest.param(
            '[rules]\nmid-clause-break = false\n', "rules.mid-clause-break: Input should be 'off'", id='boolean'
        ),
        pytest.param(
            '[rules]\nmid-clause-break = { severity = "loud" }\n', 'rules.mid-clause-break.severity', id='severity'
        ),
        pytest.param(
            '[rules]\nline-too-short = { minimum_characters = 30 }\n',
            'minimum_characters: is not an option of line-too-short, it takes min-line-width',
            id='snake case option',
        ),
        pytest.param(
            '[rules]\nmid-clause-break = { width = 3 }\n',
            'is not an option of mid-clause-break, it takes none',
            id='option of a rule with none',
        ),
        pytest.param(
            '[rules]\nline-too-short = { min-line-width = "30" }\n',
            'must be a whole number of zero or more',
            id='option type',
        ),
        pytest.param(
            '[rules]\nheading-title-case = { exceptions = "npm" }\n', 'must be a list of strings', id='list option type'
        ),
        pytest.param(
            '[rules]\nheading-title-case = { style = "ap" }\n', 'must be one of apa, chicago', id='choice option value'
        ),
        pytest.param(
            '[rules]\nheading-title-case = { levels = [0, 2] }\n',
            'must be a list of heading levels from 1 to 6',
            id='heading level',
        ),
        pytest.param(
            '[subedit]\nabbreviations = ["Dept"]\n',
            "'Dept' must be one word ending in its period",
            id='abbreviation without its period',
        ),
        pytest.param(
            '[rules]\nstub-fragment = "off"\n', 'rules.stub-fragment: is not a rule subedit defines', id='old rule name'
        ),
        pytest.param(
            '[rules]\ndiscouraged-word = { replacements = ["utilize"] }\n',
            'must be a table of words',
            id='replacements type',
        ),
        pytest.param(
            '[rules]\ndiscouraged-word = { replacements = { cancel = "cancel out" } }\n',
            'holds none of the words',
            id='replacement that is replaced again',
        ),
        pytest.param(
            '[rules]\nline-too-short = { min-line-characters = 30 }\n',
            'min-line-characters: was renamed min-line-width',
            id='renamed option',
        ),
        pytest.param('[rules\n', "Expected ']'", id='broken toml'),
        pytest.param(
            '[subedit]\nexclude = ["[[:bogus:]]"]\n',
            "subedit.exclude: '[[:bogus:]]' is no glob subedit can read, since it names no class called bogus",
            id='an unreadable exclude glob',
        ),
    ],
)
def test_a_config_written_wrong_names_its_file_and_mistake(project: Project, body: str, complaint: str) -> None:
    target = configured(project, body)
    with pytest.raises(ConfigError, match=re.escape(complaint)) as raised:
        source().resolve(str(target))
    assert CONFIG_NAME in str(raised.value)


def test_a_list_option_reaches_its_rule_as_a_tuple(project: Project) -> None:
    target = configured(project, '[rules]\nheading-title-case = { exceptions = ["npm"] }\n')
    assert source().resolve(str(target)).settings_for('heading-title-case').options == {'exceptions': ('npm',)}


def test_a_project_lists_its_own_abbreviations(project: Project) -> None:
    target = configured(project, '[subedit]\nabbreviations = ["Dept.", "Est."]\n')
    assert source().resolve(str(target)).abbreviations == frozenset({'Dept.', 'Est.'})


def test_a_delegated_rule_table_keeps_options_subedit_cannot_check(project: Project) -> None:
    target = configured(project, '[rules]\n"subedit.EmDash" = { severity = "warning", level = 2 }\n')
    settings = source().resolve(str(target)).settings_for('subedit.EmDash')
    assert settings.severity is Severity.WARNING
    assert settings.options == {'level': 2}


def test_settings_are_read_from_pyproject(project: Project) -> None:
    target = configured(project, '[project]\nname = "x"\n\n[tool.subedit]\nline-width = 96\n', PYPROJECT)
    assert source().resolve(str(target)).line_width == 96


def test_rules_nest_under_the_tool_table_in_pyproject(project: Project) -> None:
    body = '[tool.subedit]\nline-width = 96\n\n[tool.subedit.rules]\nmid-clause-break = "off"\n'
    rules = source().resolve(str(configured(project, body, PYPROJECT)))

    assert not rules.is_enabled('mid-clause-break')
    assert rules.is_enabled('line-too-long')


def test_surfaces_nest_under_the_tool_table_in_pyproject(project: Project) -> None:
    body = '[tool.subedit]\n\n[tool.subedit.surfaces.markdown.rules]\nheading-title-case = "off"\n'
    target = configured(project, body, PYPROJECT)
    rules = DEFAULT_CONFIG_SOURCE.resolve(str(target))
    assert not rules.for_language('markdown').is_enabled('heading-title-case')
    assert rules.is_enabled('heading-title-case')


def test_excludes_are_read_from_pyproject(project: Project) -> None:
    body = '[tool.subedit]\nexclude = ["build/**"]\n'
    assert source().exclude_patterns(str(configured(project, body, PYPROJECT))) == ('build/**',)


def test_a_pyproject_without_our_table_is_ignored(project: Project) -> None:
    target = configured(project, '[project]\nname = "x"\n\n[tool.ruff]\nline-length = 88\n', PYPROJECT)
    assert source().resolve(str(target)).line_width == 120


def test_a_pyproject_that_does_not_parse_and_never_opted_in_is_ignored(project: Project) -> None:
    target = configured(project, '[project\nname = "x"\n', PYPROJECT)
    assert source().resolve(str(target)).enabled_rule_ids == frozenset(AVAILABLE)
    assert not source().is_adopted(str(target))


def test_a_dedicated_file_wins_over_pyproject(project: Project) -> None:
    project.write(PYPROJECT, '[tool.subedit]\nline-width = 96\n')
    target = configured(project, '[subedit]\nline-width = 70\n')
    assert source().resolve(str(target)).line_width == 70


@pytest.mark.parametrize(
    ('file_name', 'body', 'suffix', 'width'),
    [
        ('pyproject.toml', '[tool.ruff]\nline-length = 88\n', '.py', 88),
        ('pyproject.toml', '[tool.black]\nline-length = 100\n', '.py', 100),
        ('ruff.toml', 'line-length = 79\n', '.py', 79),
        ('.prettierrc', '{ "printWidth": 100 }\n', '.ts', 100),
        ('.prettierrc', 'printWidth: 90\nsemi: false\n', '.ts', 90),
        ('.prettierrc.toml', 'printWidth = 110\n', '.tsx', 110),
        ('package.json', '{ "name": "a", "prettier": { "printWidth": 96 } }\n', '.ts', 96),
        (
            'biome.jsonc',
            '{\n  // the schema keeps its URL\n  "$schema": "https://biomejs.dev/schema.json",\n'
            '  "formatter": { "lineWidth": 100, },\n}\n',
            '.ts',
            100,
        ),
    ],
)
def test_the_width_follows_the_project_formatter(
    project: Project, file_name: str, body: str, suffix: str, width: int
) -> None:
    project.write(file_name, body)
    assert DEFAULT_CONFIG_SOURCE.resolve(str(project.root / 'src' / f'a{suffix}')).line_width == width


def test_one_language_formatter_leaves_the_other_language_alone(project: Project) -> None:
    project.write('.prettierrc', '{ "printWidth": 80 }\n')
    assert DEFAULT_CONFIG_SOURCE.resolve(str(project.root / 'a.py')).line_width == 120


def test_a_formatter_left_at_its_default_sets_no_width(project: Project) -> None:
    project.write('pyproject.toml', '[tool.ruff]\ntarget-version = "py311"\n')
    assert DEFAULT_CONFIG_SOURCE.resolve(str(project.root / 'a.py')).line_width == 120


def test_subedit_config_sets_the_width_over_the_formatter(project: Project) -> None:
    project.write('pyproject.toml', '[tool.ruff]\nline-length = 88\n\n[tool.subedit]\nline-width = 100\n')
    assert DEFAULT_CONFIG_SOURCE.resolve(str(project.root / 'a.py')).line_width == 100


def test_code_blocks_are_read_only_where_a_surface_asks(project: Project) -> None:
    project.write(CONFIG_NAME, '[surfaces.markdown]\ncode-blocks = true\n')
    notes = project.write('notes.md', '# Notes\n')

    assert DEFAULT_CONFIG_SOURCE.resolve(str(notes)).for_language('markdown').reads_embedded
    assert not DEFAULT_CONFIG_SOURCE.resolve(str(notes)).reads_embedded, 'only the surface that asks reads them'


def test_code_blocks_set_for_every_surface_say_where_they_moved(project: Project) -> None:
    with pytest.raises(ConfigError, match=re.escape('moved to [surfaces.markdown]')):
        source().resolve(str(configured(project, '[subedit]\ncode-blocks = true\n')))


@pytest.mark.parametrize(('surface', 'name'), [('comments', 'module.py'), ('markdown', 'README.md')])
def test_a_surface_switched_off_is_read_by_nothing(project: Project, surface: str, name: str) -> None:
    project.write(CONFIG_NAME, f'[surfaces]\n{surface} = "off"\n')
    target = project.write(name, '# note\n')
    language_id = language_id_for(target)

    assert language_id is not None
    assert DEFAULT_CONFIG_SOURCE.resolve(str(target)).for_language(language_id).is_off
    assert not DEFAULT_CONFIG_SOURCE.resolve(str(target)).for_language('git-commit').is_off


def test_a_surface_takes_off_or_a_table_and_nothing_else(project: Project) -> None:
    with pytest.raises(ConfigError, match=re.escape('surfaces.markdown')):
        source().resolve(str(configured(project, '[surfaces]\nmarkdown = "warning"\n')))


def test_a_prose_language_set_for_one_surface_reaches_that_surface_alone(project: Project) -> None:
    project.write(CONFIG_NAME, '[surfaces.markdown]\nprose-language = "ja"\n')
    rules = DEFAULT_CONFIG_SOURCE.resolve(str(project.write('notes.md', '# Notes\n')))

    assert rules.for_language('markdown').prose_language == ProseLanguage('ja', 'Jpan')
    assert rules.for_language('python').prose_language is None


def test_a_surface_declares_its_own_prose_language_over_the_projects(project: Project) -> None:
    project.write(CONFIG_NAME, '[subedit]\nprose-language = "ru"\n\n[surfaces.comments]\nprose-language = "en"\n')
    rules = DEFAULT_CONFIG_SOURCE.resolve(str(project.write('notes.md', '# Notes\n')))

    assert rules.for_language('markdown').prose_language == ProseLanguage('ru', 'Cyrl')
    assert rules.for_language('python').prose_language == ProseLanguage('en', 'Latn')


@pytest.mark.parametrize(
    ('tag', 'message'),
    [
        pytest.param('english', "'english' is not a BCP 47 language tag", id='a name'),
        pytest.param('und', "'und' names no language", id='an undetermined language'),
        pytest.param(
            'tlh', "'tlh' names no script Unicode defines, so name one, as in tlh-Latn", id='an unknown script'
        ),
    ],
)
def test_a_prose_language_subedit_cannot_read_is_an_error(project: Project, tag: str, message: str) -> None:
    with pytest.raises(ConfigError, match=re.escape(f'surfaces.markdown.prose-language: {message}')):
        source().resolve(str(configured(project, f'[surfaces.markdown]\nprose-language = "{tag}"\n')))


def commit_message_in(project: Project, body: str) -> pathlib.Path:
    project.write(CONFIG_NAME, body)
    return project.write('.git/COMMIT_EDITMSG', 'Fix it\n')


def test_a_commit_message_takes_gits_width_over_the_projects_code_width(project: Project) -> None:
    target = commit_message_in(project, '[subedit]\nline-width = 120\n')
    assert DEFAULT_CONFIG_SOURCE.resolve(str(target)).line_width == 72
    assert DEFAULT_CONFIG_SOURCE.resolve(str(project.write('module.py', '# note\n'))).line_width == 120


def test_a_width_set_for_a_surface_wins(project: Project) -> None:
    target = commit_message_in(
        project, '[surfaces.commit-messages]\nline-width = 100\n\n[surfaces.comments]\nline-width = 88\n'
    )
    assert DEFAULT_CONFIG_SOURCE.resolve(str(target)).line_width == 100
    assert DEFAULT_CONFIG_SOURCE.resolve(str(project.write('module.py', '# note\n'))).line_width == 88


def test_a_surface_switches_a_rule_for_itself_alone(project: Project) -> None:
    target = commit_message_in(
        project,
        '[rules]\nline-too-short = "off"\n\n[surfaces.commit-messages.rules]\nline-too-short = "error"\nmid-clause-break = "off"\n',
    )
    rules = DEFAULT_CONFIG_SOURCE.resolve(str(target))
    commits, comments = rules.for_language('git-commit'), rules.for_language('python')
    assert (commits.is_enabled('mid-clause-break'), comments.is_enabled('mid-clause-break')) == (False, True)
    assert (commits.is_enabled('line-too-short'), comments.is_enabled('line-too-short')) == (True, False)


def test_a_surface_table_adds_its_options_to_the_projects(project: Project) -> None:
    target = commit_message_in(
        project,
        '[rules.subject-style]\nstyle = "conventional"\n\n'
        '[surfaces.commit-messages.rules.subject-style]\ntypes = ["feat"]\nseverity = "warning"\n',
    )
    settings = DEFAULT_CONFIG_SOURCE.resolve(str(target)).for_language('git-commit').settings_for('subject-style')
    assert settings.options == {'style': 'conventional', 'types': ('feat',)}
    assert settings.severity is Severity.WARNING


@pytest.mark.parametrize(
    ('body', 'complaint'),
    [
        pytest.param(
            '[surfaces.cobol]\nline-width = 72\n', 'surfaces.cobol: is not a surface subedit reads', id='surface'
        ),
        pytest.param(
            '[surfaces.markdown.rules]\nstub-fragment = "off"\n',
            'surfaces.markdown.rules.stub-fragment: is not a rule subedit defines',
            id='rule',
        ),
        pytest.param(
            '[surfaces.markdown.rules]\nheading-title-case = { style = "ap" }\n',
            'surfaces.markdown.rules.heading-title-case.style: must be one of apa, chicago',
            id='option',
        ),
    ],
)
def test_a_surface_written_wrong_names_its_mistake(project: Project, body: str, complaint: str) -> None:
    target = commit_message_in(project, body)
    with pytest.raises(ConfigError, match=re.escape(complaint)):
        DEFAULT_CONFIG_SOURCE.resolve(str(target))


def test_a_config_is_read_again_once_it_changes(project: Project) -> None:
    config_source = source()
    target = configured(project, '[subedit]\nline-width = 88\n')
    assert config_source.resolve(str(target)).line_width == 88

    project.write(CONFIG_NAME, '[subedit]\nline-width = 100\n')

    assert config_source.resolve(str(target)).line_width == 100


def test_a_template_binds_to_the_files_its_paths_match(project: Project) -> None:
    project.write(CONFIG_NAME, DECISION_TEMPLATE)
    rules = DEFAULT_CONFIG_SOURCE.resolve(str(project.write('docs/adr/0001-use-postgres.md', '# Use Postgres\n')))
    template = rules.for_language('markdown').template

    assert template is not None
    assert template.name == 'adr'
    assert [section.title for section in template.sections] == ['Context', 'Decision', 'Links']
    options = template.sections[1].sections[0]
    assert options.optional
    assert options.content == frozenset({MarkdownContent.TABLE})
    assert not template.sections[2].lead
    assert not template.strict
    assert not template.sections[1].strict
    assert template.sections[0].strict
    assert template.level == 2, 'sections sit under the title unless the template says otherwise'


def test_a_file_no_template_matches_has_none(project: Project) -> None:
    project.write(CONFIG_NAME, DECISION_TEMPLATE)
    rules = DEFAULT_CONFIG_SOURCE.resolve(str(project.write('README.md', '# Readme\n')))
    assert rules.for_language('markdown').template is None


def test_a_file_two_templates_match_is_an_error(project: Project) -> None:
    project.write(CONFIG_NAME, DECISION_TEMPLATE + '\n[templates.notes]\npaths = ["docs/**"]\n')
    target = project.write('docs/adr/0001-use-postgres.md', '# Use Postgres\n')
    with pytest.raises(ConfigError, match='templates adr and notes both match'):
        DEFAULT_CONFIG_SOURCE.resolve(str(target))


def test_a_file_of_another_type_is_bound_to_no_template(project: Project) -> None:
    project.write(CONFIG_NAME, DECISION_TEMPLATE + '\n[templates.notes]\npaths = ["docs/**"]\n')
    rules = DEFAULT_CONFIG_SOURCE.resolve(str(project.write('docs/adr/conf.py', '"""Settings."""\n')))
    assert rules.template is None


@pytest.mark.parametrize(('pattern', 'path', 'matched'), GLOB_CASES)
def test_an_exclude_glob_reads_a_path_as_gitignore_does(
    project: Project, pattern: str, path: str, matched: bool
) -> None:
    target = project.write(path, '# Page\n')
    assert DEFAULT_CONFIG_SOURCE.is_excluded(target, project.root, (pattern,)) is matched


@pytest.mark.parametrize(('pattern', 'path', 'matched'), GLOB_CASES)
def test_a_template_glob_reads_a_path_as_gitignore_does(
    project: Project, pattern: str, path: str, matched: bool
) -> None:
    project.write(CONFIG_NAME, f"[templates.page]\npaths = ['{pattern}']\n")
    rules = DEFAULT_CONFIG_SOURCE.resolve(str(project.write(path, '# Page\n')))
    assert (rules.template is not None) is matched


def test_a_template_sets_the_level_of_its_sections(project: Project) -> None:
    project.write(CONFIG_NAME, '[templates.runbook]\npaths = ["*.md"]\nlevel = 1\n')
    template = DEFAULT_CONFIG_SOURCE.resolve(str(project.write('deploy.md', '# Steps\n'))).template
    assert template is not None
    assert template.level == 1


def test_templates_nest_under_the_tool_table_in_pyproject(project: Project) -> None:
    project.write(PYPROJECT, '[tool.subedit.templates.adr]\npaths = ["docs/adr/*.md"]\n')
    rules = DEFAULT_CONFIG_SOURCE.resolve(str(project.write('docs/adr/0001.md', '# Decision\n')))
    template = rules.for_language('markdown').template
    assert template is not None
    assert template.name == 'adr'


@pytest.mark.parametrize(
    ('body', 'complaint'),
    [
        pytest.param('[templates.adr]\nsections = []\n', 'templates.adr.paths: Field required', id='no paths'),
        pytest.param(
            '[templates.adr]\npaths = ["*.md"]\nsections = [{ title = "Context", content = ["chart"] }]\n',
            "Input should be 'paragraph', 'list', 'table', 'code', 'quote' or 'image'",
            id='unknown content',
        ),
        pytest.param(
            '[templates.adr]\npaths = ["*.md"]\nsections = [{ title = "Context" }, { title = "context" }]\n',
            'context is listed twice among the same sections',
            id='a title twice',
        ),
        pytest.param(
            '[templates.adr]\npaths = ["*.md"]\nsections = [{ title = "Context", required = true }]\n',
            'required: is not a setting subedit knows',
            id='unknown key',
        ),
        pytest.param(
            '[templates.adr]\npaths = ["*.md"]\nlevel = 3\n',
            'A template sets its sections at level 1 or 2',
            id='a level past 2',
        ),
        pytest.param(
            '[templates.adr]\npaths = ["*.md"]\nlevel = true\n',
            'Input should be a valid integer',
            id='a level that is no number',
        ),
        pytest.param(
            '[templates.adr]\npaths = ["docs/[z-a].md"]\n',
            "'docs/[z-a].md' is no glob subedit can read",
            id='an unreadable path glob',
        ),
    ],
)
def test_a_template_written_wrong_names_its_mistake(project: Project, body: str, complaint: str) -> None:
    target = configured(project, body)
    with pytest.raises(ConfigError, match=re.escape(complaint)):
        source().resolve(str(target))
