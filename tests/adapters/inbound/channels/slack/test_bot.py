"""The Slack channel's flow (app/adapters/inbound/channels/slack/bot.py, specs/030). Constitution Principle II is non-negotiable, so each rule that makes a button an approval is a test here,
as Telegram's are (telegram/test_bot.py): only a click by the person it was shown to, on a live record, and the first, ever reaches the API, and nothing else ever resumes a conversation."""
import pytest

from app.adapters.inbound.channels.oauth import SignInRefusedError
from app.adapters.inbound.channels.slack import bot as slack_bot
from app.adapters.inbound.channels.slack.approvals import ApprovalStore
from app.adapters.inbound.channels.slack.bot import Bot
from app.core import metrics
from app.core.config import settings
from tests.adapters.inbound.channels.slack.fakes import (
    FakeChannel,
    FakeDoor,
    FakeLinks,
    FakeRedis,
    FakeSlack,
    pause,
)
from tests.conftest import metric_value as _count

URL = "https://hooks.slack.com/actions/T1/1/abc"


class Flow:
    """What a bot needs, built once per test."""

    def __init__(self, *, door=None, accounts=None, refusal=None, post_fails=False, links=None, ttl=900):
        self.redis = FakeRedis()
        self.slack = FakeSlack(post_fails=post_fails)
        self.door = door or FakeDoor(pauses={"t-1": pause()})
        self.channel = FakeChannel(self.door, accounts=accounts, refusal=refusal)
        self.channel.links = links
        self.approvals = ApprovalStore(self.redis, ttl_seconds=ttl)  # type: ignore[arg-type]
        self.linker = FakeLinker()
        self.bot = Bot(self.slack, self.channel, self.approvals, self.linker)  # type: ignore[arg-type]

    async def ask(self, user="U1", thread="t-1", domain="support"):
        """The approval message for this pause, as the person sees it: the token of its buttons."""
        assert await self.bot.announce(user, thread, domain) == "shown"
        return self.slack.token_of_last_post()

    def click(self, token, *, user="U1", action="approve"):
        return {
            "type": "block_actions",
            "user": {"id": user},
            "response_url": URL,
            "container": {"channel_id": "D-U1", "message_ts": "1.000"},
            "message": {"blocks": [{"type": "section", "text": {"type": "mrkdwn", "text": "what it said"}}]},
            "actions": [{"action_id": action, "value": token}],
        }

    def resumed(self):
        return self.door.resumes


class FakeLinker:
    def __init__(self):
        self.logins = []
        self.unlinks = []
        self.linked = True

    async def login(self, user_id, name):
        self.logins.append((user_id, name))
        return "https://auth.example.com/login?state=s"

    async def unlink(self, user_id):
        self.unlinks.append(user_id)
        return self.linked


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(settings, "slack_link_state_ttl_seconds", 600)
    monkeypatch.setattr(settings, "agent_domain", "ecorp")


class TestShowingAnApproval:
    async def test_a_waiting_conversation_arrives_as_a_message_with_two_buttons_in_the_servers_words(self):
        flow = Flow()

        token = await flow.ask()

        (post,) = flow.slack.posts
        assert post["user"] == "U1" and token
        text = post["blocks"][0]["text"]["text"]
        assert "This needs your approval before it runs" in text and "Escalate ticket 2" in text and "cannot be undone" in text
        assert "ticket_id=2" in text, "the person sees what the call would be given, not only its title"
        assert flow.resumed() == [], "showing an approval never answers one"

    async def test_the_arguments_of_a_call_are_shown_to_slack_as_text_not_as_markup(self):
        door = FakeDoor(pauses={"t-1": {**pause(), "tool_calls": [{"name": "send", "args": {"to": "<!channel>"}}], "items": [{"call_id": "c", "tier": "outward", "title": "Send", "effect": "x", "reversible": False}]}})
        flow = Flow(door=door)

        await flow.ask()

        assert "<!channel>" not in flow.slack.posts[0]["blocks"][0]["text"]["text"]

    async def test_the_same_pause_is_one_message_however_often_it_is_announced(self):
        flow = Flow()
        await flow.ask()

        assert await flow.bot.announce("U1", "t-1", "support") == "already"
        assert len(flow.slack.posts) == 1

    async def test_a_conversation_that_waits_for_nothing_or_that_this_build_cannot_resume_is_not_shown(self):
        flow = Flow(door=FakeDoor(pauses={"t-2": pause(resumable=False)}))

        assert await flow.bot.announce("U1", "t-none", "support") == "gone"
        assert await flow.bot.announce("U1", "t-2", "support") == "gone"
        assert flow.slack.posts == []

    async def test_a_message_slack_refused_leaves_no_buttons_to_click_and_the_pause_alone(self):
        """Not cancelled: the pause is not Slack's, it began in the chat and can still be answered there."""
        flow = Flow(post_fails=True)
        refused = _count(metrics.channel_slack_approval_total, outcome="not_shown")

        assert await flow.bot.announce("U1", "t-1", "support") == "failed"
        assert _count(metrics.channel_slack_approval_total, outcome="not_shown") == refused + 1
        flow.slack.post_fails = False
        assert await flow.bot.announce("U1", "t-1", "support") == "shown", "the pause may be announced again"
        assert flow.resumed() == []

    async def test_a_person_who_cannot_be_signed_in_is_not_shown_anything(self):
        flow = Flow(refusal="not_linked")

        assert await flow.bot.announce("U1", "t-1", "support") == "failed"
        assert flow.slack.posts == []


class TestOnlyTheOwnersClickDecides:
    async def test_an_approve_click_resumes_the_conversation_as_the_account_with_the_pause_that_was_shown(self):
        flow = Flow()
        token = await flow.ask()

        await flow.bot.on_interaction(flow.click(token))

        assert flow.resumed() == [("t-1", True, "ap-1")]
        assert ("U1", "support") in flow.channel.asked
        assert "Approved" in flow.slack.updates[-1]["text"] and flow.slack.updates[-1]["blocks"], "the message says what became of it"
        assert not any(el["type"] == "button" for block in flow.slack.updates[-1]["blocks"] if block["type"] == "actions" for el in block["elements"]), "and the buttons are gone"

    async def test_a_reject_click_says_no(self):
        flow = Flow()
        token = await flow.ask()

        await flow.bot.on_interaction(flow.click(token, action="reject"))

        assert flow.resumed() == [("t-1", False, "ap-1")]
        assert "Rejected" in flow.slack.updates[-1]["text"]

    async def test_a_click_by_anyone_else_does_nothing(self):
        """A direct message can be forwarded, and a forwarded one is not a private one."""
        flow = Flow()
        token = await flow.ask()
        before = _count(metrics.channel_slack_approval_total, outcome="not_owner")

        await flow.bot.on_interaction(flow.click(token, user="U2"))

        assert flow.resumed() == []
        assert flow.slack.replies[-1]["text"] == "This approval is not yours to give."
        assert _count(metrics.channel_slack_approval_total, outcome="not_owner") == before + 1
        await flow.bot.on_interaction(flow.click(token))
        assert flow.resumed() == [("t-1", True, "ap-1")], "the approval stands for its owner"

    async def test_a_second_click_or_a_redelivered_request_is_not_a_second_resume(self):
        flow = Flow()
        token = await flow.ask()

        await flow.bot.on_interaction(flow.click(token))
        await flow.bot.on_interaction(flow.click(token))

        assert flow.resumed() == [("t-1", True, "ap-1")]

    async def test_a_click_while_the_first_is_still_running_is_told_it_is_being_handled(self):
        flow = Flow()
        token = await flow.ask()
        await flow.approvals.claim(token)
        before = _count(metrics.channel_slack_approval_total, outcome="duplicate")

        await flow.bot.on_interaction(flow.click(token))

        assert flow.resumed() == []
        assert flow.slack.replies[-1]["text"] == "Already being handled."
        assert _count(metrics.channel_slack_approval_total, outcome="duplicate") == before + 1

    async def test_a_click_after_the_record_expired_only_says_so_and_changes_nothing(self):
        flow = Flow()
        token = await flow.ask()
        del flow.redis.kv[f"slack:approval:{token}"]  # what Redis does at the end of the TTL
        before = _count(metrics.channel_slack_approval_total, outcome="expired")

        await flow.bot.on_interaction(flow.click(token))

        assert flow.resumed() == [], "expiry never acts: it does not approve and it does not cancel"
        assert flow.slack.replies[-1]["text"] == "This approval expired or was already handled."
        assert "No longer pending" in flow.slack.updates[-1]["blocks"][0]["text"]["text"] and "what it said" in flow.slack.updates[-1]["blocks"][0]["text"]["text"]
        assert _count(metrics.channel_slack_approval_total, outcome="expired") == before + 1

    @pytest.mark.parametrize(
        "payload",
        [
            {"type": "view_submission"},
            {"type": "block_actions", "user": {"id": "U1"}, "actions": []},
            {"type": "block_actions", "user": {"id": "U1"}, "actions": [{"action_id": "open_link"}]},
            {"type": "block_actions", "user": {"id": "U1"}, "actions": [{"action_id": "approve"}], "response_url": URL},
            {"type": "block_actions", "actions": [{"action_id": "approve", "value": "tok"}], "response_url": URL},
            {"type": "block_actions", "user": {"id": "U1"}, "actions": [{"action_id": "approve", "value": "no-such-token"}], "response_url": URL},
        ],
        ids=["not a click", "no action", "the sign-in link", "no token", "no user", "a token nobody made"],
    )
    async def test_anything_that_is_not_a_click_on_a_live_approval_resumes_nothing(self, payload):
        flow = Flow()
        await flow.ask()

        await flow.bot.on_interaction(payload)

        assert flow.resumed() == []

    async def test_a_click_after_the_person_linked_another_account_decides_nothing(self):
        """The pause was asked of the account linked when it was shown: a different account signed in now is not its owner."""
        flow = Flow(accounts={"U1": "p-1"})
        token = await flow.ask()
        flow.channel.accounts["U1"] = "p-another"

        await flow.bot.on_interaction(flow.click(token))

        assert flow.resumed() == []
        assert "earlier" in flow.slack.replies[-1]["text"]
        assert any(el["type"] == "button" for block in flow.slack.updates[-1]["blocks"] if block["type"] == "actions" for el in block["elements"]), "the buttons are back"


class TestADecisionTheDoorRefused:
    async def test_the_buttons_come_back_the_claim_is_released_and_a_second_click_can_decide(self):
        door = FakeDoor(pauses={"t-1": pause()}, resumes=[[{"type": "error", "content": "You are sending too much. Try again in 3 seconds."}], [{"type": "done"}]])
        flow = Flow(door=door)
        token = await flow.ask()
        before = _count(metrics.channel_slack_approval_total, outcome="resume_failed")

        await flow.bot.on_interaction(flow.click(token))

        assert "click again" in flow.slack.replies[-1]["text"] and "too much" in flow.slack.replies[-1]["text"]
        assert any(el["type"] == "button" for block in flow.slack.updates[-1]["blocks"] if block["type"] == "actions" for el in block["elements"])
        assert _count(metrics.channel_slack_approval_total, outcome="resume_failed") == before + 1

        await flow.bot.on_interaction(flow.click(token))

        assert len(flow.resumed()) == 2 and "Approved" in flow.slack.updates[-1]["text"]

    async def test_a_person_the_door_cannot_sign_in_is_told_and_nothing_is_sent(self):
        flow = Flow()
        token = await flow.ask()
        flow.channel.refusal = "not_linked"

        await flow.bot.on_interaction(flow.click(token))

        assert flow.resumed() == []
        assert "/agent login" in flow.slack.replies[-1]["text"]


class TestADecisionTheApiAnswered:
    async def test_a_pause_only_somebody_else_may_answer_says_whose_it_is_and_does_not_offer_to_retry(self):
        """specs/038 US7. It was reported as "Approved, but the agent reported a problem", which is the one thing that did not happen."""
        refused = {"type": "error", "content": "Only the owner of lan@example.com can approve or reject this.", "code": "approval_owner_only"}
        flow = Flow(door=FakeDoor(pauses={"t-1": pause()}, resumes=[[refused]]))
        token = await flow.ask()
        approved = _count(metrics.channel_slack_approval_total, outcome="approved")

        await flow.bot.on_interaction(flow.click(token))

        shown = str(flow.slack.updates[-1])
        assert "Only the owner of lan@example.com" in shown and "Approved" not in shown and "actions" not in shown
        assert _count(metrics.channel_slack_approval_total, outcome="approved") == approved

    async def test_a_pause_that_was_answered_elsewhere_runs_nothing_and_says_so(self):
        """Answered in the chat first, or replaced by a later pause: the API refuses it by its id, and that is the end of it."""
        door = FakeDoor(pauses={"t-1": pause()}, resumes=[[{"type": "error", "content": "That approval was already answered.", "code": "approval_superseded"}]])
        flow = Flow(door=door)
        token = await flow.ask()
        before = _count(metrics.channel_slack_approval_total, outcome="superseded")

        await flow.bot.on_interaction(flow.click(token))

        assert "already answered or replaced" in flow.slack.updates[-1]["text"]
        assert _count(metrics.channel_slack_approval_total, outcome="superseded") == before + 1
        await flow.bot.on_interaction(flow.click(token))
        assert len(flow.resumed()) == 1, "and it is not tried again"

    async def test_what_the_agent_says_afterwards_is_shown_briefly_and_never_as_markup(self):
        door = FakeDoor(pauses={"t-1": pause()}, resumes=[[{"type": "token", "content": "Done. <!channel> "}, {"type": "token", "content": "x" * 900}, {"type": "done"}]])
        flow = Flow(door=door)
        token = await flow.ask()

        await flow.bot.on_interaction(flow.click(token))

        shown = flow.slack.updates[-1]["blocks"][0]["text"]["text"]
        assert "The agent says: Done." in shown and "&lt;!channel&gt;" in shown and "<!channel>" not in shown
        assert len(shown) < 1500

    async def test_an_error_after_the_decision_is_reported_and_the_decision_stands(self):
        door = FakeDoor(pauses={"t-1": pause()}, resumes=[[{"type": "error", "content": "The tool failed.", "code": "tool_error"}]])
        flow = Flow(door=door)
        token = await flow.ask()

        await flow.bot.on_interaction(flow.click(token))

        assert "reported a problem: The tool failed." in flow.slack.updates[-1]["text"]
        assert len(flow.resumed()) == 1

    async def test_an_agent_that_goes_on_to_another_pause_sends_that_one_too(self):
        door = FakeDoor(pauses={"t-1": pause()}, resumes=[[{"type": "approval_required", "tool_calls": [], "approval_id": "ap-2"}]])
        flow = Flow(door=door)
        token = await flow.ask()
        door.pauses["t-1"] = pause(approval_id="ap-2", title="Send the email")

        await flow.bot.on_interaction(flow.click(token))

        assert "another approval" in flow.slack.updates[-1]["text"]
        assert len(flow.slack.posts) == 2 and "Send the email" in flow.slack.posts[1]["blocks"][0]["text"]["text"]
        assert flow.resumed() == [("t-1", True, "ap-1")], "the second pause waits for its own click"


class TestOurOwnFailures:
    async def test_a_failure_before_the_api_had_the_decision_puts_the_buttons_back_and_is_raised_for_the_listener_to_count(self):
        flow = Flow()
        token = await flow.ask()

        async def broken(user_id, domain):
            raise RuntimeError("redis away")

        flow.channel.door_for = broken

        with pytest.raises(RuntimeError):
            await flow.bot.on_interaction(flow.click(token))

        assert flow.resumed() == []
        assert "click again" in flow.slack.replies[-1]["text"]
        assert any(el["type"] == "button" for block in flow.slack.updates[-1]["blocks"] if block["type"] == "actions" for el in block["elements"])
        assert await flow.approvals.claim(token) is True, "the claim was given back"

    async def test_a_failure_after_the_api_had_the_decision_says_to_check_the_chat_and_does_not_invite_a_second_click(self):
        flow = Flow()
        token = await flow.ask()

        async def broken(pending):
            raise RuntimeError("redis away")

        flow.approvals.finish = broken

        with pytest.raises(RuntimeError):
            await flow.bot.on_interaction(flow.click(token))

        assert flow.resumed() == [("t-1", True, "ap-1")]
        assert "Check the chat" in flow.slack.replies[-1]["text"]
        await flow.bot.on_interaction(flow.click(token))
        assert len(flow.resumed()) == 1, "the claim stays: nothing decides twice"

    async def test_a_command_that_fails_is_answered_with_an_apology_and_raised_for_the_listener_to_count(self):
        flow = Flow()

        async def broken(user_id, name):
            raise RuntimeError("redis away")

        flow.linker.login = broken

        with pytest.raises(RuntimeError):
            await flow.bot.on_command({"user_id": "U1", "response_url": URL, "text": "login"})

        assert flow.slack.replies[-1]["text"] == "Something went wrong on my side. Try again shortly."


class TestTheCommand:
    def form(self, text="", user="U1"):
        return {"user_id": user, "response_url": URL, "text": text, "user_name": "ann"}

    async def test_approvals_sends_every_waiting_conversation_as_a_message_and_answers_none(self):
        door = FakeDoor(
            waiting=[{"thread_id": "t-1", "domain": "support"}, {"thread_id": "t-2", "domain": "sales"}],
            pauses={"t-1": pause(), "t-2": pause(approval_id="ap-9", title="Hand off the lead")},
        )
        flow = Flow(door=door)

        await flow.bot.on_command(self.form("approvals"))

        assert len(flow.slack.posts) == 2
        assert flow.slack.replies[-1]["text"].startswith("2 approvals sent")
        assert flow.resumed() == [], "asking what waits is not answering it"
        assert {domain for _, domain in flow.channel.asked} >= {"ecorp", "support", "sales"}

    async def test_no_words_means_approvals(self):
        flow = Flow(door=FakeDoor(waiting=[]))

        await flow.bot.on_command(self.form(""))

        assert flow.slack.replies[-1]["text"] == "Nothing is waiting for your approval."

    async def test_it_posts_at_most_a_few_and_says_how_many_more_wait(self):
        threads = {f"t-{i}": pause(approval_id=f"ap-{i}") for i in range(8)}
        door = FakeDoor(waiting=[{"thread_id": t, "domain": "support"} for t in threads], pauses=threads)
        flow = Flow(door=door)

        await flow.bot.on_command(self.form("approvals"))

        assert len(flow.slack.posts) == slack_bot._MAX_SHOWN
        assert f"{8 - slack_bot._MAX_SHOWN} more are waiting" in flow.slack.replies[-1]["text"]

    async def test_a_second_ask_does_not_repeat_what_is_already_in_the_direct_messages(self):
        door = FakeDoor(waiting=[{"thread_id": "t-1", "domain": "support"}], pauses={"t-1": pause()})
        flow = Flow(door=door)
        await flow.bot.on_command(self.form("approvals"))

        await flow.bot.on_command(self.form("approvals"))

        assert len(flow.slack.posts) == 1 and "already in your direct messages" in flow.slack.replies[-1]["text"]

    async def test_a_person_who_is_not_linked_is_told_how(self):
        flow = Flow(refusal="not_linked")

        await flow.bot.on_command(self.form("approvals"))

        assert flow.slack.replies[-1]["text"] == slack_bot.refusal_words("not_linked") and "/agent login" in flow.slack.replies[-1]["text"]
        assert flow.slack.posts == []

    async def test_an_api_that_cannot_be_reached_is_told_in_words(self):
        flow = Flow(door=FakeDoor(refuse="The front door is unreachable. Try again shortly."))

        await flow.bot.on_command(self.form("approvals"))

        assert flow.slack.replies[-1]["text"] == "The front door is unreachable. Try again shortly."

    async def test_login_shows_the_sign_in_button_to_the_person_alone(self):
        flow = Flow()

        await flow.bot.on_command(self.form("login"))

        assert flow.linker.logins == [("U1", "ann")]
        (reply,) = flow.slack.replies
        assert reply["url"] == URL, "an ephemeral reply through the request's own address: nobody else sees the one-time link"
        assert any(el.get("url") == "https://auth.example.com/login?state=s" for block in reply["blocks"] if block["type"] == "actions" for el in block["elements"])

    async def test_logout_disconnects_and_says_whether_there_was_anything_to_disconnect(self):
        flow = Flow()

        await flow.bot.on_command(self.form("logout"))
        flow.linker.linked = False
        await flow.bot.on_command(self.form("logout"))

        assert flow.linker.unlinks == ["U1", "U1"]
        assert [reply["text"] for reply in flow.slack.replies] == ["Disconnected.", "No account was connected."]

    async def test_anything_else_is_help(self):
        flow = Flow()

        await flow.bot.on_command(self.form("frobnicate"))

        assert "/agent approvals" in flow.slack.replies[-1]["text"] and "/agent login" in flow.slack.replies[-1]["text"]
        assert flow.resumed() == []


class TestWhenAWorkerSaysAPauseExists:
    HINT = {"principal": "p-1", "thread_id": "t-1", "domain": "support"}

    async def test_every_slack_user_who_linked_the_account_is_shown_the_pause(self):
        flow = Flow(accounts={"U1": "p-1", "U2": "p-1"})
        flow.channel.links = FakeLinks({"p-1": ["U1", "U2"]})
        shown = _count(metrics.channel_slack_hint_total, outcome="shown")

        await flow.bot.on_hint(self.HINT)

        assert sorted(post["user"] for post in flow.slack.posts) == ["U1", "U2"]
        assert _count(metrics.channel_slack_hint_total, outcome="shown") == shown + 2
        assert flow.resumed() == []

    async def test_an_account_nobody_linked_is_counted_and_nothing_is_sent(self):
        flow = Flow()
        flow.channel.links = FakeLinks()
        before = _count(metrics.channel_slack_hint_total, outcome="not_linked")

        await flow.bot.on_hint(self.HINT)

        assert flow.slack.posts == [] and _count(metrics.channel_slack_hint_total, outcome="not_linked") == before + 1

    async def test_a_user_who_has_since_linked_another_account_is_not_shown_this_ones_pause(self):
        """The reverse index can name a Slack user who relinked: what is asked of an account is asked only of whoever is linked to it now."""
        flow = Flow(accounts={"U1": "p-another"})
        flow.channel.links = FakeLinks({"p-1": ["U1"]})

        await flow.bot.on_hint(self.HINT)

        assert flow.slack.posts == []

    async def test_a_pause_answered_before_the_bot_looked_is_counted_not_shown(self):
        flow = Flow(door=FakeDoor(pauses={}), accounts={"U1": "p-1"})
        flow.channel.links = FakeLinks({"p-1": ["U1"]})
        before = _count(metrics.channel_slack_hint_total, outcome="nothing_waiting")

        await flow.bot.on_hint(self.HINT)

        assert flow.slack.posts == [] and _count(metrics.channel_slack_hint_total, outcome="nothing_waiting") == before + 1

    async def test_a_user_who_cannot_be_signed_in_is_counted_and_the_others_are_still_told(self):
        flow = Flow(accounts={"U2": "p-1"})
        flow.channel.links = FakeLinks({"p-1": ["U1", "U2"]})
        original = flow.channel.door_for

        async def door_for(user_id, domain):
            if user_id == "U1":
                raise SignInRefusedError("not_linked")
            return await original(user_id, domain)

        flow.channel.door_for = door_for
        before = _count(metrics.channel_slack_hint_total, outcome="failed")

        await flow.bot.on_hint(self.HINT)

        assert [post["user"] for post in flow.slack.posts] == ["U2"]
        assert _count(metrics.channel_slack_hint_total, outcome="failed") == before + 1


class TestRefusingToStart:
    def good(self, monkeypatch):
        for name, value in {
            "slack_bot_token": "xoxb-1-2-abc",
            "slack_signing_secret": "s" * 32,
            "slack_team_id": "T123",
            "auth_mode": "identity",
            "slack_public_url": "https://slack-bot.example.com",
            "slack_link_key": "bJ8dQ2yU6x6p3pYb9o5h0yq1y0C2x4QhRk7X3w2m7Zk=",
            "web_auth_issuer": "https://auth.example.com",
        }.items():
            monkeypatch.setattr(settings, name, value)

    def test_a_bot_with_everything_starts(self, monkeypatch):
        self.good(monkeypatch)

        slack_bot.check_settings()

    @pytest.mark.parametrize(
        ("setting", "value", "named"),
        [
            ("slack_bot_token", "", "SLACK_BOT_TOKEN"),
            ("slack_bot_token", "xapp-1-2", "SLACK_BOT_TOKEN"),
            ("slack_signing_secret", "short", "SLACK_SIGNING_SECRET"),
            ("slack_team_id", "", "SLACK_TEAM_ID"),
            ("auth_mode", "headers", "AUTH_MODE"),
        ],
    )
    def test_a_bot_set_up_half_way_says_what_is_missing_without_printing_a_secret(self, monkeypatch, setting, value, named):
        self.good(monkeypatch)
        monkeypatch.setattr(settings, setting, value)

        with pytest.raises(SystemExit) as excinfo:
            slack_bot.check_settings()

        assert named in str(excinfo.value)
        assert "xoxb-1-2-abc" not in str(excinfo.value) and "s" * 32 not in str(excinfo.value)
