# Quickstart: Validate Label Sets, Tiered Routing and the Decision Interface

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Contracts**: [contracts/](./contracts/)

**Status**: Retrospective, written 2026-12-27. Cheapest tier first. **Activate the venv**: `source .venv/bin/activate`.

> A green Tier 1 proves the matcher, the wire, the policy and the graph seam against fakes. It does **not** show that routing improves answers: nothing here does (SC-005).

## Tier 1: hermetic (no services, a few seconds)

```bash
pytest -q tests/core/test_routing_policy.py tests/core/test_router_settings.py \
  tests/agent/graph/test_model_route.py tests/agent/graph/test_routed_agent_call.py tests/agent/graph/test_router_beside_retrieval.py \
  tests/services/ml_service tests/adapters/outbound/mlservice \
  tests/scripts/model_eval/test_tiered_router.py tests/scripts/model_eval/test_topics_runner.py
```

**Expected** (observed 2026-12-27): `860 passed, 5 deselected`.

| Requirement | Evidence |
|-------------|----------|
| FR-003, FR-004, FR-005 the file, its refusals, the index, failover | `tests/services/ml_service/test_labelsets.py`, `test_shipped_labelsets.py` |
| 016-FR-001 to 016-FR-006 the decision wire and its refusals | `tests/services/ml_service/test_labelsets.py` |
| 016-FR-007 what the client sends, and which answers it refuses | `tests/adapters/outbound/mlservice/test_classification.py` |
| FR-011, FR-012, FR-029 scoring a set, choosing a cutoff, scoring the router | `tests/scripts/model_eval/test_topics_runner.py`, `test_tiered_router.py` |
| FR-021 settings and their refusals | `tests/core/test_router_settings.py` |
| FR-022, FR-023 rules, label table, `decide` | `tests/core/test_routing_policy.py` |
| FR-020, FR-024 to FR-028 the node, the three modes, the fallback | `tests/agent/graph/test_model_route.py`, `test_routed_agent_call.py` |

## Tier 2: the real model in a container (Docker)

`tests/integration/test_ml_service_decide_container.py`, part of `make test-integration`: the shipped set answered by the real ONNX model, against an independent computation.

## Tier 3: manual

**How good is a set?** (real models, no gateway)

```bash
make labelset-calibrate CANDIDATE=labelset-bge-small-en-v1.5                               # the cutoff, on the dev split
make model-eval KIND=classifier CANDIDATE=labelset-bge-small-en-v1.5 DATASET=route-topics  # the report, on the test split
```

Read the report's `controls` first. It stays PROVISIONAL until T113 is done.

**Turn routing on in stages.** Set the medium and strong aliases and `ROUTER_MODE=shadow`; restart the workers. Every turn still runs on the default alias while
`agent_model_route_tier_total` shows what would have been used. Only then decide on `on`. `off` restores today's behaviour at any time.

## Troubleshooting

| You see | It means |
|---------|----------|
| `refused: no calibration for <model>` in `GET /health/models` | the set has no cutoff for the model that is serving; run `make labelset-calibrate` |
| the process does not start, naming a `ROUTER_…` variable | a mode with no alias, or two tiers with one alias (FR-021) |
| `outcome="label_none"` or `label_timeout` on many turns | the ML service cannot answer; the rules decide alone. The alert is `ModelRouterLabelUnavailable` |
| `outcome="tier_unpriced"` | the tier's alias has no price, so the turn stepped down |
