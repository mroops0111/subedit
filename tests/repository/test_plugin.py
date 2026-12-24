import io
import json
import pathlib
import re
import subprocess
import time
import typing

import pytest
from factories import REPOSITORY_ROOT, Project

from subedit.infrastructure.linters.vale_linter import ValeLinter
from subedit.presentation.cli import app
from subedit.presentation.harnesses import SHELL_TOOL
from subedit.presentation.harnesses.claude_code_harness import EDIT_TOOLS


PLUGIN = REPOSITORY_ROOT / 'plugins' / 'subedit'
MANIFEST = PLUGIN / '.claude-plugin' / 'plugin.json'
MARKETPLACE = REPOSITORY_ROOT / '.claude-plugin' / 'marketplace.json'
HOOKS = PLUGIN / 'hooks' / 'hooks.json'
WRAPPER = PLUGIN / 'scripts' / 'run-subedit-hook.sh'
WRAPPER_COMMAND = f'"${{CLAUDE_PLUGIN_ROOT}}"/scripts/{WRAPPER.name}'


def load(path: pathlib.Path) -> typing.Any:
    return json.loads(path.read_text(encoding='utf-8'))


@pytest.mark.parametrize('path', [MANIFEST, MARKETPLACE, HOOKS])
def test_every_plugin_file_is_valid_json(path: pathlib.Path) -> None:
    assert isinstance(load(path), dict)


def test_the_manifest_names_the_plugin() -> None:
    assert load(MANIFEST)['name'] == 'subedit'


def test_the_manifest_version_matches_the_package() -> None:
    pyproject = (REPOSITORY_ROOT / 'pyproject.toml').read_text(encoding='utf-8')
    declared = next(line for line in pyproject.splitlines() if line.startswith('version'))

    assert load(MANIFEST)['version'] in declared, 'a plugin claiming a different version misleads whoever installs it'


def test_the_hook_matcher_covers_every_tool_the_harness_recognises() -> None:
    entries = load(HOOKS)['hooks']['PostToolUse']
    matched = set(entries[0]['matcher'].split('|'))

    assert matched == EDIT_TOOLS, 'a tool the harness reads but the matcher omits never reaches the hook'


def test_the_shell_tool_reaches_the_hook_for_commits() -> None:
    matchers = [entry['matcher'] for entry in load(HOOKS)['hooks']['PostToolUse']]

    assert SHELL_TOOL in matchers, (
        'a commit an agent makes through the shell is checked only if the shell reaches the hook'
    )


def test_the_hook_runs_the_wrapper_from_the_plugin_directory() -> None:
    commands = {entry['hooks'][0]['command'] for entry in load(HOOKS)['hooks']['PostToolUse']}

    assert commands == {WRAPPER_COMMAND}, 'a bare or unquoted path breaks once the plugin is installed elsewhere'


def test_the_wrapper_is_executable() -> None:
    assert WRAPPER.stat().st_mode & 0o111, 'a wrapper without the execute bit fails only once installed'


def test_the_wrapper_is_valid_shell() -> None:
    subprocess.run(['bash', '-n', str(WRAPPER)], check=True, capture_output=True)


def run_wrapper(project: pathlib.Path, *arguments: str, payload: str = '') -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ['bash', str(WRAPPER), *arguments],
        check=False,
        capture_output=True,
        text=True,
        env={'PATH': '/usr/bin:/bin', 'CLAUDE_PROJECT_DIR': str(project)},
        input=payload,
    )


def test_the_wrapper_says_what_to_install_when_nothing_is_found(project: Project) -> None:
    project.write('subedit.toml', '[subedit]\n')

    completed = run_wrapper(project.root)

    assert completed.returncode == 1
    assert 'astral.sh/uv' in completed.stderr, 'a missing command must say how to get it'


@pytest.mark.parametrize('arguments', [(), ('prepare',)])
def test_the_wrapper_stays_out_of_a_project_without_subedit_config(
    project: Project, arguments: tuple[str, ...]
) -> None:
    project.write('pyproject.toml', '[tool.ruff]\nline-length = 100\n')

    completed = run_wrapper(project.root, *arguments)

    assert (completed.returncode, completed.stderr) == (0, '')


@pytest.mark.parametrize('config', [('subedit.toml', '[subedit]\n'), ('pyproject.toml', '[tool.subedit.rules]\n')])
def test_the_wrapper_acts_in_a_subdirectory_of_a_configured_project(project: Project, config: tuple[str, str]) -> None:
    name, text = config
    project.write(name, text)
    (project.root / 'packages').mkdir()

    assert 'astral.sh/uv' in run_wrapper(project.root / 'packages').stderr


def test_the_wrapper_lets_a_shell_command_that_commits_nothing_pass_before_starting_subedit(project: Project) -> None:
    project.write('subedit.toml', '[subedit]\n')
    shell_payload = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': 'ls'}})

    completed = run_wrapper(project.root, payload=shell_payload)

    assert (completed.returncode, completed.stderr) == (0, ''), 'without uv on PATH, reaching uvx would fail'


def test_the_wrapper_lets_through_the_keyword_of_every_shell_reader() -> None:
    from subedit.presentation.shell_readers import ALL_SHELL_READERS

    line = next(
        line for line in WRAPPER.read_text(encoding='utf-8').splitlines() if line.startswith('COMMAND_KEYWORDS=')
    )
    keywords = set(line.split('=', 1)[1].strip("'").split())

    assert keywords == {reader.keyword for reader in ALL_SHELL_READERS}, 'a reader whose keyword is missing never runs'


@pytest.mark.parametrize('name', ['.pre-commit-hooks.yaml', '.pre-commit-config.yaml'])
def test_the_pre_commit_hook_reads_every_extension_subedit_reads(name: str) -> None:
    from subedit.infrastructure import EXTENSIONS

    hooks = (REPOSITORY_ROOT / name).read_text(encoding='utf-8')
    pattern = next(line.split('files:', 1)[1].strip() for line in hooks.splitlines() if 'files:' in line)
    listed = set(re.fullmatch(r'\\\.\((.+)\)\$', pattern).group(1).split('|'))  # type: ignore[union-attr]

    assert listed == {extension.lstrip('.') for extension in EXTENSIONS}


def test_the_wrapper_runs_the_released_version() -> None:
    pyproject = (REPOSITORY_ROOT / 'pyproject.toml').read_text(encoding='utf-8')
    version = next(line for line in pyproject.splitlines() if line.startswith('version')).split('"')[1]

    assert f"SPEC='subedit[vale]>={version}'" in WRAPPER.read_text(encoding='utf-8'), (
        'a plugin pinned below the package it ships with runs an older release than this one'
    )


def test_a_session_start_warms_the_same_wrapper() -> None:
    command = load(HOOKS)['hooks']['SessionStart'][0]['hooks'][0]['command']

    assert command == f'{WRAPPER_COMMAND} prepare'


def test_a_session_start_fetches_what_a_check_needs_in_the_background(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    project.write('subedit.toml', '')
    calls = project.root / 'calls.log'
    uvx = project.write('bin/uvx', f'#!/bin/sh\necho "$@" >> {calls}\n')
    uvx.chmod(0o755)
    subprocess.run(
        ['bash', str(WRAPPER), 'prepare'],
        check=True,
        env={'PATH': f'{uvx.parent}:/usr/bin:/bin', 'CLAUDE_PROJECT_DIR': str(project.root)},
        input='{}',
        text=True,
    )
    deadline = time.monotonic() + 5
    while ' subedit check ' not in calls.read_text(encoding='utf-8') and time.monotonic() < deadline:
        time.sleep(0.02)
    [arguments] = [
        line.split(' subedit ')[1] for line in calls.read_text(encoding='utf-8').splitlines() if ' subedit ' in line
    ]

    prepared: list[bool] = []
    monkeypatch.setattr(ValeLinter, 'prepare', lambda _: prepared.append(True))
    monkeypatch.setattr('sys.stdin', io.StringIO(''))
    with pytest.raises(SystemExit) as exit_info:
        app(arguments.split())
    assert exit_info.value.code == 0
    assert prepared, 'the hook itself never waits on a download, so the session start has to fetch it'


def test_the_marketplace_points_at_the_plugin_directory() -> None:
    listed = load(MARKETPLACE)['plugins']

    assert [plugin['name'] for plugin in listed] == ['subedit']
    assert (REPOSITORY_ROOT / listed[0]['source']).resolve() == PLUGIN, (
        'a relative source resolves from the marketplace root'
    )


def test_the_plugin_carries_everything_it_runs() -> None:
    """An install copies only the plugin directory, so nothing it loads may live outside it."""
    assert {path.name for path in PLUGIN.iterdir()} == {'.claude-plugin', 'hooks', 'scripts', 'skills'}
    assert [path.name for path in (PLUGIN / '.claude-plugin').iterdir()] == ['plugin.json']


@pytest.mark.parametrize('folder', sorted((PLUGIN / 'skills').iterdir()), ids=lambda folder: folder.name)
def test_each_skill_names_itself_as_its_folder_does(folder: pathlib.Path) -> None:
    front_matter = (folder / 'SKILL.md').read_text(encoding='utf-8').split('---')[1]

    assert f'name: {folder.name}' in front_matter, 'Claude Code loads a skill by the name in its front matter'
    assert 'description:' in front_matter
