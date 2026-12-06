import dataclasses

import pytest
from factories import document, found, lint, markdown, rule_set

from subedit.domain import Document, RuleSettings, Severity
from subedit.domain.models.prose_language import ProseLanguage, word_count
from subedit.infrastructure import LANGUAGE_RULES


ENGLISH = ProseLanguage('en', 'Latn')
FRENCH = ProseLanguage('fr', 'Latn')
RUSSIAN = ProseLanguage('ru', 'Cyrl')
JAPANESE = ProseLanguage('ja', 'Jpan')
TRADITIONAL_CHINESE = ProseLanguage('zh-Hant', 'Hant')


def ids(subject: Document, language: ProseLanguage | None, **settings: RuleSettings) -> list[str]:
    rules = dataclasses.replace(rule_set(settings=settings), prose_language=language)
    return found(lint(subject, rules, LANGUAGE_RULES))


@pytest.mark.parametrize('language', [RUSSIAN, JAPANESE, TRADITIONAL_CHINESE])
@pytest.mark.parametrize(
    'source',
    [
        pytest.param('This paragraph was copied from the upstream README.\n', id='a paragraph'),
        pytest.param('## Getting Started\n', id='a heading'),
    ],
)
def test_english_is_foreign_to_a_language_written_in_another_script(source: str, language: ProseLanguage) -> None:
    assert ids(markdown(source), language) == ['foreign-language-sentence']


@pytest.mark.parametrize(
    'source',
    [
        pytest.param('## API\n', id='a lone name'),
        pytest.param('## stage_settings and SignTaskUsed\n', id='identifiers'),
        pytest.param('## Overview {#overview}\n', id='a heading attribute block'),
        pytest.param('![][image22] ![][image23]\n', id='images by reference'),
        pytest.param('`docker compose up --build --remove-orphans`\n', id='a code span'),
        pytest.param('(Save the file as Unicode (UTF-8) encoded. It keeps every character.)\n', id='a parenthetical'),
        pytest.param('"Copied from the upstream README as written."\n', id='a quotation'),
        pytest.param(
            '\N{LEFT-POINTING DOUBLE ANGLE QUOTATION MARK}Copied from the upstream README as written.'
            '\N{RIGHT-POINTING DOUBLE ANGLE QUOTATION MARK}\n',
            id='a quotation in guillemets',
        ),
    ],
)
def test_text_that_holds_no_prose_of_its_own_is_never_foreign(source: str) -> None:
    assert ids(markdown(source), RUSSIAN) == []


def test_a_language_in_the_same_script_is_not_told_apart() -> None:
    assert ids(markdown('This paragraph was copied from the upstream README.\n'), FRENCH) == []


@pytest.mark.parametrize(
    ('source', 'expected'),
    [
        pytest.param('使用 Docker Compose 與 Kubernetes Helm chart 部署服務。\n', [], id='terms in a sentence'),
        pytest.param('禁止提交：API key、credentials、tokens\n', [], id='terms set apart by commas'),
        pytest.param(
            '請先執行run the database migration指令。\n',
            ['foreign-language-sentence'],
            id='a phrase set with no spaces',
        ),
        pytest.param('Web app、Admin Console、Android app。\n', [], id='terms set apart by ideographic commas alone'),
        pytest.param(
            '說明：Available for every business plan and above.\n',
            ['foreign-language-sentence'],
            id='a phrase after a label',
        ),
        pytest.param(
            '先讀設定檔。這一步很重要。Please run the database migration before you start the server.\n',
            ['foreign-language-sentence'],
            id='a sentence after full stops with no space',
        ),
    ],
)
def test_english_in_chinese_prose_is_foreign_once_it_runs_to_a_phrase(source: str, expected: list[str]) -> None:
    assert ids(markdown(source), TRADITIONAL_CHINESE) == expected


def test_chinese_in_english_prose_is_foreign_once_it_outweighs_the_english() -> None:
    assert ids(markdown('這一段說明是從上游文件複製過來的。\n'), ENGLISH) == ['foreign-language-sentence']
    assert ids(markdown('Install the 繁體中文 language pack for the interface.\n'), ENGLISH) == []


def test_a_project_may_raise_the_minimum_an_english_phrase_in_chinese_runs_to() -> None:
    source = markdown('Please run the database migration first 再啟動。\n')
    settings = {'foreign-language-sentence': RuleSettings(options={'min-foreign-words': 7})}

    assert ids(source, TRADITIONAL_CHINESE) == ['foreign-language-sentence']
    assert ids(source, TRADITIONAL_CHINESE, **settings) == []


def test_a_foreign_sentence_is_a_warning() -> None:
    rules = dataclasses.replace(rule_set(), prose_language=RUSSIAN)
    diagnostics = lint(markdown('This line is English.\n'), rules, LANGUAGE_RULES).diagnostics

    assert [diagnostic.severity for diagnostic in diagnostics] == [Severity.WARNING]


def test_nothing_is_checked_where_the_project_declares_no_language() -> None:
    assert ids(markdown('This line is English.\n'), None) == []


def test_comments_are_judged_by_the_language_too() -> None:
    assert ids(document('# This comment was never translated.\nx = 1\n'), RUSSIAN) == ['foreign-language-sentence']


def test_a_list_item_in_a_comment_is_judged_as_a_paragraph_is() -> None:
    source = document('# - This list item was copied from the upstream README.\nx = 1\n')
    assert ids(source, RUSSIAN) == ['foreign-language-sentence']


def test_a_project_may_raise_the_units_a_wholly_foreign_sentence_holds() -> None:
    settings = {'foreign-language-sentence': RuleSettings(options={'min-wholly-foreign-units': 3})}

    assert ids(markdown('## Docker Compose\n'), JAPANESE) == ['foreign-language-sentence']
    assert ids(markdown('## Docker Compose\n'), JAPANESE, **settings) == []


@pytest.mark.parametrize(
    ('tag', 'script'),
    [
        pytest.param('en', 'Latn', id='a language CLDR writes in one script'),
        pytest.param('zh-Hant', 'Hant', id='a tag that names its script'),
        pytest.param('ur-Aran', 'Arab', id='a variant script giving way to its language script'),
    ],
)
def test_a_tag_names_the_script_its_language_is_written_in(tag: str, script: str) -> None:
    assert ProseLanguage.from_tag(tag) == ProseLanguage(tag, script)


def test_a_language_holds_only_a_script_unicode_defines() -> None:
    with pytest.raises(ValueError, match='a script Unicode does not define'):
        ProseLanguage('en', 'Qaaa')


@pytest.mark.parametrize(
    ('text', 'words'),
    [
        pytest.param('a parser and `lint()`', 4, id='words parted by spaces'),
        pytest.param('\N{FULLWIDTH LATIN CAPITAL LETTER W}' * 6, 3, id='characters of text set without spaces'),
    ],
)
def test_a_text_runs_to_the_words_its_units_weigh_as(text: str, words: int) -> None:
    assert word_count(text) == words
