import dataclasses
import importlib.machinery
import importlib.util
import os
import pathlib
import shutil
import subprocess
import time
import typing

import autocorrect_py
import pytest
from factories import (
    FIXTURES,
    Project,
    commit_message,
    document,
    editable_text,
    found,
    lint,
    markdown,
    prose_map,
    rule_set,
    text_at,
)

from subedit.application import Linter, ReportAggregator, RuleEngine
from subedit.domain import (
    Baseline,
    Diagnostic,
    Document,
    ExternalLinter,
    Fix,
    FixKind,
    ProseMap,
    RuleSet,
    RuleSettings,
    Severity,
    SourceRange,
    apply_edits,
)
from subedit.domain.models.markdown_template import MarkdownTemplate, TemplateSection
from subedit.infrastructure import ALL_RULES, DEFAULT_PARSER, PATH_ALIASES, AutoCorrectLinter, ValeLinter


MIS_WRAPPED = (
    'def f():\n    # cap the size so the mmap does not\n    # blow past it, an unbounded value faults.\n    pass\n'
)


class StubLinter(ExternalLinter):
    def __init__(self, name: str, available: bool = True, diagnostics: tuple[Diagnostic, ...] = ()) -> None:
        self.name = name
        self._available = available
        self._diagnostics = diagnostics
        self.calls = 0

    def is_available(self) -> bool:
        return self._available

    def run(self, document: Document, prose_map: ProseMap) -> tuple[Diagnostic, ...]:
        self.calls += 1
        return self._diagnostics


def finding(rule_id: str, start: int = MIS_WRAPPED.index('#'), source: str = 'stub') -> Diagnostic:
    """A checker's finding, which counts only inside prose, so by default it sits on the comment."""
    return Diagnostic(
        rule_id=rule_id,
        range=SourceRange(start, start + 1),
        message='from an external tool',
        fix=Fix.rewrite(),
        source=source,
    )


def autocorrect(subject: Document) -> tuple[Diagnostic, ...]:
    """What AutoCorrect finds in the prose the parser maps out, as the aggregator hands it."""
    return AutoCorrectLinter().run(subject, prose_map(subject))


def aggregate(linters, text: str = MIS_WRAPPED, width: int = 60):
    core = Linter(DEFAULT_PARSER, RuleEngine(ALL_RULES))
    return ReportAggregator(core, linters).run(document(text), rule_set(width=width))


def test_native_findings_survive_with_no_linters() -> None:
    report = aggregate(())
    assert report.diagnostics
    assert all(item.source == 'subedit' for item in report.diagnostics)


def test_external_findings_are_merged_in() -> None:
    report = aggregate((StubLinter('stub', diagnostics=(finding('stub.Rule'),)),))
    assert 'stub.Rule' in [item.rule_id for item in report.diagnostics]


def test_an_unavailable_linter_is_recorded_rather_than_fatal() -> None:
    linter = StubLinter('absent', available=False, diagnostics=(finding('never'),))
    report = aggregate((linter,))
    assert report.unavailable_sources == ('absent',)
    assert linter.calls == 0
    assert report.diagnostics


def test_identical_findings_from_two_sources_are_deduplicated() -> None:
    shared = finding('same.Rule')
    report = aggregate((StubLinter('a', diagnostics=(shared,)), StubLinter('b', diagnostics=(shared,))))
    assert [item.rule_id for item in report.diagnostics].count('same.Rule') == 1


def test_findings_differing_by_position_are_both_kept() -> None:
    linter = StubLinter('a', diagnostics=(finding('same.Rule'), finding('same.Rule', 40)))
    report = aggregate((linter,))
    assert [item.rule_id for item in report.diagnostics].count('same.Rule') == 2


def test_external_rewrite_findings_reach_the_author_partition() -> None:
    report = aggregate((StubLinter('a', diagnostics=(finding('stub.Rule'),)),))
    assert 'stub.Rule' in [item.rule_id for item in report.needing_author]


def test_mechanical_and_authored_findings_stay_separated() -> None:
    report = aggregate((StubLinter('a', diagnostics=(finding('stub.Rule'),)),))
    assert all(item.fix and item.fix.kind is FixKind.REFLOW for item in report.mechanical)
    assert all(item.needs_author for item in report.needing_author)


def test_a_finding_outside_every_comment_is_dropped() -> None:
    """A checker that reads YAML as plain text reaches its keys and values, which hold no prose."""
    text = 'name: a; b\n# Keep it short.\nrun: make\n'
    linter = StubLinter('stub', diagnostics=(finding('stub.Value', text.index(';')), finding('stub.Note', 13)))
    assert found(lint(document(text, 'yaml'), checkers=(linter,))) == ['stub.Note']


def test_a_file_with_no_prose_runs_no_checker() -> None:
    linter = StubLinter('stub')
    lint(document('{\n  "a": 1\n}\n', 'json'), checkers=(linter,))
    assert linter.calls == 0


def test_a_clean_document_with_a_silent_linter_is_clean() -> None:
    report = aggregate((StubLinter('a'),), text='def f():\n    # short and fine.\n    pass\n')
    assert report.is_clean


def test_the_project_config_tunes_a_delegated_rule() -> None:
    linter = StubLinter('stub', diagnostics=(finding('stub.Loud', 0), finding('stub.Quiet', 2)))
    core = Linter(DEFAULT_PARSER, RuleEngine(ALL_RULES))
    rules = dataclasses.replace(
        rule_set(settings={'stub.Loud': RuleSettings(severity=Severity.WARNING)}),
        disabled_external_ids=frozenset({'stub.Quiet'}),
    )
    report = ReportAggregator(core, (linter,)).run(document('# Loud and quiet.\nx = 1\n'), rules)

    assert [(item.rule_id, item.severity) for item in report.diagnostics] == [('stub.Loud', Severity.WARNING)]
    assert not report.blocking, 'a warning reaches the author as advice, not as a block'


@pytest.mark.skipif(shutil.which('vale') is None, reason='vale is not installed')
def test_the_vale_adapter_normalises_real_output(project: Project) -> None:
    target = project.write('probe.py', 'def f():\n    # a semicolon; which is forbidden here.\n    pass\n')

    found = ValeLinter().run(
        Document(uri=target.resolve().as_uri(), text=target.read_text(encoding='utf-8'), language_id='python'),
        ProseMap(),
    )
    assert any('Semicolon' in item.rule_id for item in found)
    assert all(item.source == 'vale' for item in found)
    assert all(item.fix and item.fix.kind is FixKind.REWRITE for item in found)


def test_adapters_report_absence_without_raising() -> None:
    assert ValeLinter(executable='definitely-not-installed').is_available() is False
    missing = Document(uri='file:///nowhere/gone.py', text='# note\n', language_id='python')
    assert ValeLinter(executable='definitely-not-installed').run(missing, ProseMap()) == ()


@pytest.mark.skipif(shutil.which('vale') is None, reason='vale is not installed')
def test_a_repo_without_a_vale_config_gets_the_bundled_one(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.delenv('VALE_CONFIG_PATH', raising=False)
    linter = ValeLinter()
    text = 'def f():\n    # a semicolon; which is forbidden here.\n    pass\n'
    for name in ('first.py', 'second.py'):
        found = linter.run(Document(uri=(tmp_path / name).as_uri(), text=text, language_id='python'), ProseMap())
        assert any('Semicolon' in item.rule_id for item in found)


def test_vale_counts_as_missing_until_the_extra_has_downloaded_it(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    project.write('__init__.py', '')
    placeholder = project.write('vale_bin', '#!/bin/sh\n')
    found_spec = importlib.machinery.ModuleSpec('vale', None, origin=str(project.root / '__init__.py'))
    monkeypatch.setattr(importlib.util, 'find_spec', lambda name: found_spec if name == 'vale' else None)
    linter = ValeLinter(executable='sh')

    assert linter.is_available() is False, 'a first edit must not wait while the extra downloads Vale'
    placeholder.write_bytes(b'\0' * 4096)
    assert linter.is_available() is True


# A fake `vale sync` writes a grammar beside the config it is given, as the real one does.
_FETCH_GRAMMAR = (
    'folder="$(dirname "${1#--config=}")/styles/config/grammars"\nmkdir -p "$folder"\ntouch "$folder/python.wasm"\n'
)


def test_vale_fetches_the_grammars_of_its_bundled_config_only_while_one_is_missing(
    project: Project, capfd: pytest.CaptureFixture[str]
) -> None:
    linter, syncs, grammars = _linter_syncing(project, f'echo syncing\n{_FETCH_GRAMMAR}')

    linter.prepare()
    linter.prepare()
    assert (grammars / 'python.wasm').is_file()
    assert _count_lines(syncs) == 1, 'a sync downloads every grammar again'
    assert 'syncing' not in capfd.readouterr().out, 'stdout stays free for a draft'


def test_vale_fetches_no_grammars_where_the_repository_has_its_own_config(project: Project) -> None:
    linter, syncs, _ = _linter_syncing(project, _FETCH_GRAMMAR, finds_config=True)

    linter.prepare()
    assert _count_lines(syncs) == 0


def test_a_failed_fetch_leaves_no_grammar_behind_and_is_retried_an_hour_later(project: Project) -> None:
    linter, syncs, grammars = _linter_syncing(project, f'{_FETCH_GRAMMAR}exit 1\n')

    linter.prepare()
    linter.prepare()
    assert not grammars.exists(), 'a fetch cut short may have written half a grammar'
    assert _count_lines(syncs) == 1, 'each command would wait on the same failure'

    [marker] = (project.root / 'bundled').glob('.grammars-*')
    an_hour_ago = time.time() - 3601
    os.utime(marker, (an_hour_ago, an_hour_ago))
    linter.prepare()
    assert _count_lines(syncs) == 2


def test_a_fetch_that_never_answers_is_given_up_and_counts_as_failed(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr('subedit.infrastructure.linters.vale_grammars._FETCH_TIMEOUT_SECONDS', 0.2)
    linter, syncs, _ = _linter_syncing(project, 'exec sleep 5\n')

    linter.prepare()
    linter.prepare()
    assert _count_lines(syncs) == 1


@pytest.mark.skipif(os.geteuid() == 0, reason='root writes anywhere')
def test_an_install_subedit_cannot_write_to_is_left_without_grammars(project: Project) -> None:
    linter, syncs, _ = _linter_syncing(project, _FETCH_GRAMMAR)
    bundled = project.root / 'bundled'
    bundled.chmod(0o555)
    try:
        linter.prepare()
    finally:
        bundled.chmod(0o755)
    assert _count_lines(syncs) == 0


def test_vale_too_old_for_grammars_is_asked_to_fetch_them_once(project: Project) -> None:
    linter, syncs, _ = _linter_syncing(project, 'exit 0\n')

    linter.prepare()
    linter.prepare()
    assert _count_lines(syncs) == 1


def test_vale_passes_on_its_advice_about_a_grammar_the_repository_config_lacks(project: Project) -> None:
    advice = 'W101 grammar python is not installed; add it to .vale.ini and run vale sync'
    fake_vale = _fake_vale(project, f'cat > /dev/null\necho "{advice}" >&2\necho "{{}}"\n')
    linter = ValeLinter(executable=str(fake_vale))
    for name in ('a.py', 'b.py'):
        linter.run(Document(uri=(project.root / name).as_uri(), text='# a note\n', language_id='python'), ProseMap())

    assert linter.notices() == (f'vale: {advice}',), 'the author fixes their own config, once'


@pytest.mark.parametrize(
    ('bundled_run', 'said'),
    [
        pytest.param('echo \'W101 grammar "python" is not installed\' >&2', 'may have missed some', id='missing'),
        pytest.param(
            'echo \'{"Text": "grammar python: unexpected EOF", "Code": "E100"}\' >&2; exit 2',
            'failed to run. grammar python: unexpected EOF',
            id='damaged',
        ),
        pytest.param('echo "W101 \'Grammars\' is not a core option" >&2', None, id='a Vale older than grammars'),
        pytest.param('true', None, id='nothing to say, as on Markdown'),
    ],
)
def test_vale_says_when_the_bundled_config_checked_only_in_part(
    project: Project, bundled_run: str, said: str | None
) -> None:
    config = project.write('bundled/vale.ini', 'StylesPath = styles\nGrammars = python\n')
    fake_vale = _fake_vale(
        project, f'cat > /dev/null\ncase "$*" in *--config=*) echo "{{}}"; {bundled_run} ;; *) echo E100 >&2 ;; esac\n'
    )
    linter = ValeLinter(executable=str(fake_vale), fallback_config=config)
    linter.run(Document(uri=(project.root / 'a.py').as_uri(), text='# a note\n', language_id='python'), ProseMap())

    notices = linter.notices()
    if said is None:
        assert notices == ()
    else:
        assert said in notices[0], 'a check that read comments only in part must not read as clean'


@pytest.mark.skipif(shutil.which('vale') is None, reason='vale is not installed')
def test_vale_findings_inside_a_code_span_are_dropped(tmp_path: pathlib.Path) -> None:
    text = 'def f():\n    """Parse it.\n\n    For example ``zh-TW,zh;q=0.9`` and `a;b` are headers; this is prose.\n    """\n'
    found = ValeLinter().run(
        Document(uri=(tmp_path / 'probe.py').as_uri(), text=text, language_id='python'), ProseMap()
    )
    semicolons = [item for item in found if 'Semicolon' in item.rule_id]
    assert [text[item.range.start] for item in semicolons] == [';'], 'code is not prose, so only the last one counts'
    assert text.index('headers;') + len('headers') == semicolons[0].range.start


@pytest.mark.skipif(shutil.which('vale') is None, reason='vale is not installed')
def test_vale_findings_inside_an_example_block_are_dropped(tmp_path: pathlib.Path) -> None:
    text = 'def f():\n    """Parse it.\n\n    Run it like this:\n\n        parse(a); parse(b)\n    """\n'
    linter = ReportAggregator(Linter(DEFAULT_PARSER, RuleEngine(ALL_RULES)), (ValeLinter(),))
    report = linter.run(
        Document(uri=(tmp_path / 'probe.py').as_uri(), text=text, language_id='python'),
        RuleSet(enabled_rule_ids=frozenset()),
    )
    assert not [item for item in report.diagnostics if 'Semicolon' in item.rule_id], 'an example is code, not prose'


@pytest.mark.skipif(shutil.which('vale') is None, reason='vale is not installed')
@pytest.mark.parametrize('suffix', ['.ts', '.mts', '.cts'])
def test_vale_reads_only_the_comments_of_a_typescript_module(tmp_path: pathlib.Path, suffix: str) -> None:
    text = 'const a = "x; y"; // a note; with a semicolon\n'
    linter = ValeLinter(aliases=PATH_ALIASES)
    found = linter.run(
        Document(uri=(tmp_path / f'a{suffix}').as_uri(), text=text, language_id='typescript'), ProseMap()
    )
    assert [text[item.range.start] for item in found if 'Semicolon' in item.rule_id] == [';']


def test_autocorrect_never_edits_a_string_in_code() -> None:
    text = 'def f():\n    # 註解English文字\n    return "中文English"  # 尾註English\n'
    subject = document(text)
    linter = ReportAggregator(Linter(DEFAULT_PARSER, RuleEngine(ALL_RULES)), (AutoCorrectLinter(),))
    report = linter.run(subject, RuleSet(enabled_rule_ids=frozenset()))
    edited = text_at(subject, (item.range for item in report.diagnostics))
    assert edited == ['註解English文字', '尾註English'], (
        'a string is code, and changing it changes what the program does'
    )


def test_autocorrect_corrects_a_trailing_comment_after_code_that_holds_cjk() -> None:
    text = 'x = "中文"  # 尾註English\n'
    found = autocorrect(document(text))
    assert [apply_edits(text, item.fix.edits) for item in found if item.fix] == ['x = "中文"  # 尾註 English\n']


def test_autocorrect_leaves_a_code_span_in_prose_alone() -> None:
    text = '# 註解English `中文code`\n'
    found = autocorrect(document(text))
    assert [apply_edits(text, item.fix.edits) for item in found if item.fix] == ['# 註解 English `中文code`\n']


def corrected_text(subject: Document) -> list[str]:
    return text_at(subject, (item.range for item in autocorrect(subject)))


def test_autocorrect_leaves_what_its_own_directive_turns_off_alone() -> None:
    subject = markdown('<!-- autocorrect-disable -->\n\n關閉English\n\n<!-- autocorrect-enable -->\n\n開啟English\n')
    assert corrected_text(subject) == ['開啟English'], 'a writer turns AutoCorrect off for text it gets wrong'


def test_autocorrect_turns_off_only_the_rules_its_directive_names() -> None:
    text = '# autocorrect-disable space-word\n# 關閉English,好的\n# autocorrect-enable\n# 開啟English\n'
    found = autocorrect(document(text))
    assert [edit.new_text for item in found if item.fix for edit in item.fix.edits] == [
        '關閉English，好的',  # noqa: RUF001
        '開啟 English',
    ], 'the directive keeps the space out, while the full-width comma is still corrected'


def test_autocorrect_follows_a_directive_in_a_comment_after_code() -> None:
    text = 'x = 1  # autocorrect-disable\n# 關閉English\n'
    assert corrected_text(document(text)) == []


def test_autocorrect_reads_a_directive_only_where_a_comment_holds_it() -> None:
    subject = markdown('Write `autocorrect-disable` or **autocorrect: false** to turn it off.\n\n開啟English\n')
    assert corrected_text(subject) == ['開啟English'], 'a directive named in prose turns nothing off'


def test_autocorrect_reads_no_directive_in_a_string() -> None:
    text = 'MARKER = "# autocorrect-disable"\n# 開啟English\n'
    assert corrected_text(document(text)) == ['開啟English']


@pytest.mark.parametrize(
    ('text', 'language_id'),
    [
        ('# autocorrect-disable\n# 關閉English\nx = 1\n', 'python'),
        ('// autocorrect-disable\n// 關閉English\nconst x = 1;\n', 'typescript'),
        ('/* autocorrect-disable */\n// 關閉English\nconst x = 1;\n', 'typescript'),
        ('# autocorrect-disable\n# 關閉English\nx: 1\n', 'yaml'),
        ('// autocorrect-disable\n// 關閉English\n{}\n', 'json'),
        ('<!-- autocorrect-disable -->\n\n關閉English\n', 'markdown'),
    ],
)
def test_every_surface_hands_autocorrect_its_directive_and_no_prose_in_it(text: str, language_id: str) -> None:
    subject = document(text, language_id)
    assert editable_text(subject) == ['關閉English'], 'a directive is read by a tool, never checked as prose'
    assert corrected_text(subject) == []


def test_a_comment_that_names_autocorrect_is_prose() -> None:
    subject = document('# autocorrect tidies 中文English spacing here.\nx = 1\n')
    assert editable_text(subject) == ['autocorrect tidies 中文English spacing here.']


def test_autocorrect_corrects_the_description_of_a_commit_message_alone() -> None:
    subject = commit_message('fix: 修正English\n\n說明English\n# 註解English\n')
    assert corrected_text(subject) == ['修正English', '說明English'], (
        'the comment git strips from the message is no part of it'
    )


def test_a_stretch_autocorrect_cannot_parse_is_skipped_and_the_rest_still_corrected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    format_for = autocorrect_py.format_for

    def give_up_on_one(text: str, path: str) -> str:
        if 'skip' in text:
            raise ValueError('call limit reached')
        return format_for(text, path)

    monkeypatch.setattr('autocorrect_py.format_for', give_up_on_one)
    text = '// skip 註解English\nconst a = 1;\n// 註解English\n'
    found = autocorrect(Document(uri='file:///big.ts', text=text, language_id='typescript'))
    assert [apply_edits(text, item.fix.edits) for item in found if item.fix] == [
        '// skip 註解English\nconst a = 1;\n// 註解 English\n'
    ]


def test_autocorrect_needs_no_install() -> None:
    assert AutoCorrectLinter().is_available() is True


@pytest.mark.skipif(shutil.which('vale') is None, reason='vale is not installed')
def test_the_vale_adapter_lints_the_text_it_is_given_rather_than_the_disk(project: Project) -> None:
    target = project.write('probe.py', 'def f():\n    pass\n')
    unsaved = 'def f():\n    # a semicolon; which is forbidden here.\n    pass\n'

    found = ValeLinter().run(Document(uri=target.resolve().as_uri(), text=unsaved, language_id='python'), ProseMap())
    assert any('Semicolon' in item.rule_id for item in found)


def test_the_autocorrect_adapter_offers_an_edit_for_text_never_saved() -> None:
    # The unspaced sample lives in an excluded fixture, so checking this repository does not flag it.
    text = (FIXTURES / 'autocorrect' / 'unspaced.py').read_text(encoding='utf-8')
    found = autocorrect(Document(uri='file:///nowhere/probe.py', text=text, language_id='python'))

    assert len(found) == 1
    assert found[0].fix is not None and found[0].fix.kind is FixKind.TARGETED
    assert found[0].fix.edits[0].new_text == '今天下午 3 點開會'


def test_autocorrect_edits_the_line_it_corrected_past_a_record_separator() -> None:
    text = "const FORMAT = '%H\x1e%s'\n// 使用sse传输\n"
    found = autocorrect(Document(uri='file:///probe.ts', text=text, language_id='typescript'))
    assert [apply_edits(text, item.fix.edits) for item in found if item.fix] == [
        "const FORMAT = '%H\x1e%s'\n// 使用 sse 传输\n"
    ]


@pytest.mark.skipif(shutil.which('vale') is None, reason='vale is not installed')
@pytest.mark.parametrize(
    ('text', 'language_id', 'suffix'),
    [
        (
            '// @ts-expect-error the source has no types; callers exercise it.\nimport { a } from "./a.mjs";\n',
            'typescript',
            '.ts',
        ),
        ('import os  # noqa: F401 kept for its side effect; nothing calls it\n', 'python', '.py'),
    ],
)
def test_vale_leaves_a_directive_alone_as_the_native_rules_do(
    tmp_path: pathlib.Path, text: str, language_id: str, suffix: str
) -> None:
    linter = ReportAggregator(Linter(DEFAULT_PARSER, RuleEngine(ALL_RULES)), (ValeLinter(aliases=PATH_ALIASES),))
    report = linter.run(
        Document(uri=(tmp_path / f'a{suffix}').as_uri(), text=text, language_id=language_id),
        rule_set(),
    )
    assert report.diagnostics == (), 'a tool reads the directive, so no rule reads its reason as prose'


@pytest.mark.skipif(shutil.which('vale') is None, reason='vale is not installed')
def test_vale_reads_a_code_block_as_its_own_language(tmp_path: pathlib.Path) -> None:
    text = 'Notes.\n\n```python\n# Keep it short; it runs often.\nx = "a; b"\n```\n'
    report = lint(
        Document(uri=(tmp_path / 'notes.md').as_uri(), text=text, language_id='markdown'),
        dataclasses.replace(rule_set(), reads_embedded=True),
        checkers=(ValeLinter(aliases=PATH_ALIASES),),
    )
    assert [(item.rule_id, item.range.start) for item in report.diagnostics] == [
        ('subedit.Semicolon', text.index(';'))
    ], 'only the comment is prose, so the string in the code is left alone'


TWO_BROKEN_PARAGRAPHS = (
    'Cap the size so the mmap does not\nblow past it, an unbounded value faults.\n\n'
    'Keep the cache warm so a restart does not\nreload it, a cold read stalls.\n'
)


def changed_lines(baseline: str) -> list[int]:
    changed = dataclasses.replace(document(TWO_BROKEN_PARAGRAPHS, 'markdown'), baseline=Baseline(baseline))
    report = ReportAggregator(Linter(DEFAULT_PARSER, RuleEngine(ALL_RULES))).run(changed, rule_set())
    return sorted({changed.positions.to_position(item.range.start).line for item in report.diagnostics})


def test_a_baseline_keeps_the_findings_in_prose_the_change_touched() -> None:
    first_paragraph = TWO_BROKEN_PARAGRAPHS.split('\n\n')[0] + '\n'
    assert changed_lines(first_paragraph) == [3], 'the first paragraph is as it was, so its finding is not ours'


def test_a_changed_line_brings_in_the_whole_unit_it_belongs_to() -> None:
    baseline = TWO_BROKEN_PARAGRAPHS.replace('reload it, a cold read stalls.', 'reload it.')
    assert changed_lines(baseline) == [3], 'a reflow reads the paragraph whole, from the line above the change'


DECISION_RECORD = MarkdownTemplate('adr', (TemplateSection('Context'), TemplateSection('Consequences')))
DECISION = '# Use Postgres\n\nWe pick one.\n\n## Context\n\nWe need a store.\n\n## Consequences\n\nWe run backups.\n'
WITHOUT_CONTEXT = DECISION.replace('## Context\n\nWe need a store.\n\n', '')


def found_since(text: str, baseline: str) -> list[str]:
    changed = dataclasses.replace(document(text, 'markdown'), baseline=Baseline(baseline))
    return found(lint(changed, dataclasses.replace(rule_set(), template=DECISION_RECORD)))


def test_a_finding_on_the_whole_file_the_baseline_lacked_is_kept_far_from_the_change() -> None:
    assert found_since(WITHOUT_CONTEXT, DECISION) == ['missing-section']


def test_a_finding_on_the_whole_file_the_baseline_had_is_not_the_change_s() -> None:
    edited = WITHOUT_CONTEXT.replace('We run backups.', 'We run nightly backups.')
    assert found_since(edited, WITHOUT_CONTEXT) == []


def test_a_heading_the_change_opened_into_a_block_is_reported_and_its_twin_is_not() -> None:
    before = '# Doc\n\nLead.\n\n## Alpha Part\n\nSome text.\n\n## Omega Part\n\n- one\n'
    after = before.replace('Some text.\n', '- two\n')
    changed = dataclasses.replace(document(after, 'markdown'), baseline=Baseline(before))
    leads = [item for item in lint(changed).diagnostics if item.rule_id == 'missing-lead-sentence']
    assert [after[item.range.start : item.range.end] for item in leads] == ['Alpha Part'], (
        'the list under Omega was there before'
    )


def test_a_document_without_a_baseline_keeps_every_finding() -> None:
    report = ReportAggregator(Linter(DEFAULT_PARSER, RuleEngine(ALL_RULES))).run(
        document(TWO_BROKEN_PARAGRAPHS, 'markdown'), rule_set()
    )
    assert len(report.diagnostics) == 2


class RecordingLinter(StubLinter):
    def __init__(self) -> None:
        super().__init__('recording')
        self.read: list[str] = []

    def read_ahead(self, documents: typing.Sequence[Document]) -> None:
        self.read.extend(document.path.name for document in documents)


def test_reading_ahead_skips_a_document_whose_surface_is_off() -> None:
    linter = RecordingLinter()
    aggregator = ReportAggregator(Linter(DEFAULT_PARSER, RuleEngine(ALL_RULES)), (linter,))
    on = Document(uri='file:///on.py', text='# note\n', language_id='python')
    off = Document(uri='file:///off.md', text='Note.\n', language_id='markdown')
    rules = dataclasses.replace(
        rule_set(), by_language={'markdown': RuleSet(enabled_rule_ids=frozenset(), is_off=True)}
    )
    aggregator.read_ahead((on, off), lambda _: rules)
    assert linter.read == ['on.py']


@pytest.mark.skipif(shutil.which('vale') is None, reason='vale is not installed')
def test_vale_reads_many_files_in_one_run_and_lints_alone_a_text_ahead_of_its_file(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    texts = {f'probe{index}.py': f'# note {index}; with a semicolon.\nx = {index}\n' for index in range(3)}
    documents = [
        Document(uri=project.write(name, text).resolve().as_uri(), text=text, language_id='python')
        for name, text in texts.items()
    ]
    edited = documents[0].with_text('# an edited note; with two; semicolons.\nx = 0\n')
    calls: list[list[str]] = []
    run = subprocess.run

    def counted(arguments: list[str], **options: typing.Any) -> subprocess.CompletedProcess[str]:
        calls.append(arguments)
        return run(arguments, **options)

    monkeypatch.setattr('subprocess.run', counted)
    linter = ValeLinter()
    linter.read_ahead(documents)
    read_ahead_calls = len(calls)
    found = [linter.run(document, ProseMap()) for document in (edited, *documents[1:])]
    assert read_ahead_calls <= 2, 'one run reads every file, and a second only when the bundled config stands in'
    assert len(calls) - read_ahead_calls <= 2, 'only the edited text, ahead of its file, runs alone'
    assert [sum('Semicolon' in item.rule_id for item in items) for items in found] == [2, 1, 1]


def _fake_vale(project: Project, body: str) -> pathlib.Path:
    executable = project.write('bin/vale', '#!/bin/sh\n' + body)
    executable.chmod(0o755)
    return executable


def _linter_syncing(
    project: Project, sync: str, *, finds_config: bool = False
) -> tuple[ValeLinter, pathlib.Path, pathlib.Path]:
    config = project.write('bundled/vale.ini', 'StylesPath = styles\nGrammars = python\n\n[*.py]\nBasedOnStyles = x\n')
    syncs = project.write('syncs.log', '')
    search = 'echo "{}"' if finds_config else 'echo E100 >&2'
    fake_vale = _fake_vale(
        project, f'if [ "$2" != sync ]; then cat > /dev/null; {search}; exit 0; fi\necho sync >> {syncs}\n{sync}'
    )
    linter = ValeLinter(executable=str(fake_vale), fallback_config=config)
    return linter, syncs, config.parent / 'styles' / 'config' / 'grammars'


def _count_lines(path: pathlib.Path) -> int:
    return len(path.read_text(encoding='utf-8').splitlines())
