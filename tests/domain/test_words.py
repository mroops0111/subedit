import pytest

from subedit.domain.models.words import word_count, words_pattern


WIDE = '\N{FULLWIDTH LATIN CAPITAL LETTER W}'


@pytest.mark.parametrize(
    ('text', 'words'),
    [
        pytest.param('a parser and `lint()`', 4, id='words parted by spaces'),
        pytest.param(WIDE * 6, 3, id='characters of text set without spaces'),
    ],
)
def test_a_text_runs_to_the_words_its_units_weigh_as(text: str, words: int) -> None:
    assert word_count(text) == words


@pytest.mark.parametrize(
    ('text', 'found'),
    [
        pytest.param('cancel the cancellation', ['cancel'], id='a whole word'),
        pytest.param(f'{WIDE}cancel{WIDE}', ['cancel'], id='a word written against unspaced text'),
        pytest.param(f'a{WIDE}{WIDE}b', [f'{WIDE}{WIDE}'], id='an unspaced word wherever it stands'),
    ],
)
def test_a_word_matches_whole_unless_its_edge_is_unspaced(text: str, found: list[str]) -> None:
    assert words_pattern(['cancel', f'{WIDE}{WIDE}']).findall(text) == found
