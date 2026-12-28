"""A fake for `ConnectedApps` (`app/ports/outbound/connected_apps.py`): specs, accounts and answers the test sets, and every call recorded. Like the
package, `run` acts on the account it was handed while it is in use for this caller or for the team, and refuses `account_changed` once it is not."""
from collections.abc import Sequence

from pydantic import BaseModel

from app.core.security import SecurityCtx
from app.ports.outbound.connected_apps import AccountRef, Refusal, ToolSpec


class FakeConnectedApps:
    def __init__(self, specs: Sequence[ToolSpec] = ()) -> None:
        self.specs = list(specs)
        self.accounts: dict[tuple[str, str], AccountRef | Refusal] = {}  # (principal, app) -> what account_for answers
        self.answers: dict[str, str | Refusal | Exception] = {}  # tool_id -> what run answers (an Exception is raised)
        self.calls: list[tuple[str, str, dict[str, object], AccountRef]] = []  # (principal, tool_id, args, account)
        self.call_ids: list[str] = []

    def tool_specs(self, apps: Sequence[str]) -> list[ToolSpec]:
        return [spec for spec in self.specs if spec.app in apps]

    async def account_for(self, ctx: SecurityCtx, app: str) -> AccountRef | Refusal:
        return self.accounts.get((ctx["principal"], app)) or Refusal("not_connected", app, app.title(), f"{app.title()} is not connected.")

    async def run(self, ctx: SecurityCtx, tool_id: str, args: BaseModel, *, account: AccountRef, call_id: str) -> str | Refusal:
        now = self.accounts.get((ctx["principal"], account.app))
        teams = {found.connection_id for found in self.accounts.values() if isinstance(found, AccountRef) and found.scope == "team"}
        if isinstance(now, AccountRef) and account.connection_id not in {now.connection_id, *teams}:
            return Refusal("account_changed", account.app, account.app.title(), "The account changed after this was approved, so nothing was done.")
        self.calls.append((ctx["principal"], tool_id, args.model_dump(), account))
        self.call_ids.append(call_id)
        answer = self.answers.get(tool_id, f"ran {tool_id}")
        if isinstance(answer, Exception):
            raise answer
        return answer
