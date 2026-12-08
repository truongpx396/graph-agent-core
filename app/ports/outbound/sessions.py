"""The session directory: which conversation threads exist and who owns them.

The web UI's switcher, the ownership gate on every message and the checks behind `GET /chat/sessions/{id}/messages` all read it. The rules
(a valid context is required, a title is cut to length, a bookkeeping write never fails a turn while an ownership check never defaults to
"yes") are the application's (`app/agent/runtime/sessions.py`); this is only where the rows live (`app/adapters/outbound/postgres/sessions.py`).

Every row is scoped by tenant, principal and domain, and every method takes all three: a thread opened under another tenant, person or
domain reads as not found. Methods raise when the store cannot be reached; the application decides what that means.
"""
from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from app.ports.slot import Slot


@dataclass(frozen=True)
class SessionRef:
    """What `find` says about a thread: who owns it, whether it was created as the team's (a system run, specs/032) and its title. The title is the opening message's
    words for a person's thread, so only a team thread's (built by the server from two checked tokens) is ever shown to anyone but its owner."""

    principal: str
    shared: bool = False
    title: str = ""


class SessionStore(Protocol):
    async def touch(self, tenant: str, principal: str, thread_id: str, title: str, domain: str) -> None:
        """Records the thread, or refreshes its `last_active_at` when it exists. `title` and `domain` are written on first insert only."""
        ...

    async def claim(
        self, tenant: str, principal: str, thread_id: str, title: str, domain: str, *, shared: bool = False, labels: Sequence[str] = ()
    ) -> bool:
        """Atomically creates the thread if nobody has it, then reports whether this tenant, person and domain own it. `shared` and `labels` are written on the creating
        insert only and never changed after: only a system run's route passes them (specs/032; the labels are its closed vocabulary, specs/034)."""
        ...

    async def owns(self, tenant: str, principal: str, thread_id: str, domain: str) -> bool:
        """Whether the thread exists and belongs to exactly this tenant, person and domain. Does not create it."""
        ...

    async def list(self, tenant: str, principal: str, domain: str | None) -> list[dict[str, Any]]:
        """The person's threads in the domain, most recently active first: `thread_id`, `title`, `created_at`, `last_active_at`, `labels`, `waiting` (paused for a
        person's answer, as last recorded), `stopped` (why the last turn ended before it finished, or None). With no domain, all of theirs in every domain, each row also saying its `domain`."""
        ...

    async def find(self, tenant: str, thread_id: str, domain: str) -> SessionRef | None:
        """Who owns the thread and whether it was created as the team's, or None when this tenant has no such thread in this domain. It says what is true of the
        thread and nothing else: whether another person may do anything to it is `app/core/session_access.py`'s decision, made by the caller. Only a domain the
        operator declared shared, or one system runs start in, is ever asked (specs/031, specs/032)."""
        ...

    async def list_shared(self, tenant: str, domain: str, limit: int, *, flagged_only: bool = False) -> builtins.list[dict[str, Any]]:  # `list` is a method of this class: the builtin by name
        """Threads of the tenant in this domain, whoever owns them, most recently active first, at most `limit`: `thread_id`, `title`, `created_at`, `last_active_at` and
        `principal` (the owner, for the caller to leave out its own). With `flagged_only`, only the ones created as the team's (a domain that is not declared shared
        as a whole, where a person's own conversations stay private). Only such a domain is ever asked (specs/031, specs/032)."""
        ...

    async def list_waiting_shared(
        self, tenant: str, domains: Sequence[str], limit: int, *, flagged_domains: Sequence[str] = ()
    ) -> builtins.list[dict[str, Any]]:  # `list` is a method of this class: the builtin by name
        """`list_waiting` over the threads of the tenant in these domains, whoever owns them, and, in `flagged_domains`, only the ones created as the team's; each row
        also has its `principal`."""
        ...

    async def count_team_runs(self, tenant: str, *, since: datetime | None = None, waiting_only: bool = False) -> int:
        """How many team conversations (created as the team's) the tenant has: created at or after `since`, or only those marked as a run in progress or paused
        (`approval_waiting IS TRUE`). The caps on system runs read it (specs/032); a soft cap, as two starts can read the same count at once."""
        ...

    async def list_expired_waiting(self, before: datetime, limit: int) -> builtins.list[dict[str, Any]]:  # `list` is a method of this class: the builtin by name
        """Team conversations marked as paused or running (`approval_waiting IS TRUE`) whose `last_active_at` is before `before`, oldest first, at most `limit`: `thread_id`, `tenant`, `principal`,
        `domain`, `title`. Spans tenants, ON PURPOSE, like `list_inactive`: an operator's job cancels what nobody answered (`scripts/jobs/expire_system_runs.py`); no request may
        reach it."""
        ...

    async def set_approval_waiting(self, tenant: str, principal: str | None, thread_id: str, domain: str, *, waiting: bool, only_unchecked: bool = False) -> None:
        """Records whether the thread may be paused for a person. With `only_unchecked`, only while nothing has been recorded: a reader settling an old
        thread must not overwrite what a run wrote in the meantime. `principal` None is "whoever owns it": a turn a teammate runs on a shared thread marks the
        OWNER'S row, or the mark would never land and the pause would be missing from every list (only a domain the operator declared shared passes None)."""
        ...

    async def set_turn_end(self, tenant: str, principal: str | None, thread_id: str, domain: str, *, waiting: bool, stopped: str | None) -> None:
        """How a turn ended, in one write: whether the thread may be paused (as `set_approval_waiting`) and why it stopped before it finished (`timeout`,
        `cancelled`, `error`; None when it answered or paused). `principal` None is "whoever owns it", as above."""
        ...

    async def list_waiting(self, tenant: str, principal: str, domain: str | None, limit: int) -> builtins.list[dict[str, Any]]:  # `list` is a method of this class: the builtin by name
        """The person's threads that may be paused, in the domain or (None) in all: the marked ones first, then the never recorded, each most recently
        active first, at most `limit`. `thread_id`, `title`, `domain`, `last_active_at` and `checked` (False when nothing has been recorded)."""
        ...

    async def list_inactive(self, before: datetime, limit: int, after: tuple[datetime, str] | None = None) -> builtins.list[dict[str, Any]]:  # `list` is a method of this class: the builtin by name

        """Threads whose `last_active_at` is before `before`, oldest first, at most `limit`: `thread_id`, `tenant`, `principal`, `domain`, `last_active_at`.
        `after` is the `(last_active_at, thread_id)` of the last row of the previous page, so a run that deletes nothing (a dry run) still moves forward.

        The one method here that spans tenants and people, ON PURPOSE: retention is a property of the table, and the sweep that calls it is an operator's job
        (`scripts/jobs/checkpoint_sweep.py`). No request may reach it (`tests/core/test_session_sweep_is_not_reachable_from_requests.py`)."""
        ...

    async def sample_active(
        self, start: datetime, end: datetime, limit: int, tenants: tuple[str, ...] = ()
    ) -> builtins.list[dict[str, Any]]:  # `list` is a method of this class: the builtin by name
        """A random sample of at most `limit` threads whose `last_active_at` falls in `[start, end)`: `thread_id`, `tenant`, `principal`, `domain`, `last_active_at`. With
        `tenants`, only those tenants'. Spans tenants and people like `list_inactive`, ON PURPOSE and for the same reason: it is an operator's sampling job
        (`scripts/jobs/answer_sample.py`, PRODUCTION_REVIEW.md R28), and no request may reach it (`tests/core/test_session_sweep_is_not_reachable_from_requests.py`)."""
        ...

    async def delete(
        self, tenant: str, principal: str, thread_id: str, domain: str, *, inactive_before: datetime | None = None
    ) -> bool:
        """Removes the thread's row if it belongs to exactly this tenant, person and domain, and reports whether a row went. With `inactive_before`, only if it
        is STILL inactive since then: a thread that got a message while a sweep was running keeps its row. Idempotent."""
        ...


session_store: Slot[SessionStore] = Slot("session_store", SessionStore)
