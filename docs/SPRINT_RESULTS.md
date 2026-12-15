# Sprint 15–17 Dec 2026: live results

Scope and decisions: [FULL_TWO_WAY_PLAN.md](FULL_TWO_WAY_PLAN.md), "Sprint 15–17 Dec 2026".

**Setup**
- **QuickBooks:** sandbox "Sandbox Company US 6941", minorversion 75, multi-currency on (EUR).
- **ERPNext:** `site1.local`, company "US Test Co", ERPNext v15.
- **Test data:** a new customer and supplier for each run, `D1 Lakeside 141810` and `D1 Greenleaf 141810`.
- **Background jobs:** auto push ran on the real RQ worker (`frappe worker`), not inline.

## Day 1: Payment Entry push (run on 14 Dec 2026)

| # | Scenario | ERPNext | QuickBooks result | |
|---|---|---|---|---|
| L1 | Receive against three invoices, one of them partly paid | PE ACC-PAY-2026-00052 (200) | Payment 490: Invoice 487 = 100, 488 = 50, 489 = 50; deposited to Checking. Invoice balances 0 / 0 / 30, as in ERPNext | ✅ |
| L2 | Customer advance into cash, auto push; then an invoice that uses the advance (advances table) | PE 00057 (30, Cash), SINV 00118 | Background job → Payment 500, unapplied 30, deposited to **Undeposited Funds**. After the invoice was submitted, a second job rewrote the lines to Invoice 501 = 30: unapplied 0, invoice balance 0 | ✅ after fix 1 |
| L3 | Payment with a write-off deduction | PE 00053 (95 + 5 write-off) | JE 492 (Dr Write Off 5 / Cr A/R 5, customer) applied inside Payment 493: Invoice 491 = 100, JE = 5, total 95. Invoice balance 0 | ✅ |
| L4 | Payment against an invoice and a credit note | PE 00054 (40): SINV 00116 = 60, credit note 00117 = −20 | Payment 496: Invoice 494 = 60, CreditMemo 495 = 20, total 40. Invoice and credit balances 0 | ✅ |
| L5 | Bill paid by check, then by credit card | PE 00055 (50, Checking) and PE 00056 (30, Visa) | BillPayment 498 (Check, DocNumber LIVE-52114) and BillPayment 499 (CreditCard). Bill 497 balance 0 | ✅ |
| L6 | Supplier advance, auto push; then a bill that uses the advance | PE 00058 (25), PINV 00113 (40) | JE 502: Dr A/P 25 (vendor) / Cr Checking 25. After the bill: $0 BillPayment 504 linking Bill 503 = 25 and JE 502 = 25. Bill balance 15 | ✅ |
| L7 | EUR customer, invoice at rate 1.10, payment at 1.12 into USD Checking | SINV 00119 (€100), PE 00059 (€60) | Payment 506: EUR, ExchangeRate 1.12, total 60, Invoice 505 = 60, deposited to Checking. Invoice balance €40 | ✅ |
| L8 | Cancel a customer payment, then amend it | PE 00060 → 00060-1 | Cancel: Payment 508 set to 0 (QuickBooks refuses void), invoice balance back to 70. Amend: the **same Payment 508** filled again (Invoice 507 = 70), invoice balance 0 | ✅ |
| L9 | Cancel a bill payment, then amend it | PE 00061 → 00061-1 | Cancel: BillPayment 510 **deleted**. The comment and the Sync Log entry ("BillPayment deleted (ERPNext Payment Entry cancelled)") were written first. Bill balance back to 60. Amend: new BillPayment 511, bill balance 0 | ✅ |
| L10 | Cancel a payment that has a deduction journal | PE 00062 (48 + 2 write-off) | Payment 514 set to 0 first, then JE 513 deleted. Entity Map: Payment Cancelled, JE "Deleted in QuickBooks" | ✅ |
| L11 | Pull right after the pushes (echo) | scheduled pull | Every pushed Payment / BillPayment (490 … 514) skipped as "own push from ERPNext (same SyncToken)". 0 created. The 13 invoice/bill updates were SyncToken-only (applying a payment changes the invoice's token) | ✅ |
| L12 | Bulk push from the list: one new PE and one already pushed | PE 00063 + PE 00052 | `{"pushed": 2, "failed": 0}`. 00063 → Payment 516 (Invoice 515 = 25); 00052 unchanged ("already has these allocations") | ✅ |

**Not supported yet.** Each of these opens a Sync Issue "Not supported yet: …" (unit tests):
- refunds (Pay → Customer, Receive ← Supplier);
- Employee and Shareholder parties;
- Internal Transfer;
- taxes on a Payment Entry;
- Journal Entry references in a Payment Entry (Day 2).

### Bugs found by the live run (fixed the same day, each with a unit test)

1. **Re-allocating a customer Payment failed.** A sparse Payment update without `CustomerRef` gets QuickBooks error 2020. The connector now sends the customer with the new lines. Found in L2.
2. **A failed background push showed "Pending".** The job's rollback also removed the Error status. The Sync Issue was kept, but the form did not show the failure. The job now writes the Error status again after the rollback.
3. **The deduction journal was not shown on the form.** "QuickBooks Journal ID" now shows the deduction JE.
4. **Pull skipped 15 open QuickBooks documents.** They carried names of ERPNext documents, because the naming series was reused after test data was deleted. These are imported now under the rule in the plan's "safe defaults".
5. **Pull put a whole credit on one invoice.** QuickBooks Payment 164 applied CreditMemo 163 to Invoice 145 (108.25) and Invoice 34 (216.50). Invoice 145 was missing in ERPNext, so all 324.75 went to Invoice 34. Fixes:
   - each invoice now gets at most what QuickBooks applied to it;
   - a missing invoice raises a Sync Issue;
   - the wrong entry, ACC-JV-2026-00018, was cancelled and the link pulled again correctly.
6. **Invoices 103 and 129 failed on every pull** with "UOM Nos cannot be removed … Item Price". Moving the item to a fractional unit now moves its Item Prices first.

### End of day 1 checks

| Check | Result |
|---|---|
| Unit tests, whole suite in one process | 307 / 307 ✅ |
| Push regression E1–E6 (live) | ✅: E1 SINV 00140 → Invoice 517, total 108.25 and tax 8.25 equal ERPNext · E2 voided · E3 amend → same Invoice 517, 324.75 · E4 CreditMemo 519 and VendorCredit 521 deleted · E5 Bill 522 deleted, amend → Bill 523 (70) · E6 rename → DisplayName updated |
| `reconcile.run` | Customers 53 match, 0 mismatch · Vendors 33 match, 0 mismatch ✅ (before: 8 + 2 mismatches, all bugs 4–6) |

## Day 2: reconciliation both ways and Journal Entries (run on 15 Dec 2026)

Test data: a new customer and supplier for each run (`D2 Customer …`, `D2 Supplier …`, `D2A …`). Manual test guide: [MANUAL_TESTS_DAY2.md](MANUAL_TESTS_DAY2.md).

| # | Scenario | ERPNext | QuickBooks result | |
|---|---|---|---|---|
| J1 | Write-off journal against an invoice ($100, write off $30), button push | SINV 00154, JE ACC-JV-2026-00025 | JournalEntry 573 (Dr Write Off 30 / Cr A/R 30, customer). $0 Payment 574 links Invoice 572 = 30 and JE 573 = 30. Invoice balance 70 | ✅ |
| J2 | Cancel J1 | JE 00025 Deleted | Payment 574 deleted first, then JE 573. Invoice balance 100 | ✅ |
| J3 | Amend J1 to $40 (no button: the hook pushes an amendment) | JE 00025-1 | JournalEntry 575 and its link. Invoice balance 60 | ✅ |
| J4 | Supplier journal against a bill ($80, $20), then cancel | PINV 00128, JE 00026 | JournalEntry 578 (Dr A/P 20, vendor); $0 BillPayment 579 links Bill 577 and the JE. Bill balance 60. Cancel: 579 and 578 deleted, bill balance 80 | ✅ |
| J5 | Payment Entry that pays a journal (customer debit JE $45) | JE 00028, PE 00078 | JournalEntry 586 pushed first; Payment 587 has the line JournalEntry 586 = 45 (was "Not supported yet") | ✅ |
| R1 | Credit note with "Update Outstanding for Self" **ticked**, then Payment Reconciliation | SINV 00155 ($90), credit note 00156 ($25), system JE 00027 (Credit Note) | Before: Credit Memo 25 unapplied, invoice 90. After: $0 Payment 582 (Credit Link) links both. Invoice balance 65, credit 0 | ✅ |
| R2 | Return with "Update Outstanding for Self" **unticked** | SINV 00157 ($60), return 00158 ($20) | Credit Memo applied to the original. Invoice balance 40 | ✅ |
| R3 | Unreconcile Payment on a pushed Payment Entry | PE 00079 ($40 → SINV 00157) | Payment 588: no invoice line, unapplied 40. Invoice balance 40, as in ERPNext | ✅ |
| R4 | Day 1 re-check: customer advance used by an invoice (advances table) | PE 00080 ($50), SINV 00159 ($30) | Payment 589: Invoice 590 = 30, unapplied 20 | ✅ |
| R5 | Day 1 re-check: re-allocate the rest of the advance with Payment Reconciliation | SINV 00160 ($40) | Same Payment 589: Invoice 590 = 30 + Invoice 591 = 20, unapplied 0. Invoice balance 20 | ✅ |
| R6 | Day 1 re-check: supplier advance used by a bill | PE 00081 ($25), PINV 00129 ($60) | JE 592 + $0 BillPayment 594. PE status Synced (not Pending). Bill balance 35 | ✅ |
| P1 | QuickBooks: invoice added to the unapplied Payment 588 (same total), then pull | PE 00079 | The **same** PE 00079 allocated 40 to SINV 00157 (no amend). Invoice outstanding 0 in both | ✅ |
| P2 | QuickBooks: new journal entry (Dr Advertising 12.50 / Cr A/R 12.50, customer), pull | JE 595 | ACC-JV-2026-00029 created, party on the Debtors row. Our own journals (492 … 575) skipped in the same pull | ✅ |
| P3 | QuickBooks: amounts changed to 20, pull | | JE 00029 cancelled, 00029-1 ($20) submitted | ✅ |
| P4 | QuickBooks: memo only changed, pull | | "edited in QuickBooks (not financial): token updated", no new JE | ✅ |
| P5 | QuickBooks: journal deleted, pull | | JE 00029-1 cancelled with a comment | ✅ |

### Bugs found by the live run (fixed the same day, each with a unit test)

1. **A pulled payment ignored its own deduction journal line.** QuickBooks Payment 548 applies Invoice 436 = 5, Invoice 527 = 95 and its deduction JE 547 = 5, total 95. The pull capped the allocations at 95, so SINV 00145 got 90. The deduction journal now counts with the money. PE 00073 was re-linked correctly (00145 = 95).
2. **QuickBooks applied deduction journals with its own $0 payment.** Sandbox "Automatically apply credits" is on. QuickBooks applied the unapplied payments 554, 556 and 558 to open invoices. It also made $0 Payment 562, which applies the deduction journals 553, 555 and 557 (5 + 5 + 15) to Invoice 436. The pull now:
   - mirrors the payment link changes on the same Payment Entries (item 5);
   - allocates the deduction amounts of PEs 00074, 00075 and 00077 to SINV 00100-1 for Payment 562;
   - keeps those allocations when Payments 554, 556 and 558 are pulled again.
3. **Script error, not product:** the first J1 run rolled back after the push. The orphan JournalEntry 570 and Payment 571 were deleted in QuickBooks, and ERPNext JE 00024 was cancelled.

### End of day 2 checks

| Check | Result |
|---|---|
| Unit tests, whole suite in one process | 339 / 339 ✅ (Day 1: 307) |
| Push regression E1–E6 (live) | ✅: E1 SINV 00161 → Invoice 596, 108.25 / tax 8.25 · E2 voided · E3 amend → same Invoice 596, 324.75 · E4 CreditMemo 598 and VendorCredit 600 deleted · E5 Bill 601 deleted, amend → Bill 602 (70) · E6 rename → DisplayName updated |
| `reconcile.run`, documents | Customers 56 match, 0 mismatch · Vendors 36 match, 0 mismatch ✅ |
| `reconcile.run`, net balances | Vendors 36 match, 0 mismatch ✅ · Customers 57 match, 2 mismatch: both known, below |

**The 2 known net differences (not Day 2 bugs):**
- **Lakeside Gardens P1, −100.** QuickBooks Payment 428 was pulled twice on 9 Dec (PE 00047 and PE 00048, within seconds, in one pull run). PE 00048 is the duplicate. Cancelling it with the pull flag set (so QuickBooks is not changed) fixes the difference. This waits for approval because it cancels a submitted document. The same run also made a duplicate bill from Purchase 136: PINV 00097 and PINV 00109.
- **Travis Waldron, −81.** QuickBooks invoice 42 has only a SubTotal line (a statement charge) and can't be imported. The $81 payment 98 is in ERPNext as an advance. Sync Issue QBI-00030 is retried on every pull. That retry is a backlog item.
