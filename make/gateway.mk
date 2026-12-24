# The front door: Casdoor, authlimit and Caddy, and the MCP gateway behind it (specs/017, 018). The variables are in the Makefile, because the admin and test
# targets use them too. Included by the Makefile.

##@ Front door: start and stop

front-door-secrets:  # internal: create the generated passwords once (never overwritten), after moving the folder an older checkout made
	@if [ -d $(FRONT_DOOR_DIR_OLD) ] && [ ! -e $(FRONT_DOOR_DIR) ]; then mv $(FRONT_DOOR_DIR_OLD) $(FRONT_DOOR_DIR) && echo "moved $(FRONT_DOOR_DIR_OLD) to $(FRONT_DOOR_DIR) (the Casdoor passwords an existing stack needs are in it)"; fi
	@mkdir -p $(FRONT_DOOR_DIR) && chmod 700 $(FRONT_DOOR_DIR)
	@test -f $(FRONT_DOOR_SECRETS) || { ( umask 077; printf 'CASDOOR_DB_PASSWORD=%s\nCASDOOR_ADMIN_PASSWORD=%s\n' "$$(openssl rand -hex 16)" "$$(openssl rand -hex 16)" > $(FRONT_DOOR_SECRETS) ) && echo "created $(FRONT_DOOR_SECRETS) (the Casdoor admin password is in it)"; }

authlimit-keys-ensure:  # internal: create the first signing key if there is none (never replaces one)
	@test -f $(AUTHLIMIT_KEYS_DIR)/keyset.json || $(MAKE) --no-print-directory authlimit-keys
	@mkdir -p $(AUTHLIMIT_DIR)/platforms  # made by us, so Docker does not make it as root for the read-only mount (specs/026)

# Casdoor's own declarative config, the way its documentation has it (`initDataFile`): written once BEFORE Casdoor first starts, so a fresh stack comes up with its organizations,
# the chat API's clients and the demo users already in it, and no second step to forget. `front-door-bootstrap` writes it again on purpose.
front-door-init-data:  # internal: write Casdoor's init file if there is none
	@test -f $(FRONT_DOOR_INIT_DIR)/init_data.json || { $(PYTHON) -m scripts.tools.front_door_bootstrap --init-data-dir $(FRONT_DOOR_INIT_DIR) >/dev/null && echo "wrote $(FRONT_DOOR_INIT_DIR)/init_data.json (make front-door-bootstrap shows the demo users' initial passwords)"; }

# specs/017, 018: Casdoor and its Postgres, authlimit, Caddy with local TLS and the OAuth-protected MCP gateway behind them. Casdoor applies its init file when it starts.
front-door-up: front-door-secrets front-door-init-data authlimit-keys-ensure  ## Start the front door (Casdoor, authlimit, Caddy on https://*.localhost:8443) and the MCP gateway behind it; needs `make up`
	$(GATEWAY_COMPOSE) up -d --build --no-deps casdoor-db casdoor mcp-gateway authlimit authlimit-echo caddy-gateway

# Writes the file from the arguments (ARGS="--tenant acme --tenant other-co": the file lists exactly those, default ecorp) and prints the `claude mcp add` commands and the demo users'
# initial passwords. A running Casdoor applies a changed file within seconds, but only one started with the mount, so `make front-door-up` once if it predates it. No admin password, no exec.
front-door-bootstrap: front-door-secrets  ## Write Casdoor's init file (organizations, the chat API's and MCP's applications, demo users) and print the sign-in details: ARGS="--tenant acme"
	@$(PYTHON) -m scripts.tools.front_door_bootstrap --init-data-dir $(FRONT_DOOR_INIT_DIR) $(ARGS)

# Caddy makes its CA the first time it starts, a moment after `up -d` returns, so this waits for it (up-all calls it right after).
front-door-ca: front-door-secrets  ## Export Caddy's local root certificate so a client can trust https://*.localhost:8443
	@for i in $$(seq 1 30); do $(GATEWAY_COMPOSE) cp caddy-gateway:/data/caddy/pki/authorities/local/root.crt $(FRONT_DOOR_DIR)/caddy-root.crt >/dev/null 2>&1 && break; if [ $$i = 30 ]; then echo "Caddy has made no certificate yet: is the front door up (make up-all)?" >&2; exit 1; fi; sleep 1; done
	@echo "exported $(FRONT_DOOR_DIR)/caddy-root.crt"
	@echo "export NODE_EXTRA_CA_CERTS=$(FRONT_DOOR_DIR)/caddy-root.crt   # before starting Claude Code; a browser needs: make front-door-trust"

# Trusting a CA is a decision about the whole machine, so it is its own target and never part of up-all. It asks for the system's own permission (sudo on macOS; an
# administrator prompt on Windows). Each Caddy volume has its own CA: a new machine, or a volume that was recreated, needs it again.
front-door-trust: front-door-ca  ## Trust Caddy's local CA on this machine so a browser opens https://api.localhost:8443 (macOS, Windows through Git Bash; Linux prints the command); restart the browser after
	@case "$$(uname -s)" in \
	  Darwin) sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain $(FRONT_DOOR_DIR)/caddy-root.crt ;; \
	  MINGW*|MSYS*|CYGWIN*) certutil -addstore -f Root "$$(cygpath -w $(FRONT_DOOR_DIR)/caddy-root.crt)" ;; \
	  *) echo "Linux: sudo cp $(FRONT_DOOR_DIR)/caddy-root.crt /usr/local/share/ca-certificates/caddy-local.crt && sudo update-ca-certificates"; echo "Firefox keeps its own store: import the file under Settings, Certificates." ;; \
	esac
	@echo "Quit the browser completely and open it again: it reads the system's trust when it starts."

# The two writers of Casdoor's init file, run in order, then one table. `mail-demo-setup` is safe to re-run and checks each person's token, so the roles listed are the ones a sign-in carries.
demo-users: front-door-init-data mail-demo-setup  ## Every demo sign-in in one table: adds the approvers if missing (mail-demo-setup), then lists organization, user, role and initial password
	@$(PYTHON) -m scripts.tools.demo_users --init-data-dir $(FRONT_DOOR_INIT_DIR)

front-door-down: front-door-secrets  ## Stop and remove the front door's containers, the MCP gateway's included (its volumes stay)
	$(GATEWAY_COMPOSE) rm -sf caddy-gateway authlimit authlimit-echo mcp-gateway casdoor casdoor-db

# These were `mcp-gateway-*` until the front door was more than the MCP gateway's (specs 017, 018). The old names still work, so a spec's quickstart or a habit does not break;
# no `##`, so `make help` lists the new names once. `mcp-gateway-smoke` keeps its name: it is the one check that is about MCP.
mcp-gateway-up: front-door-up
mcp-gateway-down: front-door-down
mcp-gateway-ca: front-door-ca
mcp-gateway-bootstrap: front-door-bootstrap

authlimit-build:  ## Build the authlimit service image (distroless, non-root, no shell)
	docker build -t authlimit:dev services/authlimit

# Runs as you, so the key files are yours (mode 600).
authlimit-keys: authlimit-build  ## Manage the signing keys outside the repo: ARGS=init (default) | "rotate --overlap 10m" | list
	@mkdir -p $(AUTHLIMIT_DIR) && chmod 700 $(AUTHLIMIT_DIR)
	@docker run --rm --user "$$(id -u):$$(id -g)" -v $(AUTHLIMIT_DIR):/work authlimit:dev keys $(or $(ARGS),init) --dir /work/keys

authlimit-up: front-door-up  ## Alias of front-door-up (Casdoor, authlimit x2, the MCP gateway, an echo stub, Caddy)

# specs/018. Needs `make up`, `make front-door-bootstrap` and `make front-door-ca`; web UI https://api.localhost:8443/.
authlimit-up-app: front-door-secrets front-door-init-data authlimit-keys-ensure  ## Like authlimit-up, with the real API (identity mode), the web client and a worker behind the door instead of the echo stub
	AUTH_MODE=identity AUTHLIMIT_UPSTREAM=api:8000 WEB_UPSTREAM=web:8080 $(GATEWAY_COMPOSE) --profile app up -d --build --no-deps casdoor-db casdoor authlimit authlimit-echo mcp-gateway api web agent-worker caddy-gateway

# The next `--profile app up` brings the API back in header mode.
authlimit-down-app: front-door-secrets  ## Stop what authlimit-up-app started, the API and its worker included
	$(GATEWAY_COMPOSE) --profile app rm -sf caddy-gateway authlimit authlimit-echo mcp-gateway casdoor casdoor-db api web agent-worker

authlimit-down: front-door-down  ## Stop the authlimit stack's containers (same as front-door-down)

# The bot as a container (profile `telegram`), the shape production runs it in. It reaches the front door by its public names, which Caddy's aliases resolve to Caddy itself, and trusts
# Caddy's local CA from the certificate `front-door-ca` exports. Caddy is recreated so /telegram/* goes to the container; `make front-door-up` later sends it back to a host bot.
telegram-up: front-door-ca  ## Run the Telegram bot as a container behind the front door (needs `make front-door-up` and TELEGRAM_BOT_TOKEN)
	TELEGRAM_UPSTREAM=telegram-bot:8081 TELEGRAM_CA_FILE=$(FRONT_DOOR_DIR)/caddy-root.crt $(GATEWAY_COMPOSE) --profile telegram up -d --build --no-deps telegram-bot caddy-gateway

telegram-down: front-door-secrets  ## Stop and remove the Telegram bot container
	$(GATEWAY_COMPOSE) --profile telegram rm -sf telegram-bot

# The Slack approvals bot as a container (profile `slack`; specs/030), the shape production runs it in, behind the front door like the Telegram bot. Slack must reach /slack/* on a PUBLIC address (a tunnel to
# the front door in development), and the app's request URLs are <SLACK_PUBLIC_URL>/slack/commands and /slack/interactivity.
slack-up: front-door-ca  ## Run the Slack approvals bot as a container behind the front door (needs `make front-door-up` and the SLACK_* settings, see .env.example)
	SLACK_UPSTREAM=slack-bot:8082 SLACK_CA_FILE=$(FRONT_DOOR_DIR)/caddy-root.crt $(GATEWAY_COMPOSE) --profile slack up -d --build --no-deps slack-bot caddy-gateway

slack-down: front-door-secrets  ## Stop and remove the Slack approvals bot container
	$(GATEWAY_COMPOSE) --profile slack rm -sf slack-bot

# The finance jobs as a container (profile `finance`; scripts/jobs/finance_jobs.py): the drop folder, the mail watcher on a timer and the daily bank check, behind the front door like the bots. It needs the front
# door (`make front-door-up`), the finance agent's settings in `.env` (`make finance-jobs-login` writes MAIL_WATCH_USERNAME and MAIL_WATCH_PASSWORD; SYSTEM_RUN_DOMAINS and SYSTEM_RUN_ROLES must name finance), and the API running as a container
# (`make up-app`) so a run it starts has a worker that serves finance.
finance-jobs-up: front-door-ca  ## Run the finance jobs as a container behind the front door: the drop folder in MinIO, the mail watcher, the daily bank check (see .env.example, "The finance jobs")
	FINANCE_CA_FILE=$(FRONT_DOOR_DIR)/caddy-root.crt $(GATEWAY_COMPOSE) --profile finance up -d --build --no-deps finance-jobs

# up-all's step: the container exits (code 2, then restarts) without MAIL_WATCH_TENANT, so it starts only when the shell or `.env` sets one.
finance-jobs-auto:  # internal: `make finance-jobs-up` when MAIL_WATCH_TENANT is set, else say how
	@if [ -n "$$MAIL_WATCH_TENANT" ] || grep -qs '^MAIL_WATCH_TENANT=[^[:space:]#]' .env; then $(MAKE) --no-print-directory finance-jobs-up; else echo "finance jobs not started: set MAIL_WATCH_TENANT=ecorp in .env, then make finance-jobs-up"; fi

# The service account's login is made once, in Casdoor's init file (`make mail-demo-setup` adds the account); this copies it into `.env` as lines (never `>>`: a last line with no newline got the text glued
# onto it) and starts the container with it. Safe to re-run: an up-to-date `.env` is not rewritten.
finance-jobs-login: front-door-init-data mail-demo-setup  ## Put the service account's login (MAIL_WATCH_USERNAME, MAIL_WATCH_PASSWORD) into .env from Casdoor's init file, never printing it, and start the finance jobs with it (TENANT=ecorp; ARGS=--dry-run says what would change); safe to re-run
	@$(PYTHON) -m scripts.tools.finance_login --init-data-dir $(FRONT_DOOR_INIT_DIR) --tenant $(or $(TENANT),ecorp) $(ARGS)
	@case " $(ARGS) " in *" --dry-run "*) ;; *) $(MAKE) --no-print-directory finance-jobs-auto ;; esac

finance-jobs-down: front-door-secrets  ## Stop and remove the finance jobs container
	$(GATEWAY_COMPOSE) --profile finance rm -sf finance-jobs

finance-jobs-logs:  ## Follow the finance jobs' log
	$(COMPOSE) --profile finance logs -f --tail=100 finance-jobs

##@ Front door: checks (manual)

# govulncheck inside the image the Dockerfile builds with, so it reports on the standard library that ships, not on whatever Go is installed here.
authlimit-vuln:  ## Known vulnerabilities reachable from authlimit's code, with the Go version its image is built with (needs Docker)
	docker run --rm -v $(CURDIR):/src -w /src/services/authlimit $$(sed -nE 's/^FROM (golang:[^ ]+) AS build$$/\1/p' services/authlimit/Dockerfile) \
		go run golang.org/x/vuln/cmd/govulncheck@v1.10.0 ./...

authlimit-test:  ## go vet and the authlimit service's tests with the race detector (specs/018; needs Go, no Docker)
	cd services/authlimit && go vet ./... && go test -race ./...

# CI fails when the committed file differs.
authlimit-generate:  ## Regenerate services/authlimit/internal/api from its openapi.json with oapi-codegen (needs Go and the network)
	cd services/authlimit && go generate ./...

# Run after `make front-door-ca` and `make front-door-bootstrap`, and after any change to the Casdoor digest.
mcp-gateway-smoke: front-door-secrets  ## End-to-end OAuth + MCP check against the running gateway stack (throwaway users); manual, never CI
	@. $(FRONT_DOOR_SECRETS) && export CASDOOR_ADMIN_PASSWORD && python -m scripts.checks.mcp_gateway_smoke --ca $(FRONT_DOOR_DIR)/caddy-root.crt

# Throwaway users. Run after `make authlimit-up`, `make front-door-ca` and `make front-door-bootstrap`.
authlimit-smoke: front-door-secrets  ## End-to-end check of the front door: sign-in, refusal, rate limit, revocation, replica kill, Casdoor outage, key rotation; manual
	@. $(FRONT_DOOR_SECRETS) && export CASDOOR_ADMIN_PASSWORD && $(GATEWAY_ENV) python -m scripts.checks.authlimit_smoke --ca $(FRONT_DOOR_DIR)/caddy-root.crt --keys-dir $(AUTHLIMIT_KEYS_DIR) --compose '$(GATEWAY_COMPOSE_CMD)' $(ARGS)

# specs/018. Run after `make authlimit-up-app`, `make front-door-bootstrap ARGS="--tenant ecorp --tenant other-co"` and `make front-door-ca`,
# with the worker on loadtest/fake_llm_server.py.
authlimit-web-check: front-door-secrets  ## The web page in a real browser (Playwright): sign in through Casdoor, chat, tenant isolation, sign out; manual
	@. $(FRONT_DOOR_SECRETS) && export CASDOOR_ADMIN_PASSWORD && python -m scripts.checks.authlimit_web_check --ca $(FRONT_DOOR_DIR)/caddy-root.crt $(ARGS)

# A checked route against a public one, alternating. Run after `make authlimit-up` and `make front-door-bootstrap`.
authlimit-latency: front-door-secrets  ## Time what the front door's check adds to a request (specs/018 SC-008): ARGS="-n 1000 --path /chat/sessions"
	@. $(FRONT_DOOR_SECRETS) && export CASDOOR_ADMIN_PASSWORD && python -m scripts.checks.authlimit_latency --ca $(FRONT_DOOR_DIR)/caddy-root.crt $(ARGS)

# Needs Go.
authlimit-mutants:  ## Apply each deliberate authlimit defect and require a test to fail (specs/018 SC-010); edits source in place, run on a clean tree
	python scripts/checks/authlimit_mutants.py
