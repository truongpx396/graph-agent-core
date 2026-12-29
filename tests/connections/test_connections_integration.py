"""Importing app/connections_integration configures the package with the app's pool, Redis and settings; the flow store keeps a connect
under its own prefix and takes it once (GETDEL). Against a real Redis: tests/integration/test_connected_apps_store.py."""
import connected_apps
from connected_apps import host


class _FakeRedis:
    def __init__(self):
        self.calls: list[tuple] = []
        self.values: dict[str, str] = {}

    async def set(self, key, value, ex=None):
        self.calls.append(("set", key, ex))
        self.values[key] = value

    async def get(self, key):
        self.calls.append(("get", key))
        return self.values.get(key)

    async def getdel(self, key):
        self.calls.append(("getdel", key))
        return self.values.pop(key, None)


def test_importing_the_seam_configures_the_package_with_the_apps_settings():
    import importlib

    from app import connections_integration
    from app.core.config import settings

    connected_apps.unconfigure()
    importlib.reload(connections_integration)  # what the first import did, again, whatever ran before this test

    assert host.settings() is settings
    assert isinstance(host.flows(), connections_integration.RedisFlowStore)


async def test_a_flow_is_kept_under_its_prefix_for_its_ttl_and_taken_once(monkeypatch):
    from app import connections_integration

    fake = _FakeRedis()
    monkeypatch.setattr(connections_integration.redis_client, "get_client", lambda: fake)
    flows = connections_integration.RedisFlowStore()

    await flows.put("state-1", '{"app": "gmail"}', 600)

    assert await flows.take("state-1") == '{"app": "gmail"}'
    assert await flows.take("state-1") is None, "a replayed callback must find nothing"
    assert fake.calls[0] == ("set", "ca:flow:state-1", 600)
    assert all(call[0] != "get" for call in fake.calls), "a separate GET then DEL would let two callbacks both read it"


async def test_a_look_at_what_can_be_chosen_leaves_it_there(monkeypatch):
    from app import connections_integration

    fake = _FakeRedis()
    monkeypatch.setattr(connections_integration.redis_client, "get_client", lambda: fake)
    flows = connections_integration.RedisFlowStore()
    await flows.put("choice:k", "sealed", 600)

    assert [await flows.peek("choice:k"), await flows.peek("choice:k"), await flows.peek("other")] == ["sealed", "sealed", None]
