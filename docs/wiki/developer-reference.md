# Developer reference

How the connector is built: modules, hooks, scheduled jobs, DocTypes, the rules every change follows, and how to run the tests.

## 1. Modules

All in `quickbooks_connector/` (Python package of the app).

| Module | Purpose | Main functions |
|---|---|---|
| `api.py` | OAuth, `QuickBooksAPI.make_request`, invoice / bill / credit memo / vendor credit push, Sync All, token refresh, Sync Log | `get_authorization_url`, `oauth_callback`, `test_connection`, `refresh_tokens`, `create_qb_invoice_from_sales_invoice`, `create_qb_bill_from_purchase_invoice`, `manual_create_credit_memo`, `manual_create_vendor_credit`, `manual_amend_invoice`, `manual_amend_bill`, `on_cancel_remove_from_qb`, `log_action` |
| `qb_payment_push.py` | Payment Entry → Payment / BillPayment / JournalEntry | `push`, `push_payment_entry`, `bulk_push_payment_entries`, `push_in_background`, `create`, `update_allocations`, `remove_from_quickbooks`, `kind_of` |
| `qb_payment_hooks.py` | Payment Entry doc events → background push | `on_payment_entry_submit`, `on_payment_entry_update_after_submit`, `on_payment_entry_cancel` |
| `qb_payment_checks.py` | Payment Entry rules of QuickBooks (third currency, customer receipt into a credit card account, transfer between two foreign currencies): orange message on save, push fails with the rule and the fix; never blocks submit; local data only | `validate`, `check_before_push`, `problems`, `qbo_account_type` |
| `qb_pull.py` | QuickBooks → ERPNext pull of transactions | `pull_invoices`, `run_pull`, `scheduled_pull`, `start_import`, `run_import`, `import_entities`, `pull_one`, `PullContext`, `number_reused`, `allow_fractions` |
| `qb_payments.py` | Pull side of Payment / BillPayment | `apply_payment`, `desired_allocations`, `amend_payment`, `cancel_payment` |
| `qb_credits.py` | Credit / debit notes applied to invoices / bills, both ways | `link_credit_notes`, `already_applied`, `apply_pushed_credit` |
| `qb_expenses.py` | QuickBooks Purchase (expense, check, card credit) → Purchase Invoice or Journal Entry | `apply_purchase` |
| `qb_journal_push.py` | Journal Entry → JournalEntry, $0 Payment / BillPayment links (Reference Link, Credit Link) | `push`, `ensure_pushed`, `remove_from_quickbooks`, `is_reconciliation_entry` |
| `qb_journal_hooks.py` | Journal Entry and Unreconcile Payment events, button | `on_journal_entry_submit`, `on_journal_entry_cancel`, `on_unreconcile_submit`, `push_journal_entry` |
| `qb_links.py` | $0 Payment / BillPayment that links charges and credits | `sync_link`, `remove_link` |
| `qb_journal_pull.py` | QuickBooks JournalEntry → Journal Entry | `apply_journal`, `cancel_deleted` |
| `qb_payment_relink.py` | Pull: payment link changes → reconcile / unreconcile on the same Payment Entry | `relink`, `apply_journal_credits` |
| `reconcile_net.py` | Balance check: net balance per party and currency | `compare_net` |
| `reconcile_accounts.py` | Balance check: bank, card and Undeposited Funds balances vs the ERPNext GL | `compare_accounts`, `money_accounts`, `gl_balance` |
| `qb_bank_journals.py` | QuickBooks bank records pulled as Journal Entries (Deposit); shared create / amend / memo / cancel logic for bank records | `apply`, `apply_deposit`, `cancel_deleted`, `account_for`, `build` |
| `qb_bank_transfers.py` | QuickBooks Transfer, CreditCardPayment, sales tax payment → Internal Transfer Payment Entry or Journal Entry | `apply_transfer`, `apply_card_payment`, `sales_tax_payments` |
| `qb_transfer_push.py` | Internal Transfer Payment Entry → QuickBooks Transfer | `push_transfer`, `amount_fields` |
| `qb_refund_push.py` | Refund Payment Entry → Check (customer) / Deposit (supplier), $0 links to the notes | `push_refund`, `is_refund` |
| `qb_deleted.py` | Documents made in ERPNext whose QuickBooks record is deleted or voided there: pull keeps and flags or cancels them (setting); push sends them again as new records | `handle`, `handle_void`, `is_voided`, `resend_check`, `prepare_resend`, `after_push`, `rescan` |
| `qb_sales_receipts.py` | QuickBooks SalesReceipt → paid (POS) Sales Invoice | `add_payment`, `mode_of_payment` |
| `qb_purchase_push.py` | Paid Purchase Invoice (Is Paid) → QuickBooks Purchase: checks (fully paid, a Cash/Bank Account, no return, currency), the payload changes on top of the bill payload (`api.create_qb_bill_from_purchase_invoice`), payment type, amend | `is_purchase`, `check`, `apply_to_payload`, `amend` |
| `qb_sales_receipt_push.py` | Paid (POS) Sales Invoice → QuickBooks SalesReceipt: checks (one account, fully paid, no return, currency) and the payload changes on top of the invoice payload (`api.create_qb_invoice_from_sales_invoice`) | `is_sales_receipt`, `check`, `apply_to_payload` |
| `qb_refund_receipts.py` | QuickBooks RefundReceipt → credit note + refund Payment Entry | `make_refund_payment`, `amend`, `cancel_refunds` |
| `qb_masters.py` | Customer / Supplier / Item linking and creation | `ensure_master`, `find_qb_id`, `qb_name` |
| `masters/contractor.py` | 1099 contractors: Supplier `irs_1099` and `tax_id` ↔ Vendor `Vendor1099` and `TaxIdentifier` (masked tax IDs are never written to ERPNext) | `erp_values`, `qbo_values`, `add_to_payload`, `apply_pulled`, `new_supplier_fields` |
| `qb_master_push.py` | Supplier and Item edits → QuickBooks | `on_supplier_update`, `on_item_update`, `post_master` |
| `qb_customer_hooks.py` | Customer edits → QuickBooks | `on_customer_update`, `sync_customer_to_qb` |
| `qb_invoice_hooks.py` / `qb_purchase_hooks.py` | Sales / Purchase Invoice submit and cancel | `on_sales_invoice_submit`, `on_purchase_invoice_submit`, `…_cancel` |
| `qb_doc_hooks.py` | Shared hooks; the loop guard | `pull_in_progress`, `clear_quickbooks_fields_on_amend` |
| `qb_accounts.py` | Accounts both ways; payment accounts and methods | `ensure_account`, `qbo_account_for`, `payment_method_for` |
| `qb_currency.py` | Multi-currency | `party_account`, `apply_to_payload`, `pull_currencies` |
| `qb_tax.py` | UK VAT and US sales tax payloads | `get_region`, `purchase_line`, `tax_mismatch` |
| `qb_classes.py` | Classes ↔ cost centers, locations ↔ QuickBooks Location (optional) | `state`, `add_line_class`, `apply_header`, `apply_to_pulled`, `apply_to_journal_row`, `changes` |
| `qb_tax_masters.py` | Tax rates and tax codes → tax accounts and templates (one way) | `pull`, `pull_with_pull`, `start_sync`, `mapped_account`, `create_tax_account` |
| `qb_totals.py` | Lines below the items on push (discount, charges, rounding, write-off; US) and the total check after every push | `apply_sales_discount`, `apply_sales_charges`, `charge_item`, `apply_purchase_write_off`, `note_pushed`, `check_pushed` |
| `qb_address.py` | Addresses, US state codes, countries | `subdivision_code` |
| `qb_refs.py` | Reference numbers ≤ 21 characters | `doc_number`, `private_note` |
| `qb_entity_map.py` | Entity Map rows | `record`, `get`, `for_document`, `rows_for_document`, `is_own_push`, `set_status` |
| `qb_issues.py` | Sync Issues, retries, dashboard data | `track_push`, `record_failure`, `resolve`, `retry_issue`, `retry_due`, `retry_all_failed` |
| `reconcile.py` | Read-only open-balance check | `run` |

### Code layout

The top folder holds many long modules side by side. **New code goes into sub-packages by area.** Existing modules stay where they are until the refactor issue moves them (their dotted paths are used in `hooks.py`, scheduled jobs and saved settings, so they move with compatibility shims, in one PR of their own).

| Package | Holds | Existing modules it will take (refactor) |
|---|---|---|
| `core/` | QuickBooks client, Entity Map, Sync Issues, push locks and registry, reference numbers, loop guard, addresses, currency | `api.py` (client and OAuth part), `qb_entity_map`, `qb_issues`, `qb_push_lock`, `qb_push_registry`, `qb_refs`, `qb_doc_hooks`, `qb_address`, `qb_currency`, `qb_constants`, `test_guard` |
| `masters/` | Customer, supplier, item, **contractor**, **employee**, account, term, class and location sync | `qb_masters`, `qb_master_sync`, `qb_master_push`, `qb_master_pull`, `qb_terms`, `qb_item_accounts`, `qb_accounts`, `qb_classes` |
| `tax/` | Sales tax and VAT payloads, tax masters, lines below the items (discount, charges, rounding, write-off) | `qb_tax`, `qb_tax_masters`, `qb_totals` |
| `sales/` | Invoices, credit memos, sales receipts, refund receipts | `api.py` (invoice and credit memo push), `qb_invoice_hooks`, `qb_sales_receipts`, `qb_sales_receipt_push`, `qb_refund_receipts` |
| `purchases/` | Bills, vendor credits, purchase orders, expenses | `api.py` (bill and vendor credit push), `qb_purchase_hooks`, `qb_purchase_push`, `qb_purchase_order_push`, `qb_purchase_order_hooks`, `qb_expenses` |
| `payments/` | Payments, bill payments, credits, $0 links, refunds, transfers, card payments | `qb_payment_push`, `qb_payment_hooks`, `qb_payment_checks`, `qb_payments`, `qb_payment_relink`, `qb_payment_accounts`, `qb_credits`, `qb_links`, `qb_refund_push`, `qb_transfer_push`, `qb_bank_transfers` |
| `journals/` | Journal entries and bank records pulled as journals | `qb_journal_push`, `qb_journal_pull`, `qb_journal_hooks`, `qb_journal_links`, `qb_bank_journals` |
| `pull/` | The pull run, its context, scheduling, first import, deleted and voided records | `qb_pull`, `qb_deleted` |
| `attachments/` | **Files attached to documents** (new) | — |
| `reports/` | Balance checks, Trial Balance Check | `reconcile`, `reconcile_net`, `reconcile_accounts`, `reconcile_trial_balance` |

Unchanged: `hooks.py`, `install.py`, `repairs/`, `docs_tools/`, and the Frappe module folder `quickbooks_connector/quickbooks_connector/` (DocTypes, reports, workspace).

Rules for new code:

- One responsibility per file, about 300 lines, never more than 400. Split by what the code does.
- Tests mirror the package: `quickbooks_connector/tests/masters/test_contractor.py` tests `quickbooks_connector/masters/contractor.py`. Each test folder has an `__init__.py`.
- An existing module calls into a new package with one line (for example `qb_master_sync.erp_values` adds `masters.contractor.erp_values`). The logic lives in the new file.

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
| Every 5 minutes | `qb_pull.scheduled_pull` (when **Enable Auto Pull** is on), `qb_issues.retry_due` (when **Retry Failed Syncs Automatically** is on) |
| Hourly | `api.scheduled_token_refresh` |
| Daily | `api.scheduled_sync` (when **Enable Daily Auto Sync** is on) |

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
2. **minorversion 75**, from `qb_constants.MINOR_VERSION`.
3. **Entity Map row with the SyncToken** for every record pushed or pulled.
4. **Every failure becomes a Sync Issue** (`qb_issues.track_push` on push entry points, `record_failure` elsewhere). Issues survive a rollback of the failing request.
5. **Loop guard.** Pull code sets `frappe.flags.in_quickbooks_pull` and `doc.flags.from_quickbooks`; every push hook returns early on `qb_doc_hooks.pull_in_progress(doc)`. The pull skips records whose SyncToken matches our last push (`qb_entity_map.is_own_push`). Each new pull path has a test proving it makes no QuickBooks call from a hook.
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

During a test run, `frappe.enqueue` queues nothing (the job is recorded and dropped) and a call to Intuit fails at once. See `quickbooks_connector/test_guard.py`.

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

| Test module | Covers |
|---|---|
| `test_payment_push` | Payment Entry push, cancel, amend, echo, hooks |
| `test_guard` | Tests refused on a working site; no real job, no call to Intuit |
| `test_pull` | Pull guard, pull helpers, reused numbers, scheduling |
| `test_sandbox_complete` | Expenses, credits, currencies, payments pull, items, cancels |
| `test_sync_issues`, `test_entity_map` | Sync Issues, retries, Entity Map |
| `test_qb_masters`, `test_qb_tax`, `test_qb_address`, `test_uk_payload_snapshot`, `test_phase0` | Masters, tax, addresses, payload snapshots, Phase 0 fixes |

## 7. Bench commands

| Command | What it does |
|---|---|
| `bench --site <site> execute quickbooks_connector.reconcile.run` | Read-only balance check. |
| `bench --site <site> execute quickbooks_connector.qb_pull.run_pull` | One pull, as the button. |
| `bench --site <site> execute quickbooks_connector.docs_tools.publish_wiki.run` | Publishes this guide to the Wiki from `docs/wiki/`. |

## Related topics

- [Overview](overview.md)
- [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md)
- [Changelog](changelog.md)
