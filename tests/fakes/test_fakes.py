"""The fakes in `tests/fakes/` are interchangeable with the adapters: they match the Protocol, and they behave as the contract says."""
import pytest

from app.domains.finance import ports as finance_ports
from app.ports.outbound import approval_hints as approval_hint_ports
from app.ports.outbound import checkpointing as checkpointing_ports
from app.ports.outbound import classification as classification_ports
from app.ports.outbound import connected_apps as connected_app_ports
from app.ports.outbound import connectors as connector_ports
from app.ports.outbound import cost as cost_ports
from app.ports.outbound import feedback as feedback_ports
from app.ports.outbound import hints as hint_ports
from app.ports.outbound import idempotency as idempotency_ports
from app.ports.outbound import knowledge_pages as knowledge_page_ports
from app.ports.outbound import mail as mail_ports
from app.ports.outbound import models as model_ports
from app.ports.outbound import notices as notice_ports
from app.ports.outbound import retrieval as retrieval_ports
from app.ports.outbound import screening as screening_ports
from app.ports.outbound import sessions as session_ports
from app.ports.outbound import storage as storage_ports
from app.ports.outbound import trails as trail_ports
from app.ports.outbound.cost import Override
from tests.fakes.actions import InMemoryActionStore
from tests.fakes.approval_hints import RecordingApprovalHints
from tests.fakes.callbacks import InMemoryCallbackStore
from tests.fakes.conformance import mismatches
from tests.fakes.connected_apps import FakeConnectedApps
from tests.fakes.connectors import InMemoryConnectorStore, RecordingConnectorSink
from tests.fakes.cost import (
    InMemoryBudgetHoldStore,
    InMemoryBudgetPolicyStore,
    InMemoryUsageEventStore,
    NoGatewayModelCatalog,
)
from tests.fakes.documents import InMemoryDocumentWriter, InMemoryObjectStore
from tests.fakes.feedback import InMemoryFeedbackStore
from tests.fakes.hints import InMemoryHintBus
from tests.fakes.knowledge_pages import InMemoryKnowledgeStore
from tests.fakes.ledger import InMemoryLedgerStore
from tests.fakes.mail import InMemoryMailStore, ScriptedMailSource
from tests.fakes.ml import ConstantScorer, NoAnswerClassifier
from tests.fakes.notices import InMemoryNoticeStore
from tests.fakes.payment_runs import InMemoryPaymentRunStore
from tests.fakes.payment_screen import InMemoryPaymentScreenStore
from tests.fakes.sessions import InMemoryCheckpointing, InMemorySessionStore
from tests.fakes.tool_call_ledger import InMemoryToolCallLedger
from tests.fakes.trails import InMemoryAnswerTrailStore

FAKES = [
    (cost_ports.usage_events, InMemoryUsageEventStore),
    (cost_ports.budget_holds, InMemoryBudgetHoldStore),
    (cost_ports.budget_policies, InMemoryBudgetPolicyStore),
    (model_ports.model_catalog, NoGatewayModelCatalog),
    (classification_ports.route_classifier, NoAnswerClassifier),
    (screening_ports.injection_scorer, ConstantScorer),
    (retrieval_ports.document_writer, InMemoryDocumentWriter),
    (knowledge_page_ports.knowledge_store, InMemoryKnowledgeStore),
    (storage_ports.object_store, InMemoryObjectStore),
    (session_ports.session_store, InMemorySessionStore),
    (feedback_ports.feedback_store, InMemoryFeedbackStore),
    (trail_ports.answer_trails, InMemoryAnswerTrailStore),
    (checkpointing_ports.checkpointing, InMemoryCheckpointing),
    (connector_ports.connector_store, InMemoryConnectorStore),
    (connector_ports.connector_sink, RecordingConnectorSink),
    (approval_hint_ports.approval_hints, RecordingApprovalHints),
    (hint_ports.hint_bus, InMemoryHintBus),
    (mail_ports.mail_source, ScriptedMailSource),
    (mail_ports.mail_store, InMemoryMailStore),
    (notice_ports.notice_store, InMemoryNoticeStore),
    (connected_app_ports.connected_apps, FakeConnectedApps),
    (idempotency_ports.tool_call_ledger, InMemoryToolCallLedger),
    (finance_ports.ledger_store, InMemoryLedgerStore),
    (finance_ports.action_store, InMemoryActionStore),
    (finance_ports.payment_screen_store, InMemoryPaymentScreenStore),
    (finance_ports.callback_store, InMemoryCallbackStore),
    (finance_ports.payment_run_store, InMemoryPaymentRunStore),
]


@pytest.mark.parametrize(("slot", "fake"), FAKES, ids=[slot.name for slot, _ in FAKES])
def test_a_fake_conforms_to_the_protocol_it_stands_in_for(slot, fake):
    assert mismatches(slot.port, fake()) == []


ROW = {
    "event_id": "e1", "tenant": "acme", "principal": "alice", "thread_id": "t", "kind": "chat", "model_alias": "chat",
    "resolved_model": None, "input_tokens": 1, "output_tokens": 2, "cached_input_tokens": 0, "total_tokens": 3,
    "cost_usd": 0.5, "price_input_per_token": None, "price_output_per_token": None,
}


async def test_the_usage_fake_is_idempotent_on_the_event_id_and_scopes_totals_by_tenant():
    store = InMemoryUsageEventStore()

    assert await store.insert(dict(ROW)) is True  # type: ignore[arg-type] - a TypedDict literal
    assert await store.insert(dict(ROW)) is False
    await store.insert(dict(ROW, event_id="e2", tenant="other"))  # type: ignore[arg-type]

    assert (await store.totals("acme")).total_tokens == 3
    assert await store.known_tenants() == {"acme", "other"}


async def test_the_hold_fake_releases_only_its_own_hold_for_its_own_tenant():
    holds = InMemoryBudgetHoldStore()
    await holds.reserve("acme", "h1", 1.0, stale_after_minutes=5)
    await holds.reserve("other", "h2", 2.0, stale_after_minutes=5)

    await holds.release("other", "h1")  # a hold id under the wrong tenant is a no-op
    assert await holds.in_flight("acme", stale_after_minutes=5) == 1.0
    await holds.release("acme", "h1")
    assert await holds.in_flight("acme", stale_after_minutes=5) == 0.0


async def test_the_policy_fake_returns_the_tenants_own_the_default_and_the_persons_but_not_another_persons():
    policies = InMemoryBudgetPolicyStore()
    await policies.upsert("acme", "", "day", 10.0, "op")
    await policies.upsert("acme", "*", "day", 2.0, "op")
    await policies.upsert("acme", "alice", "day", 5.0, "op")
    await policies.upsert("acme", "bob", "day", 9.0, "op")

    got = {(o.subject, o.period): o.limit_usd for o in await policies.for_person("acme", "alice")}

    assert got == {("", "day"): 10.0, ("*", "day"): 2.0, ("alice", "day"): 5.0}
    assert await policies.delete("acme", "bob", "day") is True
    assert await policies.delete("acme", "bob", "day") is False
    assert Override("a", "day", None).limit_usd is None
