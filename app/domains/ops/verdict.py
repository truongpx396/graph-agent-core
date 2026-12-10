"""The verdict of an incident-report run, and the rule it gates (specs/037).

The `mail-incident-report` playbook ends its weighing in ONE of five verdicts, and says an incident and a team post follow only a confirmed one. That was prose, and a
model wrote "Unconfirmed" and then logged the incident anyway. Now the verdict is a call, `record_verdict`, and `GATES` is the rule: until a confirmed one is on record,
the batch guard refuses `log_incident` and `post_to_team_channel` before a person is shown them.

A gate cannot know the verdict is TRUE: a model can record "confirmed" it did not earn. What it takes away is the quiet way to be wrong. A write now needs the model to
state a verdict first, in a step of its own, and a person sees it beside the run (the playbook board lists the call and its subject), so a false one is a lie on the record
and not a slip between two paragraphs. The approval that follows is still a person's.
"""
from collections.abc import Mapping
from typing import Any, Literal

from app.ports.outbound.domains import PlaybookGate

Verdict = Literal["confirmed_ours", "confirmed_vendor", "already_tracked", "unconfirmed", "contradicted"]

PLAYBOOK = "mail-incident-report"
WRITES = frozenset({"log_incident", "post_to_team_channel"})
CONFIRMED = frozenset({"confirmed_ours", "confirmed_vendor"})

# What a person is told each is called: the playbook's own words for them.
WORDS: dict[str, str] = {
    "confirmed_ours": "Confirmed, ours",
    "confirmed_vendor": "Confirmed, vendor",
    "already_tracked": "Already tracked",
    "unconfirmed": "Unconfirmed",
    "contradicted": "Contradicted",
}

# What the tool tells the model once the verdict is on record: the next step, so it does not have to infer it from a long playbook.
NEXT_STEP: dict[str, str] = {
    "confirmed_ours": "Now propose the writes as ONE batch, in one step: log_incident, and post_to_team_channel only when the labels include urgent and the checks are clean.",
    "confirmed_vendor": "Now propose the writes as ONE batch, in one step: log_incident, and post_to_team_channel only when the labels include urgent and the checks are clean.",
    "already_tracked": "Propose no write: an open incident already covers it. Name its number in your answer, then draft the acknowledgement.",
    "unconfirmed": "Propose no write: the playbook allows an incident and a team post only for a confirmed verdict. Say that none was needed and why, then draft the acknowledgement.",
    "contradicted": "Propose no write: the playbook allows an incident and a team post only for a confirmed verdict. Say so plainly without blaming anyone, then draft the acknowledgement.",
}

NONE_RECORDED = (
    "Record your verdict first: call record_verdict, in a step of its own, with one of confirmed_ours, confirmed_vendor, already_tracked, unconfirmed or contradicted "
    "and the evidence it rests on (step 7 of the playbook). Nothing was proposed. A write follows a confirmed verdict only."
)


def writes_need_a_confirmed_verdict(ran: Mapping[str, Mapping[str, Any]]) -> str | None:
    """Why `log_incident` and `post_to_team_channel` may not be proposed now, or None. The verdict is the one the run recorded last."""
    recorded = ran.get("record_verdict")
    if recorded is None:
        return NONE_RECORDED
    verdict = str(recorded.get("verdict", ""))
    if verdict in CONFIRMED:
        return None
    return (
        f"Your recorded verdict is {verdict!r} ({WORDS.get(verdict, 'not one of the five')}). The playbook allows an incident and a team post only for confirmed_ours or "
        "confirmed_vendor. Propose no write: say in your answer that none was needed and why, then draft the acknowledgement. If you have found new evidence, record the verdict again first."
    )


GATES = (PlaybookGate(PLAYBOOK, WRITES, writes_need_a_confirmed_verdict),)
