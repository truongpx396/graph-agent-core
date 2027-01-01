"""The two sets the knowledge pages are judged on: what they refuse, what their figures mean, and that the search run is the app's own."""
import asyncio
import json
from itertools import pairwise

import numpy as np
import pytest

from scripts.model_eval import __main__ as cli
from scripts.model_eval import datasets as ds
from scripts.model_eval.build import knowledge
from scripts.model_eval.candidates import Candidate, Source
from scripts.model_eval.runners import base, facts, search
from scripts.model_eval.runners.base import PrerequisiteMissingError, RunSettings
from scripts.model_eval.suites import (
    FACT_LABELS,
    QUESTION_KINDS,
    FactSuite,
    ItemData,
    SearchSuite,
)

PASSAGES = {"hr/leave#0": "Staff get 15 days\nof leave.", "hr/leave#1": "Unused days expire.", "hr/news#0": "From May staff get 18 days."}


def _questions(tmp_path, *rows: str):
    path = tmp_path / "questions.tsv"
    path.write_text("# a comment\n" + "\n".join(rows) + "\n", encoding="utf-8")
    return knowledge.build_questions(PASSAGES, path)


def test_a_question_points_at_the_passages_that_hold_its_words_across_a_line_break(tmp_path):
    item = _questions(tmp_path, "test\tchanged\tHow many days?\thr/news: 18 days || hr/leave: Unused days\treplaced hr/leave: 15 days of leave")["test"][0]

    assert item["needs"] == [["hr/leave#1", "hr/news#0"]] and item["replaced"] == ["hr/leave#0"] and item["reviewed"] is False


@pytest.mark.parametrize("row, message", [
    ("test\ttable\tQ?\thr/leave: 99 days", "no passage of 'hr/leave' contains"),
    ("test\ttable\tQ?\thr/leave: ", "no passage"),
    ("test\ttwo-docs\tQ?\thr/leave: 15 days\thr/leave: Unused days", "must need two documents"),
    ("test\triddle\tQ?\thr/leave: 15 days", "unknown kind"),
    ("train\ttable\tQ?\thr/leave: 15 days", "expected `dev|test`"),
])
def test_a_question_the_documents_cannot_answer_stops_the_build(tmp_path, row, message):
    with pytest.raises(ValueError, match=message.replace("|", r"\|")):
        _questions(tmp_path, row)


def test_a_frozen_dataset_is_never_written_over(tmp_path):
    items = {"test": [{"id": "1", "known": "a", "new": "b", "label": "same"}]}
    knowledge.write_dataset("fact-pairs", "facts", items, ["x"], root=tmp_path)

    with pytest.raises(FileExistsError, match="frozen"):
        knowledge.write_dataset("fact-pairs", "facts", items, ["x"], root=tmp_path)


def test_every_kind_and_label_is_in_both_splits_of_the_committed_sets():
    for name, field, wanted in (("multi-document", "kind", QUESTION_KINDS), ("fact-pairs", "label", FACT_LABELS)):
        manifest = ds.load_verified(ds.DATASETS_ROOT / name / "v1")
        for split in ("dev", "test"):
            assert {i[field] for i in manifest.split_items(split)} == set(wanted), (name, split)


ITEM = {"qid": "q", "kind": "changed", "needs": [["new"]], "replaced": ["old"]}


def test_half_of_what_an_answer_needs_is_not_a_found_answer():
    item = {"qid": "q", "kind": "two-docs", "needs": [["a"], ["b", "b2"]], "replaced": []}

    late = search.score_question(item, ["a", "x", "y", "z", "w", "b2"])
    assert (late["all@5"], late["share@5"], late["all@20"], late["newest_first"]) == (0.0, 0.5, 1.0, -1.0)
    assert search.score_question(item, ["x", "b2", "a"])["all@3"] == 1.0  # either of the two passages will do


@pytest.mark.parametrize("ranked, newest", [(["new", "old"], 1.0), (["old", "new"], 0.0), (["new"], 1.0), (["old"], 0.0), ([], 0.0), (["a", "b", "c", "d", "e", "new"], 0.0)])
def test_newest_first_needs_the_new_rule_shown_and_above_the_old(ranked, newest):
    assert search.score_question(ITEM, ranked)["newest_first"] == newest


def test_the_search_figures_are_what_they_say():
    data = ItemData(["1", "2", "3"], {
        "kind": np.array([0, 0, 1]), "all@3": np.array([0, 0, 1]), "all@5": np.array([1, 0, 1]), "all@20": np.array([1, 1, 1]),
        "share@5": np.array([1, 0.5, 1]), "newest_first": np.array([-1, -1, 0]),
    })

    out = SearchSuite().compute(data, np.arange(3))

    assert out["all@5"] == pytest.approx(2 / 3) and out["share@5"] == pytest.approx(2.5 / 3)
    assert (out["all@5 two-docs"], out["all@5 changed"], out["newest_first"]) == (0.5, 1.0, 0.0)
    assert np.isnan(out["all@5 table"])  # no such question here: no value, never a zero


def test_the_fact_figures_tell_a_missed_change_a_false_alarm_and_an_overwrite_apart():
    same, replaces, conflicts, different = range(4)
    data = ItemData(list("abcde"), {"label": np.array([same, replaces, conflicts, conflicts, different]), "pred": np.array([same, different, replaces, -1, conflicts])})

    out = FactSuite().compute(data, np.arange(5))

    assert out == {"accuracy": 0.2, "changes_found": pytest.approx(1 / 3), "false_alarms": 0.5, "wrongly_replaced": 0.25}


def test_a_split_is_bounded_and_an_unusable_one_leaves_the_question_as_asked():
    assert search.split_question("q", lambda p: 'Sure: {"searches": ["a", " b ", "", 4, "c", "d"]}') == ["a", "b", "c"]
    for bad in ("", "no", "{broken", '{"searches": "abc"}', "{}"):
        assert search.split_question("q", lambda p, bad=bad: bad) == []


def test_merging_prefers_what_several_searches_agree_on():
    assert search.merge([["a", "b"], ["c", "b"]])[0] == "b"


def test_an_answer_the_model_did_not_give_is_wrong_and_not_skipped():
    items = [{"known": "a", "new": "b"}] * 3

    assert facts.judge_pairs(items, lambda p: '{"answers": {"1": "Same", "2": "maybe"}}') == [0, -1, -1]
    assert facts.judge_pairs(items, lambda p: "I cannot") == facts.judge_pairs(items, lambda p: '{"answers": ["same"]}') == [-1, -1, -1]


def _perfect(prompt: str) -> str:
    known = {(i["known"], i["new"]): i["label"] for i in ds.load_manifest(ds.DATASETS_ROOT / "fact-pairs" / "v1").split_items("test")}
    lines = prompt.split("shape, with every number:")[1].splitlines()
    pairs = [(a.split(". KNOWN: ")[1], b.split("   NEW: ")[1]) for a, b in pairwise(lines) if ". KNOWN: " in a]
    return json.dumps({"answers": {str(n): known[p] for n, p in enumerate(pairs, start=1)}})


def test_every_pair_is_asked_once_and_its_answer_lands_on_that_pair():
    out = facts.run(Candidate("m", "facts", "gateway", "x", Source(alias="chat")), RunSettings(), ask=_perfect)

    assert len(out.data) == out.dataset["items"] and (out.data.arrays["pred"] == out.data.arrays["label"]).all()


def test_an_alias_that_does_not_answer_is_a_missing_prerequisite(monkeypatch):
    from scripts.checks import gateway_model

    def gone(*a, **k):
        raise SystemExit("no gateway")

    monkeypatch.setattr(gateway_model, "chat", gone)
    with pytest.raises(PrerequisiteMissingError, match="no gateway"):
        base.gateway_ask("chat")("hello")


@pytest.mark.parametrize("kind, control", [("search", "random-order"), ("facts", "always-different")])
def test_a_useless_candidate_is_reported_worse_than_the_recorded_baseline(kind, control, tmp_path, capsys):
    assert cli.main(["run", "--kind", kind, "--candidate", control, "--out", str(tmp_path)]) == cli.OK

    report = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))
    assert {c["name"]: c["ok"] for c in report["controls"]}[control] is True


CORPUS = [{"id": f"d#{n}.0", "passage": f"d#{n}", "title": "T", "text": text} for n, text in enumerate(("hotel cap", "meal cap", "pager duty"))]


@pytest.fixture
def app_search(monkeypatch):
    """The app's search with its models replaced: a text's vector is which of three words it holds."""
    from app.adapters.outbound.embeddings import embeddings
    from app.adapters.outbound.qdrant import qdrant_store

    # The suite refuses every client. This allows only the one the runner registered for its own loop, so a run that opened another would fail here.
    monkeypatch.setattr(qdrant_store, "get_client", lambda: qdrant_store._clients[asyncio.get_running_loop()])
    words = ("hotel", "meal", "pager")

    def vector(text):
        return [1.0 if w in text else 0.01 for w in words]

    async def documents(texts):
        return [vector(t) for t in texts]

    async def query(text):
        return vector(text)

    async def rerank(query, texts):
        return [5.0 if set(query.split()) & set(t.split()) else -20.0 for t in texts]

    async def no_name():
        return None

    monkeypatch.setattr(embeddings, "embed_documents", documents)
    monkeypatch.setattr(embeddings, "embed_query", query)
    monkeypatch.setattr(embeddings, "embed_sparse", lambda t: ([1], [1.0]))
    monkeypatch.setattr(embeddings, "embed_sparse_batch", lambda ts: [([1], [1.0]) for _ in ts])
    monkeypatch.setattr(embeddings, "rerank", rerank)
    monkeypatch.setattr(search, "_embed_model", no_name)
    backend = search.AppSearch()
    backend.index(CORPUS)
    return backend


def test_the_search_measured_is_the_apps_with_its_relevance_floor(app_search):
    assert app_search.search("hotel") == ["d#0"]  # the other two are below the app's floor, so a turn would not see them either


def test_a_degraded_search_is_never_recorded_as_the_apps_score(app_search, monkeypatch):
    from app.adapters.outbound.embeddings import embeddings

    async def down(query, texts):
        raise ConnectionError("no ML service")

    monkeypatch.setattr(embeddings, "rerank", down)
    with pytest.raises(PrerequisiteMissingError, match="degraded"):
        app_search.search("hotel")
