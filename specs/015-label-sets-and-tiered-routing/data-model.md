# Data Model: Label Sets, Tiered Model Routing and the Decision Interface

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Research**: [research.md](./research.md)

**Status**: Retrospective, written 2026-12-27 from the merged code. This feature owns **no table and no Redis key**: its state is a file, an index in the ML service's
memory, and one field of the graph's `State`.

## 1. Label set (a file)

`services/ml-service/labelsets/<name>.json`, read once at start from `LABELSET_DIR`. Parsed by `parse_labelset` in `services/ml-service/ml_service/labelsets.py`; every rule is a refusal
of that one set, never a failed start.

| Field | Rule |
|-------|------|
| `schema_version` | `1` |
| `name` | equals the file name; lower-case letters, digits and `. _ -`, at most 64 characters |
| `description` | text; not part of the version |
| `labels` | 2 to 64 labels, each with 3 to 64 examples of 1 to 300 characters; no example under two labels; at most 512 examples in all |
| `calibration` | `{<model>: {min_similarity}}`, strictly between 0 and 1; a model with no entry does not serve the set |

`labelset_version` is the first 12 hexadecimal characters of the SHA-256 of the canonical content. The shipped set, `route-topics`, has 8 labels and 90 examples, calibrated for
`bge-small-en-v1.5` (0.709) and `all-MiniLM-L6-v2` (0.247).

## 2. Index (in memory, one per set and model)

`Index`: the model `revision` the vectors came from, the `labels`, one unit centroid per label, and `min_similarity`. Built when the model is ready, rebuilt when its revision
changes. States a reader can see in `GET /health/models`: `loaded`, `pending: …`, `refused: …`.

## 3. A question and its answer (`app/ports/outbound/classification.py`)

| Entity | Fields |
|--------|--------|
| `Choice` | `name` (a label set's name), `instructions`, `options` (option to meaning; its keys must equal the set's labels) |
| `Labelled` | `outcome` (`labelled`, `no_answer`, `timeout`, `error`), `label` (or none), `nearest`, `similarity`, `margin`, `served_by`, `labelset_version`, `confidence` (only an implementation that has a calibrated one fills it; the local one does not) |

## 4. A routing decision (`app/core/routing_policy.py`)

`Decision`: `tier` (what the turn would use), `asked` (the higher of the two signals), `rule_tier`, `label_tier`, `rules` (ids from `long_prompt`, `code`, `multi_part`,
`reasoning_markers`), `label`, `decided_by` (`none`, `rules`, `label`, `both`), `limited_by` (`ceiling`, `unconfigured`, `unpriced`, or none).

| Label | Lowest tier |
|-------|-------------|
| `smalltalk`, `lookup`, `action`, `drafting` | `local` |
| `analysis`, `code` | `medium` |
| `reasoning`, `high_stakes` | `strong` |

## 5. Graph state

`State.model_route`: `local`, `medium`, `strong` or absent. It is the only thing the router writes; a checkpoint without it runs local.

## 6. Settings

| Setting | Default | Meaning |
|---------|---------|---------|
| `ROUTER_MODE` | `off` | `off`, `shadow` (decide and count, change nothing) or `on` |
| `MEDIUM_CHAT_MODEL`, `STRONG_CHAT_MODEL` | empty | the alias of each tier; empty means the tier does not exist |
| `ROUTER_MAX_TIER` | `strong` | the ceiling |
| `ROUTER_LABELS` | `true` | ask for the topic, or decide from the rules alone |
| `ROUTER_LONG_PROMPT_CHARS` | `1500` | the `long_prompt` threshold |
| `ROUTER_TIMEOUT_SECONDS` | `1.5` | the deadline of the label call |

## 7. Metrics

| Metric | Labels |
|--------|--------|
| `agent_model_route_total` | `outcome` |
| `agent_model_route_tier_total` | `tier`, `mode`, `decided_by` |
| `agent_model_route_latency_seconds` | see `app/core/metrics.py` |
| `ml_label_requests_total` (ML service) | `labelset`, `served_by` |

## 8. Evaluation data

`evals/datasets/route-topics/v1`: 152 authored sentences (dev 56, test 96, `none` included), `reviewed: false` until a person reads them (T113).
