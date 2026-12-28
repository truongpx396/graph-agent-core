"""Which account a call uses (research.md R4): chosen by code from what is stored, never by the model."""
import pytest

from connected_apps import accounts
from connected_apps.host import Identity
from connected_apps.refusals import Refused

from .memory import MAIL, configure, connect

ANA = Identity(tenant="acme", principal="ana", can_manage_team=False)
SYSTEM = Identity(tenant="acme", principal="pipeline", can_manage_team=False, system_run=True)


@pytest.fixture
def memory(monkeypatch):
    return configure(monkeypatch)[0]


async def test_my_own_account_in_use_comes_before_the_teams(memory):
    mine = await connect(memory, account="ana@example.com")
    await connect(memory, scope="team", account="team@example.com")

    assert (await accounts.choose(ANA, MAIL)).id == mine.id


async def test_the_teams_account_is_used_when_i_have_none_in_use(memory):
    await connect(memory, account="old@example.com", in_use=False)
    team = await connect(memory, scope="team", account="team@example.com")

    assert (await accounts.choose(ANA, MAIL)).id == team.id


async def test_no_account_in_use_is_not_connected(memory):
    await connect(memory, in_use=False)
    await connect(memory, owner="bo", account="bo@example.com")  # someone else's is never mine

    chosen = await accounts.choose(ANA, MAIL)

    assert isinstance(chosen, Refused) and chosen.kind == "not_connected" and chosen.app_name == "Mail"


async def test_another_tenants_team_account_is_never_chosen(memory):
    await connect(memory, scope="team", tenant="other")

    assert (await accounts.choose(ANA, MAIL)).kind == "not_connected"


async def test_a_system_run_sees_the_teams_accounts_only(memory):
    await connect(memory, owner="pipeline", account="pipeline@example.com")
    team = await connect(memory, scope="team", account="team@example.com")

    assert (await accounts.choose(SYSTEM, MAIL)).id == team.id


async def test_my_account_needing_reconnect_says_so_rather_than_falling_back_to_the_teams(memory):
    mine = await connect(memory)
    await connect(memory, scope="team", account="team@example.com")
    memory.rows[mine.id]["status"] = "needs_reconnect"

    chosen = await accounts.choose(ANA, MAIL)

    assert isinstance(chosen, Refused) and chosen.kind == "needs_reconnect"
