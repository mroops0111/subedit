import dataclasses

import pytest
from factories import document, found, lint, markdown, rule_set

from subedit.domain import Document, RuleSettings, Severity
from subedit.domain.models.prose_language import ENGLISH, SIMPLIFIED_CHINESE, TRADITIONAL_CHINESE, ProseLanguage
from subedit.infrastructure import LANGUAGE_RULES


def ids(subject: Document, language: ProseLanguage | None, **settings: RuleSettings) -> list[str]:
    rules = dataclasses.replace(rule_set(settings=settings), prose_language=language)
    return found(lint(subject, rules, LANGUAGE_RULES))


def severities(subject: Document, language: ProseLanguage) -> list[Severity]:
    rules = dataclasses.replace(rule_set(), prose_language=language)
    return [diagnostic.severity for diagnostic in lint(subject, rules, LANGUAGE_RULES).diagnostics]


@pytest.mark.parametrize(
    'source',
    [
        pytest.param('This paragraph was copied from the upstream README.\n', id='an English paragraph'),
        pytest.param('## Getting Started\n\n說明如何開始。\n', id='an untranslated heading'),
        pytest.param(
            '先讀設定檔。這一步很重要。Please run the database migration before you start the server.\n',
            id='an English sentence after Chinese ones',
        ),
    ],
)
def test_a_sentence_in_english_is_foreign_to_chinese_prose(source: str) -> None:
    assert ids(markdown(source), TRADITIONAL_CHINESE) == ['foreign-language-sentence']


@pytest.mark.parametrize(
    'source',
    [
        pytest.param('使用 Docker Compose 與 Kubernetes Helm chart 部署服務。\n', id='terms in a Chinese sentence'),
        pytest.param('建立訂單 (CreateOrder) 會先檢查庫存。\n', id='a code name in parentheses'),
        pytest.param(
            '確定要儲存嗎？（This template is used to create a form. Are you sure you want to save it?）\n',
            id='a translation in full-width parentheses',
        ),
        pytest.param(
            '請用 UTF-8 儲存檔案。(To avoid corrupted characters, save the file as Unicode (UTF-8) encoded.)\n',
            id='a translation holding parentheses of its own',
        ),
        pytest.param('執行 `docker compose up --build --remove-orphans` 啟動。\n', id='a command in a code span'),
        pytest.param('## API\n\n說明介面。\n', id='a lone name as a heading'),
        pytest.param('禁止提交：API key、credentials、tokens\n', id='terms set apart by Chinese commas'),
        pytest.param(
            'Member 會從 Kdan service 同步 group info、roles、permissions。\n', id='terms outnumbering the Chinese'
        ),
        pytest.param('## stage_settings\n\n說明欄位。\n', id='an identifier as a heading'),
        pytest.param('## Overview {#overview}\n\n說明。\n', id='a heading with its attribute block'),
        pytest.param('![][image22] ![][image23]\n', id='images by reference'),
    ],
)
def test_english_carried_by_a_chinese_sentence_is_not_foreign(source: str) -> None:
    assert ids(markdown(source), TRADITIONAL_CHINESE) == []


def test_a_phrase_in_english_after_a_chinese_label_is_foreign() -> None:
    assert ids(markdown('說明：Available for every business plan and above.\n'), TRADITIONAL_CHINESE) == [
        'foreign-language-sentence'
    ]


def test_a_chinese_sentence_is_foreign_to_english_prose_once_it_outweighs_the_english() -> None:
    assert ids(markdown('這一段說明是從上游文件複製過來的。\n'), ENGLISH) == ['foreign-language-sentence']
    assert ids(markdown('Install the 繁體中文 language pack for the interface.\n'), ENGLISH) == []


def test_a_project_may_raise_the_minimum_a_foreign_sentence_holds() -> None:
    source = markdown('Please run the database migration first 再啟動。\n')
    settings = {'foreign-language-sentence': RuleSettings(options={'min-foreign-words': 7})}

    assert ids(source, TRADITIONAL_CHINESE) == ['foreign-language-sentence']
    assert ids(source, TRADITIONAL_CHINESE, **settings) == []


def test_a_foreign_sentence_is_a_warning_and_a_foreign_character_an_error() -> None:
    assert severities(markdown('This line is English.\n'), TRADITIONAL_CHINESE) == [Severity.WARNING]
    assert severities(markdown('這個設計可以避免超賣，这个也是。\n'), TRADITIONAL_CHINESE) == [Severity.ERROR]


@pytest.mark.parametrize(
    ('source', 'language'),
    [
        pytest.param('这个设计可以避免超賣。\n', TRADITIONAL_CHINESE, id='simplified in traditional'),
        pytest.param('這個设计可以避免超卖。\n', SIMPLIFIED_CHINESE, id='traditional in simplified'),
    ],
)
def test_a_character_of_the_other_written_form_is_foreign(source: str, language: ProseLanguage) -> None:
    assert ids(markdown(source), language) == ['foreign-script-character']


def test_a_character_of_the_other_written_form_in_code_is_left_alone() -> None:
    assert ids(markdown('設定 `这个` 參數即可。\n'), TRADITIONAL_CHINESE) == []


def test_nothing_is_checked_where_the_project_declares_no_language() -> None:
    assert ids(markdown('This line is English, 这个 is not.\n'), None) == []


def test_comments_are_judged_by_the_language_too() -> None:
    assert ids(document('# This comment was never translated.\nx = 1\n'), TRADITIONAL_CHINESE) == [
        'foreign-language-sentence'
    ]
