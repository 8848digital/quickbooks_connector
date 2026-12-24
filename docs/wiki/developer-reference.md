# Developer reference

How the connector is built: modules, hooks, scheduled jobs, DocTypes, the rules every change follows, and how to run the tests.

## 1. Modules

All in `quickbooks_connector/` (Python package of the app), grouped in sub-packages by area. Some modules that moved as a whole are still longer than 400 lines; they are split when next changed.

| Package | Module | Purpose |
|---|---|---|
| `core/` | `client` | `QuickBooksAPI.make_request` (the only HTTP path), QuickBooks faults, `test_connection`, `get_company_info`, US tax codes |
| | `oauth`, `oauth_pages` | Connect, `oauth_callback`, token refresh and cache, disconnect; the pages shown after the redirect |
| | `settings` | `get_settings` |
| | `sync_log` | Sync Log entries (`log_action`), sync status, clear logs |
| | `scheduler` | Hourly token refresh, daily sync |
| | `push_state`, `cancel` | Push bookkeeping shared by invoices and bills (reuse an earlier push, SyncToken); delete or void in QuickBooks on cancel |
| | `entity_map` | Entity Map rows: `record`, `get`, `for_document`, `rows_for_document`, `is_own_push`, `set_status` |
| | `issues` | Sync Issues, retries, dashboard data: `track_push`, `record_failure`, `resolve`, `retry_issue`, `retry_due`, `retry_all_failed` |
| | `push_lock`, `push_registry` | One push at a time per document; what was pushed from ERPNext |
| | `doc_hooks` | Shared hooks; the loop guard `pull_in_progress`, `clear_quickbooks_fields_on_amend` |
| | `refs`, `address`, `currency`, `constants` | Reference numbers ≤ 21 characters; addresses and US state codes; multi-currency; `MINOR_VERSION` |
| | `test_guard` | Refuses tests on a working site and blocks calls to Intuit during tests |
| `masters/` | `ensure` | Customer / Supplier / Item linking and creation on push: `ensure_master`, `find_qb_id`, `qb_name` |
| | `sync_push`, `push`, `sync_pull` | Two-way master sync: ERPNext edits → QuickBooks, QuickBooks changes → ERPNext |
| | `party_pull`, `item_pull`, `account_pull`, `first_import` | Customers, suppliers, items and accounts from QuickBooks; Sync All and the master import buttons |
| | `contractor` | 1099 contractors: Supplier `irs_1099` and `tax_id` ↔ Vendor `Vendor1099` and `TaxIdentifier` (masked tax IDs are never written to ERPNext) |
| | `employee`, `employee_push`, `employee_pull`, `employee_party`, `employee_payment` | Employees both ways (Entity Map entity Employee, snapshots, created on demand); Employee as a party: Journal Entry lines, Payment Entry → Check / Deposit, pulled expenses and deposits; QuickBooks A/R and A/P refused (#104) |
| | `accounts`, `item_accounts`, `terms`, `classes` | Accounts both ways, item income / expense accounts, payment terms, classes ↔ cost centers and locations |
| `tax/` | `payloads` | UK VAT and US sales tax payloads: `get_region`, `purchase_line`, `tax_mismatch` |
| | `masters` | Tax rates and codes → tax accounts and templates (one way) |
| | `totals` | Lines below the items (discount, charges, rounding, write-off) and the total check after every push |
| `sales/` | `invoice_push`, `bulk_push`, `manual` | Sales Invoice → Invoice; bulk push; manual amend and credit memo |
| | `invoice_hooks` | Sales Invoice submit and cancel |
| | `sales_receipt_push`, `sales_receipt_pull`, `refund_receipts` | Paid (POS) invoices ↔ SalesReceipt; RefundReceipt → credit note + refund |
| `purchases/` | `bill_lines`, `bill_push`, `bulk_push`, `manual` | Purchase Invoice → Bill; bulk push; manual amend and vendor credit |
| | `invoice_hooks` | Purchase Invoice submit and cancel |
| | `expense_push`, `expense_pull` | Paid Purchase Invoice ↔ QuickBooks Purchase (expense, check, card credit) |
| | `order_push`, `order_hooks` | Purchase Order → PurchaseOrder |
| `payments/` | `push`, `hooks`, `checks` | Payment Entry → Payment / BillPayment / JournalEntry; its document events; QuickBooks rules checked on save |
| | `pull`, `relink`, `first_import` | Payment / BillPayment → Payment Entry; link changes; the payment import |
| | `credits`, `links`, `accounts` | Credit and debit notes applied both ways; $0 link payments; payment accounts |
| | `refund_push`, `transfer_push`, `bank_transfers` | Refunds, Internal Transfers, Transfer / CreditCardPayment pull |
| `journals/` | `push`, `pull`, `hooks`, `links`, `bank_journals` | Journal Entry both ways, its events and button, $0 links, bank records pulled as journals (Deposit) |
| `pull/` | `run`, `first_import`, `fetch`, `specs` | The pull run (button and every 5 minutes), the first import, CDC queries, what each entity pulls into |
| | `context`, `builder`, `lookups`, `documents`, `edits`, `taxes` | Building, amending and checking the ERPNext document from a QuickBooks record |
| | `deleted` | Records deleted or voided in QuickBooks: flag or cancel, send again |
| `reports/` | `reconcile`, `net_balances`, `account_balances`, `trial_balance` | Read-only balance checks and the Trial Balance Check |
| `attachments/` | — | Files attached to documents (next feature) |

Not moved: `hooks.py`, `install.py`, `patches/`, `repairs/`, `maintenance/`, `docs_tools/`, `commands/`, `utils/`, `fixtures/`, `templates/`, `config/` and the Frappe module folder `quickbooks_connector/quickbooks_connector/` (DocTypes, reports, page, workspace).

### Old module paths

Until #99 the code was in long modules at the top of the package (`api.py`, `qb_pull.py`, `qb_*.py`, `reconcile*.py`). #99 kept a shim at each old path; #102 removed them.

- Only `quickbooks_connector.api.oauth_callback` stays: it is the OAuth redirect URI registered with Intuit. `api.py` holds that one name.
- `scheduler_events` name the new paths. The patch `patches/move_scheduled_jobs.py` renamed the four Scheduled Job Type rows on migrate, keeping their last run, Stopped flag and Scheduled Job Log history. Preview it with `bench --site <site> execute quickbooks_connector.patches.move_scheduled_jobs.run`.
- `tests/test_old_paths.py` fails if any file of the app (Python, JS, JSON, HTML, `patches.txt`) names a removed module, an `api` name other than `oauth_callback`, or imports `api`. It also checks that every path in `hooks.py`, `patches.txt` and the JS files resolves.
- Local import names such as `from quickbooks_connector.tax import payloads as qb_tax` are only names, not old paths, and are fine.
- Older notes in `docs/` (manual test logs, plans) keep the old paths as a record; those `bench execute` lines no longer run.

### Code layout

Rules for new code:

- One responsibility per file, about 300 lines, never more than 400. Split by what the code does.
- Tests mirror the package: `quickbooks_connector/tests/masters/test_contractor.py` tests `quickbooks_connector/masters/contractor.py`. Each test folder has an `__init__.py`. Tests that cover several areas stay in `tests/`.

## 2. Hooks

| DocType | Events |
|---|---|
| Sales Invoice | `before_insert` (clear QuickBooks fields on amend), `on_submit`, `on_cancel` |
| Purchase Invoice | `before_insert`, `on_submit`, `on_cancel` |
| Payment Entry | `before_insert`, `validate`, `on_submit`, `on_update_after_submit`, `on_cancel` |
| Journal Entry | `before_insert` |
| Customer / Supplier / Item | `on_update` |

Client scripts: `public/js/quickbooks_setting.js`, `sales_invoice.js`, `purchase_invoice.js`, `payment_entry.js` and the three `*_list.js` files.

## 3. Scheduled jobs

| Schedule | Job |
|---|---|
| Every 5 minutes | `qb_pull.scheduled_pull` → `pull/run.scheduled_pull` (when **Enable Auto Pull** is on), `qb_issues.retry_due` → `core/issues.retry_due` (when **Retry Failed Syncs Automatically** is on) |
| Hourly | `api.scheduled_token_refresh` → `core/scheduler` |
| Daily | `api.scheduled_sync` → `core/scheduler` (when **Enable Daily Auto Sync** is on) |

The jobs are registered under their old paths (see [Old module paths](#old-module-paths)).

Payment Entries are pushed by `frappe.enqueue(..., queue="short", enqueue_after_commit=True, job_id="quickbooks_pe_<name>", deduplicate=True)`. Imports run on the `long` queue.

## 4. DocTypes

| DocType | Purpose |
|---|---|
| Quickbooks Setting | Connection, options, Account Links, Account Type Map. One record. |
| QuickBooks Entity Map | One row per linked record: ERPNext doctype and name, QuickBooks entity and ID, origin (Created In), status, SyncToken, last direction, **Link Role** (Main, Deduction, Advance, Advance Link, Credit Link, Reference Link). |
| QuickBooks Location | A QuickBooks Location (Department): name, QuickBooks ID, disabled. The values of the accounting dimension **QuickBooks Location**. |
| QuickBooks Sync Issue | Failures; also the retry queue (`next_retry_at` after 1, 5, 30, 120, 360 minutes). |
| Quickbooks Sync Log | Every QuickBooks call and its result. |
| QuickBooks Account Link / QuickBooks Account Type Map | Child tables of the settings. |

Custom fields (prefix `quickbooks_`) are on Customer, Supplier, Item, Account, Sales Invoice, Purchase Invoice, Payment Entry and Journal Entry; all are `no_copy` and read-only.

## 5. Rules every change follows

1. **One HTTP path.** Every QuickBooks call goes through `QuickBooksAPI.make_request` (token, `requestid`, retry on 5010 and timeouts, Fault inside HTTP 200 treated as an error). A test fails on any `requests.` call elsewhere, except the two OAuth token posts.
2. **minorversion 75**, from `core/constants.MINOR_VERSION`.
3. **Entity Map row with the SyncToken** for every record pushed or pulled.
4. **Every failure becomes a Sync Issue** (`core/issues.track_push` on push entry points, `record_failure` elsewhere). Issues survive a rollback of the failing request.
5. **Loop guard.** Pull code sets `frappe.flags.in_quickbooks_pull` and `doc.flags.from_quickbooks`; every push hook returns early on `core/doc_hooks.pull_in_progress(doc)`. The pull skips records whose SyncToken matches our last push (`core/entity_map.is_own_push`). Each new pull path has a test proving it makes no QuickBooks call from a hook.
6. **Never block an ERPNext save.** Push failures are recorded, not raised, from document events.
7. **Delete only after a record.** Before deleting a QuickBooks record, `_record_qb_deletion` writes a Comment and a Sync Log entry.

## 6. Tests

Tests mock QuickBooks; the live checks run on a sandbox company.

:::caution
Run the tests only on a **test site**, never on a site that is connected to QuickBooks or used by people. The tests stop at once on a site without `quickbooks_test_site: 1` in its site config. Keep `allow_tests` off on working sites, so `run-tests` refuses them too.
:::

```bash
# make a test site once (asks for the MariaDB root password)
bench new-site qbtest.local --install-app erpnext --install-app quickbooks_connector
bench --site qbtest.local set-config allow_tests true
bench --site qbtest.local set-config quickbooks_test_site 1
bench --site qbtest.local set-config pause_scheduler 1

# all tests of the app
bench --site qbtest.local run-tests --app quickbooks_connector

# one module
bench --site qbtest.local run-tests --module quickbooks_connector.tests.payments.test_push
```

During a test run, `frappe.enqueue` queues nothing (the job is recorded and dropped) and a call to Intuit fails at once. See `quickbooks_connector/core/test_guard.py`.

The test site needs no setup by hand. The first run gives a blank site:

- ERPNext's test setup (setup wizard, company *Wind Power LLC*);
- the connector's fixtures (`quickbooks_connector/tests/fixtures.py`): company **US Test Co** (abbr UTC) with Checking, Savings, EUR Petty Cash, Mastercard, Visa, Advertising and Debtors EUR, EUR enabled, and a Quickbooks Setting that is not connected (realm `TEST-REALM`).

The tests use no data of a working site. A test that needs a customer, an item or a price list makes it with the helpers in `fixtures.py`.

Run the whole app: some modules share caches with the modules that run before them, so a single module (`--module`) can fail where the full run passes.

To test a branch without checking it out in `apps/quickbooks_connector` (a running site uses that folder), put a worktree of the branch first on the path:

```bash
git -C apps/quickbooks_connector worktree add /path/to/worktree <branch>
PYTHONPATH=/path/to/worktree bench --site qbtest.local run-tests --app quickbooks_connector
```

Tests mirror the packages: `tests/<package>/test_<module>.py`. The main ones:

| Test module | Covers |
|---|---|
| `tests/payments/test_push` | Payment Entry push, cancel, amend, echo, hooks |
| `tests/core/test_guard` | Tests refused on a working site; no real job, no call to Intuit |
| `tests/pull/test_run` | Pull guard, pull helpers, reused numbers, scheduling |
| `tests/core/test_issues`, `tests/core/test_entity_map` | Sync Issues, retries, Entity Map |
| `tests/masters/test_ensure`, `tests/tax/test_payloads`, `tests/core/test_address`, `tests/tax/test_uk_payload_snapshot` | Masters, tax, addresses, payload snapshots |
| `tests/test_sandbox_complete`, `tests/test_phase0` | Across areas: expenses, credits, currencies, payments pull, items, cancels, Phase 0 fixes |
| `tests/test_old_paths` | Every old module path, and every path in `hooks.py`, `patches.txt` and the JS files, still resolves |

## 7. Bench commands

| Command | What it does |
|---|---|
| `bench --site <site> execute quickbooks_connector.reports.reconcile.run` | Read-only balance check. |
| `bench --site <site> execute quickbooks_connector.pull.run.run_pull` | One pull, as the button. |
| `bench --site <site> execute quickbooks_connector.docs_tools.publish_wiki.run` | Publishes this guide to the Wiki from `docs/wiki/`. |

## Related topics

- [Overview](overview.md)
- [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md)
- [Changelog](changelog.md)
