-- The account a bank line's money went to or came from, where the bank prints it (docs/TOOL_PATTERNS.md 200). The payment trace compares it with the account a run asked for: the payee's
-- name is the one thing a redirected payment keeps. Empty for a line whose bank prints none, and for every line imported before this column existed; a later import of the same line may fill it
-- (the store never changes anything else of a line that is on file).
--
-- Existing deployments: the init run is for a NEW volume only; deploy/shared/appdata-migrate.sh applies this one to an existing database (every `up` and release). Re-runnable.
\connect appdata

ALTER TABLE fin_bank_lines ADD COLUMN IF NOT EXISTS counterparty_account TEXT NOT NULL DEFAULT '';
