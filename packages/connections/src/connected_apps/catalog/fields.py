"""Argument types and card helpers several apps share. Everything a card shows is built from the model's raw arguments, not yet validated, so each
helper takes whatever it is given and never raises for a wrong type."""
import re
from collections.abc import Mapping
from datetime import datetime
from types import NoneType
from typing import Annotated, Any, get_args

from pydantic import AfterValidator, BaseModel, StringConstraints, model_validator

_ADDRESS = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$")


def _address(value: str) -> str:
    """One bare address: no display name, no list and no line break, so an argument cannot add a header or a second recipient the card did not show.
    Checked in code, not as a schema `format`: some model providers refuse a tool whose schema has a format they do not know."""
    if not _ADDRESS.fullmatch(value):
        raise ValueError("must be one plain email address, like bao@example.com")
    return value


# A blank line written as `\n\n`, or a break written as `\n` after a sentence. Not every `\n`: `C:\new` holds one.
_WRITTEN_OUT = re.compile(r"\\n\\n|[,.!?]\\n(?=\w)")


def with_line_breaks(value: str) -> str:
    """The text with its line breaks, when a model wrote every one of them as a backslash and an `n` (seen live: a draft that began `Hi,\\n\\nDoes noon work`).
    A text that has a real break is left alone. The card (`prose`) and the call (`Prose`) both come through here, so what is approved is what is sent."""
    return value if "\n" in value or not _WRITTEN_OUT.search(value) else value.replace("\\n", "\n")


Prose = Annotated[str, AfterValidator(with_line_breaks)]
Email = Annotated[str, StringConstraints(max_length=320, strip_whitespace=True), AfterValidator(_address)]


class Args(BaseModel):
    """Base of a tool's arguments. One a call may leave out is declared `T | None = Field(...)`: required and nullable, so a strict provider takes the schema,
    and "nothing" is a null. A model that leaves it out all the same, or writes the word "null", means that too (both seen; the host's pattern 74)."""

    @model_validator(mode="before")
    @classmethod
    def _nothing_is_null(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        filled = dict(data)
        for name, field in cls.model_fields.items():
            if NoneType in get_args(field.annotation):
                value = filled.get(name)
                filled[name] = None if isinstance(value, str) and value.strip().lower() in ("", "null", "none") else value
        return filled


def text(args: Mapping[str, object], name: str) -> str:
    value = args.get(name)
    return "" if value is None else str(value)


def prose(args: Mapping[str, object], name: str) -> str:
    """The text of a `Prose` argument, as it will be sent."""
    return with_line_breaks(text(args, name))


def people(args: Mapping[str, object], name: str) -> str:
    value = args.get(name)
    return ", ".join(str(one) for one in value) if isinstance(value, list | tuple) else str(value or "")


def moment(value: object, *, seconds: bool = False) -> str:
    """An ISO 8601 argument as a person reads it. One with no offset is in the calendar's own time zone, which the card says: it is not known here."""
    try:
        found = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except ValueError:
        return str(value)
    shown = f"{found:%a} {found.day} {found:%b %Y %H:%M}" + (f":{found:%S}" if seconds else "")
    return f"{shown} (UTC{found:%z})" if found.tzinfo else shown


def period(args: Mapping[str, object]) -> str:
    if not args.get("start") and not args.get("end"):
        return ""
    return f"{moment(args.get('start'))} to {moment(args.get('end'))}"


def rows(*pairs: tuple[str, str]) -> tuple[tuple[str, str], ...]:
    """The rows that say something."""
    return tuple((label, value) for label, value in pairs if value)
