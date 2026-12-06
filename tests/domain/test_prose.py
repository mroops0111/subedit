import pytest

from subedit.domain.models import Prose
from subedit.domain.models.prose import (
    enclosed_spans,
    is_protected,
    join_lines,
    opening_words,
    protected_spans,
    quotation_spans,
    text_width,
)
from subedit.domain.models.reflow import BreakPolicy, break_cost, reflow_sentence


ITEM_WORDS = 3

# A clause, then a list that a break before its last item would split.
GATEWAY = (
    'Goes through the full Gateway assembly, so the auth resolver, base URL, '
    'and URI-template-driven kwarg passing are all exercised together.'
)


def texts(prose: Prose) -> list[str]:
    return [sentence.text for sentence in prose.sentences()]


@pytest.mark.parametrize(
    ('text', 'expected'),
    [('plain', 5), ('ＷＩＤＥ', 8), ('Read ＷＩＤＥ.', 14)],
)
def test_a_wide_character_fills_two_columns(text: str, expected: int) -> None:
    assert text_width(text) == expected


@pytest.mark.parametrize(
    ('text', 'kept'),
    [
        ('See [the guide][guide] now.', 'See [the guide]' + ' ' * 7 + ' now.'),
        ('Overview {#overview}', 'Overview            '),
    ],
    ids=['a reference label', 'a heading attribute block'],
)
def test_markup_beside_prose_is_protected(text: str, kept: str) -> None:
    spans = protected_spans(text)
    assert ''.join(' ' if is_protected(offset, spans) else character for offset, character in enumerate(text)) == kept


def test_empty_prose_has_no_sentences() -> None:
    assert Prose('').sentences() == ()
    assert Prose('   \n  ').sentences() == ()


def test_a_single_sentence_stays_whole() -> None:
    assert texts(Prose('cap the size to the CI limit.')) == ['cap the size to the CI limit.']


def test_sentences_split_on_terminators() -> None:
    prose = Prose('first one. second one! third one? fourth')
    assert texts(prose) == ['first one.', 'second one!', 'third one?', 'fourth']


def test_a_chinese_sentence_ends_at_its_full_stop_with_no_space_after_it() -> None:
    prose = Prose('先讀設定檔。真的嗎？Then start the server.')
    assert texts(prose) == ['先讀設定檔。', '真的嗎？', 'Then start the server.']


def test_physical_lines_are_flattened_before_segmentation() -> None:
    prose = Prose('cap the size to the CI mmap limit,\nan unbounded value faults the runner.')
    assert texts(prose) == ['cap the size to the CI mmap limit, an unbounded value faults the runner.']


@pytest.mark.parametrize(
    'text',
    [
        'use a helper, e.g. the clock, before this runs',
        'the port, i.e. the interface, lives in domain',
        'compare vs. the previous value here',
        'see Smith et al. for the derivation',
        'the fix landed in No. 5 last week',
    ],
)
def test_abbreviations_do_not_end_a_sentence(text: str) -> None:
    assert len(Prose(text).sentences()) == 1


def test_no_ends_a_sentence_unless_a_number_follows() -> None:
    assert texts(Prose('just say no. then move on.')) == ['just say no.', 'then move on.']


@pytest.mark.parametrize(
    'text',
    [
        'Ask Mr. Smith before the release.',
        'Ask Prof. Lee about the Dept. budget.',
        'Read the Ph.D. thesis first.',
        'Runs at 5 p.m. every day.',
        'The change landed in Sec. 4 of the spec.',
        'See Fig. 3 for the layout.',
    ],
)
def test_a_known_abbreviation_ends_no_sentence(text: str) -> None:
    assert len(Prose(text).sentences()) == 1


@pytest.mark.parametrize(
    'text',
    ['The tool is written in Go. It runs fast.', 'Then click OK. The dialog closes.', 'Restart your PC. Then log in.'],
)
def test_a_cldr_entry_that_is_also_a_word_ends_a_sentence_before_a_capital(text: str) -> None:
    assert len(Prose(text).sentences()) == 2


def test_a_reference_abbreviation_ends_its_sentence_when_no_number_follows() -> None:
    assert texts(Prose('The layout is in the next sec. Then it ends.')) == [
        'The layout is in the next sec.',
        'Then it ends.',
    ]


def test_a_project_abbreviation_ends_no_sentence_and_keeps_its_case() -> None:
    prose = Prose('Ask the Corp. head first. The corp. moves.')
    assert texts(prose) == ['Ask the Corp.', 'head first.', 'The corp.', 'moves.']
    assert [sentence.text for sentence in prose.sentences(frozenset({'Corp.'}))] == [
        'Ask the Corp. head first.',
        'The corp.',
        'moves.',
    ]


@pytest.mark.parametrize(
    'text',
    [
        'the cap is 3.14 percent of the budget',
        'requires version 3.11 or newer to build',
        'the ratio 0.5 holds across every run',
    ],
)
def test_decimals_do_not_end_a_sentence(text: str) -> None:
    assert len(Prose(text).sentences()) == 1


@pytest.mark.parametrize(
    'text',
    [
        'see https://vale.sh/docs/formats/code for the details',
        'mirrored at www.example.com/a.b.c today',
    ],
)
def test_urls_do_not_end_a_sentence(text: str) -> None:
    assert len(Prose(text).sentences()) == 1


def test_code_spans_do_not_end_a_sentence() -> None:
    assert len(Prose('call `obj.method.chain` before the flush').sentences()) == 1


def test_an_initial_does_not_end_a_sentence() -> None:
    assert len(Prose('named after J. Smith originally').sentences()) == 1


def test_a_terminator_needs_whitespace_after_it() -> None:
    assert len(Prose('the file a.ts holds it').sentences()) == 1


def test_a_closing_quote_after_a_terminator_still_ends_the_sentence() -> None:
    assert texts(Prose('he said "stop." then left the room.')) == ['he said "stop."', 'then left the room.']


@pytest.mark.parametrize(
    'text',
    [
        'a paragraph of 「。」 was delivered where one was planned.',
        'the model wrote “ＯＫ。” in one message and called the tool in the next.',
        'the dialog asks （Are you sure? It cannot be undone.） before it saves.',
        'the panel cut it to 「394716799....」 with the share gone.',
        'a full-width stop such as 。 or ？ standing apart ends no sentence.',
    ],
)
def test_a_stop_inside_a_quotation_or_brackets_of_any_width_or_standing_apart_ends_no_sentence(text: str) -> None:
    assert texts(Prose(text)) == [text]


def test_sentence_offsets_address_the_flattened_text() -> None:
    prose = Prose('first one. second one.')
    first, second = prose.sentences()
    assert prose.flattened[first.offset : first.end] == 'first one.'
    assert prose.flattened[second.offset : second.end] == 'second one.'


def test_physical_lines_are_preserved_separately() -> None:
    prose = Prose('one\ntwo\nthree')
    assert prose.physical_lines == ('one', 'two', 'three')
    assert prose.flattened == 'one two three'


def test_a_backslash_b_block_is_literal_and_excluded_from_prose() -> None:
    prose = Prose('Run it.\n\n\\b example --flag value\n\\b example --other value\n\nDone.')
    literal = [segment for segment in prose.segments() if segment.is_literal]

    assert len(literal) == 1
    assert literal[0].lines == ('\\b example --flag value', '\\b example --other value')
    assert prose.flattened == 'Run it. Done.'


def test_an_indented_block_is_literal() -> None:
    prose = Prose('Summary.\n\n    code_line(1)\n    code_line(2)\n\nTrailing text.')
    assert prose.flattened == 'Summary. Trailing text.'


def test_a_fenced_block_is_literal_including_its_fences() -> None:
    prose = Prose('Before.\n```\ncode here\n```\nAfter.')
    assert prose.flattened == 'Before. After.'


def test_literal_lines_stay_available_for_rendering() -> None:
    prose = Prose('Before.\n    indented code\nAfter.')
    assert [segment.lines for segment in prose.segments()] == [
        ('Before.',),
        ('    indented code',),
        ('After.',),
    ]


def test_a_literal_block_produces_no_sentences() -> None:
    assert Prose('\\b just --an example\n').sentences() == ()


def test_prose_without_literal_blocks_is_unchanged() -> None:
    prose = Prose('cap the size to the limit,\nan unbounded value faults')
    assert [segment.is_literal for segment in prose.segments()] == [False]
    assert prose.flattened == 'cap the size to the limit, an unbounded value faults'


@pytest.mark.parametrize(
    'line',
    ['1. first item here', '2) second item', '- a bullet', '* another bullet', '+ a third', 'a. lettered item'],
)
def test_a_list_item_is_literal_structure(line: str) -> None:
    prose = Prose(f'Lead in.\n\n{line}\n\nTail prose.')
    assert any(segment.is_literal and line in segment.lines for segment in prose.segments())


def test_a_numbered_list_is_not_split_into_marker_and_body() -> None:
    prose = Prose('Order:\n\n1. Detect the flows.\n2. Pick one per entry.\n\nTail.')
    assert [sentence.text for sentence in prose.sentences()] == ['Order: Tail.']


def test_a_decimal_is_still_not_a_list_marker() -> None:
    assert len(Prose('the cap is 3.14 percent of the budget').sentences()) == 1


def test_a_wrapped_list_item_stays_with_its_marker() -> None:
    prose = Prose(
        'Steps below.\n'
        '\n'
        '1. The first step runs,\n'
        '   and this line continues it rather than opening a paragraph.\n'
        '2. The second step.'
    )
    literal_text = [segment.lines for segment in prose.segments() if segment.is_literal]

    assert any('and this line continues it' in line for lines in literal_text for line in lines), (
        'a continuation indented under its marker belongs to the item, not to the prose around it'
    )


def test_a_list_ends_at_a_blank_line() -> None:
    prose = Prose('1. An item.\n\nA paragraph that follows.')
    trailing = [segment for segment in prose.segments() if not segment.is_literal]

    assert any('A paragraph that follows.' in line for segment in trailing for line in segment.lines)


def test_an_unindented_line_after_a_list_is_prose_again() -> None:
    prose = Prose('1. An item.\nA sentence at the left margin.')
    flowing = [segment for segment in prose.segments() if not segment.is_literal]

    assert any('A sentence at the left margin.' in line for segment in flowing for line in segment.lines)


def test_an_unindented_line_after_a_chinese_list_item_is_prose_again() -> None:
    prose = Prose('1. 第一項。\n左邊界的一句話。')
    flowing = [segment for segment in prose.segments() if not segment.is_literal]

    assert any('左邊界的一句話。' in line for segment in flowing for line in segment.lines)


def test_a_possessive_ends_its_sentence() -> None:
    prose = Prose("The audience is the gateway's URI, never the upstream API's. The spec requires it.")
    assert texts(prose) == ["The audience is the gateway's URI, never the upstream API's.", 'The spec requires it.']


def test_a_period_inside_brackets_ends_no_sentence() -> None:
    prose = Prose('headers (``Authorization``, ``X-API-Key``, ...) they want on the request.')
    assert len(prose.sentences()) == 1


@pytest.mark.parametrize(
    ('sentence', 'expected'),
    [
        ('a list (one, two, three) and then, a clause.', ('a list (one, two, three) and then,', 'a clause.')),
        ('the names ``a, b`` and more, then a clause.', ('the names ``a, b`` and more,', 'then a clause.')),
        ('1) a stray bracket, then a clause.', ('1) a stray bracket,', 'then a clause.')),
    ],
)
def test_only_a_comma_outside_brackets_and_code_breaks_a_sentence(sentence: str, expected: tuple[str, ...]) -> None:
    assert reflow_sentence(sentence, width=len(sentence) - 1) == expected


def test_a_break_lands_between_clauses_rather_than_inside_a_list() -> None:
    assert reflow_sentence(GATEWAY, width=100, policy=BreakPolicy(list_item_words=ITEM_WORDS)) == (
        'Goes through the full Gateway assembly,',
        'so the auth resolver, base URL, and URI-template-driven kwarg passing are all exercised together.',
    )


def test_a_brief_clause_standing_alone_is_no_list_item() -> None:
    pieces = ('A pointer into a component,', 'or a name outside the grammar,', 'returns ``None``,', 'so it is inlined.')
    lines = (' '.join(pieces[:3]), pieces[3])
    assert break_cost(lines, ITEM_WORDS) == 0


def test_fewer_lines_outrank_a_clause_boundary() -> None:
    sentence = 'first clause here, second clause, third clause that runs on.'
    assert len(reflow_sentence(sentence, width=40)) == 2


def test_an_appositive_is_no_list_item() -> None:
    lines = (
        'The extension adds a field and a required name to ``owner``, a ``Person``,',
        'and types ``approver``, a ``Reviewer`` in ``Base``, by a second component, ``Admin``.',
    )
    assert break_cost(lines, ITEM_WORDS) == 0


def test_parallel_items_led_by_articles_still_form_a_list() -> None:
    lines = ('It feeds a cat, a dog,', 'and a bird every morning before the long walk.')
    assert break_cost(lines, ITEM_WORDS) == 1


@pytest.mark.parametrize(
    'text',
    [
        'Process-local pub/sub of `WorkspaceEvent`s. Subscribers register per workspace.',
        'Stop both on Ctrl+C. Standalone, it runs the server alone.',
        'Retry on HTTP 5xx-A. Then give up.',
    ],
)
def test_a_letter_closing_a_longer_token_is_no_initial(text: str) -> None:
    assert len(Prose(text).sentences()) == 2


def test_an_initial_in_brackets_still_holds_its_sentence() -> None:
    assert len(Prose('named after (J. Smith) originally').sentences()) == 1


@pytest.mark.parametrize(
    'opener',
    ['such as', 'including', 'e.g.', 'e.g.,', 'i.e.,', 'for example,', 'for instance', 'especially', 'in particular'],
)
def test_a_break_before_a_list_opener_falls_ahead_of_the_list_it_opens(opener: str) -> None:
    lines = (
        'Holds everything that carries user content and ages out on its own,',
        f'{opener} history, parked approvals, dedupe keys and the in-chat OAuth handoff.',
    )
    assert break_cost(lines, ITEM_WORDS) == 0


def test_a_break_away_from_any_comma_splits_no_list() -> None:
    lines = (
        'Demonstrates the override in the server config:',
        'each entry mirrors the extension and fully replaces',
        'the one in the spec for that operation, with no need to fork it.',
    )
    assert break_cost(lines, ITEM_WORDS) == 0


def test_a_break_after_a_list_opener_parts_it_from_the_first_item() -> None:
    lines = (
        'Holds everything that carries user content and ages out on its own, e.g.,',
        'history, parked approvals, dedupe keys and the in-chat OAuth handoff.',
    )
    assert break_cost(lines, ITEM_WORDS) == 1


def test_a_word_that_only_starts_like_an_opener_opens_no_list() -> None:
    lines = ('Holds the cache, the index,', 'likewise the queue, and the log.')
    assert break_cost(lines, ITEM_WORDS) == 1


@pytest.mark.parametrize(
    ('lines', 'cost'),
    [
        pytest.param(('Holds two stores,', 'that is, the cache and the log.'), 0, id='set off by a comma'),
        pytest.param(('Holds cache, index,', 'that is it, and the log.'), 1, id='opening a clause'),
    ],
)
def test_that_is_opens_a_list_only_when_a_comma_sets_it_off(lines: tuple[str, ...], cost: int) -> None:
    assert break_cost(lines, ITEM_WORDS) == cost


def test_a_layout_left_without_lists_takes_the_longest_opening_line() -> None:
    assert (
        reflow_sentence(GATEWAY, width=100)[0]
        == 'Goes through the full Gateway assembly, so the auth resolver, base URL,'
    )


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        pytest.param('a value in [low, high) is kept', (), id='a half-open interval'),
        pytest.param(
            '(he said \N{DOUBLE LOW-9 QUOTATION MARK}hi\N{LEFT DOUBLE QUOTATION MARK} and left) then',
            ((0, 23),),
            id='a low quotation mark, which names no partner',
        ),
        pytest.param('read (the guide) first', ((5, 16),), id='parentheses'),
        pytest.param(
            'a label read \N{LEFT CORNER BRACKET}OK\N{RIGHT CORNER BRACKET} here', ((13, 17),), id='corner brackets'
        ),
    ],
)
def test_a_bracket_of_any_script_encloses_only_up_to_its_own_closing_bracket(
    text: str, expected: tuple[tuple[int, int], ...]
) -> None:
    assert enclosed_spans(text) == expected


@pytest.mark.parametrize(
    'text',
    [
        pytest.param(
            'install Python \N{FULLWIDTH DIGIT THREE}\N{FULLWIDTH FULL STOP}\N{FULLWIDTH DIGIT ONE} first',
            id='a full-width decimal',
        ),
        pytest.param(
            'he wrote \N{LEFT SINGLE QUOTATION MARK}it\N{RIGHT SINGLE QUOTATION MARK}s fine\N{IDEOGRAPHIC FULL STOP}\N{RIGHT SINGLE QUOTATION MARK} and left.',
            id='an apostrophe inside a quotation',
        ),
    ],
)
def test_a_full_width_stop_that_ends_no_sentence_leaves_it_whole(text: str) -> None:
    assert texts(Prose(text)) == [text]


@pytest.mark.parametrize(
    ('text', 'quoted'),
    [
        pytest.param(
            'he said \N{LEFT-POINTING DOUBLE ANGLE QUOTATION MARK}copied as written\N{RIGHT-POINTING DOUBLE ANGLE QUOTATION MARK} here',
            '\N{LEFT-POINTING DOUBLE ANGLE QUOTATION MARK}copied as written\N{RIGHT-POINTING DOUBLE ANGLE QUOTATION MARK}',
            id='guillemets',
        ),
        pytest.param(
            'he said \N{LEFT WHITE CORNER BRACKET}copied\N{RIGHT WHITE CORNER BRACKET} here',
            '\N{LEFT WHITE CORNER BRACKET}copied\N{RIGHT WHITE CORNER BRACKET}',
            id='white corner brackets',
        ),
        pytest.param(
            'he said \N{LEFT SINGLE QUOTATION MARK}it\N{RIGHT SINGLE QUOTATION MARK}s copied\N{RIGHT SINGLE QUOTATION MARK} here',
            '\N{LEFT SINGLE QUOTATION MARK}it\N{RIGHT SINGLE QUOTATION MARK}s copied\N{RIGHT SINGLE QUOTATION MARK}',
            id='single quotes around an apostrophe',
        ),
        pytest.param('he said "copied" here', '"copied"', id='straight quotes'),
        pytest.param('set `id="` first, then "copied" here', '"copied"', id='a mark inside code quoting nothing'),
        pytest.param(
            'he said \N{LEFT CORNER BRACKET}ＯＫ\N{RIGHT CORNER BRACKET}ＮＯＷ',
            '\N{LEFT CORNER BRACKET}ＯＫ\N{RIGHT CORNER BRACKET}',
            id='corner brackets with letters around them',
        ),
    ],
)
def test_a_quotation_runs_from_its_mark_to_the_mark_that_closes_its_pair(text: str, quoted: str) -> None:
    assert [text[start:end] for start, end in quotation_spans(text)] == [quoted]


def test_lines_join_with_no_space_between_wide_characters() -> None:
    wide = '\N{FULLWIDTH LATIN CAPITAL LETTER W}'
    assert join_lines((f'{wide}\N{FULLWIDTH COMMA}', wide)) == f'{wide}\N{FULLWIDTH COMMA}{wide}'
    assert join_lines(('read the', 'file')) == 'read the file'


def test_an_opening_without_spaces_is_cut_to_the_width_of_eight_words() -> None:
    assert text_width(opening_words('\N{FULLWIDTH LATIN CAPITAL LETTER W}' * 70)) <= 48
    assert opening_words('one two three four five six seven eight nine') == 'one two three four five six seven eight'
