"""The client spans against a real Postgres and Redis (app/platform/client_spans.py): that pooled connections, the LangGraph checkpointer and
an async Redis pipeline are traced at all, and that what a real server says about a refused row is not exported."""
import json
import uuid

import psycopg
import pytest
import redis.asyncio as redis_async
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.trace.sampling import ALWAYS_ON
from psycopg.rows import dict_row

from app.core import spans
from app.platform import client_spans
from app.platform.self_healing_pool import SelfHealingPool
from app.platform.sql_store import POOLER_SAFE_CONNECTION_KWARGS
from tests.containers import ensure_postgres, ensure_redis

pytestmark = pytest.mark.integration


@pytest.fixture
def services() -> tuple[str, str]:
    # Not async: on a cache miss `ensure_postgres` runs an event loop of its own.
    return ensure_postgres()["checkpointer_database_url"], ensure_redis()["redis_url"]


@pytest.fixture
def exporter(monkeypatch):
    memory = InMemorySpanExporter()
    provider = TracerProvider(sampler=client_spans.NoLoneCalls(ALWAYS_ON))
    provider.add_span_processor(SimpleSpanProcessor(client_spans.MetadataOnlyExporter(memory, {})))
    monkeypatch.setattr(spans, "_tracer", provider.get_tracer(client_spans.OUR_SCOPE))
    client_spans.instrument(provider, {})  # before the pool opens, as configure_telemetry is before any pool
    try:
        yield memory
    finally:
        client_spans.uninstrument()


def _recorded(memory: InMemorySpanExporter) -> str:
    return json.dumps(
        [[s.name, dict(s.attributes), s.status.description, [str(e.attributes) for e in s.events]] for s in memory.get_finished_spans()]
    )


async def test_pooled_statements_and_the_checkpointers_writes_are_spans_with_no_values(services, exporter):
    database_url, _ = services
    thread_id, secret = str(uuid.uuid4()), f"someone-{uuid.uuid4().hex}@example.com"
    kwargs = {"autocommit": True, "row_factory": dict_row, **POOLER_SAFE_CONNECTION_KWARGS}
    async with SelfHealingPool(database_url, name="test", min_size=1, max_size=2, kwargs=kwargs, open=False) as pool:
        saver = AsyncPostgresSaver(conn=pool)
        await saver.setup()
        exporter.clear()
        with spans.span("job"):
            config = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
            await saver.aput(config, empty_checkpoint(), {"source": "input", "step": 1, "writes": {"text": secret}}, {})
            await saver.aget_tuple(config)
            async with pool.connection() as conn:
                await conn.execute("CREATE TEMPORARY TABLE spans_probe (email text PRIMARY KEY)")
                await conn.execute("INSERT INTO spans_probe VALUES (%s)", (secret,))
                with pytest.raises(psycopg.errors.UniqueViolation):
                    await conn.execute("INSERT INTO spans_probe VALUES (%s)", (secret,))

    statements = [s for s in exporter.get_finished_spans() if s.name.startswith("postgresql ")]
    names = [s.name for s in statements]
    assert "postgresql INSERT checkpointer" in names and "postgresql SELECT checkpointer" in names
    assert any("checkpoints" in s.attributes["db.statement"] for s in statements)
    assert [s.attributes["error.type"] for s in statements if "error.type" in s.attributes] == ["UniqueViolation"]
    assert secret not in _recorded(exporter) and thread_id not in _recorded(exporter)


async def test_an_async_redis_command_pipeline_and_script_are_spans_with_masked_arguments(services, exporter):
    _, redis_url = services
    key = f"spans:{uuid.uuid4().hex}"
    client = redis_async.Redis.from_url(redis_url, decode_responses=True)
    try:
        with spans.span("job"):
            await client.set(key, "a private value", ex=30)
            async with client.pipeline(transaction=True) as pipe:
                pipe.xadd(f"{key}:stream", {"payload": "a private value"})
                pipe.expire(f"{key}:stream", 30)
                await pipe.execute()
            await client.eval("return redis.call('get', KEYS[1])", 1, key)
        await client.delete(key, f"{key}:stream")  # outside any span: no span
    finally:
        await client.aclose()

    commands = [s for s in exporter.get_finished_spans() if s.name.startswith("redis ")]
    statements = [s.attributes["db.statement"] for s in commands]
    assert "SET ? ? ? ?" in statements and "XADD ? ? ? ?\nEXPIRE ? ?" in statements and "EVAL ? ? ?" in statements
    assert not any(s.startswith("DEL") for s in statements)
    assert "private" not in _recorded(exporter) and key not in _recorded(exporter)
