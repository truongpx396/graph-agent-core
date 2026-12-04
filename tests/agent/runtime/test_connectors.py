"""The Connectors page's rules (specs/029; app/agent/runtime/connectors.py), over fakes: who may change one, which URL is accepted, which tenant a row belongs to."""
import pytest

from app.agent.runtime import connectors
from app.ports.outbound import domains
from app.ports.outbound.connectors import connector_sink, connector_store
from tests.fakes.connectors import InMemoryConnectorStore, RecordingConnectorSink

ALICE = {"tenant": "acme", "principal": "alice", "claims": {}}
BOB = {"tenant": "acme", "principal": "bob", "claims": {}}
MALLORY = {"tenant": "other", "principal": "mallory", "claims": {}}
URL = "https://hooks.slack.com/services/T0000/B0000/abcdefgh1234"


class _Catalog:
    def names(self):
        return ["ecorp", "ops", "sales", "support"]


@pytest.fixture
def world():
    store, sink = InMemoryConnectorStore(), RecordingConnectorSink()
    with connector_store.overriding(store), connector_sink.overriding(sink), domains.domain_catalog.overriding(_Catalog()):
        yield store, sink


async def _create(ctx=ALICE, **overrides):
    fields = {"kind": "slack", "name": "#ops-alerts", "webhook_url": URL, "domain_names": ["ops"], "enabled": True} | overrides
    return await connectors.create_connector(ctx, **fields)


async def test_a_created_connector_belongs_to_the_callers_tenant_and_shows_only_a_hint_of_its_url(world):
    store, _ = world

    created = await _create()

    assert created.secret_hint == "1234" and URL not in repr(created)
    assert list(store.rows) == [("acme", created.id)]
    assert (await connectors.list_connectors(ALICE)).connectors == [created]
    assert (await connectors.list_connectors(MALLORY)).connectors == [], "another tenant sees none of it"


@pytest.mark.parametrize(
    "url",
    [
        "http://hooks.slack.com/services/T0000/B0000/abcdefgh1234",  # not https
        "https://hooks.slack.com.evil.example/services/T0000/B0000/abcdefgh1234",  # a look-alike host
        "https://evil.example/hooks.slack.com/services/T0000/B0000/abcdefgh1234",
        "https://hooks.slack.com@evil.example/services/T0000/B0000/abcdefgh1234",  # the host is what follows the @
        "https://hooks.slack.com:8443/services/T0000/B0000/abcdefgh1234",
        "https://hooks.slack.com/services/T0000/B0000/abcdefgh1234?next=http://169.254.169.254/",
        "http://169.254.169.254/latest/meta-data/",
        "https://hooks.slack.com/other/T0000/B0000/abcdefgh1234",
        "",
    ],
)
async def test_only_a_slack_webhook_url_is_accepted_because_the_server_is_the_one_that_calls_it(world, url):
    with pytest.raises(connectors.InvalidError):
        await _create(webhook_url=url)
    assert world[0].rows == {}


async def test_an_unknown_kind_an_unknown_domain_and_a_bad_name_are_refused(world):
    with pytest.raises(connectors.InvalidError):
        await _create(kind="pagerduty")
    with pytest.raises(connectors.InvalidError, match="nonsense"):
        await _create(domain_names=["ops", "nonsense"])
    with pytest.raises(connectors.InvalidError):
        await _create(name="   ")
    with pytest.raises(connectors.InvalidError):
        await _create(name="x" * 61)


async def test_a_tenant_cannot_have_more_than_the_limit(world, monkeypatch):
    monkeypatch.setattr(connectors, "MAX_CONNECTORS_PER_TENANT", 2)
    await _create(name="one")
    await _create(name="two")

    with pytest.raises(connectors.LimitReachedError):
        await _create(name="three")
    await _create(MALLORY, name="theirs")  # the limit is per tenant


async def test_an_update_without_a_url_keeps_the_stored_one_and_with_one_replaces_it(world):
    store, _ = world
    created = await _create()

    kept = await connectors.update_connector(ALICE, created.id, name="renamed", webhook_url=None, domain_names=[], enabled=False)
    assert (kept.name, kept.enabled, kept.domains, kept.secret_hint) == ("renamed", False, (), "1234")
    assert store.rows[("acme", created.id)]["secret"] == URL

    replaced = await connectors.update_connector(ALICE, created.id, name="renamed", webhook_url=URL.replace("1234", "9999"), domain_names=[], enabled=True)
    assert replaced.secret_hint == "9999"
    with pytest.raises(connectors.InvalidError):
        await connectors.update_connector(ALICE, created.id, name="renamed", webhook_url="https://evil.example/x", domain_names=[], enabled=True)


async def test_another_tenants_connector_is_not_found_for_update_delete_and_test(world):
    created = await _create()

    with pytest.raises(connectors.NotFoundError):
        await connectors.update_connector(MALLORY, created.id, name="mine now", webhook_url="https://hooks.slack.com/services/T/B/zzzzzzzz1", domain_names=[], enabled=True)
    with pytest.raises(connectors.NotFoundError):
        await connectors.delete_connector(MALLORY, created.id)
    with pytest.raises(connectors.NotFoundError):
        await connectors.send_test(MALLORY, created.id)
    assert ("acme", created.id) in world[0].rows and world[1].sent == []


async def test_with_admins_named_everyone_else_may_read_and_nobody_else_may_change(world, monkeypatch):
    monkeypatch.setattr(connectors, "CONNECTORS_ADMINS", frozenset({"alice"}))
    created = await _create(ALICE)

    listed = await connectors.list_connectors(BOB)
    assert listed.connectors == [created] and listed.can_edit is False
    assert (await connectors.list_connectors(ALICE)).can_edit is True
    for attempt in (
        _create(BOB),
        connectors.update_connector(BOB, created.id, name="x", webhook_url=None, domain_names=[], enabled=True),
        connectors.delete_connector(BOB, created.id),
        connectors.send_test(BOB, created.id),
    ):
        with pytest.raises(connectors.NotAllowedError):
            await attempt


async def test_with_no_admins_named_every_person_of_the_tenant_may_change_them(world):
    assert (await connectors.list_connectors(BOB)).can_edit is True


@pytest.mark.parametrize("ctx", [{"tenant": "", "principal": "alice", "claims": {}}, {"tenant": "acme", "principal": "", "claims": {}}])
async def test_a_ctx_without_a_tenant_or_person_is_refused_before_the_store_is_asked(world, ctx):
    world[0].fail = AssertionError("the store must not be reached")

    with pytest.raises(connectors.NotAllowedError):
        await connectors.list_connectors(ctx)
    with pytest.raises(connectors.NotAllowedError):
        await _create(ctx)


async def test_a_test_message_goes_through_the_sink_with_the_stored_url(world):
    _, sink = world
    created = await _create()

    await connectors.send_test(ALICE, created.id)

    assert sink.sent == [("slack", URL, connectors.TEST_MESSAGE)]


async def test_a_delete_removes_the_row_and_its_url(world):
    store, _ = world
    created = await _create()

    await connectors.delete_connector(ALICE, created.id)

    assert store.rows == {}
