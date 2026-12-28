"""The recorded turns (specs/025 C5). Each function drives the runtime as a client would and returns what the client saw, step by step. The first line of
its docstring goes into the recording. A step may carry a `note`, for what the events alone do not say."""
import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from app.adapters.inbound.workers import agent_worker
from app.agent.runtime import core as runtime_core
from tests.contract.runtime import Call, Runtime, Say, last_event

Steps = list[dict[str, Any]]
LOOK_UP = Call([("lookup_ticket", {"ticket_id": 4821}, "call_1")])
OPEN_VPN = Call([("create_ticket", {"title": "VPN down"}, "call_1")])
OPEN_PRINTER = Call([("create_ticket", {"title": "Printer jammed"}, "call_2")])


def noted(step: dict[str, Any], note: str) -> dict[str, Any]:
    return {"note": note, **step}


async def plain_answer(rt: Runtime) -> Steps:
    """A question answered without a tool."""
    rt.model.script = [Say("There is nothing urgent in the queue today.")]
    return [await rt.turn("Anything urgent?")]


async def tool_call(rt: Runtime) -> Steps:
    """One call of a tool that only reads: no approval."""
    rt.model.script = [LOOK_UP, Say("Ticket 4821 is still open.")]
    return [await rt.turn("How is ticket 4821?")]


async def parallel_tools(rt: Runtime) -> Steps:
    """Two calls of one tool at once. The second ends first: pair `tool_start` and `tool_end` by `call_id`, never by order or tool name."""
    rt.model.script = [
        Call([("lookup_ticket", {"ticket_id": 4821}, "call_1"), ("lookup_ticket", {"ticket_id": 4822}, "call_2")]),
        Say("Both tickets are still open."),
    ]
    return [await rt.turn("How are tickets 4821 and 4822?")]


async def approval_approved(rt: Runtime) -> Steps:
    """A write pauses for a person; the pause can be read again; the person approves it."""
    rt.model.script = [OPEN_VPN, Say("I opened ticket 5001 for the VPN.")]
    paused = await rt.turn("Open a ticket: VPN down")
    approval_id = last_event(paused)["approval_id"]
    return [
        paused,
        noted(await rt.send("GET", "/chat/sessions/thread-1/pending_approval"), "after a reload: the same id and items"),
        noted(await rt.send("GET", "/chat/approvals?domain=*"), "everything waiting for this person"),
        await rt.resume(approval_id, approved=True),
    ]


async def approval_declined(rt: Runtime) -> Steps:
    """The person declines: nothing runs, and the model answers knowing that."""
    rt.model.script = [OPEN_VPN, Say("I have not opened a ticket.")]
    paused = await rt.turn("Open a ticket: VPN down")
    return [paused, await rt.resume(last_event(paused)["approval_id"], approved=False)]


async def stale_approval(rt: Runtime) -> Steps:
    """An answer to a pause that was replaced decides nothing, and an answer when nothing waits is `checkpoint_lost`."""
    rt.model.script = [OPEN_VPN, OPEN_PRINTER, Say("I opened both tickets.")]
    first = await rt.turn("Open a ticket for the VPN, then one for the printer")
    first_id = last_event(first)["approval_id"]
    second = await rt.resume(first_id, approved=True)
    second_id = last_event(second)["approval_id"]
    return [
        first,
        second,
        noted(await rt.resume(first_id, approved=True), "a double click or an old tab: refused, the second pause still waits"),
        await rt.resume(second_id, approved=True),
        noted(await rt.resume(second_id, approved=True), "nothing waits any more"),
    ]


async def cancel_mid_stream(rt: Runtime, monkeypatch: Any) -> Steps:
    """Stop while the answer streams: the turn's OWN stream ends with `cancelled`. The cancel request's stream is not the turn's outcome."""
    release = asyncio.Event()
    looked_after_a_token = asyncio.Event()
    real = agent_worker.is_cancelled

    async def watched(client: Any, thread_id: str) -> bool:
        stopped = await real(client, thread_id)
        if any(event["type"] == "token" for key in list(client.streams) if key.startswith("agent:results:") for event in rt.events_published(key.rsplit(":", 1)[1])):
            looked_after_a_token.set()
        return stopped

    monkeypatch.setattr(agent_worker, "is_cancelled", watched)
    rt.model.script = [Say("I will now go through every open ticket one by one.", hold=release)]
    turn = asyncio.create_task(rt.turn("Review every open ticket"))
    # The stop comes once the first word is out and the worker has looked for one since, so the same words are out every time.
    await asyncio.wait_for(asyncio.gather(rt.model.holding.wait(), looked_after_a_token.wait()), timeout=10)
    stop = await rt.send("POST", "/chat/cancel", body={"thread_id": "thread-1"})
    release.set()
    return [
        noted(await turn, "the turn being stopped: read its end here"),
        noted(stop, "sent while the turn above was streaming. `thread_busy` here does not mean the stop failed"),
        noted(await rt.send("GET", "/chat/sessions/thread-1/messages"), "a stopped turn in which no tool ran is taken out of the conversation"),
    ]


async def cancel_while_paused(rt: Runtime) -> Steps:
    """Stop a turn that waits for approval: the write never runs and the conversation is free again."""
    rt.model.script = [OPEN_VPN]
    paused = await rt.turn("Open a ticket: VPN down")
    return [
        paused,
        await rt.send("POST", "/chat/cancel", body={"thread_id": "thread-1"}),
        await rt.send("GET", "/chat/sessions/thread-1/pending_approval"),
    ]


async def message_while_paused(rt: Runtime) -> Steps:
    """A new message to a conversation that waits for approval is refused, and the pause stays."""
    rt.model.script = [OPEN_VPN]
    return [await rt.turn("Open a ticket: VPN down"), await rt.turn("Also, how is ticket 4821?")]


async def unattended_write(rt: Runtime) -> Steps:
    """`unattended`: nobody can approve, so a write is declined and the turn finishes without pausing."""
    rt.model.script = [OPEN_VPN, Say("I could not open the ticket: it needs a person's approval.")]
    return [await rt.turn("Open a ticket: VPN down", unattended=True)]


async def answer_rewritten(rt: Runtime) -> Steps:
    """`retry`: throw away everything streamed so far in this turn, because the answer is being rewritten."""
    rt.model.script = [Say("Ok."), Say("There is nothing urgent in the queue today.")]
    return [await rt.turn("Anything urgent?")]


async def dropped_connection(rt: Runtime) -> Steps:
    """The connection drops mid-answer; the client reads on from the last frame it got. The turn kept running on the worker."""
    rt.model.script = [Say("There is nothing urgent in the queue today.")]
    whole = await rt.turn("Anything urgent?")
    request_id = whole["response_headers"]["X-Request-Id"]
    last_seen = whole["frames"][2]["id"]
    rest = await rt.send("GET", f"/chat/stream/{request_id}", headers={"Last-Event-ID": last_seen})
    assert rest["frames"] == whole["frames"][3:], "the re-read gives exactly what had not arrived"
    return [noted({**whole, "frames": whole["frames"][:3]}, "the connection drops after the third frame"), rest]


async def worker_takeover(rt: Runtime) -> Steps:
    """A worker dies mid-answer and another takes the job over: `started` comes again and `retry` says to discard the text."""
    rt.model.script = [Say("There is nothing urgent in the queue today."), Say("There is nothing urgent in the queue today.")]
    rt.worker_running = False
    turn = asyncio.create_task(rt.turn("Anything urgent?"))
    await asyncio.wait_for(rt.lose_the_worker_after("token"), timeout=10)
    return [await turn]


async def approval_worker_takeover(rt: Runtime) -> Steps:
    """A worker dies after the approved call ran: another finishes the turn. The call may be announced again, under the same `call_id`."""
    rt.model.script = [OPEN_VPN, Say("I opened ticket 5001 for the VPN.")]
    paused = await rt.turn("Open a ticket: VPN down")
    rt.worker_running = False
    answer = asyncio.create_task(rt.resume(last_event(paused)["approval_id"], approved=True))
    await asyncio.wait_for(rt.lose_the_worker_after("tool_end"), timeout=10)
    return [paused, await answer]


async def worker_unreachable(rt: Runtime) -> Steps:
    """No worker takes the job: `queued`, never `started`, then an error. The job is withdrawn, so sending it again is safe."""
    rt.model.script = [Say("There is nothing urgent in the queue today.")]
    rt.no_worker()
    given_up = noted(await rt.turn("Anything urgent?", replay_key="run-1"), "withdrawn: no worker will run it")
    rt.worker_running = True
    return [given_up, noted(await rt.turn("Anything urgent?", replay_key="run-1"), "the same key after a withdrawal starts a new turn, once")]


async def budget_blocked(rt: Runtime, monkeypatch: Any) -> Steps:
    """A spending limit refuses the turn before any model call: `details.kind` is `blocked`, not a failure."""
    monkeypatch.setattr(runtime_core, "MAX_COST_USD_PER_TENANT_PER_DAY", 1.0)
    rt.spend.rows.append({"event_id": "earlier", "tenant": "acme", "principal": "dana", "total_tokens": 10, "cost_usd": 5.0})
    return [await rt.turn("Anything urgent?")]


async def connect_first(rt: Runtime) -> Steps:
    """A connected-app tool the person has not connected: its `tool_end` is `refused` and carries `connect`, for a connect card."""
    rt.model.script = [Call([("find_meeting", {"day": "Friday"}, "call_1")]), Say("Connect Google Calendar first, then ask me again.")]
    return [await rt.turn("When is my meeting on Friday?")]


SCENARIOS: dict[str, Callable[..., Awaitable[Steps]]] = {
    function.__name__.replace("_", "-"): function
    for function in (
        plain_answer, tool_call, parallel_tools, approval_approved, approval_declined, stale_approval, cancel_mid_stream, cancel_while_paused,
        message_while_paused, unattended_write, answer_rewritten, dropped_connection, worker_takeover, approval_worker_takeover, worker_unreachable,
        budget_blocked, connect_first,
    )
}
