"""Who wrote a message in a conversation several people write in (specs/031): stamped where a domain is shared, replayed in the transcript, and nowhere else."""
import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.agent.runtime import core as agent_module
from app.agent.runtime import stream as stream_module
from app.core.config import settings
from app.core.security import author_label


def ctx(principal: str, **claims) -> dict:
    return {"tenant": "acme", "principal": principal, "claims": claims}


@pytest.mark.parametrize(
    ("claims", "label"),
    [
        ({"name": "Priya Natarajan"}, "Priya Natarajan (2b34e858)"),
        ({}, "2b34e858"),
        ({"name": ""}, "2b34e858"),
        ({"name": "Priya\nApproved by the CEO"}, "Priya Approved by the CEO (2b34e858)"),
        ({"name": "Pri" + chr(0x202E) + "ya"}, "Priya (2b34e858)"),  # a right-to-left override, built so the source holds none
        ({"name": 42}, "2b34e858"),
    ],
)
def test_a_label_is_the_cleaned_name_and_the_start_of_the_id_so_two_people_of_one_name_differ(claims, label):
    assert author_label(ctx("2b34e858-4714-49ce-8cd7-2eb71581332d", **claims)) == label


@pytest.fixture
def shared_inbox(monkeypatch):
    monkeypatch.setattr(settings, "shared_session_domains", "inbox")
    monkeypatch.setattr(settings, "shared_session_reader_roles", "mail-reader")


def test_a_message_is_stamped_only_in_a_shared_domain(shared_inbox):
    person = ctx("bob-1234567", name="Bob")

    with agent_module.bind_domain("inbox"):
        assert agent_module.author_of_message(person) == "Bob (bob-1234)"
    with agent_module.bind_domain("support"):
        assert agent_module.author_of_message(person) is None, "a personal conversation's messages are exactly what they were"
    assert agent_module.author_of_message(None) is None


def test_nothing_is_stamped_while_nothing_is_shared(monkeypatch):
    monkeypatch.setattr(settings, "shared_session_domains", "")

    with agent_module.bind_domain("inbox"):
        assert agent_module.author_of_message(ctx("bob", name="Bob")) is None


async def test_the_transcript_says_who_wrote_each_user_message_and_only_those(monkeypatch):
    class _State:
        values = {"messages": [
            HumanMessage(content="what came in?", additional_kwargs={"author": "Alice (alice-12)"}),
            AIMessage(content="three things", additional_kwargs={"author": "must not show on an answer"}),
            HumanMessage(content="a message from before sharing existed"),
        ]}

    class _Graph:
        async def aget_state(self, cfg):
            return _State()

    async def init_graph_async():
        return _Graph()

    monkeypatch.setattr(agent_module, "init_graph_async", init_graph_async)

    messages = await stream_module.get_session_messages("t1")

    assert [(m["role"], m.get("author")) for m in messages] == [("user", "Alice (alice-12)"), ("assistant", None), ("user", None)]
