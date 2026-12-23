-- The team mailbox's closed list of categories gains the finance domain's two: `vendor_bank_change` (a supplier says where to pay it: routed to the playbook `mail-vendor-bank-change`)
-- and `vendor_billing` (a supplier asks about a statement or an invoice: routed to `mail-vendor-question`). The list is a CHECK on `mail_items.category` (32-mail-items.sql), and re-running
-- the table's own creation script does not replace a CHECK, so an existing database keeps the old list until this runs; a new volume runs 32 and then this. Dropping then adding the
-- constraint in one transaction is safe to run again.
--
-- This script holds the CURRENT list and is edited in place when the list grows, not followed by a second script: it runs on every `up` and ADD CONSTRAINT checks the rows already
-- there, so a later script that widened the list would find this one failing on the first row of the newer category.
--
-- Existing deployments: deploy/shared/appdata-migrate.sh applies this one (every `up` and release).
\connect appdata

BEGIN;
ALTER TABLE mail_items DROP CONSTRAINT IF EXISTS mail_items_category_check;
ALTER TABLE mail_items ADD CONSTRAINT mail_items_category_check CHECK (category IN ('complaint', 'outage', 'lead', 'vendor_bank_change', 'vendor_billing', 'other'));
COMMIT;
