"""Fakes the Slack channel's tests share (specs/030). Nothing here touches a network, a queue or a model.

`FakeRedis` covers exactly the commands the channel's own state uses (plain keys with `ex`/`nx`, `getdel`, `ttl`, sets, and the hint list); what a passing test
proves is the channel's logic against these commands' documented behaviour, not Redis itself (testing.md).
"""
from app.adapters.inbound.channels.door import DoorRefusedError
from app.adapters.inbound.channels.oauth import SignInRefusedError


class FakeRedis:
    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.sets: dict[str, set[str]] = {}
        self.lists: dict[str, list[str]] = {}

    async def set(self, key, value, ex=None, nx=False):
        if nx and key in self.kv:
            return None
        self.kv[key] = value
        if ex is not None:
            self.ttls[key] = ex
        return True

    async def get(self, key):
        return self.kv.get(key)

    async def getdel(self, key):
        return self.kv.pop(key, None)

    async def delete(self, *keys):
        return sum(1 for key in keys if self.kv.pop(key, None) is not None)

    async def ttl(self, key):
        return self.ttls.get(key, -1) if key in self.kv else -2

    async def sadd(self, key, *members):
        self.sets.setdefault(key, set()).update(members)

    async def srem(self, key, *members):
        self.sets.get(key, set()).difference_update(members)

    async def smembers(self, key):
        return set(self.sets.get(key, set()))

    # The hint list: lpush at the head, brpop from the tail (first in, first out).
    async def brpop(self, keys, timeout=0):
        for key in keys:
            if self.lists.get(key):
                return key, self.lists[key].pop()
        return None

    def pipeline(self, transaction=True):
        return _Pipeline(self)


class _Pipeline:
    def __init__(self, redis: FakeRedis) -> None:
        self._redis = redis
        self.ops: list[tuple] = []

    def lpush(self, key, value):
        self.ops.append(("lpush", key, value))

    def ltrim(self, key, start, stop):
        self.ops.append(("ltrim", key, start, stop))

    def expire(self, key, seconds):
        self.ops.append(("expire", key, seconds))

    async def execute(self):
        for op in self.ops:
            if op[0] == "lpush":
                self._redis.lists.setdefault(op[1], []).insert(0, op[2])
            elif op[0] == "ltrim":
                self._redis.lists[op[1]] = self._redis.lists.get(op[1], [])[op[2] : op[3] + 1]
            else:
                self._redis.ttls[op[1]] = op[2]


class FakeSlack:
    """Stands in for `SlackApi`: records what the person would see. `post_fails` is Slack refusing the message."""

    def __init__(self, *, post_fails: bool = False) -> None:
        self.posts: list[dict] = []
        self.updates: list[dict] = []
        self.replies: list[dict] = []
        self.post_fails = post_fails

    async def post(self, user_id, text, blocks):
        self.posts.append({"user": user_id, "text": text, "blocks": blocks})
        return None if self.post_fails else (f"D-{user_id}", f"{len(self.posts)}.000")

    async def update(self, channel, ts, text, blocks):
        self.updates.append({"channel": channel, "ts": ts, "text": text, "blocks": blocks})
        return True

    async def respond(self, response_url, text, blocks=None):
        self.replies.append({"url": response_url, "text": text, "blocks": blocks})
        return True

    def token_of_last_post(self) -> str:
        (actions,) = [block for block in self.posts[-1]["blocks"] if block["type"] == "actions"]
        return actions["elements"][0]["value"]


class FakeDoor:
    """Stands in for `Door`. `waiting` is what `/chat/approvals` lists, `pauses` what each conversation waits for (by thread id); each `stream_resume` plays the next scripted events."""

    def __init__(self, *, waiting=(), pauses=None, resumes=(), refuse: str | None = None) -> None:
        self.waiting = list(waiting)
        self.pauses = dict(pauses or {})
        self.resume_scripts = list(resumes)
        self.resumes: list[tuple[str, bool, str | None]] = []
        self.refuse = refuse

    async def waiting_approvals(self):
        if self.refuse:
            raise DoorRefusedError(self.refuse)
        return self.waiting

    async def pending_approval(self, thread_id):
        if self.refuse:
            raise DoorRefusedError(self.refuse)
        return self.pauses.get(thread_id)

    async def stream_resume(self, thread_id, *, approved, approval_id=None):
        self.resumes.append((thread_id, approved, approval_id))
        for event in self.resume_scripts.pop(0) if self.resume_scripts else [{"type": "done"}]:
            yield event


class FakeChannel:
    """Stands in for `Channel`: Slack user `U1` is the account `p-1`, and so on, unless `accounts` says otherwise; `refusal` refuses everyone."""

    def __init__(self, door, *, accounts=None, refusal=None, links=None) -> None:
        self.door = door
        self.accounts = dict(accounts or {})
        self.refusal = refusal
        self.links = links
        self.asked: list[tuple[str, str]] = []

    async def door_for(self, user_id, domain):
        self.asked.append((user_id, domain))
        if self.refusal is not None:
            raise SignInRefusedError(self.refusal)
        return self.door, self.accounts.get(user_id, f"p-{user_id}")


class FakeLinks:
    """Stands in for `LinkStore` where only the reverse index is read."""

    def __init__(self, users_by_account=None) -> None:
        self.users_by_account = dict(users_by_account or {})

    async def users_for(self, sub):
        return list(self.users_by_account.get(sub, []))


def pause(*, approval_id="ap-1", title="Escalate ticket 2", resumable=True, tool="escalate_ticket"):
    return {
        "tool_calls": [{"name": tool, "args": {"ticket_id": 2, "reason": "crashes"}}],
        "items": [{"call_id": "c1", "tier": "outward", "title": title, "effect": "Hands the ticket to a person", "reversible": False}],
        "approval_id": approval_id,
        "resumable": resumable,
    }
