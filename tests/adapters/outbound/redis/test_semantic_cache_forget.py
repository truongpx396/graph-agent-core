"""`semantic_cache.forget_domain`: what `make finance-reset` uses to empty one tenant's domain from the answer cache.

The cache serves a repeated question from Redis with no tool run, so a demo step tried twice would show the cache, not the agent. What must hold: only the named tenant's entries of the
named domain go (a tenant is the isolation boundary; another domain's answers stay), the entries of every embedding identity and of both kinds (a conversation's first question, and an
in-thread one) are found, and a dry run changes nothing. The fake answers what redis-py does for `JSON.GET key $.tenant $.domain`; that the real server answers so was run against the dev Redis.
"""
from typing import Any

import pytest

from app.adapters.outbound.redis import semantic_cache


class _JSON:
    def __init__(self, pipe: "_Pipeline") -> None:
        self.pipe = pipe

    def get(self, key: str, *paths: str) -> None:
        self.pipe.queued.append((key, paths))


class _Pipeline:
    def __init__(self, owner: "_Client", transaction: bool) -> None:
        self.owner, self.transaction, self.queued = owner, transaction, []

    async def __aenter__(self) -> "_Pipeline":
        return self

    async def __aexit__(self, *exc: Any) -> bool:
        return False

    def json(self) -> _JSON:
        return _JSON(self)

    async def execute(self) -> list[Any]:
        self.owner.round_trips += 1
        found = []
        for key, paths in self.queued:
            assert paths == ("$.tenant", "$.domain")
            entry = self.owner.entries.get(key)
            found.append(None if entry is None else {"$.tenant": [entry["tenant"]], "$.domain": [entry["domain"]]})
        return found


class _Client:
    def __init__(self, entries: dict[str, dict[str, str]]) -> None:
        self.entries, self.deleted, self.round_trips = dict(entries), [], 0

    async def scan_iter(self, match: str, count: int):
        assert match.endswith("*")
        for key in list(self.entries):
            if key.startswith(match[:-1]):
                yield key

    def pipeline(self, transaction: bool = True) -> _Pipeline:
        return _Pipeline(self, transaction)

    async def delete(self, *keys: str) -> int:
        self.deleted.extend(keys)
        for key in keys:
            self.entries.pop(key, None)
        return len(keys)


def _entry(tenant: str, domain: str) -> dict[str, str]:
    return {"tenant": tenant, "domain": domain}


@pytest.fixture
def redis(monkeypatch):
    client = _Client(
        {
            "cache:v2:aaaa1111:1": _entry("ecorp", "finance"),
            "cache:v2:bbbb2222:2": _entry("ecorp", "finance"),  # another embedding identity's entry: still there until its TTL ends
            "semcache_thread:v1:aaaa1111:3": _entry("ecorp", "finance"),  # an in-thread entry
            "cache:v2:aaaa1111:4": _entry("ecorp", "support"),
            "cache:v2:aaaa1111:5": _entry("other-co", "finance"),
            "semcache_thread:v1:aaaa1111:6": _entry("other-co", "finance"),
            "unrelated:7": _entry("ecorp", "finance"),
        }
    )
    monkeypatch.setattr(semantic_cache, "_get_client", lambda: client)
    return client


async def test_every_entry_of_the_tenants_domain_goes_under_every_identity_and_in_both_kinds(redis):
    removed = await semantic_cache.forget_domain("ecorp", "finance")

    assert removed == 3
    assert sorted(redis.deleted) == ["cache:v2:aaaa1111:1", "cache:v2:bbbb2222:2", "semcache_thread:v1:aaaa1111:3"]


async def test_another_domain_another_tenant_and_a_key_outside_the_cache_stay(redis):
    await semantic_cache.forget_domain("ecorp", "finance")

    assert sorted(redis.entries) == ["cache:v2:aaaa1111:4", "cache:v2:aaaa1111:5", "semcache_thread:v1:aaaa1111:6", "unrelated:7"]


async def test_a_dry_run_counts_what_it_would_remove_and_removes_nothing(redis):
    assert await semantic_cache.forget_domain("ecorp", "finance", dry_run=True) == 3
    assert redis.deleted == [] and len(redis.entries) == 7


async def test_an_entry_that_expired_between_the_scan_and_the_read_is_not_counted(redis, monkeypatch):
    original = redis.entries.copy()

    async def scan_then_expire(match: str, count: int):
        for key in original:
            if key.startswith(match[:-1]):
                yield key
                redis.entries.pop(key, None)  # its TTL ended: the read finds nothing

    monkeypatch.setattr(redis, "scan_iter", scan_then_expire)

    assert await semantic_cache.forget_domain("ecorp", "finance") == 0 and redis.deleted == []


async def test_an_empty_cache_is_zero_and_deletes_nothing(monkeypatch):
    client = _Client({})
    monkeypatch.setattr(semantic_cache, "_get_client", lambda: client)

    assert await semantic_cache.forget_domain("ecorp", "finance") == 0 and client.deleted == []


async def test_a_redis_that_cannot_be_reached_is_an_error_not_a_quiet_zero(monkeypatch):
    """`get` and `set` fail open because a cache is an optimisation; a reset asked to empty it must not report success when it did not."""

    class _Down:
        def scan_iter(self, match: str, count: int):
            raise ConnectionError("redis is down")

    monkeypatch.setattr(semantic_cache, "_get_client", lambda: _Down())

    with pytest.raises(ConnectionError):
        await semantic_cache.forget_domain("ecorp", "finance")
