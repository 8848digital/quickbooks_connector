# Payment and Journal Entry integration: gap audit (15 Dec 2026)

Scope: Payment Entry, advances, reconciliation and Journal Entry, in both directions. The audit itself did not change code. Decisions are in §6. §7 lists the fixes built after the decisions, with the live results.

Sources: the code on `feature/day2-reconcile-journal` (f3b5f13), the unit tests, [FULL_TWO_WAY_PLAN.md](FULL_TWO_WAY_PLAN.md), [SPRINT_RESULTS.md](SPRINT_RESULTS.md), and new sandbox checks run today (§2).

## 1. Matrix

**Status values**
- **Done+tested:** the code is there and a live sandbox run passed. The run ID is in the "Test" column (L, R, J, P = Day 1 and Day 2 in SPRINT_RESULTS.md; A, B, C, X = today, §2).
- **Done not tested live:** the code is there, with a unit test only.
- **Not supported (Sync Issue):** the connector refuses with "Not supported yet: …" and opens a Sync Issue. Nothing is sent.
- **Missing:** nothing happens. No Sync Issue. The two systems differ.
- **Broken:** the code tries, but the result is wrong.

E→Q = ERPNext to QuickBooks (push). Q→E = QuickBooks to ERPNext (pull). "–" = not applicable.

### 1.1 Payment Entry

| Case | E→Q | Q→E | Create | Edit | Cancel / void / delete | Multi-currency | Status | Code | Test |
|---|---|---|---|---|---|---|---|---|---|
| Receive, customer, against invoices (full, partial, several) | Payment | PE | ✅ both | E→Q: allocation change rewrites lines ✅ · Q→E: amount → amend ✅, link → re-link, no amend ✅ | E→Q: cancel → Payment set to $0 ✅ · Q→E: delete → PE cancelled ✅ · Q→E void: code only | E→Q ✅ (L7) · Q→E ✅ (X3) | **Done+tested**. The bank account on Q→E was **Broken** (G1): **fixed** in b5c60c3 (§7) | `qb_payment_push.create`, `update_allocations`, `remove_from_quickbooks` · `qb_payments.apply_payment`, `cancel_payment` · `qb_payment_relink.relink` | L1, L8, L11, P1, A1–A3, X3 · `test_payment_push.TestReceive`, `test_payment_relink` |
| Pay, supplier, against bills (Check / credit card) | BillPayment | PE | ✅ both | E→Q ✅ · Q→E: amount → amend ✅ (X4), link → re-link ✅ (A2) | E→Q: delete ✅ (L9) · Q→E: delete → cancel ✅ (A3) | E→Q ✅ (unit) · Q→E via the same code as Receive | **Done+tested**. Bank / card account on Q→E: **fixed** in b5c60c3 (G1, §7) | as above, spec `BillPayment` | L5, L9, A1–A3, X4 · `TestPay`, `test_pulled_bill_payment_is_deleted_not_voided` |
| Internal Transfer | Not sent | QBO Transfer not pulled | – | – | – | – | **Not supported (Sync Issue)** E→Q · **Missing** Q→E | `qb_payment_push.kind_of` | `test_unsupported_kinds_raise_clear_reason` |
| Refund paid to a customer (Pay → Customer) | Not sent | QBO RefundReceipt not pulled | – | – | – | – | **Not supported (Sync Issue)** E→Q · **Missing** Q→E | `kind_of` | same |
| Refund received from a supplier (Receive ← Supplier) | Not sent | Card refund (Purchase credit) ✅ · cheque / deposit refund not pulled | – | – | – | – | **Not supported (Sync Issue)** E→Q · card refund **Done+tested** (Day 1 sprint), other refunds **Missing** | `kind_of`, `qb_expenses` | `test_card_refund_*` |
| Employee / Shareholder party | Not sent | – | – | – | – | – | **Not supported (Sync Issue)** | `kind_of` | `test_unsupported_kinds_raise_clear_reason` (Employee only) |
| Against Sales Order / Purchase Order | Sent as unapplied money (QBO has no order link) | – | ✅ | later allocation to the invoice rewrites lines ✅ | ✅ | ✅ | **Done+tested** (by design: unapplied) | `reference_lines` | C5 (no unit test) |
| Against Journal Entry | JE pushed first, then a JournalEntry line in the Payment | A Payment line on a pulled Journal Entry reconciles it: a credit against the invoice / bill, a charge against the Payment Entry (G4, `qb_journal_links`) | ✅ E→Q | ✅ E→Q | ✅ E→Q | one currency only | E→Q **Done+tested** · Q→E **Done+tested** (G4, 16 Dec) | `reference_lines`, `qb_journal_push.ensure_pushed` · `qb_payments.desired_allocations` | J5 · `TestPaymentPaysJournal` |
| With deductions (write-off, discount, charges) | Deduction JournalEntry applied inside the Payment | Own deduction line counts as money ✅ | ✅ | ✅ | E→Q: payment first, then JE ✅ · Q→E: Payment deleted in QBO → PE cancelled and the deduction JE deleted in QBO (G6, 16 Dec) | ✅ (plan §3, VERIFY row G3) | **Done+tested** (deleted in QBO: G6 fixed) · deductions on a supplier advance and net-positive deductions **Not supported (Sync Issue)** | `push_deduction_journal`, `_deduction_lines` · `qb_payments._deduction_credits` | L3, L10, A3 · `test_deduction_*`, `test_own_deduction_journal_line_counts_as_allocation` |
| With taxes | Not sent | – | – | – | – | – | **Not supported (Sync Issue)** | `kind_of` | none |
| Advance booked in a separate party account | Not sent | – | – | – | – | – | **Not supported (Sync Issue)** | `kind_of` | none |
| Multi-currency (EUR party, USD bank) | CurrencyRef + ExchangeRate | PE in the party currency at the QBO rate | ✅ | E→Q ✅ · Q→E: a link change in foreign currency amends (no re-link) | ✅ | – | **Done+tested** | `party_currency_and_rate`, `build_payment_entry`, `qb_payment_relink.__link_only` | L7, X3 · `test_eur_payment_carries_currency_and_rate` |
| Posting date in a closed period | QBO error → Sync Issue "Closed Period" (by message) | ERPNext error → Sync Issue | – | – | – | – | **Done not tested live**. The sandbox closing date can only be set in the QBO UI | `qb_issues.classify` | `test_sync_issues` (classify) |
| Auto push and the "Push" button at the same time | – | – | **Fixed** (1ee875a): one QBO record (G2) | **Fixed** (1ee875a): the update is queued again, not dropped (G3) | – | – | **Done+tested** (§7) | `qb_payment_hooks._queue` (`deduplicate=True`), `qb_payment_push.push` (no lock) | A1, C2, C5 (found today) |

### 1.2 Advances

| Case | E→Q | Q→E | Status | Code | Test |
|---|---|---|---|---|---|
| Customer advance (nothing allocated) | Unapplied Payment (cash → Undeposited Funds) | Unapplied Payment → unallocated PE | **Done+tested** | `create` | L2 · `test_unallocated_customer_advance_is_unapplied_payment` |
| Customer advance applied later (invoice advances table) | Same Payment, lines rewritten | QBO link added → re-link | **Done+tested** | `update_allocations` · `relink` | L2, R4, P1 |
| Customer advance re-allocated (Payment Reconciliation) | Same Payment | link moved → re-link | **Done+tested** | as above | R5, A2 |
| Customer advance fully unallocated again (Unreconcile) | Payment lines removed, money unapplied | link removed → re-link | **Done+tested** | as above | R3 · `test_link_removed_leaves_payment_unapplied` |
| Supplier advance (nothing allocated) | JournalEntry (Dr A/P vendor, Cr bank) | – (QBO has no unapplied BillPayment) | **Done+tested** | `push_advance_journal` | L6, C2 |
| Supplier advance applied later | $0 BillPayment links the JE and the bill | – | **Done+tested** | `_sync_advance_link` | L6, R6, C2 |
| Supplier advance re-allocated to another bill | old $0 BillPayment deleted, new one made | – | **Done+tested** | `_sync_advance_link` | X2 |
| Supplier advance fully unallocated again | $0 BillPayment deleted | – | **Done+tested** | `_sync_advance_link` | C2 |
| Supplier advance with deductions | – | – | **Not supported (Sync Issue)** | `create` | `test_supplier_advance_with_deduction_not_supported` |

### 1.3 Reconciliation

| Case | E→Q | Q→E | Status | Code | Test |
|---|---|---|---|---|---|
| Payment Reconciliation (payment ↔ invoice / bill) | Payment / BillPayment lines rewritten | link change → re-link | **Done+tested** | `update_allocations` · `relink` | R5, A2 |
| Credit note (customer), "Update Outstanding for Self" ticked, then Payment Reconciliation | $0 Payment (Credit Link) | – | **Done+tested** | `qb_journal_push.__sync_credit_link`, `qb_links.sync_link` | R1 · `test_credit_note_allocation_sends_only_the_link` |
| Debit note (supplier), ticked, then Payment Reconciliation | $0 BillPayment (Credit Link) | – | **Done+tested** | same | C1 |
| "Update Outstanding for Self" unticked | CreditMemo / VendorCredit applied to the original | – | **Done+tested** (customer R2, supplier X1) | `qb_credits.apply_pushed_credit` | R2, X1 · `test_credit_memo_applied_to_original_invoice`, `test_vendor_credit_applied_to_original_bill` |
| QBO payment applies a CreditMemo / VendorCredit | – | Credit Note JE allocates the note (one per payment + credit) | **Done+tested** | `qb_credits.link_credit_notes` | Day 1 bug 5, A1 (P9) |
| That QBO payment deleted or voided | – | PE and credit JE cancelled, also for a $0 credit-only payment | **Done+tested** (G5 fixed in 6590f12, §7) | `qb_payments.cancel_payment` | A3 (invoice 80 in ERPNext, 100 in QBO) |
| Unreconcile Payment on a Payment Entry | lines rewritten | – | **Done+tested** | `qb_journal_hooks.on_unreconcile_submit` | R3, C2 |
| Unreconcile Payment on a credit / debit note allocation | link deleted | – | **Done+tested** | same | C1 · `test_unreconciled_credit_note_removes_its_link` |
| Cancel a pulled credit allocation JE (CreditApplication) | Cancelled in ERPNext only, with a comment; nothing sent to QBO | – | **Done+tested** (G7 fixed in f1d36e6, §7) | `qb_journal_push.remove_from_quickbooks` | found in cleanup (QBI-00689) |

### 1.4 The two Day 1 "Not supported yet" cases

| Case | Fixed? | Evidence |
|---|---|---|
| Re-allocating a QBO-made payment that also applies credits | **Yes (16 Dec, 0f91a06).** Credit lines and the invoice share they pay are kept; money lines rewritten. Live: Payment 944, PE 00165. Before: | C4: Unreconcile on PE 00089 (QBO Payment 647 = Invoice 100 + CreditMemo 20) → "Not supported yet: re-allocating QuickBooks Payment 647, which also applies credits in QuickBooks". `update_allocations` line 465. No unit test. |
| A supplier payment losing all its allocations | **Yes (16 Dec, 00895a9).** The BillPayment is deleted, the money is pushed as a supplier advance JournalEntry. Live: PE 00163, 00164. Before: | C3: Unreconcile on PE 00095 (BillPayment 679) → "Not supported yet: removing every allocation from QuickBooks BillPayment 679". The bill is 50 in ERPNext and 20 in QBO until somebody acts. `update_allocations` line 473. No unit test. |

### 1.5 QuickBooks side (Q→E)

| QBO record / change | Status | Code | Test |
|---|---|---|---|
| Payment: create, amount edit (amend), link change (re-link), delete | **Done+tested** | `qb_payments.apply_payment`, `qb_pull.pull_deleted_and_voided` | A1–A3, P1 |
| Payment: void | **Done not tested live.** The API void is refused on this sandbox (V5). A UI void is needed | `is_voided_payment` | `test_voided_payment` |
| BillPayment: create, amount edit, link change, delete | **Done+tested** | same, spec `BillPayment` | A1–A3, X4 |
| Payment pushed from ERPNext, then link changed in QBO | **Done+tested**: same PE re-linked, nothing pushed back | `relink` | A2 (PE 00085) |
| Payment pushed from ERPNext, then amount changed in QBO | **Done+tested** (amend, nothing pushed back) | `amend_payment` | X5 |
| Payment pushed from ERPNext, then deleted in QBO | **Done+tested** (PE cancelled). With a deduction: the deduction JE is deleted in QBO too, or a Sync Issue (G6, ac61e75) | `cancel_payment` | A3 |
| Bank account of a pulled Payment / BillPayment | **Done+tested** (G1 fixed in b5c60c3): the QBO deposit / bank / card account through the account links, fallback "Default Account" | `qb_payment_accounts.payment_account` | §7 · `test_payment_accounts` |
| RefundReceipt | **Missing** | – | – |
| Deposit (Undeposited Funds → bank) | **Missing** | – | §3 |
| Transfer | **Missing** | – | – |
| CreditCardPayment | **Missing** | – | – |
| SalesReceipt, Sales Tax Payment (found in the account check) | **Missing** | – | §3 |
| $0 Payment that links a QBO JournalEntry to an invoice | **Done+tested** (G4, e121657): the Journal Entry is reconciled against the invoice. Deleted later: Sync Issue until the link is removed by hand | `apply_payment` | A1 (Invoice 640: 45 in QBO, 60 in ERPNext) |

### 1.6 Journal Entry (E→Q)

| Case | Status | Code | Test |
|---|---|---|---|
| Journal Entry, Write Off Entry | **Done+tested** | `qb_journal_push.__push_journal` | J1–J4 |
| Bank, Cash, Credit Card, Contra, Opening, Depreciation Entry | **Done+tested** (pushed, then deleted on cancel) | same | B1 |
| Credit Note, Debit Note (system, from Payment Reconciliation) | **Done+tested** (only the $0 link) | `__sync_credit_link` | R1, C1 |
| Credit Note, Debit Note made by hand | **Done+tested** (pushed as a normal journal with the party, deleted on cancel) | `__push_journal` | B4 |
| Exchange Rate Revaluation, Exchange Gain Or Loss | **Done+tested**: not sent, by design (QBO books its own) | `__skip_reason` | B1 · `test_exchange_gain_loss_and_pulled_journals_are_skipped` |
| Deferred Revenue, Deferred Expense, Inter Company, Excise | Not sent: status "Skipped", no Sync Issue. Treated as **Not supported** | `__skip_reason` | B1 (Deferred Revenue) |
| Customer / Supplier party lines | **Done+tested** | `__lines` | J1, J4 |
| Employee / other party lines | **Not supported (Sync Issue)** | `__lines` | – |
| Rows referencing invoices / bills | **Done+tested** ($0 Reference Link) | `__sync_reference_link` | J1, J4 |
| References to more than one party | **Not supported (Sync Issue)** | `__party_of_references` | – |
| Cancel | **Done+tested** (links first, then the journal) | `remove_from_quickbooks` | J2, B1 · `TestJournalCancel` |
| Amend | **Done+tested** (same QBO journal while it exists) | `__existing_journal` | J3 · `test_amendment_updates_the_same_journal_while_it_exists` |
| One foreign currency, one rate | **Done+tested** | `__currency` | B2 · `test_one_foreign_currency_sends_currency_and_rate` |
| Mixed currencies | **Not supported (Sync Issue)** | `__currency` | B3 · `test_mixed_currencies_not_supported_and_nothing_sent` |
| Cost center → Class / Location | **Missing** (no ClassRef / DepartmentRef anywhere). Class tracking is off on the sandbox | – | – |
| Auto push off: a journal not pushed by hand | Not sent (by design, setting) | `qb_journal_hooks.__should_push` | – |

### 1.7 QuickBooks JournalEntry (Q→E)

| Case | Status | Code | Test |
|---|---|---|---|
| Create | **Done+tested** | `qb_journal_pull.apply_journal` | P2, A1 |
| Financial edit → cancel + amend | **Done+tested** | `fingerprint`, `__cancel` | P3 · `test_financial_edit_cancels_and_amends` |
| Memo edit → token only | **Done+tested** | same | P4 |
| Delete → cancel | **Done+tested** (pull and, since f3b5f13, "Import from QuickBooks") | `cancel_deleted` | P5, A3, manual Test 9 |
| EUR journal | **Done+tested** (create and delete) | `__row`, `__party_account` | A1, A3 |
| Journal later linked to an invoice inside QBO | **Done+tested** (G4) | – | A1 |
| Class / Department on the QBO journal | **Missing**: ignored, default cost center | `__row` | – |
| Our own journals (pushed, deduction, advance) | **Done+tested**: skipped | `__own_journal` | P2 · `test_own_journals_are_skipped` |

## 2. Sandbox checks run today

Fresh parties `AUD C/S/EURC 151812`, `AUD S2 151812`, `AUD X C/S/EURC 151844`, `AUD CN/DN 151857`. Every document was cancelled after the check. The QBO records were deleted (bills, journals, bill payments) or set to $0 / voided (payments, invoices). The parties are inactive in both systems. `reconcile.run` after the cleanup: Net Customers 58 match, 2 mismatch (only the 2 known items), Net Vendors 37/0, Customers 57/0, Vendors 37/0.

| # | Check | Result |
|---|---|---|
| A1 | QBO Payment 645 into **Checking**, pull | PE 00087 created, but `paid_to` = **Cash - UTC** (G1). BillPayment 648 from Checking → PE 00090 `paid_from` Cash - UTC |
| A1 | QBO Payment 647 = Invoice 100 + CreditMemo 20, pull | PE 00089 (80) + credit JE 00040 ✅ |
| A1 | QBO EUR JournalEntry 649 (A/R-EUR €10, rate 1.1), pull | JE 00041, multi-currency, $11 ✅ |
| A1 | QBO JournalEntry 650 + $0 Payment 651 linking it to Invoice 640 | JE 00042 created. Payment 651 "zero amount", skipped. Invoice 45 in QBO, 60 in ERPNext ❌ (G4) |
| A2 | Payment 645 amount 50 → 60 | PE 00087 cancelled, 00087-1 (60) ✅ |
| A2 | Payment 646 moved to another invoice, BillPayment 648 moved to another bill, pushed Payment 653 moved to another invoice | Same PEs 00088, 00090, 00085 re-linked, no amend, nothing pushed back ✅ |
| A3 | Delete in QBO: Payments 645, 646, 647, 653, 656, BillPayment 648, JournalEntries 649, 650, then pull | Every PE and JE cancelled ✅. Deduction JE 654 of PE 00086 stayed in QBO ❌ (G6). Credit JE 00040 stayed submitted ❌ (G5) |
| B1 | Bank / Cash / Credit Card / Contra / Opening / Depreciation Entry, push, then cancel | JournalEntries 657–662 created with the right accounts, all deleted on cancel ✅. Deferred Revenue and Exchange Gain Or Loss skipped ✅ |
| B2 | EUR journal (Debtors EUR / EUR Petty Cash, rate 1.1) | JournalEntry 663, CurrencyRef EUR, rate 1.1, deleted on cancel ✅ |
| B4 | Hand-made Credit Note (12) and Debit Note (9) journals | JournalEntries 697 and 698 with the party on A/R and A/P, both deleted on cancel ✅ |
| B3 | Mixed EUR + USD journal | "Not supported yet: … more than one currency (EUR, USD)", Sync Issue ✅ |
| C1 | Debit note 15 (ticked) + Payment Reconciliation; then Unreconcile | $0 BillPayment 666, bill 45 in both ✅. After Unreconcile: 666 deleted, bill 60 in both ✅ |
| C2 | Supplier advance 25, bill 40 uses it, then Unreconcile (fresh supplier) | JE 680 + $0 BillPayment 682, bill 15 in both ✅. After Unreconcile: 682 deleted, bill 40 in both, PE unallocated 25 ✅ |
| C3 | Bill payment 30 loses every allocation (Unreconcile) | "Not supported yet: removing every allocation from QuickBooks BillPayment 679" ✅ (still not supported) |
| C4 | Unreconcile on QBO-made PE 00089 that applies a credit | "Not supported yet: re-allocating QuickBooks Payment 647 …" ✅ (still not supported) |
| C5 | PE 25 against a Sales Order | Payment 672, unapplied 25, no lines ✅ |
| Race | PE submitted with auto push on, then pushed directly while the job ran | PE 00085 → Payments 652 **and** 653 · PE 00093 → Payments 672 **and** 673 · PE 00091 → JournalEntries 667 **and** 668 · PE 00092 → "error 6140 Duplicate Document Number" ❌ (G2). The later "advance applied" update of PE 00091 was dropped ❌ (G3) |

### 2.1 Extra checks (X)

| # | Check | Result |
|---|---|---|
| X1 | Supplier return 20 with "Update Outstanding for Self" unticked, against a bill of 70 | VendorCredit applied to the bill: 50 in both ✅ |
| X2 | Supplier advance 30 applied to bill A (50), unreconciled from A, then reconciled to bill B (40) | $0 BillPayment 688 deleted, 690 made for bill B. A = 50, B = 10 in both ✅ |
| X3 | QBO EUR Payment €30 at 1.15 into Checking, pull, then delete | PE 00099 in EUR (Debtors EUR), invoice €70 in both ✅. Bank account: Cash - UTC (G1). Delete → cancelled ✅ |
| X4 | QBO BillPayment 20 → 25, pull, then delete | PE 00100 cancelled, 00100-1 (25), bill 35 in both ✅. Delete → cancelled ✅ |
| X5 | Payment pushed from ERPNext (PE 00098, 30), amount changed to 35 in QBO, pull, then delete | PE 00098-1 (35), invoice 55 in both ✅. Delete → cancelled ✅ |

The X parties (`AUD X … 151844`) were cleaned the same way: every document cancelled, the parties inactive, balance 0 in QBO.

## 3. Account balances (read-only, 15 Dec 2026)

QBO: Trial Balance from 2000-01-01, and the General Ledger by transaction type. ERPNext: GL Entry for US Test Co, not cancelled. Account links: Checking - UTC ↔ Checking (35), Cash - UTC ↔ Undeposited Funds (4), Visa - UTC ↔ Visa (42), Write Off - UTC ↔ Write Off, Debtors ↔ A/R (84), Creditors ↔ A/P (33). "Default Account" in Quickbooks Setting = Cash - UTC.

| Account | QBO | ERPNext | QBO − ERPNext | Why |
|---|---|---|---|---|
| A/R (USD) | 17,706.46 | 17,525.46 | +181.00 | The 2 known items: duplicate PE 00048 (+100) and statement-charge invoice 42 not imported (+81) |
| A/R EUR (home) | 853.20 | 853.20 | 0 | |
| A/P (USD) | −6,750.82 | −6,750.82 | 0 | |
| A/P EUR (home) | −1,080.00 | −1,080.00 | 0 | |
| Visa | −401.40 | −401.40 | 0 | |
| Write Off | 130.00 | 130.00 | 0 | |
| Exchange Gain or Loss | −14.00 | −14.00 | 0 | QBO books it on 5 EUR payments. ERPNext books the same 14 on 5 journal entries |
| Checking | 1,203.20 | −1,928.65 | +3,131.85 | (1) 13 pulled BillPayments paid from Checking in QBO are booked on Cash - UTC in ERPNext: −4,995.09. (2) 6 pulled Payments deposited to Checking in QBO are on Cash - UTC: +1,213.95. (3) QBO records that are not pulled: Deposits +6,494.90, Sales Receipts +562.50, Refund −87.50, Sales Tax Payments −76.90. (4) Duplicate PINV 00109, paid from Checking in ERPNext only: +19.99. Sum: +3,131.85 |
| Cash - UTC ↔ Undeposited Funds | 6,942.94 | 4,503.54 | +2,439.40 | (1) and (2) above, the other side: pulled bill payments on Cash - UTC +5,229.50 (4,995.09 Checking + 234.41 Mastercard), pulled Checking payments on Cash - UTC −1,213.95. (3) Not pulled: Deposits out of Undeposited Funds −1,694.90, Sales Receipts +218.75. (4) Duplicate PE 00048: −100. Sum: +2,439.40 |
| Mastercard | −97.72 | +136.69 | −234.41 | 3 pulled BillPayments paid by Mastercard in QBO are booked on Cash - UTC in ERPNext |

Every difference has a cause. Only causes G1 (bank account on pull) and the missing Deposit / SalesReceipt / Refund / Sales Tax Payment pull change the bank and cash balances. The rest are the 2 known items.

## 4. Known items (status today)

| Item | Status |
|---|---|
| Lakeside Gardens P1: duplicate PE 00048 (QBO Payment 428) | **Cleaned** (§7): PE 00048 cancelled in ERPNext only, zero QBO calls. PE 00047 stays linked |
| Lakeside: duplicate PINV 00109 of PINV 00097 (QBO Purchase 136) | **Cleaned** (§7): PINV 00109 cancelled in ERPNext only, zero QBO calls. PINV 00097 stays linked |
| Duplicate guard | **In place since bcba953** (§7). Before that: **not in place.** Both pairs were made 0.3 s and 4 s apart on 9 Dec by the code of that time (ERPNext default remarks). The pull lock already existed then. No unique index on `quickbooks_payment_id`, `quickbooks_id` or the Entity Map (entity, id). The race in G2 is the same kind of fault on the push side |
| QBI-00030 (invoice 42) | **Ignored.** Since 4875ffc an Ignored record is skipped: no new issue, the cursor moves (§7). Before that, each pull opened a **new** issue for the same record (QBI-00683 today), and the failed record holds "Last Pull At" at 31 Oct 2026. Each pull reads about 490 records and takes about 3 minutes (G8) |

## 5. Gaps found (G)

| # | Gap | Effect | Status |
|---|---|---|---|
| G1 | A pulled Payment / BillPayment always uses the "Default Account" setting, not the QBO deposit / bank / card account | Checking, Cash and Mastercard balances differ (§3) | Fixed (b5c60c3) |
| G2 | Auto push job and a direct push (button, bulk, script) can run together. No lock per document | Two QBO payments or journals for one PE. A BillPayment fails with error 6140 | Fixed (1ee875a) |
| G3 | The push job uses `job_id` + `deduplicate=True`. An update queued while the first job still runs is dropped | The advance link (or a new allocation) never reaches QBO. Silent | Fixed (1ee875a) |
| G4 | A QBO payment line on a JournalEntry that is not a PE's own journal is ignored | A journal applied to an invoice in QBO does not change the invoice in ERPNext | Fixed (e121657, 85ac26c) |
| G5 | QBO payment that applied a credit is deleted / voided: the credit JE in ERPNext stays | Invoice and credit note differ | Fixed (6590f12) |
| G6 | A pushed PE with a deduction is deleted in QBO: the deduction JE stays in QBO | Customer balance in QBO is lower by the deduction | Fixed (ac61e75) |
| G7 | Cancelling a pulled credit JE tries to delete "CreditApplication" in QBO | Error 500 and a false Sync Issue | Fixed (f1d36e6) |
| G8 | An Ignored Sync Issue does not stop a new issue for the same record, and the failure holds the pull cursor | Slow pull (3 min), issue noise | Fixed (4875ffc) |
| G9 | Day 1 cases still not supported (§1.4) | Sync Issue, the two systems differ until fixed by hand | Fixed: C3 (00895a9), C4 (0f91a06) |
| G10 | Q→E not pulled: Deposit, Transfer, SalesReceipt, RefundReceipt, CreditCardPayment, Sales Tax Payment | Bank, cash and card balances differ | Backlog |

## 6. Priorities (decided 15 Dec 2026)

Effort is developer hours, including unit tests, a live sandbox run and the docs.

Decision: build items 1–6 and 11 on 16 Dec, in the order 1, 2, 3, 4, 5, 11, 6, one commit each. Items 7–10 and 12 come after the demo. Items 13–24 are the backlog, tracked in a separate GitHub issue.

**MUST before the client demo (build 16 Dec)**

| # | Item | Hours |
|---|---|---|
| 1 | G2 + G3: a lock per document around push (Payment Entry and Journal Entry), and re-queue (not drop) an update that arrives while a push runs | 4 |
| 2 | G1: pulled payments use the QBO deposit / bank / card account through the Account links, fallback "Default Account". Plus a script that re-points the 51 pulled PEs (cancel + amend with the pull flag, ERPNext only) | 6 |
| 3 | Lakeside cleanup: cancel PE 00048 and PINV 00109 in ERPNext only (approved) | 0.5 |
| 4 | G8: an Ignored issue makes the record "skipped (ignored)", not "failed": no new issue, cursor moves | 2 |

**SHOULD in this sprint.** Items 5, 6 and 11: build 16 Dec. Items 7–10 and 12: **after the demo**.

| # | Item | Hours | When |
|---|---|---|---|
| 5 | Duplicate guard on create: check the Entity Map row and the id field under a lock per QBO record before insert (pull of Payment, BillPayment, Purchase, JournalEntry) | 3 | 16 Dec |
| 6 | G5: cancel the credit JE when the QBO payment that applied the credit is deleted or voided | 3 | 16 Dec |
| 7 | G4: QBO payment lines on a pulled JournalEntry → reconcile that Journal Entry against the invoice / bill in ERPNext | 5 | after demo |
| 8 | G9 case 2: a BillPayment that loses every allocation → delete it and push the money as a supplier advance journal | 4 | after demo |
| 9 | G9 case 1: re-allocate a QBO-made payment that applies credits (keep the credit lines, rewrite the invoice lines) | 4 | after demo |
| 10 | G6: Sync Issue (or delete during the next push run) for the deduction JE of a PE deleted in QBO | 2 | after demo |
| 11 | G7: never send a QBO delete for a Journal Entry that came from the pull | 1 | 16 Dec |
| 12 | Unit tests for the untested "Not supported" branches (taxes, separate party account, Sales / Purchase Order, both Day 1 cases) | 2 | after demo |

**BACKLOG** (separate GitHub issue)

| # | Item | Hours |
|---|---|---|
| 13 | Deposit pull (Undeposited Funds → bank) | 8 |
| 14 | Internal Transfer push and Transfer pull (cross-currency: decision Q6) | 8 |
| 15 | SalesReceipt pull | 6 |
| 16 | Refunds: Pay → Customer push, RefundReceipt pull, supplier refund | 10 |
| 17 | CreditCardPayment pull | 4 |
| 18 | Sales Tax Payment pull | 3 |
| 19 | Taxes on a Payment Entry | 6 |
| 20 | Employee / Shareholder party (payments and journal lines) | 6 |
| 21 | Advances in a separate party account | 4 |
| 22 | Cost center ↔ Class / Location (both ways) | 8 |
| 23 | Closed-period live check (needs a QBO closing date set in the UI) | 1 |
| 24 | Deferred Revenue / Expense, Inter Company: Sync Issue instead of a silent "Skipped" | 1 |

MUST total: 12.5 h. SHOULD total: 24 h. BACKLOG total: 65 h.

## 7. Built after the decisions (15 Dec 2026)

One commit each, in the decided order. Full unit suite: 367 tests, all pass. E1–E6 live: all pass.

| # | Item | Commit | Live check |
|---|---|---|---|
| 1 | G2 + G3: lock per document around Payment Entry and Journal Entry push; an update that arrives during a push is queued again | 1ee875a | Auto job and the push button at the same moment: 3 Receive payments, 1 BillPayment, 1 advance JE with its link, 1 JE. Each made exactly one QBO record. The advance link reached QBO (bill 15 in both) |
| 2 | G1: pulled Payment / BillPayment use the QBO deposit / bank / card account | b5c60c3 | Repair script `maintenance.repoint_pulled_payments`: the dry run listed 22 PEs; the real run amended all 22 (6 Payments and 13 BillPayments to Checking, 3 BillPayments to Mastercard), 0 failed, 0 QBO calls. A second dry run: 0 to change |
| 3 | Lakeside cleanup | data only | PE 00048 and PINV 00109 cancelled in ERPNext only, under the pull flags, 0 QBO calls (asserted) |
| 4 | G8: Ignored issue → "skipped (ignored)", no new issue, the cursor moves | 4875ffc | Unit tests. QBI-00683 (invoice 42) is still **Open**, so it still holds the cursor: ignore it to release the cursor |
| 5 | Duplicate guard on pull: a lock per QBO record, fresh read, then the Entity Map and the id field | bcba953 | Two pulls of QBO JournalEntry 713 started at the same moment: one created ACC-JV-2026-00058, the other skipped it ("already in ERPNext") |
| 11 | G7: never delete in QBO a Journal Entry that came from the pull | f1d36e6 | ACC-JV-2026-00058 cancelled in ERPNext: QBO JournalEntry 713 unchanged, comment added, no error |
| 6 | G5: cancel the credit JE when the QBO payment that applied the credit is deleted or voided | 6590f12 | $0 Payment 716 applied CreditMemo 715 to Invoice 714 (credit JE ACC-JV-2026-00059). Payment deleted in QBO → JE cancelled, invoice back to 50, credit note open again (−20) |

Test records were removed from QBO afterwards. Their ERPNext documents are cancelled and the test customer is inactive.

### 7.1 Reconciliation and account check after the fixes

`reconcile.run`: customers 58 match, vendors 38 match; net customers 60 match and 1 mismatch (Travis Waldron, −81: invoice 42, not imported); net vendors 38 match.

| Account | QBO | ERPNext | QBO − ERPNext | Why |
|---|---|---|---|---|
| A/R (USD) | 18,081.21 | 18,000.21 | +81.00 | Invoice 42 (Travis Waldron), not imported |
| A/P (USD) | −6,860.82 | −6,860.82 | 0 | |
| Visa | −401.40 | −401.40 | 0 | |
| Mastercard | −97.72 | −97.72 | 0 | Was −234.41 before G1 |
| Write Off | 130.00 | 130.00 | 0 | |
| Checking | 1,203.20 | −5,689.80 | +6,893.00 | Only G10: Deposits +6,494.90, Sales Receipts +562.50, Sales Tax Payments −76.90, Refund −87.50 |
| Cash - UTC ↔ Undeposited Funds | 6,942.94 | 8,419.09 | −1,476.15 | Only G10: Deposits out of Undeposited Funds −1,694.90, Sales Receipts +218.75. Payments match exactly (8,419.09, 36 records) |

By type, the records that both systems have now match: Checking payments and bill payments −3,038.94 in QBO plus 2 advance journals −50.00 = −3,088.94 in ERPNext Payment Entries; expenses −1,700.86 in both; the card credit −900.00 in both. The bank and cash differences come only from the G10 records that are not pulled yet.
