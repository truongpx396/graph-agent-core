"""The Google Calendar tools over Google's MCP server (`calendar.py` runs them over the REST API, and holds what the two share).

**Guests go over REST.** Google asks the person to confirm an invitation, a change guests hear of and any deletion, in a question this app cannot show yet
(`mcp.py`). So an event with guests, and every cancellation, still uses the REST API (research.md R16).

**A second delivery of one create.** The server takes no id for a new event, so an event of the same title and times is the one.
"""
import uuid
from collections.abc import Mapping
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from connected_apps.catalog.googlecalendar import (
    CreateEvent,
    FindFreeTime,
    ListEvents,
    UpdateEvent,
)
from connected_apps.providers import oauth
from connected_apps.providers.api import another, same_words
from connected_apps.providers.google import calendar as rest
from connected_apps.providers.google.mcp import Mcp, NotDoneError, over_rest, runner
from connected_apps.providers.types import ToolRunner

SERVER = "https://calendarmcp.googleapis.com/mcp/v1"
_MAX_EVENTS = 50
_MOST_EVENTS = 250  # the most the server gives at once
_MAX_WINDOWS = 40
_NOT_BUSY = frozenset({"WORKING_LOCATION", "BIRTHDAY"})
Period = tuple[datetime, datetime]


async def _zone(calendar: Mcp) -> ZoneInfo:
    try:
        return ZoneInfo(str((await calendar.look("list_events", pageSize=1)).get("timeZone") or ""))
    except (ZoneInfoNotFoundError, ValueError):  # guessing another zone would put a meeting at the wrong hour
        raise oauth.ProviderError("google", "unavailable") from None


def _local(value: datetime, zone: ZoneInfo) -> str:
    """The server wants the local time without an offset, and the zone beside it."""
    return rest.in_zone(zone, value).replace(tzinfo=None).isoformat(timespec="seconds")


def _between(start: datetime, end: datetime, zone: ZoneInfo) -> dict[str, str]:
    return {"startTime": _local(start, zone), "endTime": _local(end, zone), "timeZone": zone.key}


def _line(event: Mapping[str, Any], zone: ZoneInfo) -> str:
    video = ((event.get("conferenceData") or {}).get("videoEntryPoint") or {}).get("uri") or event.get("conferenceUrl")
    return rest.line({**event, "hangoutLink": video}, zone)


def _is_series(event: Mapping[str, Any]) -> bool:
    """A repeating event itself, not one day of it: its times are those of its first day. Whether the server ever lists one is not documented."""
    return bool(event.get("recurrence")) and not event.get("recurringEventId")


async def _list(calendar: Mcp, args: ListEvents, key: uuid.UUID) -> str:
    zone = await _zone(calendar)
    start, end = rest.asked_period(args, zone)
    found = await calendar.look("list_events", **_between(start, end, zone), orderBy="startTime", pageSize=_MAX_EVENTS, fullText=args.query)
    events = found.get("events") or []
    lines = [_line(event, zone) + (" | repeats: this is its first day" if _is_series(event) else "") for event in events]
    return rest.listing(lines, zone, start, end, more=bool(found.get("nextPageToken")))


def _busy(event: Mapping[str, Any], zone: ZoneInfo) -> Period | None:
    declined = any(guest.get("self") and guest.get("responseStatus") == "declined" for guest in event.get("attendees") or [])
    free = event.get("availability") == "AVAILABILITY_FREE" or event.get("transparency") == "transparent"
    if free or declined or event.get("status") == "cancelled" or event.get("eventType") in _NOT_BUSY:
        return None
    return _moment(event["start"], zone), _moment(event["end"], zone)


def _moment(given: Mapping[str, Any], zone: ZoneInfo) -> datetime:
    if given.get("dateTime"):
        return rest.in_zone(zone, datetime.fromisoformat(given["dateTime"]))
    return datetime.combine(date.fromisoformat(given["date"]), time(), zone)


async def _own_busy(calendar: Mcp, zone: ZoneInfo, start: datetime, end: datetime) -> list[Period]:
    found = await calendar.look("list_events", **_between(start, end, zone), pageSize=_MOST_EVENTS)
    events = found.get("events") or []
    if found.get("nextPageToken") or any(_is_series(event) for event in events):
        raise NotDoneError("not every event of that period could be listed, so free time would be a guess. Ask for a shorter period")
    return [period for event in events if (period := _busy(event, zone))]


async def _free(calendar: Mcp, args: FindFreeTime, key: uuid.UUID) -> str:
    """The server suggests times for the people it is given, and does not say whether it counts the person whose calendar this is. So their own events are
    read here, and a suggestion is kept only where they are free too."""
    zone = await _zone(calendar)
    start, end = max(rest.in_zone(zone, args.start), rest.now().astimezone(zone)), rest.in_zone(zone, args.end)
    if end <= start:
        return rest.over(zone)
    at_least = timedelta(minutes=args.duration_minutes)
    asked, unseen = [(start, end)], []
    if args.attendees:
        answer = await calendar.look("suggest_time", attendeeEmails=args.attendees, **_between(start, end, zone), durationMinutes=args.duration_minutes,
                                     preferences={"pageSize": _MAX_WINDOWS})
        unseen = [str(one) for one in answer.get("omittedAttendees") or []]
        if len(unseen) < len(args.attendees):
            asked = [(_moment(slot["start"], zone), _moment(slot["end"], zone)) for slot in answer.get("timeSlots") or []]
    busy = await _own_busy(calendar, zone, start, end)
    windows = [window for a, b in asked for window in rest.free_windows(busy, a, b, at_least)]
    text = rest.free_text(windows, zone, args.duration_minutes, unseen)
    return f"{text}\nGoogle suggested these: there may be others." if args.attendees and windows else text


async def _create(calendar: Mcp, args: CreateEvent, key: uuid.UUID) -> str:
    if args.attendees:
        return await over_rest(calendar, rest.RUNNERS["GCAL_CREATE_EVENT"], args, key)
    zone = await _zone(calendar)
    when = _between(args.start, args.end, zone)
    there = (await calendar.look("list_events", **when, pageSize=_MOST_EVENTS)).get("events") or []
    made = next((event for event in there if _is_event(event, args, zone)), None)
    made = made or await calendar.change("create_event", summary=args.title, **when, description=args.description or None, location=args.location or None,
                                         addGoogleMeetUrl=args.add_video_link or None, notificationLevel="NONE")
    return f"The event is on the calendar:\n{_line(made, zone)}"


def _is_event(event: Mapping[str, Any], args: CreateEvent, zone: ZoneInfo) -> bool:
    return (event.get("status") != "cancelled" and not event.get("attendees") and same_words(args.title, rest.title_of(event)) and bool((event.get("start") or {}).get("dateTime"))
            and (_moment(event["start"], zone), _moment(event["end"], zone)) == (rest.in_zone(zone, args.start), rest.in_zone(zone, args.end)))


async def _update(calendar: Mcp, args: UpdateEvent, key: uuid.UUID) -> str:
    event = await calendar.look("get_event", eventId=args.event_id)
    if event.get("attendees") or args.attendees:  # an empty list where there are no guests changes nothing: models send one
        return await over_rest(calendar, rest.RUNNERS["GCAL_UPDATE_EVENT"], args, key)
    if event.get("status") == "cancelled":
        return "Nothing was done: that event has been cancelled."
    title = rest.title_of(event)
    # A second delivery finds the new title already there.
    if not same_words(args.current_title, title) and not (args.title and same_words(args.title, title)):
        return another("event", args.current_title, title)
    zone = await _zone(calendar)
    when = _between(args.start, args.end, zone) if args.start is not None and args.end is not None else {}
    made = await calendar.change("update_event", eventId=args.event_id, summary=args.title, **when, description=args.description, location=args.location,
                                 addGoogleMeetUrl=args.add_video_link or None)
    return f"The event is changed:\n{_line(made, zone)}"


RUNNERS: dict[str, ToolRunner] = {
    "GCAL_LIST_EVENTS": runner("Google Calendar", SERVER, _list),
    "GCAL_FIND_FREE_TIME": runner("Google Calendar", SERVER, _free),
    "GCAL_CREATE_EVENT": runner("Google Calendar", SERVER, _create),
    "GCAL_UPDATE_EVENT": runner("Google Calendar", SERVER, _update),
}
