"""Team connections (specs/038 US6): who may make one, who sees it, and whose account a call uses. Changing one is tests/test_manage.py's."""
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from connected_apps import accounts, flows, http
from connected_apps.host import Identity
from connected_apps.providers import CHECK_SECRET, IDENTIFY, AccountInfo
from tests import memory

ANA = Identity(tenant="acme", principal="ana", can_manage_team=False)
ADMIN = Identity(tenant="acme", principal="admin", can_manage_team=True)
OTHER_ADMIN = Identity(tenant="acme", principal="second-admin", can_manage_team=True)
ELSEWHERE = Identity(tenant="other", principal="ana", can_manage_team=True)


@pytest.fixture
def rows(monkeypatch):
    async def identify(tokens, transport, timeout):
        return AccountInfo("support", "support@example.com", ("mail.read", "mail.send"), tokens["refresh_token"], tokens["access_token"], datetime.now(UTC))

    async def check(secret, transport, timeout):
        return AccountInfo("bot-1", "@helper_bot", (), secret)

    monkeypatch.setitem(IDENTIFY, "mail", identify)
    monkeypatch.setitem(CHECK_SECRET, "bot", check)
    answer = {"access_token": "a", "refresh_token": "r"}
    return memory.configure(monkeypatch, transport=httpx.MockTransport(lambda request: httpx.Response(200, json=answer)))[0]


async def connect_for_the_team(identity):
    started = await flows.start_connect(identity, "mail", "team", "/#/apps/mail")
    state = parse_qs(urlsplit(started.authorize_url).query)["state"][0]
    return await flows.complete_connect({"state": state, "code": "c"}, started.cookie)


async def test_only_who_may_manage_the_team_connects_for_it_by_either_method(rows):
    for attempt in (flows.start_connect(ANA, "mail", "team", "/#/apps"), flows.connect_secret(ANA, "bot", "team", "a-token")):
        with pytest.raises(flows.ConnectRefusedError) as refused:
            await attempt
        assert refused.value.status == 403
    assert rows.rows == {}

    assert (await connect_for_the_team(ADMIN)).error is None
    assert (await flows.connect_secret(ADMIN, "bot", "team", "a-token")).owner is None


async def test_a_team_only_app_refuses_a_personal_account_even_an_administrators(rows):
    with pytest.raises(flows.ConnectRefusedError) as refused:
        await flows.start_connect(ADMIN, "teamonly", "personal", "/#/apps")
    assert refused.value.status == 409


async def test_every_member_sees_the_teams_account_and_nobody_elsewhere_does(rows):
    await connect_for_the_team(ADMIN)

    for identity in (ANA, ADMIN):
        page = await http.app_detail(identity, "mail")
        assert [a.name for a in page.team] == ["support@example.com"] and page.yours == () and page.can_manage_team == identity.can_manage_team
    assert (await http.app_detail(ELSEWHERE, "mail")).team == ()


async def test_a_second_administrator_connecting_the_same_account_is_the_same_row(rows):
    await connect_for_the_team(ADMIN)
    await connect_for_the_team(OTHER_ADMIN)

    (row,) = rows.rows.values()
    assert row["created_by"] == "admin" and [(e["kind"], e["actor"]) for e in rows.events] == [("connected", "admin"), ("reconnected", "second-admin")]


async def test_a_teammate_without_their_own_account_acts_through_the_teams_and_one_with_it_through_theirs(rows):
    team = await memory.connect(rows, scope="team", account="support@example.com")
    assert (await accounts.choose(ANA, memory.MAIL)).id == team.id

    hers = await memory.connect(rows)

    assert (await accounts.choose(ANA, memory.MAIL)).id == hers.id
    assert (await accounts.choose(ADMIN, memory.MAIL)).id == team.id
