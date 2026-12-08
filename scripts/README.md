# scripts

Run as `python -m scripts.<group>.<name>`; the Makefile has a target for most.

| Group | What | Examples |
|---|---|---|
| `jobs/` | Scheduled one-shots, safe to run from cron or a compose service | `followup_sweep`, `ops_digest`, `usage_events_sweep`, `usage_reconcile` |
| `checks/` | Run against a live stack or model and report pass/fail | `authlimit_smoke`, `mcp_gateway_smoke`, `gateway_check`, `toolcall_probe`, `prompt_behaviour`, `eval` |
| `tools/` | Operator and developer CLIs, run when needed | `budget_policy`, `litellm_key`, `reembed`, `vector_collections`, `seed`, `index_skills`, `gen_auth_vectors` |
| `model_eval/` | The model-evaluation harness (`evals/README.md`) | `make model-eval` |
| `ai_review/` | The AI code reviewer CI runs | `.github/workflows/ai-review.yml` |
| `mail_scenarios/` | Reads the mail scenario catalog (`scenarios/mail/`, specs/034), renders its emails as a mail source hands them over (Gmail's JSON, RFC 822), and the demo's pure half (`demo.py`) | `tests/mailbox/test_scenario_catalog.py`, `tools/mail_demo.py` (`make mail-demo*`) |
