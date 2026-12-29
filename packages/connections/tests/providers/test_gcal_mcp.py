"""The Google Calendar tools over Google's MCP server: what is asked, and what still goes over REST because Google asks the person about it."""
from datetime import UTC, datetime

import pytest

from connected_apps.providers import oauth
from connected_apps.providers.google import calendar

from .google_mcp import Server, run

CALL = {"title": "Call", "start": "2026-12-28T10:00:00", "end": "2026-12-28T10:30:00", "attendees": None, "description": None, "location": None, "add_video_link": None}
CHANGE = {"event_id": "e1", "current_title": "Call", "title": None, "start": None, "end": None, "attendees": None, "description": None, "location": None, "add_video_link": None}
FREE = {"start": "2026-12-28T09:00:00", "end": "2026-12-28T12:00:00", "duration_minutes": 30, "attendees": None}
ZONE = "Asia/Ho_Chi_Minh"


def event(start="2026-12-28T10:00:00+07:00", end="2026-12-28T10:30:00+07:00", **changes) -> dict:
    return {"id": "e1", "status": "confirmed", "summary": "Call", "start": {"dateTime": start}, "end": {"dateTime": end}} | changes


GUEST = {"attendees": [{"email": "bao@example.com", "responseStatus": "accepted"}]}


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(calendar, "now", lambda: datetime(2026, 12, 26, 18, 30, tzinfo=UTC))
    fake = Server(list_events={"timeZone": ZONE}, create_event=event(), update_event=event(), get_event=event())
    path = "/calendars/primary/events"
    fake.rest.on("GET", path, {"timeZone": ZONE})
    fake.rest.on("POST", path, event(**GUEST))
    fake.rest.on("GET", f"{path}/e1", event(**GUEST))
    fake.rest.on("PATCH", f"{path}/e1", event(**GUEST))
    return fake


async def test_events_are_listed_in_the_calendars_own_time(server):
    server.answers["list_events"] = {"timeZone": ZONE, "nextPageToken": "x", "events": [
        event(**GUEST, conferenceData={"videoEntryPoint": {"uri": "https://meet.google.com/x"}}), event(id="e2", recurrence=["RRULE:FREQ=DAILY"])]}

    text = await run(server, "GCAL_LIST_EVENTS", start=None, end=None, query="call")

    asked = server.called("list_events")[-1]
    assert asked == {"startTime": "2026-12-27T00:00:00", "endTime": "2027-01-04T00:00:00", "timeZone": ZONE, "orderBy": "startTime", "pageSize": 50, "fullText": "call"}
    assert "- Mon 28 Dec 2026 10:00 to 10:30 | Call | video https://meet.google.com/x | guests bao@example.com (accepted) | id e1" in text
    assert "id e2 | repeats: this is its first day" in text and "more events than these" in text and "It is now Sunday 27 December 2026, 01:30" in text


@pytest.mark.parametrize("zone", [None, "Mars/Base"])
async def test_a_time_zone_the_server_does_not_say_is_not_guessed(server, zone):
    server.answers["list_events"] = {"timeZone": zone}

    with pytest.raises(oauth.ProviderError):
        await run(server, "GCAL_CREATE_EVENT", **CALL)
    assert server.called("create_event") == []


async def test_free_time_is_between_the_persons_own_events(server):
    server.answers["list_events"] = {"timeZone": ZONE, "events": [
        event(), event("2026-12-28T09:00:00+07:00", "2026-12-28T09:30:00+07:00", availability="AVAILABILITY_FREE"),
        event("2026-12-28T11:00:00+07:00", "2026-12-28T12:00:00+07:00", attendees=[{"self": True, "responseStatus": "declined"}]),
        {"id": "e3", "eventType": "WORKING_LOCATION", "start": {"date": "2026-12-28"}, "end": {"date": "2026-12-29"}}]}

    text = await run(server, "GCAL_FIND_FREE_TIME", **FREE)

    assert "09:00 to 10:00" in text and "10:30 to 12:00" in text and server.called("suggest_time") == []


async def test_a_day_off_is_busy(server):
    server.answers["list_events"] = {"timeZone": ZONE, "events": [{"id": "e3", "start": {"date": "2026-12-28"}, "end": {"date": "2026-12-29"}}]}

    assert "No free time" in await run(server, "GCAL_FIND_FREE_TIME", **FREE)


async def test_a_time_suggested_for_others_is_kept_only_where_the_person_is_free_too(server):
    server.answers["list_events"] = {"timeZone": ZONE, "events": [event()]}
    server.answers["suggest_time"] = {"omittedAttendees": ["lan@example.com"], "timeSlots": [
        {"start": {"dateTime": "2026-12-28T10:00:00+07:00"}, "end": {"dateTime": "2026-12-28T10:30:00+07:00"}},
        {"start": {"dateTime": "2026-12-28T11:00:00+07:00"}, "end": {"dateTime": "2026-12-28T11:30:00+07:00"}}]}

    text = await run(server, "GCAL_FIND_FREE_TIME", **FREE | {"attendees": ["bao@example.com", "lan@example.com"]})

    assert "11:00 to 11:30" in text and "10:00 to" not in text and "calendar of lan@example.com could not be seen" in text and "may be others" in text


@pytest.mark.parametrize("found", [{"nextPageToken": "x"}, {"events": [event(recurrence=["RRULE:FREQ=DAILY"])]}])
async def test_free_time_is_not_guessed_from_part_of_the_events(server, found):
    server.answers["list_events"] = {"timeZone": ZONE} | found

    assert "would be a guess" in await run(server, "GCAL_FIND_FREE_TIME", **FREE)


async def test_an_event_alone_is_made_over_mcp_and_tells_nobody(server):
    text = await run(server, "GCAL_CREATE_EVENT", **CALL | {"add_video_link": True})

    [made] = server.called("create_event")
    assert made == {"summary": "Call", "startTime": "2026-12-28T10:00:00", "endTime": "2026-12-28T10:30:00", "timeZone": ZONE, "addGoogleMeetUrl": True, "notificationLevel": "NONE"}
    assert "Mon 28 Dec 2026 10:00 to 10:30 | Call" in text and server.rest.requests == []


@pytest.mark.parametrize(("there", "makes"), [(event(), 0), (event(summary="Another"), 1), (event(end="2026-12-28T11:00:00+07:00"), 1), (event(status="cancelled"), 1)])
async def test_a_second_delivery_finds_the_event_by_its_title_and_times(server, there, makes):
    server.answers["list_events"] = {"timeZone": ZONE, "events": [there]}

    await run(server, "GCAL_CREATE_EVENT", **CALL)

    assert len(server.called("create_event")) == makes


async def test_an_event_with_guests_goes_over_rest_without_asking_the_server_first(server):
    await run(server, "GCAL_CREATE_EVENT", **CALL | {"attendees": ["bao@example.com"]})

    assert server.requests == [] and len(server.rest.sent("POST", "/events")) == 1


async def test_a_change_sends_only_what_changes(server):
    await run(server, "GCAL_UPDATE_EVENT", **CHANGE | {"location": "Room 2"})
    await run(server, "GCAL_UPDATE_EVENT", **CHANGE | {"start": CALL["start"], "end": CALL["end"], "attendees": []})  # what a model sent, live, for no guests

    assert server.called("update_event") == [
        {"eventId": "e1", "location": "Room 2"}, {"eventId": "e1", "startTime": CALL["start"], "endTime": CALL["end"], "timeZone": ZONE}]


@pytest.mark.parametrize(("there", "asked"), [(GUEST, {"title": "Sync"}), ({}, {"attendees": ["bao@example.com"]})])
async def test_a_change_guests_hear_of_goes_over_rest(server, there, asked):
    server.answers["get_event"] = event(**there)

    await run(server, "GCAL_UPDATE_EVENT", **CHANGE | asked)

    assert server.called("update_event") == [] and len(server.rest.sent("PATCH", "/e1")) == 1


@pytest.mark.parametrize("there", [{"summary": "Dentist"}, {"status": "cancelled"}])
async def test_another_event_or_a_cancelled_one_is_left_alone(server, there):
    server.answers["get_event"] = event(**there)

    assert (await run(server, "GCAL_UPDATE_EVENT", **CHANGE | {"title": "Sync"})).startswith("Nothing was done")
    assert server.called("update_event") == []
