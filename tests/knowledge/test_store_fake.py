"""The in-memory store is held to the cases the Postgres adapter is (store_cases.py)."""
import pytest

from tests.fakes.knowledge_pages import InMemoryKnowledgeStore
from tests.knowledge.store_cases import CASES


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.__name__)
async def test_fake(case):
    await case(InMemoryKnowledgeStore())
