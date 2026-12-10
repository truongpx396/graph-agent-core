"""The verdict of an incident-report run and the rule it gates (specs/037): `record_verdict` is the decision on the record, `writes_need_a_confirmed_verdict` the rule."""
import typing

import pytest
from pydantic import ValidationError

from app.core.tool_runtime import NO_CTX_REFUSAL
from app.domains.ops import verdict as v
from app.domains.ops.tools import TOOL_CAPABILITIES, RecordVerdictArgs, record_verdict
from tests.conftest import TEST_CTX

ALL = typing.get_args(v.Verdict)


def test_every_verdict_has_words_for_a_person_and_a_next_step_for_the_model():
    assert set(v.WORDS) == set(v.NEXT_STEP) == set(ALL)
    assert v.CONFIRMED < set(ALL)


@pytest.mark.parametrize("verdict", sorted(v.CONFIRMED))
def test_a_confirmed_verdict_on_record_lets_the_writes_be_proposed(verdict):
    assert v.writes_need_a_confirmed_verdict({"record_verdict": {"verdict": verdict, "evidence": "x"}}) is None


@pytest.mark.parametrize("verdict", sorted(set(ALL) - v.CONFIRMED))
def test_any_other_verdict_forbids_them_and_the_reason_names_it_and_what_to_do_instead(verdict):
    reason = v.writes_need_a_confirmed_verdict({"record_verdict": {"verdict": verdict, "evidence": "x"}})

    assert reason is not None and repr(verdict) in reason and v.WORDS[verdict] in reason
    assert "Propose no write" in reason and "draft the acknowledgement" in reason


def test_no_verdict_on_record_says_to_record_one_first_in_a_step_of_its_own():
    assert v.writes_need_a_confirmed_verdict({"web_search": {"query": "x"}}) == v.NONE_RECORDED
    assert "record_verdict" in v.NONE_RECORDED and "step of its own" in v.NONE_RECORDED


def test_a_verdict_that_is_not_one_of_the_five_never_allows_a_write():
    assert v.writes_need_a_confirmed_verdict({"record_verdict": {"verdict": "probably_fine"}}) is not None
    assert v.writes_need_a_confirmed_verdict({"record_verdict": {}}) is not None


def test_the_gate_covers_exactly_the_two_writes_the_playbook_gates():
    (gate,) = v.GATES
    assert (gate.playbook, gate.tools) == ("mail-incident-report", frozenset({"log_incident", "post_to_team_channel"}))
    assert all(TOOL_CAPABILITIES[name] != "read_only" for name in gate.tools), "a rule about writes"


def test_record_verdict_changes_nothing_so_it_is_a_read_and_needs_no_approval():
    assert TOOL_CAPABILITIES["record_verdict"] == "read_only"


@pytest.mark.parametrize("verdict", ALL)
async def test_the_tool_records_the_verdict_and_says_what_comes_next(verdict):
    out = await record_verdict.ainvoke({"verdict": verdict, "evidence": "the readings"}, {"configurable": {"ctx": TEST_CTX}})

    assert out == f"Verdict recorded: {verdict}. {v.NEXT_STEP[verdict]}"


async def test_the_tool_refuses_without_a_security_context_like_every_tool_here():
    assert await record_verdict.ainvoke({"verdict": "unconfirmed", "evidence": "x"}, {"configurable": {}}) == NO_CTX_REFUSAL


@pytest.mark.parametrize("args", [{"verdict": "maybe", "evidence": "x"}, {"verdict": "unconfirmed", "evidence": "  "}, {"verdict": "unconfirmed"}, {"evidence": "x"}])
def test_a_call_with_a_made_up_verdict_or_no_evidence_is_not_valid(args):
    with pytest.raises(ValidationError):
        RecordVerdictArgs(**args)
