"""The `ApprovalHints` adapter (`app/ports/outbound/approval_hints.py`): a short Redis list per tenant that a channel's bot reads (specs/030). The mechanics, shared with the
reader, are `app/platform/approval_hints.py`."""
from app.platform.approval_hints import push_hint
from app.platform.redis_client import get_client


class RedisApprovalHints:
    async def announce(self, tenant: str, principal: str, thread_id: str, domain: str) -> None:
        await push_hint(get_client(), tenant, principal=principal, thread_id=thread_id, domain=domain)
