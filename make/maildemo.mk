# The mail demo (specs/034, Part 3): the catalog's emails (scenarios/mail/) through Mailpit and the real watcher, on the development stack only.
# Every command refuses unless ENVIRONMENT=dev; none of them answers a pause (a person does, in the web client).

##@ Mail demo

# The host signs in at the front door, whose certificate Caddy's local CA signed (`make front-door-ca` exports it).
MAIL_DEMO := FRONT_DOOR_INIT_DIR=$(FRONT_DOOR_INIT_DIR) CHANNEL_CA_FILE=$(FRONT_DOOR_DIR)/caddy-root.crt python -m scripts.tools.mail_demo

mail-demo-setup:  ## Start Mailpit, add the demo's people and roles to Casdoor (checked by signing in) and print the .env lines; safe to re-run
	$(COMPOSE) --profile mail-demo up -d mailpit
	$(MAIL_DEMO) setup --init-data-dir $(FRONT_DOOR_INIT_DIR)

mail-demo-list:  ## The catalog of emails and scenarios: BY=domain groups by team, COVERAGE=1 prints domain against outcome
	$(MAIL_DEMO) list $(if $(BY),--by $(BY)) $(if $(COVERAGE),--coverage)

mail-demo-plan:  ## What a scenario sends and expects, and the settings the stack lacks for it: SCENARIO=01
	$(MAIL_DEMO) plan --scenario $(SCENARIO)

mail-demo:  ## Send a scenario's emails and run its passes, then expected against actual: SCENARIO=01 or DOMAIN=support, REPEAT=1 resends the same ids, AGE=3d backdates
	$(MAIL_DEMO) run $(if $(SCENARIO),--scenario $(SCENARIO)) $(if $(DOMAIN),--domain $(DOMAIN)) $(if $(REPEAT),--repeat) $(if $(AGE),--age $(AGE))

mail-demo-pass:  ## One watcher pass and nothing sent (the retry, or the pass after a wait)
	$(MAIL_DEMO) pass

mail-demo-status:  ## The last demo run's emails: checks, route, the run and who may answer it: REF=<ref or file>
	$(MAIL_DEMO) status $(if $(REF),--ref $(REF))

mail-demo-reply:  ## The team's reply in an email's thread, from the mailbox: REF=<ref or file>
	$(MAIL_DEMO) reply --ref $(REF)

mail-demo-reset:  ## List the demo's rows (its mailbox's mail, its runs, what they wrote); CONFIRM=1 deletes them and Mailpit's messages; TENANT=maildemo clears the old organization
	$(MAIL_DEMO) reset $(if $(CONFIRM),--confirm) $(if $(TENANT),--tenant $(TENANT))
