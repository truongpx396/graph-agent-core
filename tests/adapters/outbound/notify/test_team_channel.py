"""Tests for app/adapters/outbound/notify/team_channel.py::post_to_team_channel — same "patch the
low-level client constructor" convention as tests/domains/ops/test_metrics_client.py
for the Slack leg; the local sink is a real `var/team_channel.log` write,
redirected to a tmp_path so this never touches the repo's own `var/`.

`agent_team_channel_notify_total{sink,outcome}` is the metric this module
gained specifically because this is a saga PIVOT send (see its own module
docstring) — a failed push must still be OBSERVABLE even though it's never
load-bearing, which is exactly what every "_records_..." test below proves.
"""
import pytest

from app.adapters.outbound.notify import team_channel as notify
from app.core import metrics
from app.ports.outbound.connectors import connector_sink, connector_store
from tests.conftest import metric_value as _count
from tests.fakes.connectors import InMemoryConnectorStore, RecordingConnectorSink


class _FakeResponse:
    def __init__(self, status_code=200):
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeAsyncClient:
    def __init__(self, response=None, raise_on_post=None):
        self._response = response
        self._raise_on_post = raise_on_post
        self.posted = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None):
        self.posted.append((url, json))
        if self._raise_on_post:
            raise self._raise_on_post
        return self._response


class TestLocalSink:
    async def test_appends_a_line_and_records_an_ok_outcome(self, monkeypatch, tmp_path):
        monkeypatch.setattr(notify, "_LOG_PATH", tmp_path / "team_channel.log")
        monkeypatch.setattr(notify, "SLACK_WEBHOOK_URL", None)
        before = _count(metrics.agent_team_channel_notify_total, sink="local", outcome="ok")

        result = await notify.post_to_team_channel("ops-alerts", "something happened")

        assert "ops-alerts" in result
        assert "something happened" in (tmp_path / "team_channel.log").read_text(encoding="utf-8")
        assert _count(metrics.agent_team_channel_notify_total, sink="local", outcome="ok") == before + 1

    async def test_a_write_failure_never_raises_but_records_an_error_outcome(self, monkeypatch, tmp_path):
        # A path whose parent can never be created (a file, not a dir, in
        # its place) forces mkdir to fail — the cheapest real OSError.
        blocking_file = tmp_path / "not_a_directory"
        blocking_file.write_text("x", encoding="utf-8")
        monkeypatch.setattr(notify, "_LOG_PATH", blocking_file / "team_channel.log")
        monkeypatch.setattr(notify, "SLACK_WEBHOOK_URL", None)
        before = _count(metrics.agent_team_channel_notify_total, sink="local", outcome="error")

        result = await notify.post_to_team_channel("ops-alerts", "something happened")

        assert "ops-alerts" in result  # never raises — still returns normally
        assert _count(metrics.agent_team_channel_notify_total, sink="local", outcome="error") == before + 1


class TestSlackSink:
    async def test_not_posted_at_all_when_no_webhook_is_configured(self, monkeypatch, tmp_path):
        monkeypatch.setattr(notify, "_LOG_PATH", tmp_path / "team_channel.log")
        monkeypatch.setattr(notify, "SLACK_WEBHOOK_URL", None)
        before_ok = _count(metrics.agent_team_channel_notify_total, sink="slack", outcome="ok")
        before_err = _count(metrics.agent_team_channel_notify_total, sink="slack", outcome="error")

        await notify.post_to_team_channel("ops-alerts", "something happened")

        assert _count(metrics.agent_team_channel_notify_total, sink="slack", outcome="ok") == before_ok
        assert _count(metrics.agent_team_channel_notify_total, sink="slack", outcome="error") == before_err

    async def test_a_successful_post_records_an_ok_outcome(self, monkeypatch, tmp_path):
        monkeypatch.setattr(notify, "_LOG_PATH", tmp_path / "team_channel.log")
        monkeypatch.setattr(notify, "SLACK_WEBHOOK_URL", "https://hooks.example.com/x")
        fake_client = _FakeAsyncClient(response=_FakeResponse(200))
        monkeypatch.setattr(notify.httpx, "AsyncClient", lambda **kw: fake_client)
        before = _count(metrics.agent_team_channel_notify_total, sink="slack", outcome="ok")

        await notify.post_to_team_channel("ops-alerts", "something happened")

        assert len(fake_client.posted) == 1
        assert _count(metrics.agent_team_channel_notify_total, sink="slack", outcome="ok") == before + 1

    async def test_the_single_webhook_path_escapes_slacks_control_characters_too(self, monkeypatch, tmp_path):
        monkeypatch.setattr(notify, "_LOG_PATH", tmp_path / "team_channel.log")
        monkeypatch.setattr(notify, "SLACK_WEBHOOK_URL", "https://hooks.example.com/x")
        fake_client = _FakeAsyncClient(response=_FakeResponse(200))
        monkeypatch.setattr(notify.httpx, "AsyncClient", lambda **kw: fake_client)

        await notify.post_to_team_channel("ops-alerts", "escalated by Priya <!channel> & co")

        assert fake_client.posted[0][1]["text"] == "*[ops-alerts]* escalated by Priya &lt;!channel&gt; &amp; co"

    async def test_a_failed_post_never_raises_but_records_an_error_outcome(self, monkeypatch, tmp_path):
        """The gap this metric closes: before it existed, this failure was
        a log line only — nothing could ever alert on a human going
        unnotified about a real, already-committed escalation/handoff."""
        monkeypatch.setattr(notify, "_LOG_PATH", tmp_path / "team_channel.log")
        monkeypatch.setattr(notify, "SLACK_WEBHOOK_URL", "https://hooks.example.com/x")
        fake_client = _FakeAsyncClient(raise_on_post=ConnectionError("unreachable"))
        monkeypatch.setattr(notify.httpx, "AsyncClient", lambda **kw: fake_client)
        before = _count(metrics.agent_team_channel_notify_total, sink="slack", outcome="error")

        result = await notify.post_to_team_channel("ops-alerts", "something happened")

        assert "ops-alerts" in result  # never raises — still returns normally
        assert _count(metrics.agent_team_channel_notify_total, sink="slack", outcome="error") == before + 1

    async def test_a_4xx_response_counts_as_an_error_not_an_ok(self, monkeypatch, tmp_path):
        monkeypatch.setattr(notify, "_LOG_PATH", tmp_path / "team_channel.log")
        monkeypatch.setattr(notify, "SLACK_WEBHOOK_URL", "https://hooks.example.com/x")
        fake_client = _FakeAsyncClient(response=_FakeResponse(404))
        monkeypatch.setattr(notify.httpx, "AsyncClient", lambda **kw: fake_client)
        before = _count(metrics.agent_team_channel_notify_total, sink="slack", outcome="error")

        await notify.post_to_team_channel("ops-alerts", "something happened")

        assert _count(metrics.agent_team_channel_notify_total, sink="slack", outcome="error") == before + 1


class TestTenantConnectors:
    """The connectors a tenant set up on the Connectors page (specs/029): the same notice, also sent to its own Slack channels. Still a pivot send: nothing here raises."""

    URL_A = "https://hooks.slack.com/services/T0000/B0000/aaaaaaaa1111"
    URL_B = "https://hooks.slack.com/services/T0000/B0000/bbbbbbbb2222"

    @pytest.fixture
    def world(self, monkeypatch, tmp_path):
        monkeypatch.setattr(notify, "_LOG_PATH", tmp_path / "team_channel.log")
        monkeypatch.setattr(notify, "SLACK_WEBHOOK_URL", None)
        store, sink = InMemoryConnectorStore(), RecordingConnectorSink()
        # Through the port, as the application reaches it: a fake bound to the slot is what the team channel sends through.
        with connector_store.overriding(store), connector_sink.overriding(sink):
            yield store, sink

    async def _add(self, store, tenant, secret, *, domains=(), enabled=True, name="c"):
        return await store.create(tenant=tenant, connector_id=name, kind="slack", name=name, secret=secret, domains=list(domains), enabled=enabled, principal="alice")

    async def test_a_notice_reaches_the_tenants_connectors_and_no_other_tenants(self, world):
        store, sink = world
        await self._add(store, "acme", self.URL_A, name="mine")
        await self._add(store, "other", self.URL_B, name="theirs")

        await notify.post_to_team_channel("support-escalations", "ticket 7", tenant="acme", domain="support")

        assert sink.sent == [("slack", self.URL_A, "*[support-escalations]* ticket 7")]

    async def test_a_connector_that_names_domains_gets_only_those_and_a_disabled_one_gets_nothing(self, world):
        store, sink = world
        await self._add(store, "acme", self.URL_A, domains=["ops"], name="ops-only")
        await self._add(store, "acme", self.URL_B, enabled=False, name="off")

        await notify.post_to_team_channel("sales-handoffs", "hot lead", tenant="acme", domain="sales")
        assert sink.sent == []

        await notify.post_to_team_channel("ops-alerts", "queue backing up", tenant="acme", domain="ops")
        assert [secret for _, secret, _ in sink.sent] == [self.URL_A]

    async def test_a_post_without_a_tenant_does_not_read_the_store(self, world):
        store, sink = world
        store.fail = AssertionError("must not be read")

        await notify.post_to_team_channel("ops-alerts", "x")

        assert sink.sent == []

    async def test_one_dead_connector_does_not_keep_the_next_from_the_notice_and_is_counted_not_raised(self, world, caplog):
        store, sink = world
        await self._add(store, "acme", self.URL_A, name="dead")
        await self._add(store, "acme", self.URL_B, name="alive")
        sink.refuse[self.URL_A] = "Slack answered 404"
        failed = _count(metrics.agent_team_channel_notify_total, sink="connector", outcome="error")
        sent = _count(metrics.agent_team_channel_notify_total, sink="connector", outcome="ok")

        with caplog.at_level("WARNING"):
            result = await notify.post_to_team_channel("ops-alerts", "x", tenant="acme", domain="ops")

        assert "ops-alerts" in result
        assert [secret for _, secret, _ in sink.sent] == [self.URL_B]
        assert _count(metrics.agent_team_channel_notify_total, sink="connector", outcome="error") == failed + 1
        assert _count(metrics.agent_team_channel_notify_total, sink="connector", outcome="ok") == sent + 1
        assert self.URL_A not in caplog.text and "hooks.slack.com" not in caplog.text
        assert any(getattr(record, "connector_id", None) == "dead" for record in caplog.records), "named by id, so an operator can find it"

    async def test_an_unreadable_store_is_counted_and_never_raises(self, world):
        store, _ = world
        store.fail = ConnectionError("db down")
        failed = _count(metrics.agent_team_channel_notify_total, sink="connector", outcome="error")

        result = await notify.post_to_team_channel("ops-alerts", "x", tenant="acme", domain="ops")

        assert "ops-alerts" in result
        assert _count(metrics.agent_team_channel_notify_total, sink="connector", outcome="error") == failed + 1


class TestNoticesAndSeverity:
    """Every post that names a tenant is also kept as one of the tenant's notices, for the web client's Notices region; a critical one is marked where people read it, and a
    notice about a conversation carries the way to it (specs/034, Part 4; CHANNEL_PATTERNS.md 161)."""

    URL = "https://hooks.slack.com/services/T0000/B0000/cccccccc3333"

    @pytest.fixture
    def world(self, monkeypatch, tmp_path, notice_sink):
        monkeypatch.setattr(notify, "_LOG_PATH", tmp_path / "team_channel.log")
        monkeypatch.setattr(notify, "SLACK_WEBHOOK_URL", None)
        monkeypatch.setattr(notify.config.settings, "public_web_url", "https://agent.example")
        store, sink = InMemoryConnectorStore(), RecordingConnectorSink()
        with connector_store.overriding(store), connector_sink.overriding(sink):
            yield store, sink, notice_sink, tmp_path / "team_channel.log"

    async def test_a_post_that_names_a_tenant_is_kept_as_a_notice_with_its_severity_and_conversation(self, world):
        _, _, notices, _ = world

        await notify.post_to_team_channel("support-runs", "run waiting", tenant="acme", domain="support", severity="critical", thread_id="sysrun:abc")

        [(tenant, notice)] = notices.rows
        assert (tenant, notice.domain, notice.channel, notice.severity, notice.text, notice.thread_id) == (
            "acme", "support", "support-runs", "critical", "run waiting", "sysrun:abc",
        )

    async def test_a_post_without_a_tenant_is_not_kept_since_nobody_could_be_shown_it(self, world):
        _, _, notices, _ = world

        await notify.post_to_team_channel("ops-alerts", "x")

        assert notices.rows == []

    async def test_a_notice_store_that_cannot_be_reached_is_counted_and_never_raises(self, world):
        _, _, notices, _ = world
        notices.fail = ConnectionError("db down")
        failed = _count(metrics.agent_team_channel_notify_total, sink="notices", outcome="error")

        result = await notify.post_to_team_channel("ops-alerts", "x", tenant="acme", domain="ops")

        assert "ops-alerts" in result
        assert _count(metrics.agent_team_channel_notify_total, sink="notices", outcome="error") == failed + 1

    async def test_a_critical_notice_is_marked_in_slack_and_ends_with_the_conversations_address(self, world):
        store, sink, _, log = world
        await store.create(tenant="acme", connector_id="c", kind="slack", name="c", secret=self.URL, domains=[], enabled=True, principal="alice")

        await notify.post_to_team_channel("mailbox-alerts", "suspected attack", tenant="acme", domain="support", severity="critical", thread_id="sysrun:abc")

        [(_, _, text)] = sink.sent
        assert text == ":rotating_light: *Critical* *[mailbox-alerts]* suspected attack\nOpen the conversation: https://agent.example/#/c/support/sysrun:abc"
        assert "[mailbox-alerts] [critical] suspected attack" in log.read_text(encoding="utf-8")

    async def test_an_ordinary_notice_reads_exactly_as_before_and_has_no_link_without_a_conversation(self, world):
        store, sink, _, _ = world
        await store.create(tenant="acme", connector_id="c", kind="slack", name="c", secret=self.URL, domains=[], enabled=True, principal="alice")

        await notify.post_to_team_channel("support-escalations", "ticket 7", tenant="acme", domain="support")

        assert sink.sent == [("slack", self.URL, "*[support-escalations]* ticket 7")]

    def test_no_link_when_the_deployment_has_not_said_where_its_web_client_is(self, monkeypatch):
        monkeypatch.setattr(notify.config.settings, "public_web_url", "")

        assert notify.conversation_link("support", "sysrun:abc") == ""
        assert notify.outside_text("c", "m", "info", "") == "*[c]* m"

