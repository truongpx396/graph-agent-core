"""Building the two sets the knowledge-pages work is judged on (docs/KNOWLEDGE_PAGES_RESEARCH.md):

- `multi-document`: questions whose answer needs several passages, a rule that changed, two documents that disagree, a table row or a
  Vietnamese text. `evals/sources/multi-document/questions.tsv` names the exact WORDS each answer needs, and this module finds the passage
  that holds them. A quote found nowhere stops the build, so a question can never ask for something the documents do not say.
- `fact-pairs`: a fact already known beside one from a new document, and how the second relates to the first.

A "passage" here is a PARENT chunk of the app's own chunker, because that is what the model is shown for a hit on any of its children.
Authored by the implementing agent, so every item is `reviewed: false` until a person reads it.
"""
import json
import re
import sys
from pathlib import Path
from typing import Any

from scripts.model_eval import datasets as ds
from scripts.model_eval.build.retrieval import SOURCES, Source, load_sources
from scripts.model_eval.suites import FACT_LABELS, QUESTION_KINDS

QUESTIONS = SOURCES / "multi-document" / "questions.tsv"
EXTRA_DOCS = SOURCES / "multi-document" / "docs"
PAIRS = SOURCES / "fact-pairs" / "pairs.tsv"
_REPLACED = "replaced "


def make_passages(sources: list[Source]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """(one corpus row per child chunk with the id of its passage, passage id -> passage text)."""
    from app.ingestion.chunking import chunk_text

    rows, passages = [], {}
    for src in sources:
        for p, parent in enumerate(chunk_text(f"{src.title}\n\n{src.text}")):
            passage = f"{src.domain}/{src.slug}#{p}"
            passages[passage] = parent.text
            rows += [{"id": f"{passage}.{c}", "passage": passage, "title": src.title, "text": child} for c, child in enumerate(parent.children)]
    return rows, passages


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def find_passages(reference: str, passages: dict[str, str]) -> list[str]:
    """The passages of `document: exact words` that hold those words. Raises when none does."""
    document, _, words = reference.partition(": ")
    found = [pid for pid, text in passages.items() if pid.rsplit("#", 1)[0] == document.strip() and _squash(words) in _squash(text)]
    if not words or not found:
        raise ValueError(f"no passage of {document!r} contains {words!r}")
    return found


def _rows(path: Path, least: int) -> list[list[str]]:
    rows = [line.split("\t") for line in path.read_text(encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]
    for row in rows:
        if len(row) < least or row[0] not in ("dev", "test"):
            raise ValueError(f"{path.name}: expected `dev|test` and at least {least} columns, got {row}")
    return rows


def build_questions(passages: dict[str, str], path: Path = QUESTIONS) -> dict[str, list[dict[str, Any]]]:
    splits: dict[str, list[dict[str, Any]]] = {"dev": [], "test": []}
    for number, (split, kind, query, *references) in enumerate(_rows(path, 4), start=1):
        if kind not in QUESTION_KINDS:
            raise ValueError(f"question {number}: unknown kind {kind!r}")
        needs = [sorted({p for either in r.split(" || ") for p in find_passages(either, passages)}) for r in references if not r.startswith(_REPLACED)]
        replaced = sorted({p for r in references if r.startswith(_REPLACED) for p in find_passages(r.removeprefix(_REPLACED), passages)})
        if kind in ("two-docs", "conflict") and len({n[0].rsplit("#", 1)[0] for n in needs}) < 2:
            raise ValueError(f"question {number}: a {kind} question must need two documents")
        splits[split].append({"qid": f"md-{number:03d}", "kind": kind, "query": query, "needs": needs, "replaced": replaced, "reviewed": False})
    return splits


def build_pairs(path: Path = PAIRS) -> dict[str, list[dict[str, Any]]]:
    splits: dict[str, list[dict[str, Any]]] = {"dev": [], "test": []}
    for number, (split, label, known, new) in enumerate(_rows(path, 4), start=1):
        if label not in FACT_LABELS:
            raise ValueError(f"pair {number}: unknown label {label!r}")
        splits[split].append({"id": f"fp-{number:03d}", "known": known, "new": new, "label": label, "reviewed": False})
    return splits


def write_dataset(
    name: str, kind: str, splits: dict[str, list[dict[str, Any]]], sources: list[str], *, corpus: list[dict[str, Any]] | None = None,
    version: str = "v1", root: Path = ds.DATASETS_ROOT,
) -> Path:
    target = root / name / version
    if target.exists():
        raise FileExistsError(f"{target} is frozen; add a new version instead")
    manifest: dict[str, Any] = {
        "schema_version": 1, "name": name, "version": version, "kind": kind, "licence": ds.REPO_INTERNAL,
        "provenance": {"author": "authored by the implementing agent; not yet reviewed by a person", "sources": sources},
        "splits": {s: {"file": f"{s}.jsonl", "sha256": ds.write_jsonl(target / f"{s}.jsonl", items), "items": len(items)} for s, items in splits.items()},
    }
    if corpus is not None:
        manifest["corpus"] = {"file": "corpus.jsonl", "sha256": ds.write_jsonl(target / "corpus.jsonl", corpus), "chunks": len(corpus)}
    (target / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return target


def main() -> None:
    from app.bootstrap import wire

    wire()
    corpus, passages = make_passages(load_sources() + load_sources(EXTRA_DOCS))
    questions, pairs = build_questions(passages), build_pairs()
    version = sys.argv[1] if len(sys.argv) > 1 else "v1"
    for target in (
        write_dataset("multi-document", "search", questions, ["evals/sources/*/*.md", "evals/sources/multi-document/"], corpus=corpus, version=version),
        write_dataset("fact-pairs", "facts", pairs, ["evals/sources/fact-pairs/pairs.tsv"], version=version),
    ):
        problems = ds.verify_dataset(target)
        sys.stdout.write(f"{target}: {'; '.join(problems) or 'verified'}\n")


if __name__ == "__main__":
    main()
