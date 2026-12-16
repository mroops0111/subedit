import abc
import typing

from ..models.diagnostic import Diagnostic
from ..models.document import Document
from ..models.prose_map import ProseMap


class ExternalLinter(abc.ABC):
    """An outside checker, such as Vale or AutoCorrect, whose findings join the native report."""

    name: str

    @abc.abstractmethod
    def is_available(self) -> bool: ...

    @abc.abstractmethod
    def run(self, document: Document, prose_map: ProseMap) -> tuple[Diagnostic, ...]:
        """What the checker finds in the document, which the prose map tells apart from code for one that asks."""

    def prepare(self) -> None:  # noqa: B027, an optional hook rather than a required one
        """Fetch what the tool needs, for a caller that can afford to wait. Most tools need nothing."""

    def read_ahead(self, documents: typing.Sequence[Document]) -> None:  # noqa: B027, an optional hook
        """Read many documents at once, ahead of a run on each, for a tool that starts slowly. Most tools need not."""

    def notices(self) -> tuple[str, ...]:
        """What kept the tool from checking in full during the runs so far, such as a part it could not load."""
        return ()
