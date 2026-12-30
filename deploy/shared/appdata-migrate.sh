#!/bin/sh
# Bring an EXISTING database up to the schema the app reads. postgres-init/ runs on a new volume only, so a column added later never reached a database
# that already existed: GET /chat/approvals answered 500 until someone applied 27 by hand (ENGINEERING_PATTERNS.md 125).
#
# The `appdata-migrate` service of deploy/dev and deploy/prod runs it on every `up`, and deploy/prod/release.sh runs it before a release replaces
# anything. PGHOST, PGUSER and PGPASSWORD come from the service.
set -eu

# A change that cannot get its lock gives up, instead of queueing every query on the table behind itself. Notices ("already exists") are every run's noise.
export PGOPTIONS="-c lock_timeout=5s -c client_min_messages=warning"

# On a new volume the container is "healthy" while the init scripts still run; over TCP the server answers only once they are done.
tries=60
until pg_isready -q; do
  tries=$((tries - 1))
  if [ "$tries" -le 0 ]; then
    echo "appdata-migrate: Postgres at ${PGHOST:-?} did not answer" >&2
    exit 1
  fi
  sleep 2
done

# A script belongs here when running it again changes nothing AND it needs no step before or after it (19 has a carry-over; the billing package has its
# own `make billing-migrate`). tests/core/test_appdata_migrate.py fails a new script that is left out.
for script in \
  18-budget-policies.sql \
  26-chat-feedback.sql \
  27-chat-sessions-approval-waiting.sql \
  28-usage-events-thread-index.sql \
  29-notification-connectors.sql \
  30-chat-sessions-shared-index.sql \
  31-chat-sessions-shared-flag.sql \
  32-mail-items.sql \
  33-mail-items-replies.sql \
  34-ops-incidents-tenant.sql \
  35-chat-sessions-labels.sql \
  36-team-notices.sql \
  37-chat-sessions-stopped.sql \
  38-answer-trails.sql \
  39-finance-ledger.sql \
  40-finance-actions.sql \
  41-mail-category-vendor-billing.sql \
  43-finance-statements.sql \
  45-finance-payment-screen.sql \
  46-finance-tidy.sql \
  47-finance-callbacks.sql \
  48-finance-payment-runs.sql \
  49-finance-counterparty-account.sql \
  50-connected-apps.sql \
  52-memory-suggestions.sql \
  53-usage-event-kinds.sql
do
  echo "appdata-migrate: $script"
  psql -X -q -d postgres -v ON_ERROR_STOP=1 -f "${SCHEMA_DIR:-/postgres-init}/$script"
done
