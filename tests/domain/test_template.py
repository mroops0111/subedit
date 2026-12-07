import dataclasses

import pytest
from factories import lint, markdown, rule_ids
from factories import rule_set as enabling

from subedit.domain import Baseline, Diagnostic, Document, RuleSet
from subedit.domain.models.markdown import MarkdownContent
from subedit.domain.models.markdown_template import MarkdownTemplate, TemplateSection
from subedit.infrastructure import MARKDOWN_RULES, TEMPLATE_RULES


RULES = MARKDOWN_RULES + TEMPLATE_RULES
DECISION_RECORD = MarkdownTemplate(
    'adr',
    (
        TemplateSection('Context', hint='Say what forces the decision.'),
        TemplateSection(
            'Decision',
            sections=(
                TemplateSection('Options Considered', optional=True, content=frozenset({MarkdownContent.TABLE})),
            ),
        ),
        TemplateSection('Consequences'),
        TemplateSection('Links', optional=True, lead=False),
    ),
)
# The rules on a document's shape, leaving out those on its wording.
SHAPE_RULE_IDS = rule_ids(TEMPLATE_RULES) | {'missing-lead-sentence'}
COMPLETE = (
    '# Use Postgres\n\n'
    'We pick a database.\n\n'
    '## Context\n\nWe need one store.\n\n'
    '## Decision\n\nWe use Postgres.\n\n'
    '### Options Considered\n\nTwo fit.\n\n| Option | Cost |\n| --- | --- |\n| Postgres | Low |\n\n'
    '## Consequences\n\nWe run backups.\n'
)


def templated(template: MarkdownTemplate | None = DECISION_RECORD) -> RuleSet:
    return dataclasses.replace(enabling(rule_ids(RULES)), template=template)


def findings(text: str, rules: RuleSet | None = None) -> list[Diagnostic]:
    report = lint(markdown(text), rules or templated(), RULES)
    return [item for item in report.diagnostics if item.rule_id in SHAPE_RULE_IDS]


def found_ids(text: str, rules: RuleSet | None = None) -> list[str]:
    return [item.rule_id for item in findings(text, rules)]


def found_ids_of(document: Document) -> list[str]:
    return [item.rule_id for item in lint(document, templated(), RULES).diagnostics if item.rule_id in SHAPE_RULE_IDS]


def test_a_document_that_follows_its_template_passes() -> None:
    assert findings(COMPLETE) == []


def test_a_document_bound_to_no_template_is_left_alone() -> None:
    assert findings('# Notes\n\n## Anything\n\nText.\n', templated(None)) == []


def test_a_missing_section_is_reported_with_its_hint() -> None:
    missing = findings(COMPLETE.replace('## Context\n\nWe need one store.\n\n', ''))
    assert [item.rule_id for item in missing] == ['missing-section']
    assert 'Context' in missing[0].message
    assert 'Say what forces the decision.' in missing[0].message


def test_an_optional_section_may_be_left_out() -> None:
    without_options = COMPLETE[: COMPLETE.index('### Options')] + COMPLETE[COMPLETE.index('## Consequences') :]
    assert findings(without_options) == []


def test_a_missing_subsection_is_reported_under_its_parent() -> None:
    template = MarkdownTemplate('adr', (TemplateSection('Decision', sections=(TemplateSection('Options'),)),))
    missing = findings('# Title\n\nLead.\n\n## Decision\n\nWe decide.\n', templated(template))
    assert [item.rule_id for item in missing] == ['missing-section']
    assert 'under Decision' in missing[0].message


def test_a_section_the_template_does_not_list_is_unexpected() -> None:
    extra = findings(COMPLETE + '\n## Appendix\n\nMore.\n')
    assert [item.rule_id for item in extra] == ['unexpected-section']
    assert 'Appendix' in extra[0].message


def test_a_section_written_twice_is_unexpected_the_second_time() -> None:
    repeated = findings(COMPLETE + '\n## Consequences\n\nMore.\n')
    assert [item.rule_id for item in repeated] == ['unexpected-section']
    assert 'already holds a Consequences section' in repeated[0].message


def test_a_template_not_strict_lets_other_sections_sit_among_its_own() -> None:
    loose = dataclasses.replace(DECISION_RECORD, strict=False)
    assert findings(COMPLETE + '\n## Appendix\n\nMore.\n', templated(loose)) == []
    assert found_ids(COMPLETE.replace('## Context', '## Background'), templated(loose)) == ['missing-section']


def test_a_section_not_strict_lets_other_subsections_sit_among_its_own() -> None:
    template = MarkdownTemplate(
        'adr', (TemplateSection('Decision', sections=(TemplateSection('Options'),), strict=False),)
    )
    text = '# Title\n\nLead.\n\n## Decision\n\nWe decide.\n\n### Risks\n\nFew.\n\n### Options\n\nTwo.\n'
    assert findings(text, templated(template)) == []
    assert found_ids(text + '\n## Appendix\n\nMore.\n', templated(template)) == ['unexpected-section']


def test_a_section_that_lists_no_subsections_leaves_them_free() -> None:
    free = COMPLETE.replace('We need one store.\n', 'We need one store.\n\n### Load\n\nIt is small.\n')
    assert findings(free) == []


def test_sections_out_of_order_are_reported_at_the_one_out_of_place() -> None:
    swapped = COMPLETE.replace('## Context\n\nWe need one store.\n\n', '') + '\n## Context\n\nWe need one store.\n'
    out_of_order = findings(swapped)
    assert [item.rule_id for item in out_of_order] == ['section-out-of-order']
    assert 'Context before Decision, so move it above' in out_of_order[0].message


def test_a_section_put_first_by_mistake_is_the_only_one_reported() -> None:
    template = MarkdownTemplate('steps', tuple(TemplateSection(title) for title in 'ABCDE'))
    text = '# Steps\n\nLead.\n\n' + ''.join(f'## {title}\n\nText.\n\n' for title in 'EABCD')
    out_of_order = findings(text, templated(template))
    assert [item.message for item in out_of_order] == [
        'The steps template lists E after D, so move it below that section.'
    ]


def test_a_later_level_1_heading_is_a_section_the_template_has_to_list() -> None:
    assert found_ids(COMPLETE + '\n# Appendix\n\nMore.\n') == ['unexpected-section']


def test_a_template_that_lists_no_sections_leaves_them_free() -> None:
    assert findings(COMPLETE, templated(MarkdownTemplate('notes', ()))) == []


@pytest.mark.parametrize(
    'heading',
    [
        pytest.param('## context', id='case'),
        pytest.param('## Context ##', id='closing number signs'),
        pytest.param('## **Context**', id='emphasis'),
        pytest.param('## `Context`', id='code'),
    ],
)
def test_titles_match_whatever_their_case_and_markup(heading: str) -> None:
    assert findings(COMPLETE.replace('## Context', heading)) == []


def test_an_empty_document_misses_every_section() -> None:
    assert found_ids('') == ['missing-section'] * 3


def test_a_section_removed_since_the_baseline_is_reported_though_no_line_near_it_changed() -> None:
    removed = COMPLETE.replace('## Context\n\nWe need one store.\n\n', '')
    changed = dataclasses.replace(markdown(removed), baseline=Baseline(COMPLETE))
    assert found_ids_of(changed) == ['missing-section']


def test_a_section_missing_from_the_baseline_too_is_not_the_change_s() -> None:
    removed = COMPLETE.replace('## Context\n\nWe need one store.\n\n', '')
    edited = dataclasses.replace(
        markdown(removed.replace('We run backups.', 'We run nightly backups.')), baseline=Baseline(removed)
    )
    assert found_ids_of(edited) == []


def test_a_section_lacking_the_content_it_asks_for_is_reported() -> None:
    no_table = COMPLETE.replace('\n| Option | Cost |\n| --- | --- |\n| Postgres | Low |\n', '')
    lacking = findings(no_table)
    assert [item.rule_id for item in lacking] == ['missing-section-content']
    assert 'a table' in lacking[0].message


@pytest.mark.parametrize(
    ('block', 'content'),
    [
        pytest.param('- one\n- two\n', MarkdownContent.LIST, id='list'),
        pytest.param('[![Diagram](diagram.png)](diagram.png)\n', MarkdownContent.IMAGE, id='image in a link'),
        pytest.param('**![Diagram](diagram.png)**\n', MarkdownContent.IMAGE, id='image in emphasis'),
        pytest.param('<img src="diagram.png" width="400">\n', MarkdownContent.IMAGE, id='image in HTML'),
        pytest.param('```sh\nmake\n```\n', MarkdownContent.CODE, id='code'),
        pytest.param('> Quoted.\n', MarkdownContent.QUOTE, id='quote'),
        pytest.param('![Diagram](diagram.png)\n', MarkdownContent.IMAGE, id='image'),
        pytest.param('See ![Diagram](diagram.png) here.\n', MarkdownContent.IMAGE, id='image in a sentence'),
    ],
)
def test_each_kind_of_content_is_found(block: str, content: MarkdownContent) -> None:
    template = MarkdownTemplate('guide', (TemplateSection('Usage', content=frozenset({content})),))
    text = f'# Guide\n\nLead.\n\n## Usage\n\nIt goes so.\n\n{block}'
    assert findings(text, templated(template)) == []
    assert found_ids('# Guide\n\nLead.\n\n## Usage\n\nIt goes so.\n', templated(template)) == [
        'missing-section-content'
    ]


def test_content_inside_a_subsection_belongs_to_the_subsection() -> None:
    template = MarkdownTemplate('guide', (TemplateSection('Usage', content=frozenset({MarkdownContent.LIST})),))
    text = '# Guide\n\nLead.\n\n## Usage\n\nIt goes so.\n\n### Steps\n\nThese.\n\n- one\n'
    assert found_ids(text, templated(template)) == ['missing-section-content']


def test_a_template_section_may_open_straight_into_a_block() -> None:
    assert findings(COMPLETE + '\n## Links\n\n- https://example.com\n') == []


def test_a_template_section_still_asks_for_a_lead_by_default() -> None:
    assert found_ids(COMPLETE.replace('We run backups.\n', '- We run backups.\n')) == ['missing-lead-sentence']


def test_a_template_lists_each_title_once_among_the_same_sections() -> None:
    with pytest.raises(ValueError, match='context is listed twice'):
        MarkdownTemplate('adr', (TemplateSection('Context'), TemplateSection('context')))
