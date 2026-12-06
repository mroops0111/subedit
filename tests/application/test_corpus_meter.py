import dataclasses

import pytest
from factories import commit_message, markdown, rule_set

from subedit.application import CorpusMeter, CorpusStatistics, Distribution, OptionStatistics, SurfaceStatistics
from subedit.domain import Document, RuleSet, RuleSettings
from subedit.domain.models.prose_language import TRADITIONAL_CHINESE
from subedit.infrastructure import ALL_RULES, DEFAULT_PARSER


def measure_all(*documents: Document) -> CorpusStatistics:
    return CorpusMeter(DEFAULT_PARSER).run(documents, lambda _: rule_set())


def measure(*sources: str) -> SurfaceStatistics:
    documents = tuple(
        Document(uri=f'file:///a{index}.py', text=source, language_id='python') for index, source in enumerate(sources)
    )
    measured = measure_all(*documents).for_surface('comments')
    assert measured is not None
    return measured


def test_an_empty_corpus_reports_nothing() -> None:
    assert measure_all().surfaces == ()


def test_each_surface_is_measured_apart() -> None:
    measured = measure_all(
        Document(uri='file:///a.py', text='# note.\n', language_id='python'),
        markdown('# Notes\n\nA paragraph of two sentences. It ends here.\n'),
        commit_message('Add the parser\n\nIt reads the subject.\n'),
    )

    assert [surface.surface for surface in measured.surfaces] == ['comments', 'markdown', 'commit-messages']
    prose = measured.for_surface('markdown')
    assert prose is not None
    assert prose.sentence_lengths.count >= 2
    assert prose.line_counts == (), 'a Markdown block is not laid out in lines, so it has no line count'
    body = measured.for_surface('commit-messages')
    assert body is not None
    assert [distribution.label for distribution in body.line_counts] == ['all']


def test_an_empty_distribution_has_no_percentiles_rather_than_zero() -> None:
    empty = Distribution('none', ())
    assert empty.percentile(0.9) is None
    assert empty.minimum is None
    assert empty.maximum is None


def test_percentiles_bracket_the_data() -> None:
    distribution = Distribution('d', tuple(range(99, 0, -1)))
    assert distribution.minimum == distribution.percentile(0.0) == 1
    assert distribution.maximum == distribution.percentile(1.0) == 99
    assert distribution.percentile(0.5) == 50


def test_blocks_group_by_form_placement_and_visibility() -> None:
    report = measure(
        'def build():\n    """Public doc."""\n',
        'def _helper():\n    """Internal doc."""\n',
        'def f():\n    # inline\n    pass\n',
        'x = 1  # trailing\n',
    )
    labels = {distribution.label for distribution in report.line_counts}
    assert labels == {'doc/public', 'doc/internal', 'plain/inline-body', 'plain/trailing'}
    public = next(item for item in report.line_counts if item.label == 'doc/public')
    assert public.count == 1


def test_physical_width_measures_the_source_line_not_the_payload() -> None:
    indent = ' ' * 40
    report = measure(f'def a():\n{indent}# short\n')
    assert report.physical_widths.maximum == len(f'{indent}# short')


def test_an_unbreakable_sentence_is_one_that_is_long_with_no_comma() -> None:
    breakable = 'x = 1  # ' + 'word ' * 30 + 'and, a comma here.\n'
    unbreakable = 'y = 2  # ' + 'word ' * 30 + 'no comma at all.\n'
    report = measure(breakable, unbreakable)
    counts = dict(report.unbreakable_counts_by_width)
    assert counts[80] == 1
    assert counts[120] == 1


def test_a_short_sentence_is_never_unbreakable() -> None:
    report = measure('# brief note.\n')
    assert all(count == 0 for _, count in report.unbreakable_counts_by_width)


@pytest.mark.parametrize('width', [72, 80, 88, 100, 120])
def test_every_configured_width_is_reported(width: int) -> None:
    assert width in dict(measure('# note.\n').unbreakable_counts_by_width)


def test_unbreakable_counts_fall_as_the_width_rises() -> None:
    source = '# ' + 'word ' * 20 + 'without any comma.\n'
    counts = [count for _, count in sorted(measure(source).unbreakable_counts_by_width)]
    assert counts == sorted(counts, reverse=True)


def options_of(*documents: Document, settings: dict[str, RuleSettings] | None = None) -> dict[str, OptionStatistics]:
    measured = CorpusMeter(DEFAULT_PARSER, rules=ALL_RULES).run(
        documents, lambda _: rule_set(width=50, settings=settings)
    )
    return {
        f'{option.rule_id} {option.option.name}': option for surface in measured.surfaces for option in surface.options
    }


def values(options: dict[str, OptionStatistics], name: str) -> tuple[int, ...]:
    return tuple(sorted(options[name].distribution.measurements))


def test_a_comment_is_measured_against_the_limit_for_its_kind() -> None:
    options = options_of(Document(uri='file:///a.py', text='# one.\n# two.\nx = 1\n', language_id='python'))

    assert values(options, 'comment-too-long max-plain-lines') == (2,)
    assert values(options, 'comment-too-long max-public-doc-lines') == ()


def test_a_broken_sentence_is_measured_by_its_shortest_line_as_the_project_lays_it_out() -> None:
    sentence = 'the cache keeps every entry it reads from disk, so a second read is quick'
    options = options_of(Document(uri='file:///a.py', text=f'x = 1\n# {sentence}.\n', language_id='python'))

    assert values(options, 'line-too-short min-line-width') == (len('so a second read is quick.'),)


def test_a_comment_beside_code_is_measured_by_no_rule_on_breaks() -> None:
    options = options_of(
        Document(
            uri='file:///a.py',
            text='x = 1  # reads files, the rule engine, a fixer, and the rest\n',
            language_id='python',
        )
    )

    assert values(options, 'mid-list-break max-item-words') == ()
    assert values(options, 'line-too-short min-line-width') == ()


@pytest.mark.parametrize(
    ('sentence', 'expected'),
    [
        pytest.param(
            'It reads the source files, the rule engine, a fixer, and the rest of what the project holds.',
            (2, 3),
            id='items of a serial list',
        ),
        pytest.param(
            'In short, when the cache is cold, the parser reads every file it finds, and the fixer writes.',
            (),
            id='clauses before a closer',
        ),
        pytest.param(
            'However, the linter, a fixer, and a parser run over each file.', (2, 2), id='a lead-in before the items'
        ),
        pytest.param('It reads files, a fixer, and the rest.', (), id='a sentence that fits on its line'),
    ],
)
def test_the_items_of_a_serial_list_are_measured_in_words(sentence: str, expected: tuple[int, ...]) -> None:
    options = options_of(Document(uri='file:///a.py', text=f'# {sentence}\nx = 1\n', language_id='python'))

    assert values(options, 'mid-list-break max-item-words') == expected


def test_each_kind_of_label_is_measured_against_its_own_limit() -> None:
    options = options_of(
        markdown(
            'A lead.\n\n- **Bold Label Here**: text.\n- Plain label: text.\n'
            '- ＷＩＤＥ：text.\n'  # noqa: RUF001
            '- The cache is warm: a clause.\n\nNote: a tag.\n'
        )
    )

    assert values(options, 'mid-sentence-colon max-bold-label-words') == (3,)
    # A tag is held to the label limit as well as its own.
    assert values(options, 'mid-sentence-colon max-label-words') == (1, 2)
    assert values(options, 'mid-sentence-colon max-full-width-label-characters') == (4,)
    assert values(options, 'mid-sentence-colon max-tag-words') == (1,)


def test_a_paragraph_opening_on_lowercase_wide_text_is_no_label_to_measure() -> None:
    options = options_of(markdown('ｗｉｄｅ ｔｅｘｔ：then a clause.\n'))  # noqa: RUF001

    assert values(options, 'mid-sentence-colon max-full-width-label-characters') == ()


@pytest.mark.parametrize(
    'text',
    [
        pytest.param('- Each run of the parser reads these kinds of files and their headers:\n', id='a trailing colon'),
        pytest.param('- The team meets on the third floor at 10:30 sharp.\n', id='a time'),
        pytest.param('- Read `host:port` from the config.\n', id='a colon in code'),
    ],
)
def test_a_colon_the_rule_never_judges_measures_no_label(text: str) -> None:
    options = options_of(markdown(f'A lead.\n\n{text}'))

    assert values(options, 'mid-sentence-colon max-label-words') == ()


def test_the_english_in_a_sentence_it_outweighs_is_measured_where_chinese_is_declared() -> None:
    measured = CorpusMeter(DEFAULT_PARSER, rules=ALL_RULES).run(
        (markdown('Please run the database migration first 再啟動。\n\n使用 Docker 部署。\n'),),
        lambda _: dataclasses.replace(rule_set(), prose_language=TRADITIONAL_CHINESE),
    )
    options = {f'{option.rule_id} {option.option.name}': option for option in measured.surfaces[0].options}

    assert values(options, 'foreign-language-sentence min-foreign-words') == (6,)


def test_a_commit_subject_is_measured_in_columns() -> None:
    options = options_of(commit_message('Add the parser\n'))

    assert values(options, 'subject-too-long max-subject-width') == (len('Add the parser'),)


def test_an_option_shows_the_value_the_project_sets_beside_its_default() -> None:
    options = options_of(
        commit_message('Add the parser\n'),
        settings={'subject-too-long': RuleSettings(options={'max-subject-width': 50})},
    )

    measured = options['subject-too-long max-subject-width']
    assert (measured.option.default, measured.setting) == (72, 50)


def test_a_rule_is_measured_even_when_the_project_runs_it_not() -> None:
    measured = CorpusMeter(DEFAULT_PARSER, rules=ALL_RULES).run(
        (commit_message('Add the parser\n'),), lambda _: rule_set(())
    )

    surface = measured.for_surface('commit-messages')
    assert surface is not None
    assert any(option.rule_id == 'subject-too-long' for option in surface.options)


def test_each_value_the_configs_set_is_measured_apart() -> None:
    plain = RuleSettings(options={'max-plain-lines': 2})
    measured = CorpusMeter(DEFAULT_PARSER, rules=ALL_RULES).run(
        (
            Document(uri='file:///a/a.py', text='# one.\nx = 1\n', language_id='python'),
            Document(uri='file:///b/b.py', text='# one.\n# two.\nx = 1\n', language_id='python'),
        ),
        lambda document: rule_set(settings={'comment-too-long': plain} if '/b/' in document.uri else None),
    )

    surface = measured.for_surface('comments')
    assert surface is not None
    plain_lines = {
        option.setting: option.distribution.measurements
        for option in surface.options
        if option.option.name == 'max-plain-lines'
    }
    assert plain_lines == {4: (1,), 2: (2,)}


def test_a_surface_the_project_switches_off_is_not_measured() -> None:
    off = RuleSet(frozenset(), is_off=True)
    measured = CorpusMeter(DEFAULT_PARSER, rules=ALL_RULES).run(
        (commit_message('Add the parser\n'),),
        lambda _: dataclasses.replace(rule_set(), by_language={'git-commit': off}),
    )

    assert measured.surfaces == ()


def test_a_surface_no_rule_measures_has_no_options() -> None:
    assert measure('# note.\n').options == (), 'a meter given no rules measures no option'
