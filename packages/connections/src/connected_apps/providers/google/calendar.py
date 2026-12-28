"""What runs the Google Calendar tools (`catalog/googlecalendar.py`), over the account's main calendar.

**A second delivery of one call.** An event is created with an id made from the call's key, so Google refuses the second insert (409 `duplicate`,
developers.google.com/workspace/calendar/api/guides/errors) and the first one is reported. A change and a cancellation are the same state twice.
"""
import base64
import uuid
from collections.abc import Mapping
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from connected_apps.catalog.googlecalendar import (
    CancelEvent,
    CreateEvent,
    FindFreeTime,
    ListEvents,
    UpdateEvent,
)
from connected_apps.providers import oauth
from connected_apps.providers.api import runner, same_words
from connected_apps.providers.google.api import Google
from connected_apps.providers.types import ToolRunner

BASE = "https://www.googleapis.com/calendar/v3"
_EVENTS = "/calendars/primary/events"
_MAX_EVENTS = 50
_MAX_WINDOWS = 40


def now() -> datetime:
    return datetime.now(UTC)


async def _zone(calendar: Google) -> ZoneInfo:
    """The calendar's own time zone. An event list says it, so no wider scope is asked for the calendar's settings."""
    name = str((await calendar.read(_EVENTS, params={"maxResults": 1, "fields": "timeZone"})).get("timeZone") or "UTC")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):  # guessing another zone would put a meeting at the wrong hour
        raise oauth.ProviderError("google", "unavailable") from None


def in_zone(zone: ZoneInfo, value: datetime) -> datetime:
    return value.replace(tzinfo=zone) if value.tzinfo is None else value.astimezone(zone)


def _day(value: date) -> str:
    return f"{value:%a} {value.day} {value:%b %Y}"


def _span(start: datetime, end: datetime) -> str:
    until = f"{end:%H:%M}" if start.date() == end.date() else f"{_day(end)} {end:%H:%M}"
    return f"{_day(start)} {start:%H:%M} to {until}"


def _when(event: Mapping[str, Any], zone: ZoneInfo) -> str:
    start, end = event.get("start") or {}, event.get("end") or {}
    try:
        if "dateTime" in start:
            return _span(in_zone(zone, datetime.fromisoformat(start["dateTime"])), in_zone(zone, datetime.fromisoformat(end["dateTime"])))
        first, last = date.fromisoformat(start["date"]), date.fromisoformat(end["date"]) - timedelta(days=1)  # Google's end day is the day after
        return f"{_day(first)}, all day" if last <= first else f"{_day(first)} to {_day(last)}, all day"
    except (KeyError, ValueError):
        return "time unknown"


def title_of(event: Mapping[str, Any]) -> str:
    return str(event.get("summary") or "(no title)")


def line(event: Mapping[str, Any], zone: ZoneInfo) -> str:
    guests = ", ".join(f"{g.get('email')} ({g.get('responseStatus', 'unknown')})" for g in event.get("attendees") or [])
    extra = [("at", event.get("location")), ("video", event.get("hangoutLink")), ("guests", guests)]
    return " | ".join([f"- {_when(event, zone)}", title_of(event), *(f"{label} {value}" for label, value in extra if value), f"id {event.get('id')}"])


def _clock(zone: ZoneInfo) -> str:
    local = now().astimezone(zone)
    return f"It is now {local:%A} {local.day} {local:%B %Y}, {local:%H:%M}. Times are in the calendar's time zone, {zone.key}."


def asked_period(args: ListEvents, zone: ZoneInfo) -> tuple[datetime, datetime]:
    if args.start is None or args.end is None:
        start = datetime.combine(now().astimezone(zone).date(), time(), zone)
        return start, start + timedelta(days=8)  # today and the next 7
    return in_zone(zone, args.start), in_zone(zone, args.end)


def listing(lines: list[str], zone: ZoneInfo, start: datetime, end: datetime, *, more: bool) -> str:
    listed = [f"{len(lines)} event(s), {_span(start, end)}:", *lines] if lines else [f"No events, {_span(start, end)}."]
    return "\n".join([_clock(zone), *listed, *(["There are more events than these: ask for a shorter period."] if more else [])])


async def _list(calendar: Google, args: ListEvents, key: uuid.UUID) -> str:
    zone = await _zone(calendar)
    start, end = asked_period(args, zone)
    params = {"timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true", "orderBy": "startTime", "maxResults": _MAX_EVENTS}
    found = await calendar.read(_EVENTS, params=params | ({"q": args.query} if args.query else {}))
    return listing([line(event, zone) for event in found.get("items") or []], zone, start, end, more=bool(found.get("nextPageToken")))


def free_windows(busy: list[tuple[datetime, datetime]], start: datetime, end: datetime, at_least: timedelta) -> list[tuple[datetime, datetime]]:
    """The gaps of at least this long between the busy periods, which may overlap and come in any order."""
    windows, free_from = [], start
    for busy_from, busy_to in sorted(busy):
        if busy_from - free_from >= at_least:
            windows.append((free_from, min(busy_from, end)))
        free_from = max(free_from, busy_to)
    if end - free_from >= at_least:
        windows.append((free_from, end))
    return [(a, b) for a, b in windows if b - a >= at_least]


async def _free(calendar: Google, args: FindFreeTime, key: uuid.UUID) -> str:
    zone = await _zone(calendar)
    start, end = max(in_zone(zone, args.start), now().astimezone(zone)), in_zone(zone, args.end)  # a free hour this morning is no use this afternoon
    if end <= start:
        return over(zone)
    who = ["primary", *(args.attendees or [])]
    answer = await calendar.read("/freeBusy", json={"timeMin": start.isoformat(), "timeMax": end.isoformat(), "items": [{"id": one} for one in who]})
    calendars = answer.get("calendars") or {}
    # One that is missing or has errors is unknown, not free.
    unseen = [one for one in who if one not in calendars or calendars[one].get("errors")]
    if "primary" in unseen:
        raise oauth.ProviderError("google", "unavailable")
    busy = [
        (in_zone(zone, datetime.fromisoformat(period["start"])), in_zone(zone, datetime.fromisoformat(period["end"])))
        for one in who if one not in unseen for period in calendars[one].get("busy") or []
    ]
    windows = free_windows(busy, start, end, timedelta(minutes=args.duration_minutes))
    return free_text(windows, zone, args.duration_minutes, unseen)


def over(zone: ZoneInfo) -> str:
    return f"{_clock(zone)}\nThat period is already over."


def free_text(windows: list[tuple[datetime, datetime]], zone: ZoneInfo, minutes: int, unseen: list[str]) -> str:
    lines = [_clock(zone)]
    if unseen:
        lines.append(f"The calendar of {', '.join(unseen)} could not be seen, so these times may not suit them.")
    lines.append(f"Free for at least {minutes} minutes:" if windows else f"No free time of {minutes} minutes in that period.")
    lines += [f"- {_span(a, b)}" for a, b in windows[:_MAX_WINDOWS]]
    if len(windows) > _MAX_WINDOWS:
        lines.append("There are more: ask for a shorter period.")
    return "\n".join(lines)


def event_id(key: uuid.UUID) -> str:
    """Google takes 5 to 1024 characters of base32hex (a to v and 0 to 9) as an event's id."""
    return base64.b32hexencode(key.bytes).decode("ascii").rstrip("=").lower()


def _time(value: datetime, zone: ZoneInfo) -> dict[str, str]:
    return {"dateTime": in_zone(zone, value).isoformat(), "timeZone": zone.key}


def _meet(key: uuid.UUID) -> dict[str, Any]:
    return {"createRequest": {"requestId": key.hex, "conferenceSolutionKey": {"type": "hangoutsMeet"}}}


async def _create(calendar: Google, args: CreateEvent, key: uuid.UUID) -> str:
    zone = await _zone(calendar)
    event: dict[str, Any] = {"id": event_id(key), "summary": args.title, "start": _time(args.start, zone), "end": _time(args.end, zone)}
    event |= {name: value for name, value in (("description", args.description), ("location", args.location)) if value}
    if args.attendees:
        event["attendees"] = [{"email": one} for one in args.attendees]
    if args.add_video_link:
        event["conferenceData"] = _meet(key)
    params = {"sendUpdates": "all" if args.attendees else "none", "conferenceDataVersion": 1}
    try:
        made = await calendar.write("POST", _EVENTS, params=params, json=event)
    except oauth.ProviderError as exc:
        if exc.status != 409:
            raise
        made = await calendar.read(f"{_EVENTS}/{event['id']}")  # this call's first delivery made it
        if made.get("status") == "cancelled":
            return "The event was added, and has been cancelled since."
    return f"The event is on the calendar:\n{line(made, zone)}"


async def _named(calendar: Google, given_id: str, title: str) -> tuple[dict[str, Any], str | None]:
    """The event with this id, and why it must not be touched when it is not the one the person was shown."""
    event = await calendar.read(f"{_EVENTS}/{quote(given_id, safe='')}")
    if event.get("status") != "cancelled" and not same_words(title, title_of(event)):
        return event, f"Nothing was done: the event with that id is {title_of(event)!r}, not {title!r}. List the events again and use the id beside the right one."
    return event, None


async def _update(calendar: Google, args: UpdateEvent, key: uuid.UUID) -> str:
    event, wrong = await _named(calendar, args.event_id, args.current_title)
    # A second delivery finds the new title already there.
    if wrong and not (args.title and same_words(args.title, title_of(event))):
        return wrong
    if event.get("status") == "cancelled":
        return "Nothing was done: that event has been cancelled."
    zone = await _zone(calendar)
    changes: dict[str, Any] = {
        name: value for name, value in (("summary", args.title), ("description", args.description), ("location", args.location)) if value is not None
    }
    if args.start is not None and args.end is not None:
        changes |= {"start": _time(args.start, zone), "end": _time(args.end, zone)}
    guests = event.get("attendees") or []
    if args.attendees is not None:
        # The list is replaced whole, so a guest who stays keeps their entry, and with it the answer they gave.
        known = {str(guest.get("email")).lower(): guest for guest in guests}
        changes["attendees"] = [known.get(one.lower(), {"email": one}) for one in args.attendees]
    if args.add_video_link and not event.get("conferenceData"):
        changes["conferenceData"] = _meet(key)
    told = "all" if guests or args.attendees else "none"
    made = await calendar.write("PATCH", f"{_EVENTS}/{quote(args.event_id, safe='')}", params={"sendUpdates": told, "conferenceDataVersion": 1}, json=changes)
    return f"The event is changed:\n{line(made, zone)}"


async def _cancel(calendar: Google, args: CancelEvent, key: uuid.UUID) -> str:
    event, wrong = await _named(calendar, args.event_id, args.title)
    if wrong:
        return wrong
    if event.get("status") != "cancelled":
        try:
            await calendar.write(
                "DELETE", f"{_EVENTS}/{quote(args.event_id, safe='')}", params={"sendUpdates": "none" if args.notify_attendees is False else "all"})
        except oauth.ProviderError as exc:
            if exc.status != 410:  # 410: already deleted
                raise
    return f"{args.title!r} is cancelled."


RUNNERS: dict[str, ToolRunner] = {
    "GCAL_LIST_EVENTS": runner(Google, BASE, _list),
    "GCAL_FIND_FREE_TIME": runner(Google, BASE, _free),
    "GCAL_CREATE_EVENT": runner(Google, BASE, _create),
    "GCAL_UPDATE_EVENT": runner(Google, BASE, _update),
    "GCAL_CANCEL_EVENT": runner(Google, BASE, _cancel),
}
