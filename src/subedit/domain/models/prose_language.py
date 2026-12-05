import abc
import dataclasses
import importlib.resources
import re


# A word of two letters or more, standing apart from any digit or underscore, with no capital after a lowercase letter,
# so an identifier such as stage_settings or SignTaskUsed, or a code such as DSCLD2019, is no word.
_LATIN_WORD = re.compile(r"(?<![A-Za-z0-9_])(?![A-Za-z'-]*[a-z][A-Z])[A-Za-z][A-Za-z'-]*[A-Za-z](?![A-Za-z0-9_])")
# Words in a row have nothing but spaces between them, and perhaps a lone letter such as a,
# as a phrase does and a list of terms set apart by commas does not.
_WORD_GAP = re.compile(r' +(?:[A-Za-z] +)*')
# The unified ideographs, their first extension, and the compatibility ideographs,
# with the full-width punctuation only Chinese text sets, so a list of terms set apart by 、 reads as Chinese.
_HAN_CHARACTER = re.compile(r'[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff01-\uff0f\uff1a-\uff1f]')
_HAN_RUN = re.compile(f'{_HAN_CHARACTER.pattern}+')
# Pairs of a Simplified character and its Traditional one, each used only in its own written form.
_SCRIPT_PAIRS = tuple(
    (line[0], line[1])
    for line in importlib.resources.files(__name__.rpartition('.')[0])
    .joinpath('chinese_script_pairs.txt')
    .read_text(encoding='utf-8')
    .splitlines()
    if line and not line.startswith('#')
)


class Script(abc.ABC):
    """A writing system, which counts the text written in it in its own unit, words or characters."""

    @property
    @abc.abstractmethod
    def unit(self) -> str:
        """What the script is counted in, in the plural, as a message names it."""

    @abc.abstractmethod
    def count(self, text: str) -> int:
        """How many units of the text are written in this script."""

    @abc.abstractmethod
    def longest_run(self, text: str) -> int:
        """The most units of the text written in this script in a row, as a phrase or a clause runs."""


class LatinScript(Script):
    """Latin letters, counted in words of two letters or more, since a lone letter is a symbol or a name."""

    @property
    def unit(self) -> str:
        return 'words'

    def count(self, text: str) -> int:
        return len(_LATIN_WORD.findall(text))

    def longest_run(self, text: str) -> int:
        longest = run = 0
        previous_end = None
        for word in _LATIN_WORD.finditer(text):
            joined = previous_end is not None and _WORD_GAP.fullmatch(text[previous_end : word.start()])
            run = run + 1 if joined else 1
            longest = max(longest, run)
            previous_end = word.end()
        return longest


class HanScript(Script):
    """Chinese characters and the punctuation only Chinese sets, counted one by one, as Chinese sets no space."""

    @property
    def unit(self) -> str:
        return 'characters'

    def count(self, text: str) -> int:
        return len(_HAN_CHARACTER.findall(text))

    def longest_run(self, text: str) -> int:
        return max((len(run.group()) for run in _HAN_RUN.finditer(text)), default=0)


@dataclasses.dataclass(frozen=True, slots=True)
class ProseLanguage:
    """A language a project writes its prose in, by its BCP 47 tag, with what text in it may carry from elsewhere."""

    tag: str
    name: str
    script: Script
    # The script a stray sentence from the other language is written in.
    foreign_script: Script
    # How many foreign units outweigh one unit of the language's own,
    # which is higher where the language borrows less, as English does from Chinese.
    foreign_weight: int
    # Characters only another written form of the language uses, such as Simplified ones in Traditional Chinese.
    foreign_characters: frozenset[str] = frozenset()


LATIN = LatinScript()
HAN = HanScript()

# The languages a project may declare, each set against the script a stray sentence in it comes in.
ENGLISH = ProseLanguage('en', 'English', LATIN, foreign_script=HAN, foreign_weight=2)
TRADITIONAL_CHINESE = ProseLanguage(
    'zh-Hant',
    'Traditional Chinese',
    HAN,
    foreign_script=LATIN,
    foreign_weight=1,
    foreign_characters=frozenset(simplified for simplified, _ in _SCRIPT_PAIRS),
)
SIMPLIFIED_CHINESE = ProseLanguage(
    'zh-Hans',
    'Simplified Chinese',
    HAN,
    foreign_script=LATIN,
    foreign_weight=1,
    foreign_characters=frozenset(traditional for _, traditional in _SCRIPT_PAIRS),
)
PROSE_LANGUAGES = {language.tag: language for language in (ENGLISH, TRADITIONAL_CHINESE, SIMPLIFIED_CHINESE)}
