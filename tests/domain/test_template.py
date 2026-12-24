import dataclasses

import pytest
from factories import lint, markdown, rule_ids
from factories import rule_set as enabling

from subedit.domain import Diagnostic, RuleSet, RuleSettings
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
    assert 'already holds the Consequences section' in repeated[0].message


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


def test_an_empty_document_misses_every_section_and_its_title() -> None:
    assert sorted(found_ids('')) == ['missing-section'] * 3 + ['section-level']


def test_a_section_at_another_level_is_reported_with_the_level_it_takes() -> None:
    nested = COMPLETE.replace('## Context', '### Context')
    [finding] = findings(nested)
    assert finding.rule_id == 'section-level'
    assert 'at level 2' in finding.message
    assert nested[finding.range.start : finding.range.end] == 'Context'


STEPS = MarkdownTemplate('steps', (TemplateSection('Context'), TemplateSection('Steps'), TemplateSection('Rollback')))
DECISION_AFTER_CONTEXT = MarkdownTemplate(
    'decision', (TemplateSection('Context'), TemplateSection('Decision', sections=(TemplateSection('Options'),)))
)
NESTED = MarkdownTemplate(
    'nested',
    (TemplateSection('Plan', sections=(TemplateSection('Build', sections=(TemplateSection('Test'),)),)),),
)


@pytest.mark.parametrize(
    ('template', 'headings', 'misleveled'),
    [
        pytest.param(STEPS, '# T|## Context|### Steps|## Rollback', ['Steps'], id='too deep after another'),
        pytest.param(STEPS, '# T|## Context|### Steps|### Rollback', ['Steps', 'Rollback'], id='two too deep'),
        pytest.param(STEPS, '# T|# Context|## Steps|## Rollback', ['Context'], id='the first too shallow'),
        pytest.param(
            DECISION_AFTER_CONTEXT,
            '# T|## Context|### Decision|### Options',
            ['Decision'],
            id='its subsection in place',
        ),
        pytest.param(NESTED, '# T|## Plan|## Build|#### Test', ['Build'], id='a subsection too shallow'),
        pytest.param(NESTED, '# T|## Plan|### Build|## Test', ['Test'], id='a nested subsection too shallow'),
        pytest.param(NESTED, '# T|## Plan|## Build|## Test', ['Build', 'Test'], id='two levels of subsection'),
    ],
)
def test_a_section_at_another_level_is_not_reported_missing_wherever_it_nests(
    template: MarkdownTemplate, headings: str, misleveled: list[str]
) -> None:
    text = '\n\n'.join(f'{heading}\n\nText.' for heading in headings.split('|')) + '\n'
    found = findings(text, templated(template))
    assert [item.rule_id for item in found] == ['section-level'] * len(misleveled)
    assert [text[item.range.start : item.range.end] for item in found] == misleveled


def test_a_heading_too_shallow_stands_for_one_section_only() -> None:
    inner = TemplateSection('Check', sections=(TemplateSection('Check'),))
    template = MarkdownTemplate('twice', (TemplateSection('Plan', sections=(inner,)),))
    text = '# T\n\nText.\n\n## Plan\n\nText.\n\n## Check\n\nText.\n'
    assert sorted(found_ids(text, templated(template))) == ['missing-section', 'section-level']


def test_a_subsection_past_the_next_section_belongs_to_neither() -> None:
    template = MarkdownTemplate(
        'plan', (TemplateSection('Plan', sections=(TemplateSection('Build'),)), TemplateSection('Rollback'))
    )
    text = '# T\n\nText.\n\n## Plan\n\nText.\n\n## Rollback\n\nText.\n\n## Build\n\nText.\n'
    assert sorted(found_ids(text, templated(template))) == ['missing-section', 'unexpected-section']


def test_a_level_1_heading_that_alone_names_a_section_is_no_title() -> None:
    shallow = COMPLETE.replace('# Use Postgres\n\nWe pick a database.\n\n## Context', '# Context')
    assert found_ids(shallow) == ['section-level', 'section-level'], 'the section is too shallow, and no title is left'
    assert findings(COMPLETE.replace('# Use Postgres', '# Context')) == [], 'the section stands under a title like it'
    assert findings(COMPLETE.replace('# Use Postgres', '# Links')) == [], 'the document may leave that section out'


def test_a_free_subsection_may_share_the_title_of_a_section_the_document_holds() -> None:
    shared = COMPLETE.replace('We need one store.\n', 'We need one store.\n\n### Consequences\n\nFew.\n')
    assert findings(shared) == []
    optional = COMPLETE.replace('We need one store.\n', 'We need one store.\n\n### Links\n\nSee these.\n')
    assert findings(optional) == [], 'a section the document may leave out is not missed'


def test_a_subsection_takes_the_level_below_its_section() -> None:
    shallow = COMPLETE.replace('### Options Considered', '## Options Considered')
    [finding] = findings(shallow)
    assert finding.rule_id == 'section-level'
    assert 'at level 3' in finding.message
    deep = COMPLETE.replace('### Options Considered', '#### Options Considered')
    [finding] = findings(deep)
    assert finding.rule_id == 'section-level'
    assert 'at level 3' in finding.message


def test_a_document_without_a_title_is_reported_once_on_its_first_heading() -> None:
    untitled = COMPLETE.replace('# Use Postgres\n\nWe pick a database.\n\n', '')
    [finding] = findings(untitled)
    assert finding.rule_id == 'section-level'
    assert untitled[finding.range.start : finding.range.end] == 'Context'


@pytest.mark.parametrize(
    ('front_matter', 'titled'),
    [
        pytest.param('---\nid: 1\ntitle: "Use Postgres"\n---\n', True, id='YAML'),
        pytest.param('+++\ntitle = "Use Postgres"\n+++\n', True, id='TOML'),
        pytest.param('---\nid: 1\n---\n', False, id='no title'),
        pytest.param('---\ntitle: ""\n---\n', False, id='an empty title'),
        pytest.param('---\ntitle: # later\n---\n', False, id='a comment for a title'),
        pytest.param('---\nauthor:\n  title: Editor\n---\n', False, id='a title inside another key'),
        pytest.param('+++\n[author]\ntitle = "Editor"\n+++\n', False, id='a title inside a TOML table'),
    ],
)
def test_a_title_in_front_matter_titles_the_document(front_matter: str, titled: bool) -> None:
    untitled = COMPLETE.replace('# Use Postgres\n\nWe pick a database.\n\n', '')
    assert found_ids(f'{front_matter}\n{untitled}') == ([] if titled else ['section-level'])


def test_a_level_1_heading_that_names_a_section_is_no_title_under_one_in_front_matter() -> None:
    text = '---\ntitle: T\n---\n\n' + ''.join(
        f'{heading}\n\nText.\n\n' for heading in ('# Context', '## Steps', '## Rollback')
    )
    [finding] = findings(text, templated(STEPS))
    assert finding.rule_id == 'section-level'
    assert text[finding.range.start : finding.range.end] == 'Context'
    titled = text.replace('# Context', '# A Title\n\nLead.\n\n## Context', 1)
    assert findings(titled, templated(STEPS)) == []


def test_a_template_at_level_1_holds_its_sections_at_the_top_and_needs_no_title() -> None:
    top = MarkdownTemplate('runbook', (TemplateSection('Steps'), TemplateSection('Rollback')), level=1)
    assert findings('# Steps\n\nRun it.\n\n# Rollback\n\nUndo it.\n', templated(top)) == []
    [finding] = findings('## Steps\n\nRun it.\n\n# Rollback\n\nUndo it.\n', templated(top))
    assert finding.rule_id == 'section-level'


def test_a_template_at_level_1_checks_the_lead_of_its_first_section() -> None:
    top = MarkdownTemplate('runbook', (TemplateSection('Steps'),), level=1)
    assert found_ids('# Steps\n\n- Run it.\n', templated(top)) == ['missing-lead-sentence'], (
        'the first heading opens a section, not a title that may open into a logo'
    )


def test_a_section_that_may_open_into_a_block_still_introduces_the_blocks_after_it() -> None:
    introduced = dataclasses.replace(
        templated(),
        settings={'missing-lead-sentence': RuleSettings(options={'introduced': ['list']})},
    )
    links = COMPLETE + '\n## Links\n\n- [RFC](rfc.md)\n'
    assert findings(links, introduced) == [], 'lead = false lets the section open straight into its list'
    [finding] = findings(links + '\n```sh\nmake\n```\n\n- [Runbook](runbook.md)\n', introduced)
    assert finding.rule_id == 'missing-lead-sentence'


@pytest.mark.parametrize('level', [0, 3])
def test_a_template_sets_its_sections_at_level_1_or_2(level: int) -> None:
    with pytest.raises(ValueError, match='level 1 or 2'):
        MarkdownTemplate('adr', (), level=level)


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
        pytest.param('[<img src="diagram.png">](diagram.png)\n', MarkdownContent.IMAGE, id='HTML image in a link'),
        pytest.param('[![CI][badge]][build]\n', MarkdownContent.IMAGE, id='image by reference'),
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


def test_a_template_section_may_open_straight_into_a_block_in_each_of_two_like_documents() -> None:
    links = COMPLETE + '\n## Links\n\n- https://example.com\n'
    assert findings(links) == []
    assert findings(links) == [], 'a second document with the same text is read as the first'


def test_a_template_section_still_asks_for_a_lead_by_default() -> None:
    assert found_ids(COMPLETE.replace('We run backups.\n', '- We run backups.\n')) == ['missing-lead-sentence']


def test_a_template_lists_each_title_once_among_the_same_sections() -> None:
    with pytest.raises(ValueError, match='context is listed twice'):
        MarkdownTemplate('adr', (TemplateSection('Context'), TemplateSection('context')))
