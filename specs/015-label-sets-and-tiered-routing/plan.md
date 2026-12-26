# Implementation Plan: Label Sets, Tiered Model Routing and the Decision Interface

**Spec**: [spec.md](spec.md) · **Contracts**: [label-sets.md](contracts/label-sets.md), [tiered-router.md](contracts/tiered-router.md) · **Evidence**: [research.md](research.md)

## Summary

Three parts, in the order they depend on each other. (1) The ML service answers `task: "label"` from a reviewed label-set file: a centroid per label,
embedded by the serving model, a per-model cutoff. (2) The harness can score a label set on sentences with a known topic, and pick its cutoff on a
separate split. (3) The app routes a turn to one of three tiers from two signals (rules over the prompt, the label), behind `ROUTER_MODE`
`off | shadow | on`, with the policy in one pure module the harness runs too. Nothing here changes behaviour until an operator sets `ROUTER_MODE`.

### What 016 changed

1. **`POST /v1/decide`** on the ML service answers `choice` questions in the System One / Jev request and answer shape, from the label sets of spec 015
   (contract: `contracts/decide.md`).
1a. **`/classify` is deleted** (the owner's word, 2026-10-24: "delete leftover for now"). It served `task: "label"` (never released) and `task: "route"`, a
   trained routing head that spec 014 built, no person ever accepted and the app stopped asking for in spec 015. Gone with it: `classify.py`, the head
   files and `docker/ml-service/heads/`, `ROUTER_HEAD_DIR`, the metrics `ml_classifier_serving` and `ml_classify_requests_total`, the `classifier` key of
   `/health/models`, the alert `RouterClassifierOnFallback` (`MlServiceModelDown` still alerts when either model is out, after 5 minutes instead of 15),
   the harness's `service` backend and its candidate `ml-service-classify` (the app's own router is now the classifier baseline), and the head tests. The
   `classify` ROLE in `models.toml` and the `ML_CLASSIFY_*` settings stay: they name the models that serve decisions and their bounds, and renaming them is
   churn for operators with nothing gained.
2. **The app asks through a `Choice`** (`app/core/classification.py::choose`): a name, instructions and an option-to-description map. The model router's
   question is `routing_policy.ROUTE_INSTRUCTIONS` and `LABEL_DESCRIPTIONS` (same keys as `LABEL_TIERS`, pinned by a test).
3. **`ROUTER_LABELSET` becomes `ROUTER_LABELS`** (true/false: ask for the topic, or decide from rules alone). The name of a set was never a free choice: the
   tier table is written for the eight labels of `route-topics`.

## Constitution check

| Principle | How this feature touches it |
|---|---|
| I Tenant isolation | The label call sends the user's current message and nothing else: no tenant, principal, history or retrieved text (014 FR-031, kept). Label sets are global configuration, not tenant data. |
| II Mandatory approval | Routing chooses a model for the reply; it cannot see or change which tools a turn may call or whether a write pauses for approval. A graph test runs the same mutating call under all three tiers. |
| III Typed tools | No tool is added. |
| IV Exactly-once | No write is added; `idempotent()` is unaffected. A routed-call retry on the local alias is a model call, not a side effect, and is not metered twice (a failed call records nothing). |
| V Bounded, observable failure | Every wait has a ceiling: the label call (`ROUTER_TIMEOUT_SECONDS`), the service's per-model deadline (250 ms), index building (30 s). Every degradation is a counted outcome; nothing in `route_model` raises; a bad label set is one `refused` line, not a failed start. |
| VI Untrusted content | A prompt is user data: never logged, never a metric label, never stored by the service. A label set is data, strict JSON, never code. |
| VII Tests with real backends | Hermetic tests for the logic; a container test for the real ONNX path against an independent computation; the harness for quality. The default suite makes no label call. |
| VIII Honest gaps | `spec.md` "Not built" and `research.md` limits; the PR bodies repeat them. |

016 touches the same rows in the same way: it adds no tool and no write (II, III, IV), sends the question and the first 2,000 characters of the message and nothing
else (I, VI), and answers a stable 4xx or 503 rather than a guess (V).

## Decisions, each with the evidence or the reason

| # | Decision | Why |
|---|---|---|
| D1 | A label's vector is the **centroid** of its examples (mean of unit vectors, renormalised), not the best single example or the mean of the best two. | Measured on CLINC150 with bge-small, anchors being the first *k* training examples per intent, accuracy on 1,800 test items: k=3 0.778 vs 0.749 (max) vs 0.775 (top-2); k=5 0.795 vs 0.761 vs 0.781; k=10 0.863 vs 0.806 vs 0.834. Centroid also rejected the most out-of-scope items at the same 95% in-scope keep rate (78% vs 71% at k=10). Caveat: 150 fine-grained intents is a harder task than seven topics, and one centroid per label assumes a label is one cluster of meaning. |
| D2 | The "no label" cutoff (`min_similarity`) is stored **in the label set, per model**, and a set is served only by a model that has an entry. | Similarity scales differ by model (the CLINC cutoffs were 0.69-0.75 for bge-small; MiniLM sits elsewhere), and the service's fallback is a different model. One app-side number would be wrong whenever the fallback answers. Same principle as a head bound to its model (014 FR-028). |
| D3 | Examples are stored as **text**, and the serving model embeds them. | A stored vector is only valid for one model revision, and the failure of a wrong one is confident nonsense with no error. Text cannot go stale; the cost is embedding ~80 short sentences once per model load. |
| D4 | The service returns facts (`label`, `similarity`, `runner_up`, `margin`); it never returns a tier. | The tier depends on the tenant's ceiling, which aliases exist and which are priced. The service receives the prompt and nothing else, by design (014 FR-031). The label-to-tier policy is app code. |
| D5 | `combine = min(ceiling, max(rules, label))`, and a signal that is missing contributes `local`. | `max` is the cost-safe reading of "either signal can ask for more"; `min` with an operator ceiling bounds spend. A missing signal must not cancel the other one. |
| D6 | Three tiers named `local`, `medium`, `strong`. `local` is the existing name for the default tier (the value is already stored in checkpoints and counted in metrics). | A rename would put two spellings of one thing in persisted state. In documents "low" and `local` are the same tier. |
| D7 | A tier with no configured alias, or an unpriced one, **steps down** to the next lower tier. | Never spend more than the operator configured. Counted, so a misconfiguration is visible. |
| D8 | `ROUTER_MODE=off\|shadow\|on`, default `off`. | The evidence in 014 is that routing quality could not be measured on the labels available. Shadow mode is how the quality question gets asked on real traffic without taking the risk. |
| D9 | The head scoring path (`task: "route"`) stays in the service and leaves the app. | The head trainer is withdrawn (014 T070/T076). The service keeps the path so an accepted head can still be served and the harness can still evaluate it; the app stops calling it because nothing can make it answer. Removing the path is a separate decision. |

## Source layout

```text
docker/ml-service/ml_service/labelsets.py      # NEW  parse + index + match + failover for task=label
docker/ml-service/ml_service/classify.py       # task dispatch; "route" unchanged
docker/ml-service/labelsets/route-topics.json  # NEW  the shipped set (8 topics, 90 examples, 2 cutoffs); README.md beside it
scripts/model_eval/runners/topics.py           # NEW  score a label set (IntentSuite) and calibrate its cutoff
scripts/model_eval/build/topics.py             # NEW  build evals/datasets/route-topics from evals/sources/route-topics/prompts.tsv
app/core/routing_policy.py                     # NEW  (PR 2) rules, label table, decide(): pure
app/core/classification.py                     # NEW  (PR 2) the app's client for task=label; never raises
app/agent/graph/model_route.py                 # (PR 2) three tiers, modes, price step-down
app/agent/graph/agent_node.py                  # (PR 2) the routed alias and its fallback
```

016 replaced `classify.py` with `decide.py` and moved the app's client behind the port. Where the code is today:

```text
services/ml-service/ml_service/{labelsets,decide}.py       # the matcher; POST /v1/decide
services/ml-service/labelsets/route-topics.json            # the shipped set
app/ports/outbound/classification.py                       # Choice, Labelled, RouteClassifier
app/adapters/outbound/mlservice/classification.py          # the client
app/core/routing_policy.py                                 # rules, label table, decide(): pure
app/agent/graph/model_route.py                             # the graph node
```

## Delivery

More than one reviewable change (CLAUDE.md: about 400 hand-written lines, 1,000 at most), split at the dependency:

1. **PR 1: label sets** (T101-T113): the spec, the service task, the shipped set, the dataset, the harness runner and calibration. Changes nothing the app does.
2. **PR 2: the tiered router** (T114-T124): policy, client, graph, settings, metrics, alert, the harness candidate, the evidence run. Off by default.
3. **PR 3: a guard for gateway-side router aliases** (T125): small, independent.

The branch is stacked on #179 (the harness it extends); PR 1 is restacked onto `main` when #179 merges.

4. **016** (T201-T208): one PR after the first two.

## Risks, and what answers them

| Risk | Answer |
|---|---|
| The labels do not predict where a stronger model wins (014's finding) | `shadow` first; the tier table is a policy and is called one; no claim of improved answers anywhere (SC-005) |
| Cutoffs chosen on a small dev split generalise badly (22% of test in-scope sentences abstained against 6% on dev) | Disclosed in `research.md`; `make labelset-calibrate` makes re-choosing cheap; a larger dev set is the fix |
| The wrong label sends a cheap message to a paid tier | One of two signals; the ceiling bounds spend; `agent_model_route_tier_total` shows the share per tier in `shadow` before anything is paid |
| A model reload changes what the examples mean | The index is rebuilt from text whenever the revision changes (T102, test 4) |
