"""Connecting by a pasted secret (a Telegram bot token): checked with the provider first, stored only when accepted, bounded."""
import pytest

from connected_apps import flows
from connected_apps.host import Identity
from connected_apps.providers import CHECK_SECRET, AccountInfo, SecretRefusedError
from connected_apps.providers.oauth import ProviderError
from tests import memory

LAN = Identity(tenant="t1", principal="lan", can_manage_team=False)


@pytest.fixture
def checked(monkeypatch):
    seen: list[str] = []

    async def check(secret, transport, timeout):
        seen.append(secret)
        if secret != memory.TELEGRAM_TOKEN:
            raise SecretRefusedError("Telegram did not accept this bot token.")
        return AccountInfo("bot-42", "@helper_bot", (), secret)

    monkeypatch.setitem(CHECK_SECRET, "bot", check)
    rows, _ = memory.configure(monkeypatch)
    return rows, seen


async def test_an_accepted_secret_is_checked_first_then_stored_sealed_and_in_use(checked):
    rows, seen = checked

    connection = await flows.connect_secret(LAN, "bot", "personal", f"  {memory.TELEGRAM_TOKEN}\n")

    assert seen == [memory.TELEGRAM_TOKEN], "trimmed, and checked before anything is stored"
    assert (connection.display_name, connection.in_use, connection.owner) == ("@helper_bot", True, "lan")
    (row,) = rows.rows.values()
    assert memory.TELEGRAM_TOKEN.encode() not in row["sealed_secret"]


async def test_a_refused_secret_stores_nothing_and_says_so_in_the_apps_words(checked):
    rows, _ = checked

    with pytest.raises(flows.ConnectRefusedError) as refused:
        await flows.connect_secret(LAN, "bot", "personal", "123:wrong")

    assert refused.value.status == 422 and str(refused.value) == "Telegram did not accept this bot token."
    assert rows.rows == {}


async def test_a_provider_that_does_not_answer_stores_nothing(checked, monkeypatch):
    rows, _ = checked

    async def down(secret, transport, timeout):
        raise ProviderError("telegram", "unavailable")

    monkeypatch.setitem(CHECK_SECRET, "bot", down)
    with pytest.raises(flows.ConnectRefusedError) as refused:
        await flows.connect_secret(LAN, "bot", "personal", memory.TELEGRAM_TOKEN)
    assert refused.value.status == 409 and rows.rows == {}


@pytest.mark.parametrize("secret", ["", "   ", "x" * 513])
async def test_a_secret_is_1_to_512_characters(checked, secret):
    rows, seen = checked
    with pytest.raises(flows.ConnectRefusedError) as refused:
        await flows.connect_secret(LAN, "bot", "personal", secret)
    assert refused.value.status == 422 and seen == [] and rows.rows == {}


async def test_an_oauth_app_is_not_connected_by_secret(checked):
    with pytest.raises(flows.ConnectRefusedError) as refused:
        await flows.connect_secret(LAN, "mail", "personal", memory.TELEGRAM_TOKEN)
    assert refused.value.status == 409


async def test_a_secret_app_with_no_checker_is_not_set_up(checked, monkeypatch):
    monkeypatch.delitem(CHECK_SECRET, "bot")
    with pytest.raises(flows.ConnectRefusedError) as refused:
        await flows.connect_secret(LAN, "bot", "personal", memory.TELEGRAM_TOKEN)
    assert refused.value.status == 409
