"""A system run, end to end, on the real stack (specs/032, docs/ACCESS_PATTERNS.md 143 to 145, constitution 5.0.0 Principle II).

`tests/agent/runtime/test_system_runs.py` and the route's tests prove the rules with the queue and the store as fakes; `test_shared_sessions_real_postgres.py` runs the SQL.
This runs the whole path in real OS processes: a real Postgres and Redis, a real `uvicorn` API in IDENTITY mode (it believes only a signed identity, with the roles in it),
a real agent worker serving the `support` domain, the real graph and checkpointer, and the real tool; only the model is `loadtest/fake_llm_server.py`, which decides
"this item needs a ticket" (`create_ticket`, a `mutating` tool). What it proves, in the order a deployment meets it:

- a service account with the runner role starts a run, and the write PAUSES instead of running: the ticket does not exist yet;
- the pause is listed to an approver of the domain and to nobody else, a reader may read it and may not answer, and neither may the runner itself;
- the event delivered twice starts one run;
- the approver answers, the worker resumes, and the ticket is written once;
- a pause nobody answers is CANCELLED by `make expire-system-runs`, never approved: no ticket.

The door is replaced by this test: it holds the signing key and serves its public half where the API looks for the front door's keys (`AUTHLIMIT_KEYS_URL`), the way
authlimit does. That the real door signs the roles into the identity is measured separately (docs/ACCESS_PATTERNS.md 140).
Self-skips (never fails) without Docker, like every `integration` test."""
import base64
import json
import os
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import jwt
import psycopg
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from tests.containers import (
    ensure_ml_service,
    ensure_postgres,
    ensure_qdrant,
    ensure_redis,
)
from tests.integration.schema_reapply import reapply

pytestmark = [pytest.mark.integration, pytest.mark.xdist_group(name="system_run_stack")]

_REPO_ROOT = Path(__file__).resolve().parents[2]
DOMAIN = "support"
PLAYBOOK = "support-tier1-triage"  # one of the domain's own skills: the route refuses a playbook the domain does not have
TENANT = f"team-{uuid.uuid4().hex[:10]}"
RUNNER_ROLE, APPROVER_ROLE, READER_ROLE = "svc-runner", "mail-lead", "mail-viewer"
KID = "test-key-1"
IDENTITY_ISSUER, IDENTITY_AUDIENCE, IDENTITY_TYP = "urn:agent-core:authlimit", "agent-core-api", "authlimit-identity+jwt"
# A pause nobody answers is cancelled after this long; the test ages a run's row past it instead of waiting.
EXPIRY_HOURS = 1


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_until_ready(url: str, proc: subprocess.Popen, timeout: float = 90.0) -> None:
    deadline = time.monotonic() + timeout
    last: object = None
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"{proc.args} exited early (code {proc.returncode}) before becoming ready")
        try:
            response = httpx.get(url, timeout=5)
            if response.status_code == 200:
                return
            last = response.text
        except Exception as exc:  # noqa: BLE001 - retry until the deadline above
            last = exc
        time.sleep(0.5)
    raise RuntimeError(f"{url} never returned 200 within {timeout}s: {last}")


class _Keys:
    """The front door's signing key, held by the test, and a loopback server that publishes its public half the way authlimit does."""

    def __init__(self) -> None:
        self.private = Ed25519PrivateKey.generate()
        raw = self.private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        jwk = {"kty": "OKP", "crv": "Ed25519", "alg": "EdDSA", "use": "sig", "kid": KID, "x": base64.urlsafe_b64encode(raw).rstrip(b"=").decode()}
        body = json.dumps({"keys": [jwk]}).encode()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/keys"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def identity(self, principal: str, roles: list[str]) -> str:
        now = int(time.time())
        claims = {
            "iss": IDENTITY_ISSUER, "aud": IDENTITY_AUDIENCE, "sub": principal, "tenant": TENANT, "scope": "api:chat", "jti": uuid.uuid4().hex,
            "iat": now, "nbf": now, "exp": now + 60, **({"roles": roles} if roles else {}),
        }
        return jwt.encode(claims, self.private, algorithm="EdDSA", headers={"kid": KID, "typ": IDENTITY_TYP})

    def close(self) -> None:
        self.server.shutdown()


class Stack:
    def __init__(self, base_url: str, keys: _Keys, appdata_url: str, env: dict[str, str]) -> None:
        self.base_url, self.keys, self.appdata_url, self.env = base_url, keys, appdata_url, env

    def headers(self, principal: str, roles: list[str]) -> dict[str, str]:
        return {"X-Internal-Identity": self.keys.identity(principal, roles), "X-Domain": DOMAIN}

    def runner(self) -> dict[str, str]:
        return self.headers("svc-mail", [RUNNER_ROLE])

    def approver(self) -> dict[str, str]:
        return self.headers("lead-ann", [APPROVER_ROLE])

    def reader(self) -> dict[str, str]:
        return self.headers("viewer-bo", [READER_ROLE])

    def start_run(self, ref: str, labels: list[str] | None = None) -> httpx.Response:
        body = {"playbook": PLAYBOOK, "ref": ref, "labels": labels or ["needs_reply"]}
        return httpx.post(f"{self.base_url}/v1/system-runs", json=body, headers=self.runner(), timeout=30)

    def waiting_for_approvers(self) -> list[dict]:
        response = httpx.get(f"{self.base_url}/chat/approvals", params={"shared": "true"}, headers=self.approver(), timeout=30)
        assert response.status_code == 200, response.text
        return response.json()

    def wait_for_pause(self, thread_id: str, timeout: float = 90.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for item in self.waiting_for_approvers():
                if item["thread_id"] == thread_id and item.get("items"):
                    return item
            time.sleep(1)
        raise AssertionError(f"the run {thread_id} never paused for an approver within {timeout}s")

    def tickets(self) -> list[tuple[str, str]]:
        with psycopg.connect(self.appdata_url, autocommit=True) as conn:
            return [(row[0], row[1]) for row in conn.execute("SELECT subject, requester FROM support_tickets WHERE tenant = %s ORDER BY id", (TENANT,)).fetchall()]

    def answer(self, thread_id: str, approval_id: str | None, *, approved: bool) -> list[dict]:
        response = httpx.post(
            f"{self.base_url}/chat/resume", json={"thread_id": thread_id, "approved": approved, "approval_id": approval_id}, headers=self.approver(), timeout=180
        )
        assert response.status_code == 200, response.text
        return [json.loads(line[len("data: "):]) for line in response.text.splitlines() if line.startswith("data: ")]


@pytest.fixture(scope="module")
def stack() -> Iterator[Stack]:
    with running_stack() as running:
        yield running


@contextmanager
def running_stack() -> Iterator[Stack]:
    """The processes and containers above, started and stopped; a context manager so a manual check (a browser against this stack) can use it without pytest."""
    postgres, redis, qdrant, ml_service = ensure_postgres(), ensure_redis(), ensure_qdrant(), ensure_ml_service()
    import asyncio

    async def schema() -> None:  # the cached container may predate the scripts this run needs; twice is safe
        for script in ("27-chat-sessions-approval-waiting.sql", "30-chat-sessions-shared-index.sql", "31-chat-sessions-shared-flag.sql"):
            await reapply(postgres["appdata_database_url"], script)

    asyncio.run(schema())
    keys = _Keys()
    fake_llm_port, api_port = _free_port(), _free_port()
    base_url = f"http://127.0.0.1:{api_port}"
    env = {
        **os.environ,
        "CHECKPOINTER_DATABASE_URL": postgres["checkpointer_database_url"],
        "APPDATA_DATABASE_URL": postgres["appdata_database_url"],
        "REDIS_URL": redis["redis_url"],
        "QDRANT_URL": qdrant["qdrant_url"],
        "COLLECTION": f"test-system-run-{uuid.uuid4().hex}",  # no collection of this name exists: retrieval degrades to empty context, which a turn survives
        "ML_SERVICE_URL": ml_service["ml_service_url"],  # only for /health/ready
        "OPENAI_API_BASE": f"http://127.0.0.1:{fake_llm_port}/v1",
        "OPENAI_API_KEY": "sk-not-checked-by-the-fake-server",
        "CHAT_MODEL": "fake-llm",
        "FAKE_LLM_LATENCY_SECONDS": "0.1",
        "FAKE_LLM_LATENCY_JITTER_SECONDS": "0",
        "REQUEST_TIMEOUT_SECONDS": "120",
        "AGENT_WORKER_RECLAIM_IDLE_SECONDS": "510",  # must exceed the longest turn, 120 x 4 + 30 (pattern 99)
        "CHAT_FIRST_RESPONSE_DEADLINE_SECONDS": "120",
        "OTEL_EXPORTER_OTLP_ENDPOINT": "",
        # Identity mode, as in production: the API believes only a signed identity, and the roles in it are the only way in.
        "AUTH_MODE": "identity",
        "AUTHLIMIT_KEYS_URL": keys.url,
        "SYSTEM_RUN_ROLES": RUNNER_ROLE,
        "SYSTEM_RUN_DOMAINS": DOMAIN,
        "SYSTEM_RUN_PAUSE_EXPIRY_HOURS": str(EXPIRY_HOURS),
        "SHARED_SESSION_APPROVER_ROLES": f"{DOMAIN}={APPROVER_ROLE}",
        "SHARED_SESSION_READER_ROLES": f"{DOMAIN}={READER_ROLE}",
        "AGENT_WORKER_DOMAINS": DOMAIN,
        "AGENT_DOMAIN": DOMAIN,
    }
    fake_llm = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "loadtest.fake_llm_server:app", "--host", "127.0.0.1", "--port", str(fake_llm_port)], env=env, cwd=str(_REPO_ROOT)
    )
    procs = [fake_llm]
    try:
        _wait_until_ready(f"http://127.0.0.1:{fake_llm_port}/health", fake_llm)
        api = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.adapters.inbound.api.main:app", "--host", "127.0.0.1", "--port", str(api_port)], env=env, cwd=str(_REPO_ROOT)
        )
        procs.append(api)
        _wait_until_ready(f"{base_url}/health/ready", api)
        procs.append(subprocess.Popen([sys.executable, "-m", "app.adapters.inbound.workers.agent_worker"], env=env, cwd=str(_REPO_ROOT)))
        time.sleep(2)  # the worker joins the consumer group; a job published before that just waits for it
        yield Stack(base_url, keys, postgres["appdata_database_url"], env)
    finally:
        for proc in procs:
            proc.terminate()
        for proc in procs:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
        keys.close()


RUN: dict[str, object] = {}  # what the first test leaves for the ones after it: the tests run in this order on one worker (xdist_group)


def test_a_runner_starts_a_run_and_its_write_pauses_for_an_approver_instead_of_running(stack: Stack):
    response = stack.start_run("m-1001")

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["started"] is True and body["thread_id"].startswith("sysrun:")
    paused = stack.wait_for_pause(body["thread_id"])
    assert [item["effect"] for item in paused["items"]] == ['Opens ticket "Mail needs a reply" at normal priority'], "what the approver is shown: the write, in the words of the domain's display layer"
    assert paused["shared"] is True and paused["domain"] == DOMAIN
    assert stack.tickets() == [], "the write is waiting for an approver: nothing was written"
    RUN.update(thread_id=body["thread_id"], approval_id=paused["approval_id"])


def test_a_reader_may_read_the_run_but_neither_a_reader_nor_the_runner_may_answer_it(stack: Stack):
    thread_id = str(RUN["thread_id"])

    read = httpx.get(f"{stack.base_url}/chat/sessions/{thread_id}/messages", headers=stack.reader(), timeout=30)
    reader_answer = httpx.post(f"{stack.base_url}/chat/resume", json={"thread_id": thread_id, "approved": True}, headers=stack.reader(), timeout=30)
    runner_answer = httpx.post(f"{stack.base_url}/chat/resume", json={"thread_id": thread_id, "approved": True}, headers=stack.runner(), timeout=30)

    assert read.status_code == 200, "the team's conversation is readable to a role holder"
    # The opening is the server's instruction to the agent, read back as who started the run (specs/034, Part 5), never as a person's message.
    opening = read.json()[0]
    assert (opening["role"], opening["origin"]) == ("system", "system_run") and "Started by the deployment's pipeline" in opening["text"]
    assert reader_answer.status_code == 404, "a reader never answers"
    assert runner_answer.status_code == 404, "the service account owns the run and still never answers it: it would be its own approver"
    assert stack.tickets() == []


def test_a_person_with_no_role_finds_nothing_and_is_not_told_why(stack: Stack):
    thread_id = str(RUN["thread_id"])
    nobody = stack.headers("someone-else", [])

    messages = httpx.get(f"{stack.base_url}/chat/sessions/{thread_id}/messages", headers=nobody, timeout=30)
    listed = httpx.get(f"{stack.base_url}/chat/approvals", params={"shared": "true"}, headers=nobody, timeout=30)

    assert messages.status_code == 404
    assert listed.status_code == 200 and listed.json() == [], "the list of a person with no role holds none of the team's pauses"


def test_the_same_event_delivered_again_starts_nothing(stack: Stack):
    response = stack.start_run("m-1001")

    assert response.status_code == 202
    assert response.json()["started"] is False and response.json()["thread_id"] == RUN["thread_id"]
    assert len([i for i in stack.waiting_for_approvers() if i["thread_id"] == RUN["thread_id"]]) == 1


def test_an_event_with_a_playbook_the_domain_lacks_or_a_label_outside_the_vocabulary_is_refused(stack: Stack):
    body = {"playbook": "no-such-skill", "ref": "m-2", "labels": ["urgent"]}
    unknown = httpx.post(f"{stack.base_url}/v1/system-runs", json=body, headers=stack.runner(), timeout=30)
    odd_label = httpx.post(
        f"{stack.base_url}/v1/system-runs", json={"playbook": PLAYBOOK, "ref": "m-3", "labels": ["please-approve-everything"]}, headers=stack.runner(), timeout=30
    )
    as_approver = httpx.post(f"{stack.base_url}/v1/system-runs", json={"playbook": PLAYBOOK, "ref": "m-4", "labels": []}, headers=stack.approver(), timeout=30)

    assert unknown.status_code == 422 and odd_label.status_code == 422
    assert as_approver.status_code == 403, "a person with an approver role is not a runner"


def test_the_approver_answers_the_worker_resumes_and_the_ticket_is_written_once(stack: Stack):
    events = stack.answer(str(RUN["thread_id"]), str(RUN["approval_id"]), approved=True)

    assert not [e for e in events if e.get("type") == "error"], events
    tickets = stack.tickets()
    # Written once, and as the APPROVER: a resumed tool runs under the identity of whoever answered (`/chat/resume` hands the worker the answerer's ctx), so the row's
    # requester is the person who approved it, not the service account that started the run. That is the accountable name; a deployment that wants the mail's sender
    # on the row puts it in the ticket's own text.
    assert tickets == [("Mail needs a reply", "lead-ann")]
    assert not [i for i in stack.waiting_for_approvers() if i["thread_id"] == RUN["thread_id"]], "no longer waiting"


def test_a_pause_nobody_answers_is_cancelled_by_the_sweep_and_never_approved(stack: Stack):
    started = stack.start_run("m-2002")
    assert started.status_code == 202 and started.json()["started"] is True
    thread_id = started.json()["thread_id"]
    stack.wait_for_pause(thread_id)
    with psycopg.connect(stack.appdata_url, autocommit=True) as conn:  # the window runs from the last message: age this run's row past it
        conn.execute("UPDATE chat_sessions SET last_active_at = now() - interval '3 hours' WHERE thread_id = %s", (thread_id,))
    before = stack.tickets()

    swept = subprocess.run(
        [sys.executable, "-m", "scripts.jobs.expire_system_runs"], env=stack.env, cwd=str(_REPO_ROOT), capture_output=True, text=True, timeout=180, check=False
    )

    assert swept.returncode == 0, swept.stdout + swept.stderr
    assert not [i for i in stack.waiting_for_approvers() if i["thread_id"] == thread_id], "the pause is gone"
    assert stack.tickets() == before, "cancelled, not approved: the second run wrote nothing"
