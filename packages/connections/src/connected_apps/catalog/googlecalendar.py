"""Google Calendar: five tools over the account's main calendar (specs/038 data-model.md). What runs them is `providers/google/calendar.py`.

A time with no offset is in the calendar's own time zone: a person says "Friday at 10", and the model does not know where they are.
"""
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Self

from pydantic import Field, model_validator

from connected_apps.catalog.fields import (
    Args,
    Email,
    Prose,
    people,
    period,
    prose,
    rows,
    text,
)
from connected_apps.catalog.gmail import IDENTITY_SCOPES
from connected_apps.catalog.types import AppDefinition, OAuth2Method, ToolDefinition

EVENTS = "https://www.googleapis.com/auth/calendar.events"
FREEBUSY = "https://www.googleapis.com/auth/calendar.freebusy"  # `calendar.events` does not cover the free/busy query
LONGEST = timedelta(days=62)
_WHEN = "ISO 8601, e.g. 2026-12-28T10:00:00. With no offset it is in the calendar's own time zone"


def _check_period(start: datetime | None, end: datetime | None, longest: timedelta | None = None) -> None:
    if (start is None) != (end is None):
        raise ValueError("give both start and end, or neither")
    if start is None or end is None:
        return
    if (start.tzinfo is None) != (end.tzinfo is None):
        raise ValueError("give start and end the same way: both with an offset, or both without")
    if end <= start:
        raise ValueError("end must be after start")
    if longest is not None and end - start > longest:
        raise ValueError(f"start and end can be at most {longest.days} days apart")


class ListEvents(Args):
    start: datetime | None = Field(description=f"{_WHEN}. Null for both start and end lists today and the next 7 days")
    end: datetime | None = Field(description="As start, at most 62 days after it")
    query: str | None = Field(max_length=200, description="Only events with these words in them. Null for all")

    @model_validator(mode="after")
    def _period(self) -> Self:
        _check_period(self.start, self.end, LONGEST)
        return self


class FindFreeTime(Args):
    start: datetime = Field(description=_WHEN)
    end: datetime = Field(description="As start, at most 62 days after it")
    duration_minutes: int = Field(ge=15, le=480)
    attendees: list[Email] | None = Field(max_length=20, description="Other people who must be free too, by email address. Null for nobody else")

    @model_validator(mode="after")
    def _period(self) -> Self:
        _check_period(self.start, self.end, LONGEST)
        return self


class CreateEvent(Args):
    title: str = Field(min_length=1, max_length=300)
    start: datetime = Field(description=_WHEN)
    end: datetime = Field(description="As start")
    attendees: list[Email] | None = Field(max_length=50, description="Guests, by email address: Google emails each an invitation. Null for none")
    description: Prose | None = Field(max_length=5_000, description="Null to leave it out")
    location: str | None = Field(max_length=300, description="Null to leave it out")
    add_video_link: bool | None = Field(description="True adds a Google Meet link. Null for no")

    @model_validator(mode="after")
    def _period(self) -> Self:
        _check_period(self.start, self.end)
        return self


class UpdateEvent(Args):
    event_id: str = Field(min_length=1, max_length=1024, description="The id gcal_list_events gave")
    current_title: str = Field(max_length=1000, description="The event's title now, as it was listed: the person approving sees it, and it is checked")
    title: str | None = Field(min_length=1, max_length=300, description="A new title. Null here, and in each argument below, for what does not change")
    start: datetime | None = Field(description=f"{_WHEN}. Give start and end together")
    end: datetime | None = Field(description="As start")
    attendees: list[Email] | None = Field(max_length=50, description="The complete new guest list: anyone left out is removed. Null to keep the guests")
    description: Prose | None = Field(max_length=5_000, description="Null to leave it out")
    location: str | None = Field(max_length=300, description="Null to leave it out")
    add_video_link: bool | None = Field(description="True adds a Google Meet link. Null for no")

    @model_validator(mode="after")
    def _something_changes(self) -> Self:
        _check_period(self.start, self.end)
        if all(value is None for value in (self.title, self.start, self.attendees, self.description, self.location)) and not self.add_video_link:
            raise ValueError("say what to change")
        return self


class CancelEvent(Args):
    event_id: str = Field(min_length=1, max_length=1024, description="The id gcal_list_events gave")
    title: str = Field(max_length=1000, description="The event's title as it was listed: the person approving sees it, and it is checked")
    notify_attendees: bool | None = Field(description="Whether Google emails the guests that it is cancelled. Null for yes")


def _guests(args: Mapping[str, object]) -> str:
    if args.get("attendees") == []:  # an update to an empty list takes everyone off, which a missing row would hide
        return "nobody"
    return people(args, "attendees")


def _where(args: Mapping[str, object]) -> str:
    return " + ".join(part for part in (text(args, "location"), "a Google Meet link" if args.get("add_video_link") else "") if part)


def _changes(args: Mapping[str, object]) -> tuple[tuple[str, str], ...]:
    return rows(("When", period(args)), ("Guests", _guests(args)), ("Where", _where(args)), ("Details", prose(args, "description")))


def _in_words(args: Mapping[str, object]) -> str:
    return "; ".join(f"{label.lower()}: {value}" for label, value in _changes(args))


def _update_rows(args: Mapping[str, object]) -> tuple[tuple[str, str], ...]:
    renamed = f"{text(args, 'current_title')} → {text(args, 'title')}" if args.get("title") else text(args, "current_title") or "?"
    return (("Event", renamed), *_changes(args))


GOOGLE_CALENDAR = AppDefinition(
    id="googlecalendar", name="Google Calendar", category="Productivity", logo="googlecalendar.svg", tool_prefix="GCAL_",
    description="See your calendar and find free time, and add, change or cancel events once you approve.",
    method=OAuth2Method(provider="google", scopes=(*IDENTITY_SCOPES, EVENTS, FREEBUSY)), scopes_allowed=frozenset({"personal", "team"}),
    tools=(
        ToolDefinition(
            "GCAL_LIST_EVENTS", "List events",
            "List the events on the connected calendar, with their ids and guests. It also says what the date and time are now and the calendar's time "
            "zone: call it first whenever the request says today, tomorrow or a weekday.",
            "read_only", ListEvents, frozenset({EVENTS}),
        ),
        ToolDefinition(
            "GCAL_FIND_FREE_TIME", "Find free time",
            "Find when the person, and any others named, have no event for at least this long. Nights and weekends are included: choose a sensible hour.",
            "read_only", FindFreeTime, frozenset({EVENTS, FREEBUSY}),
        ),
        ToolDefinition(
            "GCAL_CREATE_EVENT", "Create an event", "Add an event to the connected calendar and invite its guests by email.",
            "outward", CreateEvent, frozenset({EVENTS}), idempotency="target_key",
            rows=lambda args: rows(("Event", text(args, "title")), *_changes(args)),
            describe=lambda args, account: f"Add {text(args, 'title')!r} to the calendar of {account}. {_in_words(args)}",
        ),
        ToolDefinition(
            "GCAL_UPDATE_EVENT", "Change an event", "Change an event on the connected calendar. Its guests are emailed about the change.",
            "outward", UpdateEvent, frozenset({EVENTS}), idempotency="natural", rows=_update_rows,
            describe=lambda args, account: f"Change {_update_rows(args)[0][1]!r} on the calendar of {account}. {_in_words(args)}",
        ),
        ToolDefinition(
            "GCAL_CANCEL_EVENT", "Cancel an event",
            "Cancel an event on the connected calendar. For one that repeats, an id from gcal_list_events cancels only that day's.",
            "outward", CancelEvent, frozenset({EVENTS}), idempotency="natural",
            rows=lambda args: rows(
                ("Event", text(args, "title")), ("Guests are told", "yes" if args.get("notify_attendees") is not False else "no"), ("Event id", text(args, "event_id"))),
            describe=lambda args, account: (
                f"Cancel {text(args, 'title')!r} on the calendar of {account}" + (" and tell its guests" if args.get("notify_attendees") is not False else "")
            ),
        ),
    ),
)
