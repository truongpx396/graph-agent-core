"""Managing a connected account (specs/038 US5): rename, choose, reconnect, disconnect. Each changes one row of the caller's own, and an account that
is not theirs to change is answered like one that does not exist."""
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from connected_apps import flows, manage
from connected_apps.host import Identity
from connected_apps.providers import IDENTIFY, AccountInfo
from connected_apps.vault import Vault
from tests import memory

ANA = Identity(tenant="acme", principal="ana", can_manage_team=False)
BEN = Identity(tenant="acme", principal="ben", can_manage_team=False)
ADMIN = Identity(tenant="acme", principal="admin", can_manage_team=True)
ELSEWHERE = Identity(tenant="other", principal="ana", can_manage_team=True)
PIPELINE = Identity(tenant="acme", principal="ana", can_manage_team=False, system_run=True)


class Google:
    def __init__(self):
        self.revoked: list[str] = []
        self.answer: httpx.Response | Exception = httpx.Response(200)
        self.account = "ana@example.com"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode())
        if request.url.path == "/revoke":
            self.revoked.append(form["token"][0])
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer
        return httpx.Response(200, json={"access_token": "new-access", "refresh_token": "new-refresh"})


@pytest.fixture
def google():
    return Google()


@pytest.fixture
def rows(monkeypatch, google):
    async def identify(tokens, transport, timeout):
        return AccountInfo(google.account, google.account, ("mail.read", "mail.send"), tokens["refresh_token"], tokens["access_token"])

    monkeypatch.setitem(IDENTIFY, "mail", identify)
    monkeypatch.setitem(IDENTIFY, "teamonly", identify)
    return memory.configure(monkeypatch, transport=httpx.MockTransport(google))[0]


def kinds(rows):
    return [(event["kind"], event["connection_id"]) for event in rows.events]


# --- whose account it is ---

@pytest.mark.parametrize("identity", [BEN, ADMIN, ELSEWHERE, PIPELINE], ids=["a teammate", "an administrator", "another tenant", "a system run"])
async def test_somebody_elses_account_does_not_exist_for_any_of_them(rows, google, identity):
    hers = await memory.connect(rows)
    before = dict(rows.rows[hers.id])

    for act in (manage.change(identity, hers.id, label="Mine"), manage.change(identity, hers.id, choose=True), manage.disconnect(identity, hers.id),
                flows.start_reconnect(identity, hers.id, "/#/apps/mail")):
        with pytest.raises(manage.AccountNotFoundError):
            await act

    assert rows.rows[hers.id] == before and rows.events == [] and google.revoked == []


async def test_the_teams_account_is_changed_only_by_who_may_manage_it(rows, google):
    team = await memory.connect(rows, scope="team")

    with pytest.raises(manage.AccountNotFoundError):
        await manage.disconnect(ANA, team.id)
    assert (await manage.change(ADMIN, team.id, label="Support")).name == "Support"
    assert (await manage.disconnect(ADMIN, team.id)).revoked_at_provider is True
    assert rows.rows == {} and rows.events[-1]["owner"] is None and rows.events[-1]["actor"] == "admin"


@pytest.mark.parametrize("connection_id", ["", "not-a-uuid", "00000000-0000-0000-0000-000000000000"])
async def test_an_id_that_names_nothing(rows, connection_id):
    with pytest.raises(manage.AccountNotFoundError):
        await manage.disconnect(ANA, connection_id)


# --- rename and choose ---

async def test_a_rename_is_trimmed_recorded_and_can_be_taken_back(rows):
    account = await memory.connect(rows)

    assert (await manage.change(ANA, account.id, label="  Work   mail ")).name == "Work mail"
    assert (await manage.change(ANA, account.id, label=None)).name == "ana@example.com"
    assert kinds(rows) == [("renamed", account.id)] * 2


async def test_choosing_moves_the_flag_and_only_within_the_app_and_the_owner(rows):
    first = await memory.connect(rows, account="one@example.com")
    second = await memory.connect(rows, account="two@example.com", in_use=False)
    team = await memory.connect(rows, account="team@example.com", scope="team")
    bens = await memory.connect(rows, owner="ben")

    assert (await manage.change(ANA, second.id, choose=True)).in_use

    in_use = {row["id"] for row in rows.rows.values() if row["in_use"]}
    assert in_use == {second.id, team.id, bens.id} and not rows.rows[first.id]["in_use"]
    await manage.change(ANA, second.id, choose=True)
    assert kinds(rows) == [("chosen", second.id)], "choosing the one in use already is not an event"


# --- disconnect ---

async def test_disconnecting_withdraws_the_access_then_forgets_the_credentials(rows, google):
    account = await memory.connect(rows)

    done = await manage.disconnect(ANA, account.id)

    assert done == manage.Disconnected(True) and google.revoked == [memory.GOOGLE_REFRESH]
    assert rows.rows == {} and kinds(rows) == [("disconnected", account.id)]


@pytest.mark.parametrize("answer", [httpx.Response(503), httpx.Response(400, json={"error": "invalid_request"}), httpx.ConnectError("down")])
async def test_the_credentials_go_even_when_the_provider_does_not_confirm(rows, google, answer):
    account = await memory.connect(rows)
    google.answer = answer

    assert (await manage.disconnect(ANA, account.id)).revoked_at_provider is False

    assert rows.rows == {} and kinds(rows) == [("disconnected", account.id), ("revoke_failed", account.id)]


async def test_access_the_person_took_back_at_the_provider_first_is_withdrawn(rows, google):
    account = await memory.connect(rows)
    google.answer = httpx.Response(400, json={"error": "invalid_token"})

    assert (await manage.disconnect(ANA, account.id)).revoked_at_provider is True


async def test_a_credential_no_key_opens_is_still_removed(rows, google):
    account = await memory.connect(rows)
    rows.rows[account.id]["sealed_secret"] = b"sealed under a key that is gone"

    assert (await manage.disconnect(ANA, account.id)).revoked_at_provider is False
    assert rows.rows == {} and google.revoked == []


@pytest.mark.parametrize("other", [{"app": "teamonly"}, {"scope": "team"}, {"owner": "ben"}], ids=["another app", "the team's", "a teammate's"])
async def test_a_google_account_something_here_still_uses_keeps_its_access(rows, google, other):
    """Google withdraws everything a person granted at once, so revoking for Gmail would also cut off their Calendar."""
    account = await memory.connect(rows)
    kept = await memory.connect(rows, **other)

    assert await manage.disconnect(ANA, account.id) == manage.Disconnected(None, still_used=True)
    assert google.revoked == [] and list(rows.rows) == [kept.id]


@pytest.mark.parametrize("other", [{"account": "two@example.com"}, {"tenant": "other"}, {"app": "bot"}], ids=["another account", "another tenant", "another provider"])
async def test_what_is_not_the_same_sign_in_does_not_keep_the_access(rows, google, other):
    account = await memory.connect(rows)
    await memory.connect(rows, **other)

    assert (await manage.disconnect(ANA, account.id)).revoked_at_provider is True


async def test_a_pasted_secret_is_forgotten_and_nobody_is_asked(rows, google):
    bot = await memory.connect(rows, app="bot", access=None, expires_in=None)

    assert await manage.disconnect(ANA, bot.id) == manage.Disconnected(None)
    assert rows.rows == {} and google.revoked == []


async def test_the_next_account_is_used_when_the_one_in_use_goes(rows):
    """Otherwise the agent says the app is not connected, or acts through the team's account, while the page lists one of the person's own."""
    gone = await memory.connect(rows, account="one@example.com")
    left = await memory.connect(rows, account="two@example.com", in_use=False)
    team = await memory.connect(rows, account="team@example.com", scope="team", in_use=False)

    await manage.disconnect(ANA, gone.id)

    assert rows.rows[left.id]["in_use"] and not rows.rows[team.id]["in_use"]
    assert kinds(rows) == [("disconnected", gone.id), ("chosen", left.id)]


async def test_an_app_the_deployment_stopped_offering_can_still_be_disconnected(monkeypatch, google):
    rows = memory.configure(monkeypatch, transport=httpx.MockTransport(google), connected_apps_enabled="bot")[0]
    account = await memory.connect(rows)

    assert (await manage.disconnect(ANA, account.id)).revoked_at_provider is True


# --- reconnect ---

async def back(started):
    state = parse_qs(urlsplit(started.authorize_url).query)["state"][0]
    return await flows.complete_connect({"state": state, "code": "c"}, started.cookie)


async def test_reconnecting_gives_the_same_row_new_credentials_and_keeps_its_name(rows, google):
    account = await memory.connect(rows)
    rows.rows[account.id].update(status="needs_reconnect", label="Work")

    started = await flows.start_reconnect(ANA, account.id, "/#/apps/mail")
    assert parse_qs(urlsplit(started.authorize_url).query)["login_hint"] == ["ana@example.com"]
    done = await back(started)

    (row,) = rows.rows.values()
    assert done.error is None and (row["id"], row["status"], row["label"]) == (account.id, "active", "Work")
    assert Vault.from_settings(memory.host.settings()).open(row["sealed_secret"])[0] == "new-refresh"
    assert kinds(rows) == [("reconnected", account.id)]


async def test_reconnecting_as_somebody_else_changes_nothing(rows, google):
    account = await memory.connect(rows)
    before = dict(rows.rows[account.id])
    google.account = "wrong@example.com"

    done = await back(await flows.start_reconnect(ANA, account.id, "/#/apps/mail"))

    assert done.error == "other_account" and rows.rows == {account.id: before} and rows.events == []


async def test_an_account_disconnected_while_signing_in_does_not_come_back(rows):
    account = await memory.connect(rows)
    started = await flows.start_reconnect(ANA, account.id, "/#/apps/mail")
    await manage.disconnect(ANA, account.id)

    assert (await back(started)).error == "expired" and rows.rows == {}


async def test_an_administrator_reconnects_the_teams_account(rows):
    team = await memory.connect(rows, scope="team")

    assert (await back(await flows.start_reconnect(ADMIN, team.id, "/#/apps/mail"))).error is None
    assert list(rows.rows) == [team.id]


async def test_a_pasted_secret_has_no_sign_in_to_repeat(rows):
    bot = await memory.connect(rows, app="bot")

    with pytest.raises(flows.ConnectRefusedError) as refused:
        await flows.start_reconnect(ANA, bot.id, "/#/apps/bot")
    assert refused.value.status == 409
