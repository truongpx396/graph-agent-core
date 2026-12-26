"""The five Google Calendar tools: times in the calendar's own zone, one event however often a call is delivered, and only the event the card named."""
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import ValidationError

from connected_apps.providers import OutcomeUnknownError, oauth
from connected_apps.providers.google import calendar
from connected_apps.providers.google.calendar import event_id, free_windows

from .google import KEY, FakeGoogle, body, query, run

EVENTS = "/calendars/primary/events"
CALL = {"title": "Call", "start": "2026-12-28T10:00:00", "end": "2026-12-28T10:30:00"}
NOW = datetime(2026, 12, 26, 18, 30, tzinfo=UTC)  # already the 27th in Ho Chi Minh City


def event(**changes) -> dict:
    return {"id": "e1", "status": "confirmed", "summary": "Call", "start": {"dateTime": "2026-12-28T10:00:00+07:00"},
            "end": {"dateTime": "2026-12-28T10:30:00+07:00"}} | changes


@pytest.fixture
def google(monkeypatch):
    monkeypatch.setattr(calendar, "now", lambda: NOW)
    fake = FakeGoogle()
    fake.on("GET", EVENTS, {"timeZone": "Asia/Ho_Chi_Minh"})
    fake.on("POST", EVENTS, lambda request: event(**body(request)))
    fake.on("GET", f"{EVENTS}/e1", event())
    fake.on("PATCH", f"{EVENTS}/e1", lambda request: event(**body(request)))
    fake.on("DELETE", f"{EVENTS}/e1", 204)
    return fake


async def test_a_list_with_no_dates_is_today_and_the_next_7_days_where_the_calendar_is(google):
    google.on("GET", EVENTS, {"timeZone": "Asia/Ho_Chi_Minh", "items": [
        event(attendees=[{"email": "bao@example.com", "responseStatus": "accepted"}], hangoutLink="https://meet.google.com/x"),
        {"id": "e2", "start": {"date": "2026-12-29"}, "end": {"date": "2026-12-30"}},
        {"id": "e3", "summary": "Trip", "start": {"date": "2026-12-30"}, "end": {"date": "2027-01-02"}}]})

    text = await run(google, "GCAL_LIST_EVENTS")

    asked = query(google.requests[-1])
    assert asked["timeMin"] == ["2026-12-27T00:00:00+07:00"] and asked["timeMax"] == ["2027-01-04T00:00:00+07:00"]
    assert asked["singleEvents"] == ["true"] and asked["orderBy"] == ["startTime"]
    assert "It is now Sunday 27 December 2026, 01:30" in text and "Asia/Ho_Chi_Minh" in text
    assert "- Mon 28 Dec 2026 10:00 to 10:30 | Call | video https://meet.google.com/x | guests bao@example.com (accepted) | id e1" in text
    assert "Tue 29 Dec 2026, all day | (no title) | id e2" in text and "Wed 30 Dec 2026 to Fri 1 Jan 2027, all day | Trip" in text


async def test_an_event_in_another_zone_is_shown_in_the_calendars(google):
    google.on("GET", EVENTS, {"timeZone": "Asia/Ho_Chi_Minh", "items": [event(start={"dateTime": "2026-12-28T20:00:00Z"}, end={"dateTime": "2026-12-28T21:00:00Z"})]})

    assert "Tue 29 Dec 2026 03:00 to 04:00" in await run(google, "GCAL_LIST_EVENTS")


@pytest.mark.parametrize("args", [
    {"start": "2026-12-01T00:00:00"}, {"start": "2026-12-01T00:00:00", "end": "2027-02-02T00:00:00"}, {"start": "2026-12-02", "end": "2026-12-01"},
    {"start": "2026-12-01T00:00:00Z", "end": "2026-12-02T00:00:00"}, {"start": "tomorrow", "end": "friday"}])
async def test_a_period_is_two_ordered_times_at_most_62_days_apart(google, args):
    with pytest.raises(ValidationError):
        await run(google, "GCAL_LIST_EVENTS", **args)


async def test_free_time_is_what_nobody_named_is_busy_in(google):
    google.on("POST", "/freeBusy", {"calendars": {
        "primary": {"busy": [{"start": "2026-12-28T02:00:00Z", "end": "2026-12-28T03:00:00Z"}]},
        "bao@example.com": {"busy": [{"start": "2026-12-28T09:30:00+07:00", "end": "2026-12-28T11:00:00+07:00"}]},
        "lan@example.com": {"errors": [{"reason": "notFound"}], "busy": []}}})

    text = await run(google, "GCAL_FIND_FREE_TIME", start="2026-12-28T08:30:00", end="2026-12-28T12:00:00", duration_minutes=30,
                     attendees=["bao@example.com", "lan@example.com"])

    assert [i["id"] for i in body(google.requests[-1])["items"]] == ["primary", "bao@example.com", "lan@example.com"]
    assert [line for line in text.splitlines() if line.startswith("- ")] == ["- Mon 28 Dec 2026 08:30 to 09:00", "- Mon 28 Dec 2026 11:00 to 12:00"]
    assert "lan@example.com could not be seen" in text and "bao@example.com could" not in text


async def test_free_time_never_offers_an_hour_that_has_passed(google):
    google.on("POST", "/freeBusy", {"calendars": {"primary": {"busy": []}}})

    assert "- Sun 27 Dec 2026 01:30 to 03:00" in await run(
        google, "GCAL_FIND_FREE_TIME", start="2026-12-27T00:00:00", end="2026-12-27T03:00:00", duration_minutes=60)
    assert "already over" in await run(google, "GCAL_FIND_FREE_TIME", start="2026-12-26T00:00:00", end="2026-12-27T01:00:00", duration_minutes=60)


async def test_the_persons_own_calendar_unseen_is_a_failure_not_free(google):
    google.on("POST", "/freeBusy", {"calendars": {"primary": {"errors": [{"reason": "internalError"}]}}})

    with pytest.raises(oauth.ProviderError):
        await run(google, "GCAL_FIND_FREE_TIME", start="2026-12-28T00:00:00", end="2026-12-28T03:00:00", duration_minutes=60)


def test_free_windows_over_busy_periods_that_overlap_nest_and_overrun():
    def at(hour, minute=0):
        return datetime(2026, 12, 28, hour, minute, tzinfo=UTC)

    busy = [(at(12), at(13)), (at(9), at(11)), (at(9, 30), at(10)), (at(17), at(20))]
    assert free_windows(busy, at(8), at(18), timedelta(minutes=60)) == [(at(8), at(9)), (at(11), at(12)), (at(13), at(17))]
    assert free_windows([(at(7), at(19))], at(8), at(18), timedelta(minutes=15)) == []
    assert free_windows([(at(19), at(20))], at(8), at(18), timedelta(hours=10)) == [(at(8), at(18))]


async def test_an_event_is_created_where_the_calendar_is_with_its_guests_invited(google):
    text = await run(google, "GCAL_CREATE_EVENT", **CALL, attendees=["bao@example.com"], location="Room 2", add_video_link=True)

    [request] = google.sent("POST", "/events")
    made = body(request)
    assert query(request) == {"sendUpdates": ["all"], "conferenceDataVersion": ["1"]}
    assert made["start"] == {"dateTime": "2026-12-28T10:00:00+07:00", "timeZone": "Asia/Ho_Chi_Minh"} and made["attendees"] == [{"email": "bao@example.com"}]
    assert made["location"] == "Room 2" and "description" not in made
    assert made["conferenceData"]["createRequest"] == {"requestId": KEY.hex, "conferenceSolutionKey": {"type": "hangoutsMeet"}}
    assert "Mon 28 Dec 2026 10:00 to 10:30 | Call" in text


async def test_an_event_alone_tells_nobody_and_a_time_with_an_offset_is_kept(google):
    await run(google, "GCAL_CREATE_EVENT", title="Focus", start="2026-12-28T03:00:00Z", end="2026-12-28T04:00:00Z")

    [request] = google.sent("POST", "/events")
    assert query(request)["sendUpdates"] == ["none"] and body(request)["start"]["dateTime"] == "2026-12-28T10:00:00+07:00"


def test_the_events_id_is_the_calls_and_in_googles_alphabet():
    ids = {event_id(uuid.uuid5(KEY, str(n))) for n in range(200)}

    assert len(ids) == 200 and event_id(KEY) == event_id(KEY)
    assert all(5 <= len(one) <= 1024 and set(one) <= set("0123456789abcdefghijklmnopqrstuv") for one in ids)


async def test_a_second_delivery_finds_the_event_there_and_reports_it(google):
    google.on("POST", EVENTS, 409)
    google.on("GET", f"{EVENTS}/{event_id(KEY)}", event())

    assert "Call" in await run(google, "GCAL_CREATE_EVENT", **CALL)

    google.on("GET", f"{EVENTS}/{event_id(KEY)}", event(status="cancelled"))
    assert "cancelled since" in await run(google, "GCAL_CREATE_EVENT", **CALL)


async def test_a_lost_answer_to_a_create_may_have_run(google):
    google.on("POST", EVENTS, 502)

    with pytest.raises(OutcomeUnknownError):
        await run(google, "GCAL_CREATE_EVENT", **CALL)


async def test_a_change_sends_only_what_changes_and_keeps_the_answers_of_guests_who_stay(google):
    stays = {"email": "Bao@example.com", "responseStatus": "accepted"}
    google.on("GET", f"{EVENTS}/e1", event(attendees=[stays, {"email": "old@example.com"}]))

    await run(google, "GCAL_UPDATE_EVENT", event_id="e1", current_title="call", attendees=["bao@example.com", "lan@example.com"])

    [request] = google.sent("PATCH", "/e1")
    assert body(request) == {"attendees": [stays, {"email": "lan@example.com"}]} and query(request)["sendUpdates"] == ["all"]


async def test_a_rename_delivered_twice_is_the_same_change_twice(google):
    google.on("GET", f"{EVENTS}/e1", event(summary="Kick-off"))

    assert "changed" in await run(google, "GCAL_UPDATE_EVENT", event_id="e1", current_title="Call", title="Kick-off")


@pytest.mark.parametrize("args", [{}, {"start": "2026-12-28T10:00:00"}, {"add_video_link": False}])
async def test_a_change_says_what_changes(google, args):
    with pytest.raises(ValidationError):
        await run(google, "GCAL_UPDATE_EVENT", event_id="e1", current_title="Call", **args)


@pytest.mark.parametrize(("notify", "told"), [(True, "all"), (False, "none")])
async def test_a_cancellation_tells_the_guests_or_not(google, notify, told):
    assert "is cancelled" in await run(google, "GCAL_CANCEL_EVENT", event_id="e1", title="Call", notify_attendees=notify)
    assert query(google.sent("DELETE", "/e1")[0])["sendUpdates"] == [told]


async def test_cancelling_what_is_cancelled_is_done(google):
    google.on("DELETE", f"{EVENTS}/e1", 410)
    assert "is cancelled" in await run(google, "GCAL_CANCEL_EVENT", event_id="e1", title="Call")

    google.requests.clear()
    google.on("GET", f"{EVENTS}/e1", event(status="cancelled"))
    assert "is cancelled" in await run(google, "GCAL_CANCEL_EVENT", event_id="e1", title="Call") and google.sent("DELETE", "") == []


@pytest.mark.parametrize(("tool", "args"), [
    ("GCAL_CANCEL_EVENT", {"title": "Lunch"}), ("GCAL_UPDATE_EVENT", {"current_title": "Lunch", "location": "Room 2"})])
async def test_an_event_that_is_not_the_one_the_card_named_is_left_alone(google, tool, args):
    """The person approved "Lunch". The id is what Google acts on, and the model chose it."""
    text = await run(google, tool, event_id="e1", **args)

    assert text.startswith("Nothing was done") and "'Call'" in text
    assert {r.method for r in google.requests} == {"GET"}


async def test_a_time_zone_this_machine_does_not_know_is_not_guessed(google):
    google.on("GET", EVENTS, {"timeZone": "Mars/Olympus"})

    with pytest.raises(oauth.ProviderError):
        await run(google, "GCAL_CREATE_EVENT", **CALL)
    assert google.sent("POST", "") == []


async def test_an_unanswered_time_zone_question_leaves_the_create_not_done(google):
    google.on("GET", EVENTS, lambda request: httpx.ReadTimeout("slow"))

    with pytest.raises(oauth.ProviderError):
        await run(google, "GCAL_CREATE_EVENT", **CALL)
