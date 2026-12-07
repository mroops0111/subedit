import pytest

from subedit.domain.models.characters import closing_bracket, is_comma, join_lines, line_starts, text_width


WIDE = '\N{FULLWIDTH LATIN CAPITAL LETTER W}'


@pytest.mark.parametrize(('text', 'expected'), [('plain', 5), (WIDE * 4, 8), (f'Read {WIDE * 4}.', 14)])
def test_a_wide_character_fills_two_columns(text: str, expected: int) -> None:
    assert text_width(text) == expected


@pytest.mark.parametrize('character', [',', '\N{FULLWIDTH COMMA}', '\N{IDEOGRAPHIC COMMA}', '\N{ARABIC COMMA}'])
def test_a_comma_of_any_script_is_a_comma(character: str) -> None:
    assert is_comma(character)


@pytest.mark.parametrize(
    ('opening', 'closing'),
    [('(', ')'), ('\N{LEFT CORNER BRACKET}', '\N{RIGHT CORNER BRACKET}'), ('\N{DOUBLE LOW-9 QUOTATION MARK}', '')],
)
def test_a_bracket_closes_with_the_bracket_of_the_same_name(opening: str, closing: str) -> None:
    assert closing_bracket(opening) == closing


def test_lines_join_with_no_space_between_wide_characters() -> None:
    lines = (f'{WIDE}\N{FULLWIDTH COMMA}', WIDE)
    assert join_lines(lines) == f'{WIDE}\N{FULLWIDTH COMMA}{WIDE}'
    assert line_starts(lines) == (0, 2)
    assert join_lines(('read the', 'file')) == 'read the file'
