# Full two-way ERPNext ↔ QuickBooks Online (Accounting) sync: plan

Branch `feature/full-two-way-accounting`, cut from `integration-master` at 85ea483 (the merge of `feature/sandbox-complete`, PR #7; that branch was deleted after the merge).

- **QuickBooks:** sandbox "Sandbox Company US 6941", realm 9341458780939078, Automated Sales Tax on, multi-currency on (EUR).
- **ERPNext:** v15.128.0, site `site1.local`, company **US Test Co**. Earlier docs say `development.localhost`. This site's data was copied from that machine, so some document names in the older docs differ here.

## Sprint 15–17 Dec 2026 (current scope)

The CEO deadline replaces the 67–77 day plan with a 3-day sprint. **Only the items in this section are built now.** Everything else in this file is the **Backlog (after sprint)** (§B at the end). The phase sections below stay as design reference.

**Decisions (14 Dec, owner):** recommendations Q1–Q12 accepted (§9), with these notes:
- Q8: auto push of payments runs as a background job after commit (`enqueue_after_commit=True`). The setting is off by default.
- Q11: commits by `sonu kumar <sonu@8848digital.com>` with the Claude co-author line.
- Q12: tests are enabled on `site1.local`; Price List "Standard Selling USD" is created; test isolation is fixed so the full suite passes in one process.

| Day | Scope |
|---|---|
| **1 (15 Dec): Payment Entry push** | Receive → Payment (several invoices, partial); Pay → BillPayment (Check / CreditCard); customer advance → unapplied Payment; supplier advance → JE (Dr A/P vendor / Cr bank), linked later by a $0 BillPayment; PE against credit/debit notes → $0 link; deductions → JE inside the payment; multi-currency; cash accounts → Undeposited Funds; cancel (Payment → set to 0; BillPayment → delete, with comment and Sync Log first; payment before its JE); amend (Payment → same id; BillPayment → new); party and referenced documents pushed on demand; auto push (background, after commit), button, bulk push; SI advances table → payment linked in QBO; bug fix: pulled BillPayment cancel → delete; DocNumber / PaymentRefNum ≤ 21 helper for every reference number; echo skip by SyncToken. **Sync Issue "not supported yet"** for refunds (Pay → Customer, Receive ← Supplier), Employee / Shareholder parties and Internal Transfer |
| **2 (16 Dec): reconciliation both ways + Journal Entry** | Payment Ledger as the one source: every allocation change for a synced party (Payment Reconciliation, advances, credit/debit note allocation, JE allocation, Unreconcile Payment) → rebuild that QBO payment's lines and update it, including advances that came from QBO. "Update Outstanding for Self": unticked → applied to the original in QBO; ticked → unapplied, applied when reconciled later. QBO → ERPNext: a `LinkedTxn` change on Payment / BillPayment → `reconcile_against_document` (new link) or unreconcile (removed link), no PE amend. JE push (accounts through the Entity Map, created on demand; A/R and A/P `Entity`; one currency, mixed → Sync Issue; voucher types below; invoice references → $0 link; cancel → delete after its links; amend → update; auto push + button). JE pull (create, edit through financial hash → cancel + amend, delete → cancel; skip our own JEs) |
| **3 (17 Dec): masters both ways + regression** | ERPNext → QBO: Customer / Supplier name and docname rename, billing + shipping address, primary contact, payment terms, disabled; Address / Contact `on_update` / `on_trash` → push their party; Item rename, name and description, UnitPrice, PurchaseCost, disabled; Account rename and disabled; Payment Terms Template → Term. QBO → ERPNext: Customer / Vendor DisplayName (docname renamed only with the setting "Rename ERPNext documents from QuickBooks"), BillAddr + ShipAddr, contact, email, phone, terms, active; Item Name, Description, UnitPrice, active; Account Name, active. Conflict: the creator (Entity Map origin) wins, plus a Sync Issue `Conflict` with both versions. Then the 14 sprint scenarios, live, in `docs/SPRINT_RESULTS.md`; demo guide updated |

**JE voucher types (Day 2):**
- Pushed: Journal Entry, Bank Entry, Cash Entry, Credit Card Entry, Contra Entry, Write Off Entry, Credit Note, Debit Note, Opening Entry, Depreciation Entry.
- **Skipped with a Sync Log note:** Exchange Rate Revaluation and Exchange Gain Or Loss. Each system books its own gain/loss (QBO calculates realized gain/loss on its payments and revalues on its own), so pushing ERPNext's would book it twice.

**Safe defaults taken during the sprint** (written here as they are decided):
- Payment push is sent only when every referenced invoice, bill or note is in QBO or can be pushed now. Otherwise nothing is sent and a Sync Issue names the blocking document.
- A Payment Entry with a Sales Order / Purchase Order reference sends that amount as unapplied (QBO has no order link).
- A Payment Entry dated before the Sync Start Date is still pushed when asked (the button), but never by the auto push.
- Pull: a QuickBooks document whose DocNumber is an ERPNext document's name is imported only when that ERPNext document is linked to another QuickBooks record **and** belongs to another party (the naming series was reused). Anything less certain is still skipped as our own push.
- Pull: a QuickBooks payment that applies a credit to an invoice that is not in ERPNext fails with a Sync Issue naming the invoice. The credit is never spread over the other invoices.
- Pull: an item sold in fractional quantities moves to the unit "QuickBooks Unit" together with its Item Prices (1:1, same price).

**Status:** Day 1 ✅ done 14 Dec (one day early). Day 2 ✅ done 15 Dec (one day early). Evidence is in [SPRINT_RESULTS.md](SPRINT_RESULTS.md). After Day 2: full suite 339/339, E1–E6 ✅, `reconcile.run` 0 mismatches except 2 known items (Day 2 checks).

Each item below gives:
- its **state** (✅ done · ⚠️ partial · ❌ missing), with file and function;
- the **design**;
- **VERIFY** checks, run in the sandbox before building;
- an **effort** estimate in developer-days, including unit tests, a live sandbox run and the docs;
- **questions** for the owner, all collected in §9.

Phase 1 is fully designed, and its VERIFY checks have been run (§3). Phases 2–7 are designed to the level needed for estimates and decisions; each gets its own detailed design and VERIFY run when it starts.

---

## 0. Baseline (14 Dec 2026)

| Check | Result |
|---|---|
| Unit tests, run module by module (bench Python, `unittest`) | **274 / 276 pass.** The 2 errors are in `test_sandbox_complete.TestPaidDocumentEditAndVoid`: `Could not find Price List: Standard Selling USD`. This site lacks that record; the tests need it. |
| Unit tests, all modules in one process | 13 more failures in `test_sync_issues`. That module passes 16/16 on its own, so another module leaks state into it. To fix in Phase 1 (test hygiene). |
| `bench run-tests` | Refused: `allow_tests` is off on `site1.local` (Q12). |
| Settings | Connected, region US, AST on. Default Account = `Cash - UTC`. Auto push SI/PI on. Auto pull off. `last_pull_at` 2026-10-31. |

**Found while reading the code. Both are fixed in Phase 1:**

1. **Cancelling a pulled BillPayment's Payment Entry never removes it in QuickBooks.**
   - `qb_payment_hooks._void_in_quickbooks` sends `operation=void`, which QuickBooks rejects for BillPayment ("Operation void is not supported", §3 V6c).
   - The "set to 0" fallback only runs for `Payment`.
   - So the error goes to the Error Log and the BillPayment stays live.
2. **Pulled payments are booked to the bank account they were actually deposited to only by chance.**
   - `qb_payments.build_payment_entry` posts every pulled payment to `Quickbooks Setting.default_account` (`Cash - UTC`).
   - QuickBooks deposits them to `DepositToAccountRef`, which is mostly *Undeposited Funds*: $6,157.94 on the sandbox.
   - Party balances match (`reconcile.run`), but bank and cash balances can't.
   - Phase 1 handles the push side through the account link table (§4.2). The pull side follows the same table in Phase 3 (Deposit).

---

## 1. Entity coverage matrix (every QuickBooks Accounting entity)

Push = ERPNext → QBO; Pull = QBO → ERPNext. "Edit" = an edit on one side reaches the other. "Cancel/void" and "Delete" = a removal on one side reaches the other.

| QBO entity | ERPNext | Push | Pull | Edit | Cancel / void | Delete | Where (today) | Phase |
|---|---|---|---|---|---|---|---|---|
| Account | Account | ❌ | ⚠️ created on demand by name when a pulled doc needs it | ❌ | ❌ | ❌ | `qb_accounts.ensure_account` | 4 (push for JE in 2) |
| Attachable | File | ❌ | ❌ | – | – | – | – | 4 |
| Bill | Purchase Invoice | ✅ | ✅ | ✅ both ways (amend ↔ update / cancel + amend) | ERPNext → delete ✅ | ✅ both | `api.create_qb_bill_from_purchase_invoice`, `qb_pull` | – |
| BillPayment | Payment Entry (Pay) | ❌ | ✅ | QBO → ERPNext ✅ | ERPNext → QBO ❌ (bug, §0) | QBO → ERPNext ✅ | `qb_payments`, `qb_payment_hooks` | **1** |
| Budget | Budget | ❌ | ❌ | – | – | – | – | not planned |
| Class | Cost Center / Dimension | ❌ | ❌ | – | – | – | – | 4 |
| CompanyCurrency / ExchangeRate | Currency / Currency Exchange | – | ✅ | – | – | – | `qb_currency.pull_currencies` | – |
| CompanyInfo / Preferences | Settings | – | ✅ read | – | – | – | `api.test_connection`, `fetch_us_uses_ast` | – |
| CreditCardPayment | Payment Entry / JE | ❌ | ❌ | – | – | – | – | 3 |
| CreditMemo | Sales Invoice (return) | ✅ | ✅ | ✅ | ERPNext → delete ✅ | ✅ | `api.manual_create_credit_memo`, `qb_pull` | – |
| Customer | Customer | ✅ (create, edit, disable) | ✅ | ✅ | inactive ✅ | ❌ | `qb_masters`, `qb_customer_hooks`, `api.create_or_update_customer` | 4 (ShipAddr, Contact, delete, merge, sub-customers) |
| Department | Cost Center / Dimension | ❌ | ❌ | – | – | – | – | 4 |
| Deposit | Payment Entry / JE | ❌ | ❌ | – | – | – | – | 3 |
| Employee | Employee | ❌ | ❌ | – | – | – | – | 4 |
| Estimate | Quotation | ❌ | ❌ | – | – | – | – | not planned (ask) |
| Invoice | Sales Invoice | ✅ | ✅ | ✅ | ✅ void both ways | ✅ | `api.create_qb_invoice_from_sales_invoice`, `qb_pull` | 3 (write-off, rounding, StatementCharge) |
| Item | Item | ⚠️ name, type, accounts from settings | ✅ | ✅ | inactive ✅ | ❌ | `qb_masters.ensure_master`, `qb_master_push` | 4 |
| JournalEntry | Journal Entry | ❌ (only made by Phase 1 deductions and advances) | ❌ | – | – | – | – | **2** |
| Payment | Payment Entry (Receive) | ❌ (only $0 credit links: `qb_credits.apply_pushed_credit`) | ✅ | QBO → ERPNext ✅ | ERPNext → QBO ✅ (void → set to 0) | QBO → ERPNext ✅ | `qb_payments`, `qb_payment_hooks` | **1** |
| PaymentMethod | Mode of Payment | ❌ | ⚠️ created during the old payment sync | – | – | – | `api.get_or_create_mode_of_payment` | 1 (lookup for push) |
| Purchase (Expense / Check / CC) | paid Purchase Invoice / JE | ❌ (a paid PI is pushed as a *Bill*) | ✅ incl. card refunds | QBO → ERPNext ✅ | – | QBO → ERPNext ✅ | `qb_expenses` | 3 |
| PurchaseOrder | Purchase Order | ❌ | ❌ | – | – | – | – | not planned (ask) |
| RefundReceipt | return SI + PE (Pay) | ❌ | ❌ | – | – | – | – | 3 |
| SalesReceipt | POS / paid Sales Invoice | ❌ | ❌ | – | – | – | – | 3 |
| TaxAgency / TaxCode / TaxRate | Accounts + tax templates | – | ✅ per jurisdiction | – | – | – | `qb_pull` (tax rows), `api.get_us_tax_codes` | 5 |
| TaxPayment (sales tax payments) | Journal Entry | ❌ | ❌ | – | – | – | – | 5 (VERIFY entity) |
| Term | Payment Terms Template | ⚠️ matched by name on SI push | ❌ | – | – | – | `api.create_qb_invoice_from_sales_invoice` | 4 |
| TimeActivity | Timesheet | ❌ | ❌ | – | – | – | – | not planned |
| Transfer | Payment Entry (Internal Transfer) | ❌ | ❌ | – | – | – | – | **1** (push), 3 (pull) |
| Vendor | Supplier | ✅ (create, edit, disable) | ✅ | ✅ | inactive ✅ | ❌ | `qb_masters`, `qb_master_push` | 4 |
| VendorCredit | Purchase Invoice (return) | ✅ | ✅ | ✅ | ERPNext → delete ✅ | ✅ | `api.manual_create_vendor_credit`, `qb_pull` | – |
| ReimburseCharge, RecurringTransaction, JournalCode (FR), InventoryAdjustment | – | ❌ | ❌ | – | – | – | – | not planned |
| Reports API (TrialBalance, GeneralLedger) | GL | – | ❌ | – | – | – | – | 6 |

Infrastructure, already in place and reused by every phase:
- Entity Map (`qb_entity_map.record`)
- Sync Issue with auto-retry (`qb_issues`)
- Loop guard (`qb_doc_hooks.pull_in_progress`)
- Single HTTP path (`QuickBooksAPI.make_request`: requestid, 5010 retry, 610 `missing_ok`)
- CDC and query pull (`qb_pull`)
- Party reconciliation (`reconcile.run`)

---

## 2. Rules applied to every change (from the brief)

1. Every QuickBooks call goes through `QuickBooksAPI.make_request`. The test that forbids direct `requests.` calls stays green.
2. Every pushed or pulled record gets an Entity Map row, and the SyncToken is stored after every write.
3. Every failure becomes a Sync Issue with the right `error_type`. Nothing is skipped silently.
4. Loop guard: nothing done by a pull calls QuickBooks, and our own pushes come back as "Skipped (own push)" by SyncToken. Every new pull path gets a zero-API-call test.
5. Linked cancels, amends and submits run in one DB transaction, with rollback on failure.
6. Multi-currency is handled on every new document type.
7. Every new path gets a mocked unit test **and** a live sandbox run, with the evidence recorded in `docs/`.
8. After each phase: all tests pass, E1–E6 pass, `reconcile.run` shows 0 mismatches, and each logical change is committed separately.
9. VERIFY first. If QuickBooks behaves differently than assumed, adapt and report it.
10. Stop at the end of each phase with: what was built, the settings added, a manual test list, and the decisions needed.

---

## 3. Phase 1 VERIFY results (sandbox, 14 Dec 2026, minorversion 75)

Every record below was created through the API with fresh parties (`VERIFY P1 … 1214…`), then deleted. The parties were set inactive, so the next pull ignores all of it.

| # | Check | Result | Consequence for the design |
|---|---|---|---|
| V1 | One Payment, 2 invoices, partial: TotalAmt 120 → Inv 455 (100) + Inv 456 (20 of 50); DepositTo Checking (35); PaymentMethod Check | ✅ Inv 455 balance 0, Inv 456 balance 30, UnappliedAmt 0 | Line per reference with `LinkedTxn` |
| V2 | Unapplied Payment (no `Line`) 30, then a full update adding a line to Inv 456 | ✅ Created with UnappliedAmt 30. **AutoApplyPayments (on in Preferences) does not touch API payments**: the invoice stayed at 30. After the update, UnappliedAmt 0 and invoice 0 | Customer advance = unapplied Payment. A later allocation = full update with the stored SyncToken |
| V3 | Deduction as **JournalEntry** (Dr Bank Charges 5 / Cr A/R 5 with Entity = customer) linked in the Payment: TotalAmt 15, lines Inv 457 (20) + JE 461 (5) | ✅ invoice 0, UnappliedAmt 0 | Deductions can be a JE applied in the payment (proposal §4.6) |
| V3b | Deduction as **CreditMemo** (4) applied in the Payment: TotalAmt 36, lines Inv 458 (40) + CM 463 (4) | ✅ invoice 0. **AutoApplyCredit (on) does not touch API credit memos**: the invoice stayed at 40 after the CM was created | Alternative to V3. Also how ERPNext credit notes in PE references are sent |
| V10 | `PaymentRefNum` length | **21 characters max** ("You cannot enter more than 21 characters in the doc_num field"). 22 and 30 refused | Reference number cut to 21. The ERPNext name always goes in `PrivateNote` |
| V5 / F3 / F3b | `operation=void` on a Payment created by the API: without a method, with Check, and with Cash into Undeposited Funds | ❌ **Always** error 6000: "You can't void this credit card amount because this transaction doesn't have an outstanding credit card amount" | Void never works on this sandbox. Keep today's fallback (update to TotalAmt 0, no lines), or delete (Q4) |
| V12 | Full update of a Payment: 120 → 110, Inv 456 line 20 → 10 | ✅ SyncToken 0 → 1, invoice balance follows | Amend = update of the same Payment |
| V6 | BillPayment `PayType Check` (BankAccountRef Checking, DocNumber `ACC-PAY-2026-00098`) and `PayType CreditCard` (CCAccountRef Visa) on one Bill | ✅ both; the Bill is fully paid. DocNumber kept | PayType from the QBO type of the linked `paid_from` account |
| V6b | BillPayment with no `Line` (vendor advance) | ❌ error 2020 "Required parameter Line is missing" | A fully unallocated supplier payment can't be a BillPayment (G1, F2) |
| G1 | BillPayment TotalAmt 100 with one Bill line of 60 | ✅ the vendor balance becomes −40 (credit) | A partly allocated supplier payment = BillPayment with overpayment |
| G1b | Update that BillPayment to add a 2nd Bill (30) | ✅ Bill 2 paid, vendor balance −10 | A later supplier allocation = update of the BillPayment |
| F2 | Fully unallocated vendor advance as **JournalEntry** (Dr A/P with Entity = vendor 25 / Cr Checking 25), then a **$0 BillPayment** linking Bill (25) + JE (25) | ✅ JE accepted; the $0 BillPayment applied it; Bill 40 → 15 | Supplier advance = JE; allocated later through a $0 BillPayment |
| F2b | Vendor advance as a Check (`Purchase`) with an A/P line | ✅ accepted; vendor balance −7 | Possible, but linking it to a bill later was not tested. JE chosen (verified end to end) |
| V6c | `operation=void` on a BillPayment | ❌ "Operation void is not supported" | Cancel = delete (same as Bill, D12) |
| F1 | Delete BillPayment / Payment (Invoice + CreditMemo) / Transfer | ✅ Bill balance restored (50); invoice back to 40, credit memo RemainingCredit back to 4; Transfer deleted | Delete is clean, and QBO re-opens what was linked |
| V7 | EUR customer: invoice €100 at 1.10; Payment €60 at **1.12** into **USD Checking**; €40 at 1.12 into EUR Petty Cash | ✅ both accepted; invoice and customer balance 0 | Foreign-currency payment into a home-currency bank works. `CurrencyRef` + `ExchangeRate` from the PE |
| G3 | EUR deduction JE (Dr USD Bank Charges €2 / Cr A/R-EUR €2, ExchangeRate 1.12) linked in an EUR Payment (€48 + JE €2 = invoice €50) | ✅ invoice 0 | Deductions also work in foreign currency |
| G4 | EUR vendor advance JE (Dr A/P-EUR €10 / Cr USD Checking, rate 1.10) | ✅ vendor balance −€10 | Supplier advance JE works in foreign currency |
| V8 | Transfer Checking → Savings 10; `operation=void` | Created ✅; void ❌ "Operation void is not supported" | Internal Transfer cancel = delete |
| G2b | Transfer update (amount 9 → 8, date) | ✅ | Amend = update |
| G2 | Transfer USD Checking → EUR Petty Cash | ❌ error 6000 "You can only use one foreign currency per transaction" (no CurrencyRef sent) | Cross-currency transfer: Q6. Re-test with CurrencyRef + ExchangeRate when built |
| V9 | `void` then `delete` of JE 461 while Payment 462 applies it | Both accepted. **After the delete, QuickBooks quietly shrank the Payment's invoice line from 20 to 15**, and the invoice re-opened by 5 | Never delete a deduction JE without updating or removing its payment first. Cancel order: payment, then JE |

IDs used:
- Customers 100000021, 100000031, 100000041; Vendors 200000351, 200000361, 200000371 (all inactive).
- Invoices 455–458, 469, 473, 483; Payments 459–460, 462, 464–465, 470–471, 474, 485.
- JEs 461, 475, 484, 486; CreditMemo 463; Bills 466, 476, 479, 481; BillPayments 467–468, 477, 480; Transfers 472, 482; Purchase 478.

All deleted.

---

## 4. Phase 1: Payment Entry push (ERPNext → QBO). Design

### 4.1 State today

| Item | State | Where |
|---|---|---|
| PE Receive → Payment | ❌ | – |
| PE Pay → BillPayment | ❌ | – |
| Advances and later allocation | ❌ push. ✅ pull (`qb_payments.apply_payment`, reconcile on QBO link) | `qb_payments` |
| Deductions | ❌ | – |
| Credit note applied in ERPNext → $0 link | ⚠️ only for a return pushed with "Update Outstanding for Self" unticked | `qb_credits.apply_pushed_credit` |
| Multi-currency | ❌ push. ✅ pull | `qb_payments.build_payment_entry` |
| Auto push, button, bulk | ❌ | – |
| Cancel → void | ✅ Payment (void → set to 0). ❌ BillPayment (bug §0) | `qb_payment_hooks` |
| Amend → update | ❌ (before_insert clears the QuickBooks fields of amendments) | `qb_doc_hooks.clear_quickbooks_fields_on_amend` |
| Internal Transfer → Transfer | ❌ | – |
| References and party pushed on demand | ✅ helpers exist for SI, PI and masters | `qb_masters.ensure_master`, `api.create_qb_*` |
| Echo skip | ⚠️ the pull compares allocations (`qb_payments._same`), not the SyncToken | `qb_payments.apply_payment` |
| SI with allocated advances → link in QBO | ❌ | – |

### 4.2 New settings and fields

**Quickbooks Setting, new section "Payments → QuickBooks":**

| Field | Type | Default | Purpose |
|---|---|---|---|
| `auto_push_payment_entry` | Check | 0 | Auto Push Payment Entry on Submit |
| `account_links` | Table → **QuickBooks Account Link** (`erpnext_account` Link Account, `qbo_account_id` Data, `qbo_account_name` Data read-only, `qbo_account_type` Data read-only) | filled automatically (below) | ERPNext bank, cash, card or deduction account → QBO account |
| `deduction_mode` | Select: Journal Entry / Credit Memo | Journal Entry | how PE deductions are sent (Q2) |

**How an ERPNext account is resolved to a QBO account:**
1. The `account_links` row.
2. Else the Entity Map row (`Account`).
3. Else an active QBO account with **the same name** (`account_name`, e.g. "Checking - UTC" → "Checking") and a compatible currency. It is saved as a link row plus an Entity Map row, so the next time is a lookup.
4. Else a **Sync Issue "Missing Mapping"**: "Link ERPNext account X to a QuickBooks account in Quickbooks Setting → Account Links". Accounts are not created in QBO in Phase 1; that comes with JE push in Phase 2.

`Cash - UTC` has no QBO namesake. See Q1.

**Payment Entry custom fields** (fixtures, `no_copy`):
- `quickbooks_entity` (Select: Payment / BillPayment / JournalEntry / Transfer)
- `quickbooks_sync_token`
- `quickbooks_sync_error` (Small Text)
- `quickbooks_sync_status` gets the options *Deleted* and *Skipped*.
- `quickbooks_payment_id` / `quickbooks_bill_payment_id` stay; a new `quickbooks_transfer_id` and `quickbooks_journal_id` hold the other entities.
- A "QuickBooks" section is shown on the form.

**Entity Map:**
- `qbo_entity` gets the options `JournalEntry`, `Transfer` and `CreditApplication` (the last already exists).
- New field `link_role` (Select: *Main / Deduction / Advance / Advance Link / Credit Link*). One Payment Entry can own several QBO records: a payment, its deduction JE, its advance-link $0 BillPayment. `for_document()` returns the *Main* row.

### 4.3 Mapping: Receive (Customer) → QBO `Payment`

| QBO field | From ERPNext |
|---|---|
| `CustomerRef` | `qb_masters.ensure_master("Customer", party)` |
| `TxnDate` | `posting_date` |
| `TotalAmt` | `paid_amount` (party / `paid_from` account currency) |
| `CurrencyRef`, `ExchangeRate` | `paid_from_account_currency` and `source_exchange_rate`, when not the company currency (V7) |
| `DepositToAccountRef` | `paid_to` through the account links (§4.2) |
| `PaymentMethodRef` | `mode_of_payment` by name to QBO PaymentMethod (case-insensitive; "Cheque" ↔ "Check"); left out when there is no match |
| `PaymentRefNum` | `reference_no` or the PE name, cut to 21 (V10) |
| `PrivateNote` | `ERPNext <PE name>` + remarks (first 4,000 characters) |
| `Line[]` | one line per reference: Sales Invoice → `Invoice`; return Sales Invoice (negative allocation) → `CreditMemo` with the absolute amount (V3b); Journal Entry → `JournalEntry` once the JE is mapped (Phase 2), else a Sync Issue; Sales Order references have no QBO counterpart, so that amount stays unapplied |
| unallocated amount | stays as QBO `UnappliedAmt` (V2) |

### 4.4 Mapping: Pay (Supplier) → QBO `BillPayment`

| QBO field | From ERPNext |
|---|---|
| `VendorRef` | `ensure_master("Supplier", party)` |
| `TotalAmt` | `received_amount` (party / `paid_to` currency); `CurrencyRef`/`ExchangeRate` from `target_exchange_rate` |
| `PayType` | **CreditCard** when the linked QBO account of `paid_from` has AccountType *Credit Card* (`CreditCardPayment.CCAccountRef`), else **Check** (`CheckPayment.BankAccountRef`) (V6) |
| `DocNumber` | `reference_no` or the PE name, cut to 21 |
| `Line[]` | Purchase Invoice → `Bill`; return PI → `VendorCredit`; Journal Entry → `JournalEntry` (Phase 2) |
| unallocated, **partly** | `TotalAmt` > sum of lines: QBO holds the rest as vendor credit (G1) |
| unallocated, **fully** | BillPayment needs a line (V6b), so a **JournalEntry** "advance": Dr A/P (Entity = vendor) / Cr bank or card account, in the party currency with ExchangeRate (F2, G4). Entity Map `link_role = Advance` (Q3) |

### 4.5 Advances allocated later

**What triggers it:**
- **Payment Reconciliation**, and an **SI or PI submitted with allocated advances**: ERPNext `reconcile_against_document` → `update_reference_in_payment_entry` → `pe.save()` on the submitted PE. This fires `on_update_after_submit`, and a new hook there pushes the change.
- **Unreconcile Payment** changes references with direct SQL (`unlink_ref_doc_from_payment_entries`). A new hook on `Unreconcile Payment.on_submit` pushes each affected PE again.

**What is sent:**
- **Payment, and a BillPayment with overpayment:** a full update with the new `Line[]` and the stored SyncToken (V2, G1b). A 5010 re-reads and retries once (already in `make_request`).
- **Supplier JE advance:** one **$0 BillPayment** per PE, with role *Advance Link*, linking each Bill and the JE for the allocated amounts (F2). Later allocations update it; when nothing is allocated any more, it is deleted.
- **Advances that came from QBO** (a pulled advance later allocated in ERPNext): the same update is pushed to the QBO payment, following D1 (sync is fully two-way). See Q7.
- When the referenced invoice or bill isn't in QBO yet, it is pushed first (§4.8).

### 4.6 Deductions (proposal, Q2)

ERPNext `deductions` rows (write-off, discount, bank charges, rounding) are posted as a separate **QBO JournalEntry**, applied inside the payment:
- One JE per Payment Entry, one line per deduction account, plus one balancing line on the party's A/R or A/P account with `Entity` = the party.
- Debit or credit follows the GL entry ERPNext makes for the row, so the signs need no special cases.
- In party currency with `CurrencyRef`/`ExchangeRate`; the expense account can be in the home currency (V3, G3).
- The Payment or BillPayment gets a line `LinkedTxn JournalEntry` for the JE amount (V3, F2).
- Deduction accounts resolve through the same account links (§4.2). A missing one → Sync Issue Missing Mapping, and the payment is not pushed.
- A **negative** deduction on a Receive (a gain) gives a JE that *debits* A/R, so the payment would have to apply it like a charge. VERIFY during the build. If QBO refuses, it becomes a Sync Issue "Validation".

Why a JE and not a Credit Memo (V3b, the alternative):
- a JE keeps the amount on the same GL account as ERPNext;
- it doesn't need a QBO "discount" item for every account;
- it doesn't reduce sales income or touch AST sales tax.

The credit-memo route stays available as `deduction_mode = Credit Memo`, but only if you want it.

### 4.7 Credit notes applied in ERPNext → $0 link

| ERPNext event | QBO |
|---|---|
| PE references a credit note (return SI or PI with negative allocation) | `CreditMemo` / `VendorCredit` line in the Payment / BillPayment (V3b) |
| **Payment Reconciliation of a credit note against an invoice**: ERPNext submits a system-generated Journal Entry, `voucher_type` Credit Note or Debit Note, whose 2 rows reference the note and the invoice (`reconcile_dr_cr_note`) | new hook `Journal Entry.on_submit` → **$0 Payment** (Invoice + CreditMemo lines) / **$0 BillPayment** (Bill + VendorCredit), generalised from `qb_credits.apply_pushed_credit`. Entity Map row `CreditApplication` on the JE, role *Credit Link*. `on_cancel` → delete that $0 payment (F1: QBO re-opens both) |
| Return with "Update Outstanding for Self" unticked | unchanged: `apply_pushed_credit` |

### 4.8 Triggers, order, failures

| Event | Action |
|---|---|
| PE `on_submit` | when `auto_push_payment_entry`, or always for an amendment of a pushed PE (like D11) → push |
| Form button **QuickBooks → Push to QuickBooks**; list action **Push to QuickBooks** (bulk, background job above 20 rows) | push |
| PE `on_update_after_submit` (references changed), `Unreconcile Payment.on_submit` | update (§4.5) |
| PE `on_cancel` | in order: delete the advance-link $0 BillPayment, then remove the main record, then delete the deduction or advance JE (V9: never delete a JE that is still applied). **Payment:** void → set to 0 (V5; Q4). **BillPayment / Transfer:** delete (V6c, V8). The status becomes *Voided* / *Deleted*, and the Entity Map status is updated |
| PE amend + submit | **Payment:** the same QBO Payment is updated (it still exists, at $0; V12). **BillPayment / Transfer:** they were deleted on cancel, so a new record is created. The cancelled original's Entity Map row stays *Cancelled* / *Deleted in QuickBooks* |
| Sync Issue **Retry** | `_retry_push` gets a "Payment Entry" route |

**Push order** inside one push:
1. Party (`ensure_master`).
2. Every referenced SI / PI / return that has no `quickbooks_id`, pushed through the existing builders (`create_qb_invoice_from_sales_invoice`, `create_qb_bill_from_purchase_invoice`, `manual_create_credit_memo`, `manual_create_vendor_credit`).
3. Accounts resolved.
4. The deduction JE.
5. The Payment or BillPayment.
6. The SyncTokens stored on the PE and in the Entity Map.

**If a step fails:**
- QBO records already made by this push are removed again: the deduction JE is deleted. This is the compensation for the fact that the QBO writes can't share a DB transaction.
- The PE gets `quickbooks_sync_status = Error` and `quickbooks_sync_error`.
- A **Sync Issue** opens through `qb_issues.track_push("Payment Entry")`. `_push_failed` learns the Payment Entry entity.
- The submit itself is never blocked.

Auto push runs inside the submit request, like today's invoice push. Moving every auto push after commit is Phase 7 (Q8).

**Not pushed in Phase 1.** Each gets a clear Sync Issue, type *Validation*, "not supported yet (Phase 3)", and the submit goes through:
- Pay to a **Customer** (refund) and Receive from a **Supplier** (vendor refund): RefundReceipt / Deposit, Phase 3.
- Party type Employee / Shareholder / Student.
- A cross-currency Internal Transfer (G2; Q6).
- Payment Entries of a company other than the settings company: silently ignored, the same rule as the pull.

### 4.9 Internal Transfer → QBO `Transfer`

| QBO field | From ERPNext |
|---|---|
| `FromAccountRef`, `ToAccountRef` | `paid_from`, `paid_to` through the account links |
| `Amount` | `paid_amount` (same-currency accounts only, G2) |
| `TxnDate`, `PrivateNote` | `posting_date`; the PE name + remarks |

Cancel → delete; amend → new Transfer (G2b shows update works, but cancel has already deleted the original).

### 4.10 Echo and the pull side

- After every write, the SyncToken goes into the Entity Map and `Payment Entry.quickbooks_sync_token`.
- `qb_payments.apply_payment`: when the Entity Map row's SyncToken equals the record's SyncToken → **Skipped "own push"**, with no allocation compare and no writes. The same applies to payments reached through a document's `LinkedTxn` (`PullContext.pull_linked_payments`).
- A payment of ours that was **later edited in QBO** has a different SyncToken → the normal pull (re-allocate or amend). `desired_allocations` learns to count the PE's own deduction JE line as a credit, so a QBO-side edit doesn't break a PE that has deductions.
- JournalEntry and Transfer are not pulled yet (Phases 2 and 3). When they are, rows with `origin = ERPNext` and an equal SyncToken are skipped.
- New tests:
  - a pull of a pushed payment makes **zero** QBO calls and **zero** writes;
  - cancelling a pushed PE inside a pull (`in_quickbooks_pull`) makes zero calls;
  - reconciliation done by the pull (flags) makes zero calls.

### 4.11 Files

| File | Change |
|---|---|
| `qb_payment_push.py` (new) | builders (Payment, BillPayment, Transfer, deduction or advance JE, $0 links), `push_payment_entry` (whitelisted, `track_push`), `update_allocations`, `bulk_push_payment_entries`, `remove_pushed` |
| `qb_accounts.py` | `qbo_account_for(erpnext_account)` (links → Entity Map → name match → Missing Mapping), `payment_method_for(mode_of_payment)` |
| `qb_payment_hooks.py` | `on_submit`, `on_update_after_submit`, `on_cancel` rewritten (BillPayment and Transfer delete, linked JE order), `on_unreconcile` |
| `qb_credits.py` | `apply_pushed_credit` generalised for reconciliation JEs; `on_journal_entry_submit` / `on_journal_entry_cancel` |
| `qb_payments.py` | echo skip by SyncToken; deduction JE lines counted |
| `qb_issues.py` | Payment Entry in `_push_failed` / `_retry_push`; `quickbooks_url` for Transfer and JournalEntry |
| `hooks.py` | doc_events for Payment Entry, Journal Entry, Unreconcile Payment; `doctype_js` / `doctype_list_js` for Payment Entry |
| `public/js/payment_entry.js`, `payment_entry_list.js` (new) | button, bulk action, sync status indicator |
| doctypes / fixtures / patch | settings section and the Account Link child doctype; PE custom fields; Entity Map options and `link_role` |
| `tests/payments/test_push.py` (new) | payload snapshots (multi-invoice, partial, credit note, unapplied, overpaid BillPayment, JE advance, deductions, EUR), cancel and amend paths, echo, zero-call, failure compensation, allocation updates |

### 4.12 Effort

| Slice | Scope | Days |
|---|---|---|
| 1a | Settings, Account Link table, custom fields, Entity Map options, account and payment-method resolution | 1 |
| 1b | Receive → Payment (multi-invoice, partial, credit notes, unapplied, EUR), button, bulk, auto | 2 |
| 1c | Pay → BillPayment (Check / CreditCard, overpayment, JE advance) | 1.5 |
| 1d | Later allocation: reconciliation, SI/PI advances, unreconcile, pulled advances | 1.5 |
| 1e | Deductions (after Q2) | 1 |
| 1f | Credit-note reconciliation → $0 links | 0.5 |
| 1g | Cancel and amend; BillPayment cancel bug | 1 |
| 1h | Internal Transfer | 0.5 |
| 1i | Echo by SyncToken, pull adjustments, zero-call tests, test hygiene (§0) | 1 |
| 1j | Live sandbox run with fresh data, E1–E6, `reconcile.run`, evidence in docs | 1 |
| | **Total** | **11** |

---

## 5. Phase 2: Journal Entry push and pull

**State:** ❌ no JE push or pull.
- Journal Entries are created *by* the pull for cheque/expense payees that aren't vendors (`qb_expenses._build_journal_entry`), for credit applications (`qb_credits._allocation_entry`) and for exchange gain/loss (ERPNext itself).
- `quickbooks_id`, `quickbooks_entity` (Purchase / CreditApplication), `quickbooks_sync_token` and `quickbooks_doc_number` already exist on Journal Entry.

**Design:**
- **Push** ERPNext JE → QBO `JournalEntry`:
  - one line per account row (Debit / Credit `PostingType`);
  - `AccountRef` through the account links. Missing accounts are **created in QBO on demand**, with the QBO AccountType chosen through the reverse of the Account Type Map (`qb_accounts.DEFAULTS` + the settings table) and the ERPNext `account_currency`;
  - A/R and A/P rows send `Entity` (Customer / Vendor through `ensure_master`);
  - `DocNumber` = the JE name (≤ 21, Phase 7 strategy);
  - `TxnDate`, `PrivateNote` = `user_remark`.
- **Multi-currency:** QBO allows one foreign currency per JE plus the home currency (G2 shows the same rule on Transfer). JE `CurrencyRef` = the single foreign account currency, `ExchangeRate` = the row rate. When rows mix two foreign currencies, or the rows' exchange rates differ → Sync Issue "Validation: mixed currencies". Proposed split rule (Q13): split into one QBO JE per foreign currency, each balanced through an "ERPNext FX clearing" account.
- **Rows with `reference_type` Sales / Purchase Invoice:** push the JE, then a $0 Payment / BillPayment linking JournalEntry + Invoice / Bill (verified for payments in V3 and F2; to VERIFY for JE-originated links).
- **Per `voucher_type`** (proposal, Q14):

| voucher_type | Proposed |
|---|---|
| Journal Entry, Bank Entry, Cash Entry, Credit Card Entry, Contra Entry | push as JournalEntry |
| Credit Note / Debit Note | system-generated reconciliation → $0 link (Phase 1 §4.7); hand-made → JournalEntry + $0 link |
| Write Off Entry | JournalEntry + $0 link to the invoice |
| Opening Entry | skip; the go-live tool (Phase 6) |
| Depreciation Entry | JournalEntry (Phase 6, asset) |
| Exchange Rate Revaluation | skip by default; QBO revalues itself (Phase 6, Q19) |
| Exchange Gain Or Loss | skip: QBO books its own realized gain/loss on payments (V7). Pushing it would book it twice |
| Deferred Revenue / Deferred Expense | JournalEntry |
| JEs created by the pull (`quickbooks_entity` set) | never pushed |

- **Cancel:** VERIFY. V9 shows that both `void` and `delete` are accepted on JournalEntry, even while a payment applies it, and that QBO then shrinks the payment. Proposed: **delete** (void leaves a $0 JE behind), after removing the $0 links. **Amend:** update the same JE if it still exists, else create.
- **Pull** QBO `JournalEntry` → ERPNext JE:
  - accounts through the Entity Map or `ensure_account` (auto-create);
  - party from `Entity`;
  - create, edit (financial hash → cancel + amend + submit) and delete through CDC;
  - JEs with `origin = ERPNext` and an equal SyncToken are skipped;
  - zero-call test.

**VERIFY:**
- JE with `Entity` on A/R and A/P;
- a JE whose two foreign currencies are refused;
- void vs delete on a JE applied to an invoice;
- a $0 Payment linking JournalEntry + Invoice;
- `DocNumber` length on JournalEntry;
- creating an Account through the API (fields, sub-accounts).

**Effort:** 9–11 d. **Questions:** Q13, Q14.

---

## 6. Phase 3: remaining transaction types, both ways

| Item | State | Design | VERIFY | Days |
|---|---|---|---|---|
| Paid PI (`is_paid`) → QBO `Purchase` | ⚠️ pushed as a *Bill* (`create_qb_bill_from_purchase_invoice`), so QBO shows an open bill that ERPNext shows as paid. The pull maps Purchase → paid PI (`qb_expenses.apply_purchase`) | push paid PI as `Purchase` (`PaymentType` Cash / Check / CreditCard from `cash_bank_account` QBO type, `AccountRef` = that account); the Entity Map entity becomes Purchase, so the round-trip matches the pull; cancel → delete | Purchase delete vs void; item lines on a Purchase | 1.5 |
| POS / paid SI ↔ `SalesReceipt` | ❌ | push `is_pos` or fully paid-at-submit SI as SalesReceipt (`DepositToAccountRef` from the POS payment rows); pull SalesReceipt → SI with `is_pos` + payments; edit, void and delete as for Invoice | void on SalesReceipt; AST on SalesReceipt | 2.5 |
| `RefundReceipt` ↔ credit note with refund | ❌ | pull: return SI + PE Pay to customer; push: a return SI whose refund PE (Pay, Customer) exists → RefundReceipt. This also covers the Phase 1 gap "Pay to Customer" | linking a RefundReceipt to the original | 2 |
| `Deposit` pull (Undeposited Funds → Bank) | ❌; pulled payments land on `default_account` (§0 finding 2) | pull payments to the ERPNext account linked to `DepositToAccountRef` (account links); a QBO Deposit → Internal Transfer PE (Undeposited Funds account → bank) or a JE for other deposit lines; Receive from Supplier → Deposit with an A/P line; push side: decide (Q15) | the `DepositToAccountRef` that pulled payments use; Deposit lines linked to payments | 2 |
| `Transfer` pull ↔ PE Internal Transfer | ❌ | Transfer → PE Internal Transfer; edit → amend, delete → cancel; skip own pushes | – | 0.5 |
| `CreditCardPayment` pull | ❌ | card liability → bank: PE Internal Transfer (card account "Bank" type in ERPNext) | entity available in minorversion 75 | 0.5 |
| SI write-off, rounding, loyalty on push | ❌ (only item lines and tax are sent) | rounding adjustment → a line on a "Rounding" item mapped to Round Off; `write_off_amount` → the Phase 1 deduction JE linked by a $0 Payment; loyalty redemption → a discount line or JE (proposal after VERIFY, Q16) | QBO total and balance = ERPNext for each | 1.5 |
| Credit note with "Update Outstanding for Self" | ⚠️ the CM stays unapplied in QBO, but QBO AutoApplyCredit applies it to the oldest invoice (O10). The pull follows, so the balances match, but the target differs | when ERPNext later reconciles it, the Phase 1 §4.7 hook links it; when QBO auto-applies it first, the pull reconciles it in ERPNext (already done). Recommend turning off AutoApplyCredit (Q17) | – | 0.5 |
| Invoices with no item lines (StatementCharge, e.g. Invoice 42) | ❌ open Sync Issue O12 | fallback line on a "QuickBooks Statement Charge" non-stock item at the subtotal | – | 0.5 |
| Expense Claim → QBO | n/a: HRMS is not installed on this bench (`apps.txt`: frappe, erpnext) | built only if HRMS is added (Q18) | – | (1.5) |

**Effort:** 11–12 d.

---

## 7. Phases 4–7 (summary designs)

### Phase 4: masters, accounts, dimensions (13–15 d)

| Item | State | Design |
|---|---|---|
| Per-line accounts on pull | ⚠️ one `default_income_account` for all pulled SI lines (`qb_pull` ~l.709); expenses already use AccountRef | Item `IncomeAccountRef` / `ExpenseAccountRef` and line `AccountRef` through the Entity Map / `ensure_account`; the setting becomes the fallback |
| Item push fields | ⚠️ Name, Type, income/expense account from settings or heuristics (`qb_masters.item_payload`) | UnitPrice (Standard Selling price), PurchaseCost (Standard Buying), accounts from Item Default / Item Group through the account links, SKU = item_code; optional Item Group ↔ Category |
| Account push and edits | ❌ | create on demand (shared with Phase 2); rename, disable and parent change both ways through the Entity Map |
| Class / Department ↔ Cost Center / Dimension | ❌ | settings: which ERPNext dimension maps to Class and which to Department; line-level `ClassRef` and txn-level `DepartmentRef` both ways; masters pulled and created on demand |
| Payment Terms | ⚠️ name match only | Term push and pull (`DueDays`, `DayOfMonthDue`); Customer / Vendor `SalesTermRef` |
| Customer / Supplier | ⚠️ BillAddr, email, phone pushed; no ShipAddr, Contact doc, tax exemption | ShipAddr ↔ shipping Address; Contact both ways; `Taxable` / `ResaleNum` ↔ tax category or exemption; currency; credit limit stays ERPNext-only |
| Employee ↔ QBO Employee | ❌ | for expenses (Phase 3 Expense Claim) |
| Sub-customers (`ParentRef`, `BillWithParent`) | ❌ | proposal (Q20): sub-customer → Customer with a `quickbooks_parent_customer` link (no ERPNext hierarchy); BillWithParent → invoices billed to the parent |
| Merge in QBO | ❌ | CDC shows the merged record as Deleted plus the survivor updated; re-point the Entity Map, disable the merged ERPNext record, comment |
| Delete master in ERPNext | ❌ | `on_trash` → inactive in QBO |
| Disable with open documents | ⚠️ Sync Issue + manual (`qb_master_push.report_inactive_blocked`) | the hold flag is applied by the scheduler once the QBO balance is 0 |
| Duplicate names across types | ✅ Sync Issue (default) | optional setting to add a suffix such as " (C)" / " (V)" |
| Attachments (`Attachable`) | ❌ | setting, off by default; upload on push, download on pull for SI/PI/expenses |

### Phase 5: US tax completeness (5–6 d)

| Item | State | Design / VERIFY |
|---|---|---|
| Transaction ShipAddr | ❌ (only BillAddr) | push from `shipping_address_name`; AST computes from ship-to. VERIFY that AST tax changes with ShipAddr |
| Customer tax exemption | ❌ | `Taxable=false` + `ResaleNum` from ERPNext Tax Category / exemption fields |
| Line taxability | ⚠️ TAX/NON for the whole invoice (`qb_tax.sales_line_tax_code`) | per item (Item Tax Template / `is_taxable` flag); shipping taxability through a shipping item |
| AST OFF | ⚠️ code path exists (`us_sales_tax_code`); never run live | a second sandbox company, or temporarily turn AST off; run the full SI/CM set |
| Sales tax payments / adjustments | ❌ | VERIFY which entity exposes them in minorversion 75 (`TaxPayment`, read-only, or JournalEntry with TaxAgency). Pull → JE on the tax liability accounts |

### Phase 6: GL-level reconciliation, stock, revaluation (9–11 d)

- `reconcile.run` extended, read-only:
  - QBO Reports API `TrialBalance` and `GeneralLedger` per date range against ERPNext GL per mapped account (account links + Entity Map);
  - every difference listed per voucher;
  - plus bank, tax liability and inventory asset accounts.
- Stock GL (Delivery Note COGS, Purchase Receipt / SRBNB, Stock Entry, Stock Reconciliation, Landed Cost). Proposal (Q19): a **periodic summary JE** per account (daily or monthly setting) pushed to QBO through Phase 2. A per-voucher push would flood QBO and has no counterpart there.
- Exchange-rate revaluation: proposal (Q19). QBO owns *unrealized* gain/loss (its own Home Currency Adjustment). ERPNext revaluation JEs are not pushed. Realized gain/loss is booked by each system on its own payments.
- Asset depreciation → JE push (through Phase 2).
- Opening balances tool for go-live: export ERPNext open items and balances as a QBO opening JE + open invoices/bills, or the reverse.

### Phase 7: reliability (9–11 d)

| Item | State | Design |
|---|---|---|
| Auto push after commit | ❌ runs inside the submit (`qb_invoice_hooks.on_sales_invoice_submit`, …) | `frappe.enqueue(..., enqueue_after_commit=True)` for every auto push; the status shows *Queued* |
| QBO closing date | ⚠️ `qb_issues.classify` matches some texts | VERIFY the QBO error text and code when the books are closed; map it to `Closed Period` |
| DocNumber | ⚠️ the SI/PI name is sent as is. **Payment 21-character limit confirmed (V10)**; VERIFY Invoice / Bill / JE | strategy: keep the name when ≤ 21; else the last 21 characters plus a hash suffix; the full name always in PrivateNote and the Entity Map |
| Timezone | ⚠️ `qbo_datetime` uses the system TZ | tests around midnight IST vs US time; TxnDate from `posting_date`; CDC cursor in UTC |
| Fiscal Year missing | ❌ raw error | Sync Issue "Missing Mapping: Fiscal Year"; optional auto-create setting |
| Rounding on push | ❌ | Phase 3 rounding line |
| Webhooks | ❌ | `allow_guest` endpoint, HMAC `intuit-signature`, legacy + CloudEvents payloads, queue-only, return 200 fast; CDC stays as the sweep |
| Batch API | ❌ | 30 operations per request for bulk push and the initial export |
| Rate limits | ⚠️ 429 → `time.sleep(60)` even inside web requests | token bucket per realm (≈ 500/min, ≤ 10 concurrent); back off only in background jobs; a web request fails fast with a Sync Issue *Rate Limit* |
| Refresh-token expiry | ❌ | store `x_refresh_token_expires_in`; alert 14 days ahead; reconnect / disconnect flow |
| Notifications | ⚠️ dashboard only | email to Accounts Manager on new issues (digest); "pull not run in X minutes" banner |
| Role permissions | ⚠️ `frappe.only_for(System Manager, Accounts Manager)` | a role "QuickBooks Sync Manager" for Push / Retry / Ignore / Import |
| Cleanup | ❌ | scheduled deletion of Sync Log and resolved issues older than N days (setting) |

---

## 8. Summary of effort

| Phase | Days |
|---|---|
| 1 Payment Entry push | 11 |
| 2 Journal Entry push + pull | 9–11 |
| 3 Remaining transaction types | 11–12 |
| 4 Masters, accounts, dimensions | 13–15 |
| 5 US tax completeness | 5–6 |
| 6 GL reconciliation, stock, revaluation | 9–11 |
| 7 Reliability | 9–11 |
| **Total** | **67–77** |

---

## 9. Questions for the owner

**Needed before Phase 1 starts:**

| # | Question | Recommendation |
|---|---|---|
| Q1 | ERPNext `Cash - UTC` (the Default Account where pulled payments land) has no QBO namesake. Pushed receipts into it should go to: (a) **Undeposited Funds** (QBO account 4), (b) a new QBO bank account "Cash" (created by us), or (c) nowhere: a Sync Issue until you link it by hand? | **(a)**: it is what QBO itself does with received payments, so push and pull use the same pair |
| Q2 | Deductions (write-off, discount, bank charges): **JournalEntry** applied in the payment (V3, G3), or **CreditMemo** with a discount item (V3b)? | JournalEntry |
| Q3 | Fully unallocated supplier payment: **JournalEntry advance** (Dr A/P vendor / Cr bank), linked later through a $0 BillPayment (F2, G4); or don't push until it is allocated? | JournalEntry (the bank balance stays right in QBO) |
| Q4 | Cancel of a pushed customer Payment: QBO void always fails here (V5). Keep **set to 0** (record kept, amend updates the same id; today's behaviour), or **delete**? BillPayment and Transfer can only be deleted (V6c, V8), so their amend creates a new id. OK? | Set to 0 for Payment; delete for BillPayment and Transfer |
| Q5 | Pay to Customer (refund), Receive from Supplier, and Employee / Shareholder Payment Entries: a Sync Issue "not supported yet" until Phase 3? | Yes |
| Q6 | Cross-currency Internal Transfer (USD ↔ EUR) is refused by QBO without a currency (G2). Re-test with `CurrencyRef` + `ExchangeRate` during the build; if still refused → Sync Issue (or a Phase 2 JE)? | Re-test; JE fallback in Phase 2 |
| Q7 | When ERPNext allocates an advance that came **from QBO** (a pulled payment), push that allocation to the QBO payment? | Yes (D1: fully two-way) |
| Q8 | Auto push of payments: inside the submit like invoices today, or already **after commit** (a background job) for payments in Phase 1? Default of the new setting: off? | After commit for payments now; setting off by default |
| Q9 | Fix the pulled-BillPayment cancel bug (§0) in Phase 1 by **deleting** the BillPayment? | Yes |
| Q10 | Pulled payments' bank account (§0 finding 2): move it into Phase 1 (the pull uses the account links for `DepositToAccountRef`), or leave it for Phase 3 Deposit? | Phase 3, together with Deposits (moving it alone splits a payment and its deposit) |
| Q11 | Commits: the repo is owned by `sonu` and I run as root; past commits use `sonu kumar <sonu@8848digital.com>`. May I commit with that author identity, plus the Claude co-author line? | – |
| Q12 | Tests: may I set `allow_tests` on `site1.local` and create the Price List "Standard Selling USD" that two existing tests need? | Yes (otherwise rule 8 "all tests pass" can't be met on this site) |

**Needed before later phases:**

| # | Question |
|---|---|
| Q13 | JE with several foreign currencies: split per currency through an "ERPNext FX clearing" account, or a Sync Issue only? |
| Q14 | The per-`voucher_type` table in §5: confirm or change |
| Q15 | Deposit push: should ERPNext movements from Undeposited Funds / Cash to a bank create QBO Deposits, or stay Transfers? |
| Q16 | Loyalty redemption on push: a discount line, or a JE? |
| Q17 | Turn off QBO "Automatically apply credits" (O10)? |
| Q18 | Is HRMS planned (Expense Claim, Employee)? |
| Q19 | Stock GL: a periodic summary JE (daily or monthly?) vs per voucher. Unrealized FX: QBO owns it? |
| Q20 | Sub-customers: a flat Customer + parent link field, or another mapping? |
| Q21 | Estimates and Purchase Orders: in scope at all? |

---

## B. Backlog (after sprint)

Not built in the sprint. Designs are in §5–§7; questions in §9 (Q13–Q21).

- **Payments:** refunds (Pay → Customer as RefundReceipt / Check, Receive ← Supplier as Deposit); Employee / Shareholder Payment Entries; Internal Transfer → QBO Transfer (VERIFY results in §3: delete only; USD ↔ EUR refused); deduction mode "Credit Memo".
- **JE:** several foreign currencies in one JE (split rule, Q13).
- **Phase 3:** paid PI → Purchase; POS / paid SI ↔ SalesReceipt; RefundReceipt; Deposit pull and pulled payments on their real deposit account (§0 finding 2); Transfer pull; CreditCardPayment pull; SI write-off, rounding and loyalty on push; StatementCharge invoices (Invoice 42); Expense Claim (HRMS not installed).
- **Phase 4 (not in Day 3):** per-line accounts on pull; Item Group ↔ Category; account parent change; Class / Department ↔ Cost Center / Dimension; customer tax exemption; Employee; sub-customers; QBO merges; delete master → inactive; held "inactive" push once the balance is 0; duplicate-name suffix; attachments.
- **Phase 5:** US tax completeness (ShipAddr on transactions, exemption, per-line taxability, AST off, tax payments).
- **Phase 6:** Trial Balance / GL reconciliation, stock GL summary JEs, revaluation ownership, depreciation, opening balances tool.
- **Phase 7:** after-commit auto push for SI / PI (payments and JEs get it in the sprint), closed-period mapping, timezone tests, fiscal year issue, rounding, webhooks, Batch API, rate limiting, refresh-token alert, notifications, roles, cleanup.
