import abc
import dataclasses
import pathlib
import typing

from ..models.document import Document
from ..models.embedded import EmbeddedDocument
from ..models.file_type import FileType
from ..models.position import SourceRange
from ..models.prose_unit import ProseUnit


UnitT = typing.TypeVar('UnitT', bound=ProseUnit, covariant=True)


@dataclasses.dataclass(frozen=True, slots=True)
class ParsedDocument(typing.Generic[UnitT]):
    """What one parse of a document yields, its prose units and the stretches outside them no checker reads."""

    units: tuple[UnitT, ...] = ()
    # Text such as a lint directive or a Markdown code block, which a prose checker has no business reading.
    skipped: tuple[SourceRange, ...] = ()
    # Documents in another language embedded in this one, such as the code blocks of a Markdown file.
    embedded: tuple[EmbeddedDocument, ...] = ()
    # Comments a tool may read, such as noqa or autocorrect-disable, kept apart from what is skipped.
    # No checker reads them as prose, but a tool obeys its own.
    directives: tuple[SourceRange, ...] = ()


class SourceParser(abc.ABC, typing.Generic[UnitT]):
    """Finds the prose units in the documents of the file types it declares."""

    @property
    @abc.abstractmethod
    def file_types(self) -> tuple[FileType, ...]: ...

    @abc.abstractmethod
    def read(self, document: Document) -> ParsedDocument[UnitT]: ...

    @property
    def unit_types(self) -> tuple[type[ProseUnit], ...]:
        """The kinds of unit this parser yields, which tell a rule reference what surfaces a rule reads."""
        return ()

    def surfaces_reading(self, unit_type: type[ProseUnit]) -> tuple[str, ...]:
        """The surfaces whose documents yield a unit that a rule reading unit_type reads, by their config names."""
        if not any(issubclass(own_type, unit_type) for own_type in self.unit_types):
            return ()
        return tuple(dict.fromkeys(file_type.surface for file_type in self.file_types))

    def parse(self, document: Document) -> tuple[UnitT, ...]:
        return self.read(document).units

    def supports(self, language_id: str) -> bool:
        return any(file_type.language_id == language_id for file_type in self.file_types)

    def file_type_named(self, name: str) -> FileType | None:
        """The file type a name such as a code block's info string calls for, by its language ID or an extension."""
        lowered = name.strip().lower()
        return next(
            (
                file_type
                for file_type in self.file_types
                if lowered == file_type.language_id or f'.{lowered}' in file_type.extensions
            ),
            None,
        )

    def language_id_for(self, extension: str) -> str | None:
        """The language a file is read as, from its extension."""
        return next((file_type.language_id for file_type in self.file_types if extension in file_type.extensions), None)

    def file_type_for(self, path: pathlib.PurePath) -> FileType | None:
        """The file type a path is read as, by its name where git names the file, and otherwise by its extension."""
        return next((file_type for file_type in self.file_types if file_type.matches(path)), None)
