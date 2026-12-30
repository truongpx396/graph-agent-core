"""The rules every catalog entry must follow (specs/038 data-model.md; constitution Principle III: fixed, typed, bounded tools).

`catalog_problems` returns what is wrong, as sentences, rather than raising on the first: a test prints them all. The rules a person
cannot check by reading one tool: an unbounded string the model can fill with a whole mailbox, a `dict` argument that lets it invent
fields, a write with no approval sentence or no story for a second delivery, a scope a tool needs that its app never asks for.
"""
import re
import types
import typing
from collections.abc import Iterable, Mapping, Sequence
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel

from connected_apps.catalog.types import (
    CATEGORIES,
    AppDefinition,
    OAuth2Method,
    SecretMethod,
)

TOOL_ID = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
APP_ID = re.compile(r"^[a-z][a-z0-9]{1,31}$")
IDEMPOTENCY = frozenset({"target_key", "natural", "first_layer_only"})
SCOPES = frozenset({"personal", "team"})

# `typing.Dict` and `typing.List`, bare or subscripted, have these as their origin, so the old spellings are caught by the same check.
_FREE_FORM = (dict, Mapping)
_CONTAINERS = (list, tuple, set, frozenset, Sequence)


def _bounded(metadata: Iterable[object]) -> bool:
    # A bound inside a list's item is a whole `Field(...)`, which keeps its own metadata.
    return any(getattr(part, "max_length", None) is not None for item in metadata for part in (item, *getattr(item, "metadata", ())))


def _annotation_problems(annotation: Any, metadata: list[object], where: str) -> list[str]:
    origin = typing.get_origin(annotation)
    if origin is Annotated:
        base, *more = typing.get_args(annotation)
        return _annotation_problems(base, [*metadata, *more], where)
    if annotation is Any or annotation is object:
        return [f"{where} is Any: give it a type"]
    if annotation in _FREE_FORM or origin in _FREE_FORM:
        return [f"{where} is a free-form mapping: name its fields in a model"]
    if annotation is str:
        return [] if _bounded(metadata) else [f"{where} is a string with no max_length"]
    if origin in (Union, types.UnionType):
        return [problem for arg in typing.get_args(annotation) if arg is not type(None) for problem in _annotation_problems(arg, metadata, where)]
    if origin in _CONTAINERS or annotation in _CONTAINERS:
        found = [] if _bounded(metadata) else [f"{where} is a list with no max_length"]
        return found + [problem for arg in typing.get_args(annotation) if arg is not Ellipsis for problem in _annotation_problems(arg, [], f"{where}[]")]
    if origin is Literal:
        return []
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return model_problems(annotation, where)
    return []


def model_problems(model: type[BaseModel], where: str) -> list[str]:
    """Every string bounded, every list bounded, nothing free-form, nested models included."""
    return [
        problem
        for name, info in model.model_fields.items()
        for problem in _annotation_problems(info.annotation, list(info.metadata), f"{where}.{name}")
    ]


def _app_problems(entry: AppDefinition) -> list[str]:
    problems: list[str] = []
    if not APP_ID.match(entry.id):
        problems.append(f"app id {entry.id!r} is not lower-case letters and digits")
    if entry.category not in CATEGORIES:
        problems.append(f"{entry.id}: category {entry.category!r} is not one of {CATEGORIES}")
    if not entry.scopes_allowed or not entry.scopes_allowed <= SCOPES:
        problems.append(f"{entry.id}: scopes_allowed must be a non-empty subset of {sorted(SCOPES)}")
    if not TOOL_ID.match(entry.tool_prefix.rstrip("_") + "_X") or not entry.tool_prefix.endswith("_"):
        problems.append(f"{entry.id}: tool_prefix {entry.tool_prefix!r} must be upper-case and end with '_'")
    asked = set(entry.method.scopes) if isinstance(entry.method, OAuth2Method) else set()
    for definition in entry.tools:
        name = definition.tool_id
        if not TOOL_ID.match(name):
            problems.append(f"{name}: a Tool ID must match {TOOL_ID.pattern}")
        if not name.startswith(entry.tool_prefix):
            problems.append(f"{name}: does not start with {entry.id}'s prefix {entry.tool_prefix}")
        if definition.tier != "read_only":
            if definition.describe is None:
                problems.append(f"{name}: a write needs `describe`, the sentence its approval card shows")
            if definition.idempotency not in IDEMPOTENCY:
                problems.append(f"{name}: a write needs an `idempotency` in {sorted(IDEMPOTENCY)}")
        missing = definition.needs_scopes - asked
        if missing:
            how = "a secret grants no scopes" if isinstance(entry.method, SecretMethod) else f"{entry.id} never asks for them"
            problems.append(f"{name}: needs {sorted(missing)}, but {how}")
        problems.extend(model_problems(definition.args, f"{name}.args"))
    return problems


def catalog_problems(apps: Sequence[AppDefinition]) -> list[str]:
    problems: list[str] = []
    asks = {entry.id: set(entry.method.scopes) if isinstance(entry.method, OAuth2Method) else set() for entry in apps}
    seen_apps: set[str] = set()
    seen_tools: set[str] = set()
    for entry in apps:
        if entry.id in seen_apps:
            problems.append(f"app id {entry.id!r} is used twice")
        seen_apps.add(entry.id)
        for definition in entry.tools:
            if definition.tool_id in seen_tools:
                problems.append(f"Tool ID {definition.tool_id} is used twice")
            seen_tools.add(definition.tool_id)
            if (source := definition.source) and (source.app not in asks or source.needs_scopes - asks[source.app]):
                problems.append(f"{definition.tool_id}: reads from {source.app!r}, which is not an app here that asks for what it needs")
        problems.extend(_app_problems(entry))
    return problems
