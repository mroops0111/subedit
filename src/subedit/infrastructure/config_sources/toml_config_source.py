import dataclasses
import functools
import pathlib
import re
import tomllib
import typing

from ...domain.models.diagnostic import RuleMetadata
from ...domain.models.file_type import FileType
from ...domain.models.markdown_template import MarkdownTemplate
from ...domain.models.prose_language import ProseLanguage
from ...domain.models.rule_set import DEFAULT_LINE_WIDTH, RuleSet, RuleSettings
from ..parsers.markdown_parser import MARKDOWN
from .config_schema import ConfigError, ConfigFile, RuleEntry, RuleTable
from .formatter_width import FormatterWidths


CONFIG_NAME = 'subedit.toml'
_PYPROJECT_NAME = 'pyproject.toml'
# The tables that sit beside [tool.subedit]'s own settings rather than among them.
_TABLES = ('rules', 'surfaces', 'templates')

# A file as it stood when read, by its path, the time it last changed, and its size.
_FileStamp = tuple[pathlib.Path, int, int]


class TomlConfigSource:
    """Reads subedit.toml or the tool table in pyproject.toml, found by walking up from the file checked.

    A config it cannot read as written raises a ConfigError naming the file, rather than leave the project on defaults.
    """

    def __init__(
        self,
        rules: tuple[RuleMetadata, ...],
        formatter_widths: FormatterWidths | None = None,
        fallback_width: int = DEFAULT_LINE_WIDTH,
        file_types: tuple[FileType, ...] = (),
    ) -> None:
        self._rules = {metadata.rule_id: metadata for metadata in rules}
        self._available_rule_ids = tuple(self._rules)
        self._formatter_widths = formatter_widths or FormatterWidths({})
        self._fallback_width = fallback_width
        self._file_types = file_types
        # Each file read so far and each config parsed from one, by its path, the time it last changed, and its size,
        # so a run over many files reads each once, and every pyproject.toml it passes on the way up once too.
        self._tables: dict[_FileStamp, dict[str, object] | None] = {}
        self._config_files: dict[_FileStamp, ConfigFile | None] = {}

    def resolve(self, path: str) -> RuleSet:
        config_file = self._read(path)
        if config_file is None:
            return self.defaults(path)
        rule_set = self._to_rule_set(config_file, path)
        template = self._template_for(config_file, path)
        if template is None:
            return rule_set
        by_language = {
            language: dataclasses.replace(rules, template=template) for language, rules in rule_set.by_language.items()
        }
        return dataclasses.replace(rule_set, template=template, by_language=by_language)

    def defaults(self, path: str = '') -> RuleSet:
        return RuleSet(enabled_rule_ids=frozenset(self._available_rule_ids), line_width=self.default_width(path))

    def default_width(self, path: str) -> int:
        """The width a file gets when subedit's config sets none.

        A commit message takes the width its own convention sets. Any other file takes its formatter's, if it has one.
        """
        file_type = self._file_type_for(path)
        if file_type is not None and file_type.line_width is not None:
            return file_type.line_width
        formatter_width = self._formatter_widths.width_for(path)
        return self._fallback_width if formatter_width is None else formatter_width

    def exclude_patterns(self, path: str) -> tuple[str, ...]:
        config_file = self._read(path)
        return config_file.subedit.exclude if config_file else ()

    def is_excluded(self, target: pathlib.Path, root: pathlib.Path, patterns: tuple[str, ...]) -> bool:
        return _matches(target, root, patterns)

    def is_adopted(self, path: str) -> bool:
        """Whether a subedit.toml or a pyproject.toml with [tool.subedit] covers the path, as a project opts in."""
        return self._locate(pathlib.Path(path)) is not None

    def root_for(self, path: str) -> pathlib.Path:
        config_path = self._locate(pathlib.Path(path))
        return config_path.parent if config_path else pathlib.Path.cwd()

    # A file two templates match would be shaped two ways, which the project has to settle.
    # A template shapes Markdown, so a file of any other type is bound to none, whatever the paths match.
    def _template_for(self, config_file: ConfigFile, path: str) -> MarkdownTemplate | None:
        file_type = self._file_type_for(path)
        if not config_file.templates or file_type is None or file_type.language_id != MARKDOWN.language_id:
            return None
        target = pathlib.Path(path)
        names = [
            name for name, table in config_file.templates.items() if _matches(target, self.root_for(path), table.paths)
        ]
        if len(names) > 1:
            raise ConfigError(f'{path}: templates {" and ".join(names)} both match it, so narrow their paths')
        return config_file.templates[names[0]].template(names[0]) if names else None

    def _read(self, path: str) -> ConfigFile | None:
        config_path = self._locate(pathlib.Path(path))
        if config_path is None:
            return None
        stamp = _stamp(config_path)
        if stamp not in self._config_files:
            self._config_files[stamp] = self._parse(config_path)
        return self._config_files[stamp]

    def _table(self, config_path: pathlib.Path) -> dict[str, object] | None:
        stamp = _stamp(config_path)
        if stamp not in self._tables:
            self._tables[stamp] = _load(config_path)
        return self._tables[stamp]

    def _parse(self, config_path: pathlib.Path) -> ConfigFile | None:
        raw_table = self._table(config_path)
        if raw_table is None:
            return None
        if config_path.name == _PYPROJECT_NAME:
            raw_table = self._reshape_pyproject(raw_table)
            if raw_table is None:
                return None
        try:
            config_file = ConfigFile.parse(raw_table)
            self._check_options(config_file)
        except ConfigError as error:
            raise ConfigError(f'{config_path}: {error}') from None
        return config_file

    def _reshape_pyproject(self, raw_table: dict[str, object]) -> dict[str, object] | None:
        tools = raw_table.get('tool')
        tool_section = tools.get('subedit') if isinstance(tools, dict) else None
        if not isinstance(tool_section, dict):
            return None
        return {
            'subedit': {name: setting for name, setting in tool_section.items() if name not in _TABLES},
            **{name: tool_section[name] for name in _TABLES if name in tool_section},
        }

    def _locate(self, start: pathlib.Path) -> pathlib.Path | None:
        base = start if start.is_dir() else start.parent
        for directory in (base.resolve(), *base.resolve().parents):
            for name in (CONFIG_NAME, _PYPROJECT_NAME):
                config_path = directory / name
                if config_path.is_file() and self._carries_settings(config_path):
                    return config_path
        return None

    def _carries_settings(self, config_path: pathlib.Path) -> bool:
        if config_path.name != _PYPROJECT_NAME:
            return True
        # A pyproject.toml that does not parse shows no opt in, and its mistake belongs to the project's other tools.
        try:
            raw_table = self._table(config_path)
        except ConfigError:
            return False
        tools = raw_table.get('tool') if raw_table else None
        return isinstance(tools, dict) and 'subedit' in tools

    def _check_options(self, config_file: ConfigFile) -> None:
        known_surfaces = sorted({file_type.surface for file_type in self._file_types})
        for surface in config_file.surfaces:
            if known_surfaces and surface not in known_surfaces:
                raise ConfigError(
                    f'surfaces.{surface}: is not a surface subedit reads, it reads {", ".join(known_surfaces)}'
                )
        self._check_rules('rules', config_file.rules)
        for surface, section in config_file.surface_tables.items():
            self._check_rules(f'surfaces.{surface}.rules', section.rules)

    # A rule subedit does not define belongs to a delegated tool, whose options it cannot know.
    # A delegated tool names its rules Style.Rule, as Vale and AutoCorrect do,
    # so a name with no dot that subedit does not define is a mistake, such as a rule's old name.
    def _check_rules(self, table: str, rules: typing.Mapping[str, RuleEntry]) -> None:
        for rule_id, rule_entry in rules.items():
            metadata = self._rules.get(rule_id)
            if metadata is None and '.' not in rule_id:
                raise ConfigError(
                    f'{table}.{rule_id}: is not a rule subedit defines, and a Vale rule is named Style.Rule'
                )
            if metadata is None or not isinstance(rule_entry, RuleTable):
                continue
            declared = {option.name: option for option in metadata.options}
            for name, value in rule_entry.options.items():
                option = declared.get(name)
                renamed = next((option for option in declared.values() if name in option.former_names), None)
                if renamed is not None:
                    raise ConfigError(f'{table}.{rule_id}.{name}: was renamed {renamed.name}, so write it as that')
                if option is None:
                    takes = f'it takes {", ".join(declared)}' if declared else 'it takes none'
                    raise ConfigError(f'{table}.{rule_id}.{name}: is not an option of {rule_id}, {takes}')
                if not option.accepts(value):
                    raise ConfigError(f'{table}.{rule_id}.{name}: must be {option.expected}')

    # Each option of a native rule converts its own value, and a delegated tool's options pass through as read.
    def _converted(self, rule_id: str, options: typing.Mapping[str, object]) -> dict[str, object]:
        metadata = self._rules.get(rule_id)
        if metadata is None:
            return dict(options)
        declared = {option.name: option for option in metadata.options}
        return {name: declared[name].convert(value) for name, value in options.items()}

    # A width set for the file's surface wins, then a width the file's own convention sets,
    # since a project's line-width is chosen for its code.
    def _width(self, config_file: ConfigFile, path: str) -> int:
        file_type = self._file_type_for(path)
        if file_type is not None:
            surface = config_file.surface_tables.get(file_type.surface)
            if surface is not None and surface.line_width is not None:
                return surface.line_width
            if file_type.line_width is not None:
                return file_type.line_width
        return config_file.subedit.line_width or self.default_width(path)

    def _file_type_for(self, path: str) -> FileType | None:
        return next((file_type for file_type in self._file_types if file_type.matches(pathlib.Path(path))), None)

    def _to_rule_set(self, config_file: ConfigFile, path: str) -> RuleSet:
        project = config_file.subedit
        project_rules = self._rule_set(
            config_file, config_file.rules, self._width(config_file, path), prose_language=project.prose_language
        )
        by_language: dict[str, RuleSet] = {}
        for file_type in self._file_types:
            if file_type.surface in config_file.off_surfaces:
                by_language[file_type.language_id] = RuleSet(enabled_rule_ids=frozenset(), is_off=True)
        for surface, section in config_file.surface_tables.items():
            rules = _overlaid(config_file.rules, section.rules)
            for file_type in self._file_types:
                if file_type.surface == surface:
                    width = section.line_width or file_type.line_width or project_rules.line_width
                    by_language[file_type.language_id] = self._rule_set(
                        config_file,
                        rules,
                        width,
                        reads_embedded=bool(section.code_blocks),
                        prose_language=section.over(project).prose_language,
                    )
        return dataclasses.replace(project_rules, by_language=by_language)

    def _rule_set(
        self,
        config_file: ConfigFile,
        rules: typing.Mapping[str, RuleEntry],
        line_width: int,
        *,
        reads_embedded: bool = False,
        prose_language: ProseLanguage | None = None,
    ) -> RuleSet:
        enabled_ids = set(self._available_rule_ids)
        disabled_external_ids: set[str] = set()
        settings: dict[str, RuleSettings] = {}

        # A name subedit does not define belongs to a delegated tool, such as subedit.Semicolon from Vale.
        for rule_id, rule_entry in rules.items():
            if rule_entry == 'off':
                if rule_id in self._available_rule_ids:
                    enabled_ids.discard(rule_id)
                else:
                    disabled_external_ids.add(rule_id)
            elif isinstance(rule_entry, RuleTable):
                options = self._converted(rule_id, rule_entry.options)
                settings[rule_id] = RuleSettings(severity=rule_entry.resolved_severity, options=options)
            else:
                settings[rule_id] = RuleSettings(severity=RuleTable(severity=rule_entry).resolved_severity)

        return RuleSet(
            enabled_rule_ids=frozenset(enabled_ids),
            settings=settings,
            line_width=line_width,
            disabled_external_ids=frozenset(disabled_external_ids),
            reads_embedded=reads_embedded,
            abbreviations=frozenset(config_file.subedit.abbreviations),
            prose_language=prose_language,
        )


# A pattern matches a path relative to the project's root, as git and the project's other tools write one.
def _matches(target: pathlib.Path, root: pathlib.Path, patterns: tuple[str, ...]) -> bool:
    try:
        relative = target.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        relative = target.resolve().as_posix()
    return any(_path_pattern(pattern).fullmatch(relative) for pattern in patterns)


# As in a .gitignore file, * and ? stay inside one folder while ** spans any number of them.
# A pattern without a slash names a file at any depth, and one that opens with a slash only at the root.
@functools.cache
def _path_pattern(pattern: str) -> re.Pattern[str]:
    anchored = '/' in pattern.rstrip('/')
    pattern = pattern.removeprefix('/')
    parts: list[str] = [] if anchored else ['(?:.*/)?']
    index = 0
    while index < len(pattern):
        if pattern.startswith('**/', index):
            parts.append('(?:.*/)?')
            index += 3
        elif pattern.startswith('**', index):
            parts.append('.*')
            index += 2
        elif pattern[index] == '*':
            parts.append('[^/]*')
            index += 1
        elif pattern[index] == '?':
            parts.append('[^/]')
            index += 1
        elif pattern[index] == '[' and (close := pattern.find(']', index + 2)) != -1:
            body = pattern[index + 1 : close]
            parts.append('[' + ('^' + body[1:] if body.startswith('!') else body).replace('\\', '\\\\') + ']')
            index = close + 1
        else:
            parts.append(re.escape(pattern[index]))
            index += 1
    return re.compile(''.join(parts))


def _stamp(path: pathlib.Path) -> _FileStamp:
    status = path.stat()
    return path, status.st_mtime_ns, status.st_size


# A file that cannot be read is no config, but one that does not parse is a mistake the project should see.
def _load(config_path: pathlib.Path) -> dict[str, object] | None:
    try:
        text = config_path.read_text(encoding='utf-8')
    except OSError:
        return None
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f'{config_path}: {error}') from None


# A surface's entry replaces the project's for that rule, except that a table's options join the project's table.
def _overlaid(
    rules: typing.Mapping[str, RuleEntry], surface_rules: typing.Mapping[str, RuleEntry]
) -> dict[str, RuleEntry]:
    merged = dict(rules)
    for rule_id, entry in surface_rules.items():
        base = merged.get(rule_id)
        if isinstance(entry, RuleTable) and isinstance(base, RuleTable):
            entry = RuleTable.model_validate(
                {'severity': entry.severity or base.severity, **base.options, **entry.options}
            )
        merged[rule_id] = entry
    return merged
